#!/usr/bin/env python3
"""epidissect : désassembleur de trames MeshCore / EpiLink / Reticulum, à la Wireshark, sur votre machine.

Écoute ce que capte une carte companion MeshCore et décode chaque trame (mêmes couches que la supervision : radio,
MeshCore, EpiLink, Reticulum). Rien n'est jamais émis : le programme ne fait qu'écouter le journal de réception de la
carte (trames 0x88).

Sources :
  epidissect                         # par reticore (coresplitter, 127.0.0.1:5000) : la carte reste partagée
  epidissect --port /dev/ttyUSB0     # carte branchée en USB, ouverte pour nous seuls (reticore arrêté)
  epidissect --read capture.jsonl    # relire une capture enregistrée
Affichage :
  (défaut)        interface dans le navigateur : tableau en direct + désassembleur côte à côte
  --text          une ligne par trame dans le terminal ; -V : l'arbre complet de chaque trame
Autres :
  --write FICHIER enregistre la capture (une trame par ligne, JSON) ; --filter MOTS ne garde que les trames qui
  contiennent tous ces mots (type, routage, empreintes, octets hexa) ; --clear DB : clair EpiLink de ce nœud
  (record_clear) pour la vue déchiffrée.
"""
import argparse
import asyncio
import collections
import datetime as dt
import json
import os
import pathlib
import sys
import threading
import time
import urllib.parse
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

HERE = pathlib.Path(__file__).resolve().parent
# Dans le dépôt : décodeur et interface partagés avec la supervision. Installé : tout est copié à côté.
for d in (HERE, HERE.parent / "pc" / "supervision"):
    if (d / "dissect.py").exists() and str(d) not in sys.path:
        sys.path.insert(0, str(d))
import dissect                      # noqa: E402
import live                         # noqa: E402

WEB_DIRS = [HERE / "web", HERE.parent / "pc" / "supervision" / "web"]
WEB_FILES = {"/": "index.html", "/index.html": "index.html", "/epidissect.js": "epidissect.js", "/dissector.js": "dissector.js",
             "/style.css": "style.css", "/theme.js": "theme.js", "/epidissect.css": "epidissect.css"}
TYPES = {"text/html", "application/javascript", "text/css"}
KEEP = 20000


def packet_from_log(payload, ts, pid, names=None):
    """Événement RX_LOG_DATA de la bibliothèque meshcore (raw_hex : SNR, RSSI, trame) → paquet décodé."""
    p = live.parse_rx_log(bytes([live.LOG_RX]) + bytes.fromhex(payload["raw_hex"]), ts, pid)
    if names:
        p["path_names"] = [names.get(h, "") for h in p["path"]]
        for k in ("src", "dst"):
            if p.get(k) and names.get(p[k][:2]):
                p[f"{k}_name"] = names[p[k][:2]]
    return p


def matches(p, words):
    """Même règle que le filtre du journal de la supervision : chaque mot doit apparaître quelque part."""
    hay = " ".join(str(x) for x in [p["type"], "epilink" if p["type"] == "RAW_CUSTOM" else None, p["route"], p.get("src"), p.get("dst"), *p["path"], *p.get("path_names", []),
                                     p.get("name"), p.get("src_name"), p["raw"]] if x).lower()
    return all(w in hay for w in words)


