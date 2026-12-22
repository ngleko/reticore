"""Paquets radio en direct : décodage des trames entendues par la radio (journal LOG_RX_DATA, 0x88).

Source réelle : la table raw_rx du cache coresplitter, remplie quand coresplitter tourne avec
CORESPLITTER_RECORD_RADIO_RX=true. Lecture seule, rien n'est émis. Source de démo : DemoFeed fabrique de
vraies trames MeshCore sur les nœuds de demo-state.json, décodées par le même code.

Format (MeshCore src/Packet.cpp) : [SNR×4][RSSI][en-tête][codes transport 4 o si route 0/3][path_len]
[chemin : hops × taille de hash][charge utile]. En flood, chaque répéteur ajoute son hash au chemin :
la liste se lit de la source vers nous. En direct, le chemin est consommé en route : il arrive vide.
"""
import collections
import datetime as dt
import json
import random
import secrets
import socket
import sqlite3
import struct
import threading
import time

ROUTES = {0: "transport_flood", 1: "flood", 2: "direct", 3: "transport_direct"}
TYPES = {0: "REQ", 1: "RESPONSE", 2: "TXT_MSG", 3: "ACK", 4: "ADVERT", 5: "GRP_TXT", 6: "GRP_DATA", 7: "ANON_REQ",
         8: "PATH", 9: "TRACE", 10: "MULTIPART", 11: "CONTROL", 15: "RAW_CUSTOM"}
ADV_ROLES = {1: "companion", 2: "repeater", 3: "room", 4: "sensor"}
LOG_RX = 0x88
MAX_BATCH = 300