class Capture:
    """Trames reçues, en mémoire (les KEEP dernières), remplies par un fil qui écoute la carte."""

    def __init__(self, keep=KEEP, write=None):
        self.buf, self.lock, self.next_id = collections.deque(maxlen=keep), threading.Lock(), 1
        self.status = {"source": None, "connected": False, "error": None, "node": None, "count": 0}
        self.names, self.write, self.listeners = {}, write, []

    def add(self, payload, ts=None):
        ts = ts or time.time()
        with self.lock:
            try:
                p = packet_from_log(payload, ts, self.next_id, self.names)
            except (ValueError, KeyError, IndexError):
                return None
            self.next_id += 1
            self.buf.append(p)
            self.status["count"] += 1
        if self.write:
            self.write.write(json.dumps({"t": ts, "raw_hex": payload["raw_hex"]}) + "\n")
            self.write.flush()
        for f in self.listeners:
            f(p)
        return p

    def since(self, pid):
        with self.lock:
            return [p for p in self.buf if p["id"] > pid], self.next_id - 1

    def all(self):
        with self.lock:
            return list(self.buf)

    def load(self, path):
        """Relit une capture --write (ou toute ligne {t, raw_hex})."""
        with open(path, encoding="utf-8") as f:
            for line in f:
                try:
                    d = json.loads(line)
                    self.add({"raw_hex": d["raw_hex"]}, float(d["t"]))
                except (ValueError, KeyError, TypeError):
                    continue
        self.status.update(source=f"fichier {path}", connected=False)

    # ---- écoute de la carte ----
    def run(self, port=None, host=None, tcp_port=None, stop=None):
        asyncio.run(self._listen(port, host, tcp_port, stop or threading.Event()))

    async def _listen(self, port, host, tcp_port, stop):
        from meshcore import EventType, MeshCore
        self.status["source"] = f"carte USB {port}" if port else f"reticore (coresplitter {host}:{tcp_port})"
        delay = 2
        while not stop.is_set():
            mc = None
            try:
                mc = await (MeshCore.create_serial(port, 115200) if port else MeshCore.create_tcp(host, tcp_port))
                if mc is None:
                    raise ConnectionError("la carte ne répond pas" if port else "coresplitter injoignable : reticore est-il lancé ?")
                self.status.update(connected=True, error=None, node=(mc.self_info or {}).get("name"))
                delay = 2
                mc.subscribe(EventType.RX_LOG_DATA, lambda e: self.add(e.payload))
                try:   # noms des contacts de la carte : un chemin « 5c → a3 » devient « Rooftop → Relais »
                    await mc.ensure_contacts()
                    self.names = {k[:2]: c.get("adv_name", "") for k, c in (mc.contacts or {}).items()}
                except Exception:
                    pass
                while not stop.is_set() and mc.is_connected:
                    await asyncio.sleep(0.5)
                if not stop.is_set():
                    raise ConnectionError("connexion perdue")
            except Exception as e:   # carte débranchée, reticore arrêté : on réessaie, sans fin
                err = ("coresplitter injoignable : lancer reticore (ou reticore dissect)" if isinstance(e, ConnectionRefusedError) and not port
                       else str(e) or type(e).__name__)
                self.status.update(connected=False, error=err)
                await asyncio.sleep(delay)
                delay = min(delay * 2, 30)
            finally:
                if mc is not None:
                    try:
                        await mc.disconnect()
                    except Exception:
                        pass


# ---------- interface web locale ----------

def make_handler(cap, clears, port):
    class H(BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def send(self, code, body, ctype="application/json; charset=utf-8", extra=None):
            if isinstance(body, (dict, list)):
                body = json.dumps(body, ensure_ascii=False).encode()
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Content-Security-Policy", "default-src 'self'; frame-ancestors 'none'")
            for k, v in (extra or {}).items():
                self.send_header(k, v)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self):
            # Pas de rebinding DNS : seulement par 127.0.0.1 ou localhost (aucun autre site ne peut lire les trames).
            if self.headers.get("Host") not in (f"127.0.0.1:{port}", f"localhost:{port}"):
                return self.send(403, {"error": "hôte refusé"})
            u = urllib.parse.urlsplit(self.path)
            q = urllib.parse.parse_qs(u.query)
            if u.path in WEB_FILES:
                name = WEB_FILES[u.path]
                for d in WEB_DIRS:
                    f = d / name
                    if f.exists():
                        ctype = {"html": "text/html", "js": "application/javascript", "css": "text/css"}[name.rsplit(".", 1)[1]]
                        return self.send(200, f.read_bytes(), f"{ctype}; charset=utf-8")
                return self.send(404, {"error": "absent"})
            if u.path == "/api/frames":
                try:
                    since = int(q.get("since", ["0"])[0])
                except ValueError:
                    return self.send(400, {"error": "since : entier"})
                ps, last = cap.since(since)
                return self.send(200, {"last": last, "frames": ps[-2000:], "status": cap.status})
            if u.path == "/api/dissect":
                h = q.get("raw", [""])[0]
                try:
                    if len(h) > 600 or len(h) % 2:
                        raise ValueError
                    raw = bytes.fromhex(h)
                    snr = float(q["snr"][0]) if q.get("snr", [""])[0] else None
                    rssi = float(q["rssi"][0]) if q.get("rssi", [""])[0] else None
                except ValueError:
                    return self.send(400, {"error": "raw : hexadécimal, 300 octets au plus"})
                out = dissect.dissect(raw, snr, rssi, clears=clears, show_clear=q.get("clair", ["0"])[0] == "1")
                out["clear"] = "ok" if clears else "off"
                return self.send(200, out)
            if u.path == "/api/save":
                body = "".join(json.dumps({"t": dt.datetime.fromisoformat(p["t"].replace("Z", "+00:00")).timestamp(),
                                           "raw_hex": bytes([round(p["snr"] * 4) & 0xFF, p["rssi"] & 0xFF]).hex() + p["raw"]}) + "\n"
                               for p in cap.all()).encode()
                name = f"capture-{time.strftime('%Y%m%d-%H%M%S')}.jsonl"
                return self.send(200, body, "application/x-ndjson", {"Content-Disposition": f'attachment; filename="{name}"'})
            return self.send(404, {"error": "inconnu"})
    return H


# ---------- mode texte ----------

def tree_lines(layers, depth=1):
    for n in layers:
        yield "  " * depth + n["n"] + (f" : {n['v']}" if n.get("v") else "") + (" [chiffré]" if n.get("enc") else "")
        yield from tree_lines(n.get("c", []), depth + 1)


def text_line(p):
    path = " → ".join((nm or h) for h, nm in zip(p["path"], p.get("path_names", [""] * len(p["path"])))) or "—"
    local = dt.datetime.fromisoformat(p["t"].replace("Z", "+00:00")).astimezone().strftime("%H:%M:%S")
    return (f"{local}  {p['snr']:6.2f} dB {p['rssi']:5d} dBm  {p['type']:<11} {p['route']:<16} "
            f"{p['hops']:>2} saut(s)  {p['len']:>3} o  {path}")


def main(argv=None):
    a = argparse.ArgumentParser(prog="epidissect", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    src = a.add_mutually_exclusive_group()
    src.add_argument("--port", metavar="DEV", help="carte branchée en USB (reticore arrêté : la carte n'est pas partagée)")
    src.add_argument("--tcp", metavar="HÔTE:PORT", default="127.0.0.1:5000", help="coresplitter de reticore (défaut 127.0.0.1:5000)")
    src.add_argument("--read", metavar="FICHIER", help="relire une capture (--write)")
    a.add_argument("--write", metavar="FICHIER", help="enregistrer chaque trame reçue (JSON, une par ligne)")
    a.add_argument("--text", action="store_true", help="terminal : une ligne par trame")
    a.add_argument("-V", "--verbose", action="store_true", help="avec --text : l'arbre complet de chaque trame")
    a.add_argument("--filter", default="", metavar="MOTS", help="ne garder que les trames qui contiennent tous ces mots")
    a.add_argument("--clear", metavar="DB", help="clair EpiLink de ce nœud (record_clear) : vue déchiffrée")
    a.add_argument("--http", type=int, default=8770, metavar="PORT", help="port de l'interface (127.0.0.1 seulement, défaut 8770)")
    a.add_argument("--no-browser", action="store_true", help="ne pas ouvrir le navigateur")
    o = a.parse_args(argv)

    out = open(o.write, "a", encoding="utf-8") if o.write else None
    if out:
        os.chmod(o.write, 0o600)   # métadonnées de trafic : lisible par vous seul
    cap = Capture(write=out)
    clears = dissect.ClearStore(o.clear) if o.clear else None
    words = o.filter.lower().split()

    if o.text:
        def show(p):
            if not matches(p, words):
                return
            print(text_line(p), flush=True)
            if o.verbose:
                d = dissect.dissect(bytes.fromhex(p["raw"]), p["snr"], p["rssi"], clears=clears)
                print("\n".join(tree_lines(d["layers"])) + "\n", flush=True)
        cap.listeners.append(show)

    stop = threading.Event()
    if o.read:
        cap.load(o.read)
    else:
        if o.port:
            target = dict(port=o.port)
        else:
            host, _, p = o.tcp.rpartition(":")
            if not host or not p.isdigit():
                a.error("--tcp HÔTE:PORT")
            if host not in ("127.0.0.1", "localhost", "::1"):
                print(f"attention : coresplitter n'a pas d'authentification ; {host} devrait être un tunnel SSH ou WireGuard", file=sys.stderr)
            target = dict(host=host, tcp_port=int(p))
        threading.Thread(target=cap.run, kwargs=dict(target, stop=stop), daemon=True, name="capture").start()

    try:
        if o.text:
            if o.read:
                return 0
            last_err = None
            while True:   # l'affichage se fait dans le fil de capture ; ici, l'état de la connexion
                st = cap.status
                if st["error"] != last_err:
                    last_err = st["error"]
                    print(f"[{st['source']}] {'connecté' if st['connected'] else st['error'] or 'connexion…'}", file=sys.stderr)
                time.sleep(1)
        srv = ThreadingHTTPServer(("127.0.0.1", o.http), make_handler(cap, clears, o.http))
        url = f"http://127.0.0.1:{o.http}/"
        print(f"epidissect : {url}  (Ctrl+C pour arrêter)")
        if not o.no_browser:
            threading.Timer(0.5, webbrowser.open, (url,)).start()
        srv.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        stop.set()
        if out:
            out.close()
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except BrokenPipeError:   # epidissect --text | head : la suite est jetée, sans trace d'erreur
        os.dup2(os.open(os.devnull, os.O_WRONLY), sys.stdout.fileno())
        sys.exit(0)