def _iso(t):
    return dt.datetime.fromtimestamp(t, dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def parse_rx_log(frame, ts, pid=None):
    """Trame 0x88 complète (code compris) → paquet décodé. Le contenu chiffré n'est jamais lu."""
    if len(frame) < 5 or frame[0] != LOG_RX:
        raise ValueError("trame LOG_RX_DATA invalide")
    snr = struct.unpack("b", frame[1:2])[0] / 4
    rssi = struct.unpack("b", frame[2:3])[0]
    raw = frame[3:]
    route, ptype = raw[0] & 0x03, (raw[0] >> 2) & 0x0F
    p = {"id": pid, "t": _iso(ts), "snr": snr, "rssi": rssi, "route": ROUTES[route], "type": TYPES.get(ptype, f"type {ptype}"),
         "hops": 0, "path": [], "src": None, "dst": None, "len": len(raw), "malformed": False, "raw": raw.hex()}
    i = 1 + (4 if route in (0, 3) else 0)
    if i >= len(raw):
        p["malformed"] = True
        return p
    hops, size = raw[i] & 0x3F, (raw[i] >> 6) + 1
    i += 1
    path, body = raw[i:i + hops * size], raw[i + hops * size:]
    if len(path) < hops * size:
        p["malformed"] = True
        return p
    p["hops"] = hops
    # TRACE : le « chemin » porte des SNR, pas des hash de répéteurs.
    p["path"] = [] if ptype == 9 else [path[k:k + size].hex() for k in range(0, len(path), size)]
    if ptype in (0, 1, 2, 8) and len(body) >= 2:          # [hash dest][hash source][MAC + chiffré]
        p["dst"], p["src"] = body[0:1].hex(), body[1:2].hex()
    elif ptype == 7 and len(body) >= 33:                  # requête anonyme : [hash dest][clé publique 32 o]
        p["dst"], p["src"] = body[0:1].hex(), body[1:33].hex()
    elif ptype == 4 and len(body) >= 101:                 # advert : [clé 32][date 4][signature 64][appdata]
        p["src"] = body[:32].hex()
        p.update(parse_advert_appdata(body[100:]))
    return p


def apply_seen(state, seen, now=None):
    """Avance last_seen des nœuds d'après `seen` ({clé hex : instant}, ex. BrokerFeed.node_seen) : un nœud que notre
    radio n'entend pas mais qu'un autre observateur entend est vivant. Retire l'alerte « muet » qui ne tient plus."""
    now = now or time.time()
    fresh = set()
    for n in state.get("nodes", []):
        t = max((v for k, v in seen.items() if k.startswith(n["id"])), default=0)
        old = dt.datetime.fromisoformat(n["last_seen"].replace("Z", "+00:00")).timestamp() if n.get("last_seen") else 0
        if t > old:
            n["last_seen"] = _iso(t)
        if max(t, old) > now - 3600:
            fresh.add(n["id"])
    state["alerts"] = [a for a in state.get("alerts", []) if not (a.get("kind") == "muet" and a.get("node") in fresh)]
    return state


def parse_advert_appdata(a):
    """Données d'advert (signées, non chiffrées) : rôle, position GPS, nom."""
    out = {}
    if not a:
        return out
    flags, j = a[0], 1
    out["role"] = ADV_ROLES.get(flags & 0x0F, "unknown")
    if flags & 0x10 and len(a) >= j + 8:
        lat, lon = (v / 1e6 for v in struct.unpack("<ii", a[j:j + 8]))
        j += 8
        if (lat, lon) != (0, 0) and -90 <= lat <= 90 and -180 <= lon <= 180:
            out["lat"], out["lon"] = lat, lon
    j += 2 * bool(flags & 0x20) + 2 * bool(flags & 0x40)
    if flags & 0x80 and j < len(a):
        out["name"] = a[j:].split(b"\0")[0].decode("utf-8", "replace")[:40]
    return out


def read_packets(db_path, since=0, limit=MAX_BATCH, window_s=24 * 3600, now=None):
    """Trames 0x88 de raw_rx après l'id `since` (au premier appel : les plus récentes des dernières 24 h)."""
    now = now or time.time()
    db = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
    try:
        tables = {r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        if "raw_rx" not in tables:
            return {"source": "cache", "recording": False, "last": 0, "packets": []}
        rows = db.execute("SELECT id, ts, payload FROM raw_rx WHERE code = ? AND id > ? AND ts > ? ORDER BY id DESC LIMIT ?",
                          (LOG_RX, since, now - window_s, limit)).fetchall()
        any_rx = db.execute("SELECT 1 FROM raw_rx LIMIT 1").fetchone() is not None
        last = db.execute("SELECT COALESCE(MAX(id), 0) FROM raw_rx").fetchone()[0]
    finally:
        db.close()
    packets = []
    for pid, ts, payload in reversed(rows):
        try:
            packets.append(parse_rx_log(payload, ts, pid))
        except ValueError:
            continue
    return {"source": "cache", "recording": any_rx, "last": max(last, since), "packets": packets}


MAX_HISTORY = 20000


def read_history(db_path, start, end, limit=MAX_HISTORY):
    """Trames 0x88 de raw_rx entre start et end (secondes), dans l'ordre ; oldest : la plus ancienne conservée.
    Ids préfixés « h » : ils ne se confondent pas avec ceux du flux en direct (broker ou cache)."""
    db = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
    try:
        if not db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='raw_rx'").fetchone():
            return {"recording": False, "oldest": None, "truncated": False, "packets": []}
        rows = db.execute("SELECT id, ts, payload FROM raw_rx WHERE code = ? AND ts >= ? AND ts <= ? ORDER BY id DESC LIMIT ?",
                          (LOG_RX, start, end, limit + 1)).fetchall()
        oldest = db.execute("SELECT MIN(ts) FROM raw_rx WHERE code = ?", (LOG_RX,)).fetchone()[0]
    finally:
        db.close()
    packets = []
    for pid, ts, payload in reversed(rows[:limit]):  # au-delà de limit : les plus récentes
        try:
            packets.append(parse_rx_log(payload, ts, f"h{pid}"))
        except ValueError:
            continue
    return {"recording": True, "oldest": _iso(oldest) if oldest else None, "truncated": len(rows) > limit, "packets": packets}


class DemoFeed:
    """Trafic fictif pour les démonstrations : une trame toutes les 1,5 à 4 s, le long des liens de la démo."""
    WEIGHTS = (("ADVERT", 3), ("GRP_TXT", 4), ("TXT_MSG", 3), ("ACK", 2), ("PATH", 1), ("REQ", 1), ("RAW_CUSTOM", 2))

    def __init__(self, state, seed=None, now=None):
        self.rng = random.Random(seed)
        self.nodes = {n["id"]: n for n in state["nodes"]}
        self.me = state.get("self") or next(n["id"] for n in state["nodes"] if n.get("ours"))
        self.graph = collections.defaultdict(set)
        for l in state.get("links", []):
            self.graph[l["a"]].add(l["b"])
            self.graph[l["b"]].add(l["a"])
        self.buf, self.next_id, self.lock = collections.deque(maxlen=500), 1, threading.Lock()
        now = now or time.time()
        self.next_t = now - 600
        self._fill(now)

    def route(self, src):
        """Plus court chemin src → nous par les liens connus ; les relais intermédiaires sont le chemin flood."""
        prev, todo = {src: None}, collections.deque([src])
        while todo:
            x = todo.popleft()
            if x == self.me:
                break
            for y in sorted(self.graph[x]):
                if y not in prev:
                    prev[y] = x
                    todo.append(y)
        if self.me not in prev:
            return None
        chain, x = [], prev[self.me]
        while x is not None and x != src:
            chain.append(x)
            x = prev[x]
        return list(reversed(chain))

    def frame(self, now):
        others = [k for k in self.nodes if k != self.me]
        src = self.rng.choice(others)
        ptype = self.rng.choices([t for t, _ in self.WEIGHTS], [w for _, w in self.WEIGHTS])[0]
        path = self.route(src)
        direct = path is not None and ptype in ("TXT_MSG", "ACK", "REQ") and self.rng.random() < 0.4
        if path is None or ptype == "GRP_TXT" and self.rng.random() < 0.15:
            path = (path or ["5c20"]) + ["f3"]  # relais hors de nos contacts : affiché « inconnu »
            path = [path[-1], *path[:-1]]
        hashes = b"" if direct else b"".join(bytes.fromhex(h[:2]) for h in path)
        code = {v: k for k, v in TYPES.items()}[ptype]
        key = bytes.fromhex(src).ljust(32, b"\x11")
        if ptype == "ADVERT":
            n = self.nodes[src]
            flags = {"companion": 1, "repeater": 2, "room": 3, "sensor": 4}.get(n["role"], 1) | 0x80
            loc = b""
            if n.get("lat") is not None:
                flags |= 0x10
                loc = struct.pack("<ii", round(n["lat"] * 1e6), round(n["lon"] * 1e6))
            body = key + struct.pack("<I", int(now)) + bytes(64) + bytes([flags]) + loc + n["name"].encode()
        elif ptype == "GRP_TXT":
            body = b"\x5a" + bytes(self.rng.randrange(20, 60))
        elif ptype == "ACK":
            body = bytes(4)
        elif ptype == "RAW_CUSTOM":   # trame EpiLink chiffrée : type 3, session, compteur, chiffré, étiquette
            body = b"\x03" + key[:4] + struct.pack(">I", self.rng.randrange(1, 5000)) + bytes(self.rng.randrange(30, 140)) + bytes(16)
        else:
            body = bytes.fromhex(self.me[:2]) + key[:1] + bytes(self.rng.randrange(16, 48))
        last = path[-1] if path and not direct else src
        snr = max(-14.0, min(12.0, (self.nodes.get(last, {}).get("snr") or 2.0) + self.rng.uniform(-3, 3)))
        rssi = int(-120 + (snr + 15) * 2.4)
        header = (code << 2) | (2 if direct else 1)
        raw = bytes([header, len(hashes)]) + hashes + body
        return bytes([LOG_RX, round(snr * 4) & 0xFF, rssi & 0xFF]) + raw

    def _fill(self, now):
        while self.next_t <= now:
            self.buf.append(parse_rx_log(self.frame(self.next_t), self.next_t, self.next_id))
            self.next_id += 1
            self.next_t += self.rng.uniform(1.5, 4)

    def read(self, since=0, now=None):
        with self.lock:
            self._fill(now or time.time())
            packets = [p for p in self.buf if p["id"] > since][-MAX_BATCH:]
            return {"source": "demo", "recording": True, "last": self.next_id - 1, "packets": packets}


class BrokerFeed:
    """Trames publiées par les observateurs sur le broker MQTT privé du Pi (meshcore/{IATA}/{clé}/packets).

    Chaque observateur (une radio + meshcore-packet-capture) publie ce qu'il entend : la console voit ainsi les
    trames de tous les postes, plus seulement celles de la radio du Pi. Abonnement en lecture seule (compte
    lecteur, rôle 2) ; rien n'est gardé sur disque : 500 trames en mémoire."""
    TOPICS = ("meshcore/+/+/packets", "meshcore/+/+/status")

    def __init__(self, host="127.0.0.1", port=8883, user="console", password="", client=None):
        self.host, self.port, self.user, self.password = host, port, user, password
        self.buf, self.next_id, self.lock = collections.deque(maxlen=500), 1, threading.Lock()
        self.observers, self.connected, self.error, self.client = {}, False, None, client
        self.heard = {}   # clé publique (hex) → dernière advert entendue par un observateur

    def handle(self, topic, payload, now=None):
        """Message du broker → trame décodée (None si ce n'est pas une trame reçue lisible). Un message d'état
        (…/status) met à jour l'observateur : c'est lui qui dit s'il est en ligne, même dans une zone calme."""
        try:
            d = json.loads(payload)
        except ValueError:
            return None
        if topic.endswith("/status") and isinstance(d, dict):
            self._status(topic, d, now)
            return None
        if not isinstance(d, dict) or d.get("type") != "PACKET" or d.get("direction", "rx") != "rx" or not d.get("raw"):
            return None
        try:
            ts = dt.datetime.fromisoformat(d["timestamp"]).timestamp() if d.get("timestamp") else (now or time.time())
            snr, rssi = float(d.get("SNR") or 0), int(float(d.get("RSSI") or 0))
            frame = bytes([LOG_RX, round(snr * 4) & 0xFF, rssi & 0xFF]) + bytes.fromhex(d["raw"])
        except (ValueError, TypeError):
            return None
        parts = topic.split("/")
        key = str(d.get("origin_id") or (parts[2] if len(parts) >= 4 else "?")).lower()  # clé de l'observateur
        name = d.get("origin") or key[:12]
        with self.lock:
            try:
                p = parse_rx_log(frame, ts, self.next_id)
            except ValueError:
                return None
            p["observer"], p["observer_id"] = name, key[:12]
            self.buf.append(p)
            self.next_id += 1
            o = self.observers.setdefault(key, {"name": name, "id": key[:12], "count": 0, "last": 0})
            o.update(name=name, last=ts)
            o["count"] += 1
            if p["type"] == "ADVERT" and p["src"]:   # advert : clé complète de l'émetteur, entendu par cet observateur
                self.heard[p["src"]] = max(ts, self.heard.get(p["src"], 0))
        return p

    def _status(self, topic, d, now=None):
        parts = topic.split("/")
        key = str(d.get("origin_id") or (parts[2] if len(parts) >= 4 else "?")).lower()
        try:
            ts = dt.datetime.fromisoformat(d["timestamp"]).timestamp() if d.get("timestamp") else (now or time.time())
        except (ValueError, TypeError):
            ts = now or time.time()
        with self.lock:
            o = self.observers.setdefault(key, {"name": d.get("origin") or key[:12], "id": key[:12], "count": 0, "last": 0})
            o.update(name=d.get("origin") or o["name"], status=str(d.get("status", "")).lower(), status_at=ts,
                     model=d.get("model"), firmware=d.get("firmware_version"), radio=d.get("radio"))
            tx = (d.get("stats") or {}).get("tx_air_secs") if isinstance(d.get("stats"), dict) else None
            if isinstance(tx, (int, float)):   # compteur d'émission de sa radio, dans le statut publié toutes les 5 min
                o.setdefault("air", collections.deque(maxlen=320)).append({"t": _iso(ts), "tx_air_secs": tx})

    def read(self, since=0):
        with self.lock:
            packets = [p for p in self.buf if p["id"] > since][-MAX_BATCH:]
            return {"source": "broker", "recording": self.connected, "last": self.next_id - 1, "packets": packets,
                    "error": self.error}

    def observer_state(self, now=None):
        """Observateurs vus sur le broker. En ligne : dernier état « online » reçu depuis moins de 20 min, ou une trame
        depuis moins de 15 min. Un état « offline » (message de fin de session) le met hors ligne."""
        now = now or time.time()
        out = []
        with self.lock:
            for o in self.observers.values():
                st, st_at, last = o.get("status"), o.get("status_at") or 0, o.get("last") or 0
                online = (st == "online" and now - st_at < 1200) or (now - last < 900 and not (st == "offline" and st_at > last))
                out.append({"name": f"{o['name']} (MQTT)", "id": o["id"], "online": online,
                            "last_seen": _iso(max(last, st_at)) if max(last, st_at) else None, "packets": o["count"],
                            "model": o.get("model"), "firmware": o.get("firmware")})
        return out

    def node_seen(self):
        """{clé ou préfixe hex : dernière preuve de vie} : adverts entendues par n'importe quel observateur, et chaque
        observateur lui-même (sa carte publie, donc elle tourne), sauf après un état « offline »."""
        with self.lock:
            seen = dict(self.heard)
            for k, o in self.observers.items():
                st_at = o.get("status_at") or 0
                t = max(o.get("last") or 0, st_at if o.get("status") == "online" else 0)
                if t and not (o.get("status") == "offline" and st_at >= t):
                    seen[k] = max(t, seen.get(k, 0))
            return seen

    def airtime(self):
        """{(nom, identifiant): [{t, tx_air_secs}, …]} des observateurs qui publient leurs statistiques radio."""
        with self.lock:
            return {(o["name"], o["id"]): list(o["air"]) for o in self.observers.values() if o.get("air")}

    @staticmethod
    def client_id():
        """Identifiant MQTT unique : deux consoles (Pi, et PC par le tunnel) ne se déconnectent pas l'une l'autre en boucle."""
        return f"epimesh-console-{socket.gethostname()}-{secrets.token_hex(3)}"

    def start(self):
        import paho.mqtt.client as mqtt  # environnement de la console seulement

        c = self.client or mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id=self.client_id(), transport="websockets")
        c.ws_set_options(path="/")
        c.username_pw_set(self.user, self.password)
        c.reconnect_delay_set(min_delay=5, max_delay=120)

        def on_connect(client, userdata, flags, rc, props=None):
            self.connected, self.error = not rc.is_failure, None if not rc.is_failure else str(rc)
            if self.connected:
                client.subscribe([(t, 0) for t in self.TOPICS])

        def on_disconnect(client, userdata, flags, rc, props=None):
            self.connected, self.error = False, f"déconnecté du broker ({rc})"

        c.on_connect, c.on_disconnect = on_connect, on_disconnect
        c.on_message = lambda client, userdata, m: self.handle(m.topic, m.payload)
        c.connect_async(self.host, self.port, keepalive=60)
        c.loop_start()  # fil de paho : reconnexion automatique si le broker redémarre
        self.client = c
