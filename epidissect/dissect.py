"""Désassembleur de trames radio, à la Wireshark : couches radio → MeshCore → EpiLink → Reticulum.

dissect(raw) rend un arbre de champs ; chaque champ dit où sont ses octets (tampon, position, longueur) pour que
l'interface surligne l'hexa. Tampon 0 : la trame MeshCore telle que la radio l'a reçue. Tampon 1 : le clair EpiLink,
seulement si le Pi a lui-même déchiffré cette trame (elle lui était adressée) et que l'enregistrement du clair est
activé dans EpiLink (record_clear). Rien n'est déchiffré ici : aucune clé n'est lue.

Formats : MeshCore src/Packet.cpp et src/Mesh.cpp ; EpiLink ../../epilink/EpiLinkInterface.py et
../../pqtunnel/pqtunnel.py ; Reticulum RNS/Packet.py et RNS/Identity.py (validate_announce).
"""
import datetime as dt
import hashlib
import math
import sqlite3
import struct

from live import ADV_ROLES, ROUTES, TYPES

# Réglages radio du réseau (get radio d'un répéteur) : SF8, 62,5 kHz, CR 4/8, préambule 16 symboles.
SF, BW_KHZ, CR, PREAMBLE = 8, 62.5, 8, 16
MAC = 2                     # CIPHER_MAC_SIZE de MeshCore
T_INIT, T_RESP, T_PAIR, T_HELLO, T_FRAG, T_HNACK = 1, 2, 3, 7, 8, 9
EPI_TYPES = {T_INIT: "INIT (poignée de main)", T_RESP: "RESP (poignée de main)", T_PAIR: "données chiffrées",
             T_HELLO: "HELLO (clé publique du tunnel)", T_FRAG: "fragment de poignée de main",
             T_HNACK: "accusé négatif de poignée de main"}
K_PKT, K_NACK, K_CONF = 0x10, 0x11, 3
RNS_PTYPES = {0: "DATA", 1: "ANNOUNCE", 2: "LINKREQUEST", 3: "PROOF"}
RNS_DTYPES = {0: "SINGLE", 1: "GROUP", 2: "PLAIN", 3: "LINK"}
RNS_CONTEXTS = {0x00: "NONE", 0x01: "RESOURCE", 0x02: "RESOURCE_ADV", 0x03: "RESOURCE_REQ", 0x04: "RESOURCE_HMU",
                0x05: "RESOURCE_PRF", 0x06: "RESOURCE_ICL", 0x07: "RESOURCE_RCL", 0x08: "CACHE_REQUEST",
                0x09: "REQUEST", 0x0A: "RESPONSE", 0x0B: "PATH_RESPONSE", 0x0C: "COMMAND", 0x0D: "COMMAND_STATUS",
                0x0E: "CHANNEL", 0xFA: "KEEPALIVE", 0xFB: "LINKIDENTIFY", 0xFC: "LINKCLOSE", 0xFD: "LINKPROOF",
                0xFE: "LRRTT", 0xFF: "LRPROOF"}


def airtime_ms(n):
    """Temps d'antenne LoRa (formule Semtech, en-tête explicite, CRC), même calcul qu'EpiLink."""
    tsym = (2 ** SF) / (BW_KHZ * 1000.0)
    de = 1 if tsym > 0.016 else 0
    payload = 8 + max(math.ceil((8 * n - 4 * SF + 28 + 16) / (4 * (SF - 2 * de))) * CR, 0)
    return (PREAMBLE + 4.25 + payload) * tsym * 1000


def frame_digest(frame):
    """Clé commune avec EpiLink (record_clear) : 16 premiers octets du SHA-256 de la trame brute."""
    return hashlib.sha256(frame).digest()[:16]


class ClearStore:
    """Clairs enregistrés par EpiLink sur le Pi (table clear : digest, ts, peer, inner). Lecture seule."""

    def __init__(self, path):
        self.path = path

    def get(self, frame):
        try:
            db = sqlite3.connect(f"file:{self.path}?mode=ro", uri=True)
        except sqlite3.Error:
            return None
        try:
            return db.execute("SELECT ts, peer, inner FROM clear WHERE digest = ?", (frame_digest(frame),)).fetchone()
        except sqlite3.Error:
            return None
        finally:
            db.close()


class DemoClears:
    """Mode démo seulement : un clair fictif (paquet Reticulum DATA de 1 saut) pour chaque trame EpiLink fictive."""

    def get(self, frame):
        n = len(frame) - 9 - 16
        if n < 3 + 19:
            return None
        h = hashlib.sha256(frame).digest()
        rns = bytes([0x00, 1]) + h[:16] + b"\x00" + (h * 8)[:n - 3 - 19]
        return 0.0, "Node PC (démo)", bytes([K_PKT, frame[8], 0x01]) + rns


class _B:
    """Construit les champs d'un tampon : f() ajoute un champ, les positions suivent toutes seules."""

    def __init__(self, data, buf=0):
        self.d, self.buf = data, buf

    def f(self, name, o, n, value=None, enc=False, children=None):
        o = min(o, len(self.d))              # trame tronquée : champ vide en fin de tampon, jamais hors limites
        n = max(0, min(n, len(self.d) - o))
        node = {"n": name, "v": value if value is not None else self.d[o:o + n].hex(), "b": self.buf, "o": o, "l": n}
        if enc:
            node["enc"] = True
        if children:
            node["c"] = children
        return node


def _bits(byte, spec):
    """spec : [(masque, nom, rendu)] → lignes « ..xx .... = nom : valeur » comme Wireshark."""
    out = []
    for mask, name, fmt in spec:
        shift = (mask & -mask).bit_length() - 1
        v = (byte & mask) >> shift
        pattern = "".join(("1" if byte >> (7 - i) & 1 else "0") if mask >> (7 - i) & 1 else "." for i in range(8))
        out.append((f"{pattern[:4]} {pattern[4:]}", name, fmt(v)))
    return out


def _date(ts):
    return dt.datetime.fromtimestamp(ts, dt.timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC")


# ---------- MeshCore ----------

def _advert(b, o, body):
    kids = [b.f("Clé publique de l'émetteur", o, 32), b.f("Date", o + 32, 4)]
    if len(body) >= 36:
        kids[-1]["v"] = _date(struct.unpack("<I", body[32:36])[0])
    kids.append(b.f("Signature Ed25519", o + 36, 64))
    a, j = body[100:], o + 100
    if a:
        flags = a[0]
        app = [b.f("Drapeaux", j, 1, f"0x{flags:02x}", children=[
            {"n": f"{p} = {nm} : {v}", "v": "", "b": b.buf, "o": j, "l": 1} for p, nm, v in _bits(flags, [
                (0x80, "nom", lambda v: "présent" if v else "absent"),
                (0x40, "champ 2", lambda v: "présent" if v else "absent"),
                (0x20, "champ 1", lambda v: "présent" if v else "absent"),
                (0x10, "position", lambda v: "présente" if v else "absente"),
                (0x0F, "rôle", lambda v: ADV_ROLES.get(v, f"inconnu ({v})"))])])]
        k = j + 1
        if flags & 0x10 and len(a) >= 9:
            lat, lon = struct.unpack("<ii", a[1:9])
            app += [b.f("Latitude", k, 4, f"{lat / 1e6:.6f}"), b.f("Longitude", k + 4, 4, f"{lon / 1e6:.6f}")]
            k += 8
        for bit, nm in ((0x20, "Champ 1"), (0x40, "Champ 2")):
            if flags & bit:
                app.append(b.f(nm, k, 2))
                k += 2
        if flags & 0x80 and k < o + len(body):
            name = b.d[k:o + len(body)].split(b"\0")[0].decode("utf-8", "replace")
            app.append(b.f("Nom", k, o + len(body) - k, name))
        kids.append(b.f("Données de l'advert (signées, en clair)", j, len(a), "", children=app))
    return kids


def _meshcore(raw):
    b = _B(raw)
    if not raw:
        return [], None
    h = raw[0]
    route, ptype, ver = h & 0x03, (h >> 2) & 0x0F, h >> 6
    tname = TYPES.get(ptype, f"type {ptype}")
    kids = [b.f("En-tête", 0, 1, f"0x{h:02x}", children=[
        {"n": f"{p} = {nm} : {v}", "v": "", "b": 0, "o": 0, "l": 1} for p, nm, v in _bits(h, [
            (0xC0, "version", lambda v: str(v + 1)),
            (0x3C, "type", lambda v: TYPES.get(v, f"inconnu ({v})")),
            (0x03, "routage", lambda v: ROUTES[v])])])]
    i = 1
    if route in (0, 3):
        kids.append(b.f("Codes de transport", 1, 4, f"{raw[1:3].hex()} {raw[3:5].hex()}"))
        i = 5
    payload = None
    if i < len(raw):
        pl = raw[i]
        hops, size = pl & 0x3F, (pl >> 6) + 1
        kids.append(b.f("Longueur du chemin", i, 1, f"{hops} saut(s), empreintes de {size} octet(s)"))
        i += 1
        if hops:
            label = "SNR relevés (TRACE)" if ptype == 9 else "Chemin (répéteurs, de la source vers nous)"
            kids.append(b.f(label, i, hops * size, " → ".join(raw[i + k:i + k + size].hex() for k in range(0, hops * size, size)),
                            children=[b.f(f"Saut {k // size + 1}", i + k, size) for k in range(0, hops * size, size)]))
            i += hops * size
        body = raw[i:]
        pk = []
        if ptype in (0, 1, 2, 8) and len(body) >= 2:   # REQ, RESPONSE, TXT_MSG, PATH
            pk = [b.f("Destinataire (empreinte)", i, 1), b.f("Émetteur (empreinte)", i + 1, 1),
                  b.f("MAC", i + 2, MAC), b.f("Contenu chiffré (AES-128, secret partagé des deux nœuds)", i + 2 + MAC,
                                              len(body) - 2 - MAC, f"{max(0, len(body) - 2 - MAC)} octets", enc=True)]
        elif ptype == 7 and len(body) >= 33:            # ANON_REQ
            pk = [b.f("Destinataire (empreinte)", i, 1), b.f("Clé publique de l'émetteur", i + 1, 32),
                  b.f("MAC", i + 33, MAC), b.f("Contenu chiffré", i + 33 + MAC, len(body) - 33 - MAC,
                                               f"{max(0, len(body) - 33 - MAC)} octets", enc=True)]
        elif ptype == 3:                                # ACK
            pk = [b.f("Somme de contrôle du message acquitté", i, 4)]
        elif ptype == 4 and len(body) >= 100:           # ADVERT
            pk = _advert(b, i, body)
        elif ptype in (5, 6) and len(body) >= 1:        # GRP_TXT, GRP_DATA
            pk = [b.f("Canal (empreinte)", i, 1), b.f("MAC", i + 1, MAC),
                  b.f("Contenu chiffré (clé du canal)", i + 1 + MAC, len(body) - 1 - MAC,
                      f"{max(0, len(body) - 1 - MAC)} octets", enc=True)]
        elif ptype == 9 and len(body) >= 9:             # TRACE
            pk = [b.f("Étiquette", i, 4), b.f("Code d'authentification", i + 4, 4), b.f("Drapeaux", i + 8, 1),
                  b.f("Empreintes du chemin demandé", i + 9, len(body) - 9)]
        elif ptype == 15:
            payload = (i, body)
        if pk:
            kids.append(b.f(f"Charge utile {tname}", i, len(body), f"{len(body)} octets", children=pk))
        elif ptype != 15:
            kids.append(b.f(f"Charge utile {tname}", i, len(body), f"{len(body)} octets (format non décodé)"))
    layer = {"n": "MeshCore", "v": f"{tname}, {ROUTES[route]}", "b": 0, "o": 0, "l": len(raw), "c": kids}
    return [layer], payload


# ---------- EpiLink ----------

def _epilink(raw, o, frame, clear):
    b = _B(raw)
    t = frame[0] if frame else None
    kids = [b.f("Type", o, 1, EPI_TYPES.get(t, f"inconnu ({t})"))]
    buffers, extra = [], []
    if t == T_PAIR and len(frame) >= 9 + 16:
        kids += [b.f("Session", o + 1, 4), b.f("Compteur (anti-rejeu, nonce)", o + 5, 4, str(int.from_bytes(frame[5:9], "big"))),
                 b.f("Contenu chiffré (ChaCha20-Poly1305, session X25519 + ML-KEM-768)", o + 9, len(frame) - 25,
                     f"{len(frame) - 25} octets", enc=True),
                 b.f("Étiquette d'authentification Poly1305", o + len(frame) - 16, 16)]
        if clear:
            ts, peer, inner = clear
            buffers.append({"name": "Clair EpiLink", "hex": inner.hex()})
            extra = _clear(inner, peer)
    elif t == T_HELLO and len(frame) >= 137:
        kids += [b.f("Clé publique X25519 du tunnel", o + 1, 32),
                 b.f("Numéro de démarrage", o + 33, 8, str(int.from_bytes(frame[33:41], "big"))),
                 b.f("Clé publique MeshCore de la carte", o + 41, 32),
                 b.f("Signature de la carte (Ed25519)", o + 73, 64,
                     "absente (64 zéros)" if not any(frame[73:137]) else None)]
    elif t == T_FRAG and len(frame) >= 7:
        kids += [b.f("Empreinte du message", o + 1, 4), b.f("Fragment", o + 5, 2, f"{frame[5] + 1} / {frame[6]}"),
                 b.f("Morceau de poignée de main (clés publiques, en clair par conception)", o + 7, len(frame) - 7,
                     f"{len(frame) - 7} octets")]
    elif t == T_HNACK and len(frame) >= 10:
        miss = int.from_bytes(frame[6:10], "big")
        kids += [b.f("Empreinte du message", o + 1, 4), b.f("Total", o + 5, 1, str(frame[5])),
                 b.f("Fragments manquants", o + 6, 4, ", ".join(str(k + 1) for k in range(32) if miss >> k & 1) or "aucun")]
    else:
        kids.append(b.f("Données", o + 1, len(frame) - 1, f"{len(frame) - 1} octets (pas une trame EpiLink)"))
    note = None
    if t == T_PAIR and not clear:
        note = "non déchiffrée : trame d'une autre paire de nœuds, ou clair non enregistré (record_clear) par ce nœud"
    layer = {"n": "EpiLink", "v": EPI_TYPES.get(t, "trame brute"), "b": 0, "o": o, "l": len(frame), "c": kids}
    if note:
        layer["note"] = note
    return [layer] + extra, buffers


def _clear(inner, peer):
    b = _B(inner, 1)
    k = inner[0] if inner else None
    if k == K_PKT and len(inner) > 3:
        idx, total = inner[2] >> 4, inner[2] & 0x0F
        kids = [b.f("Type", 0, 1, "fragment de paquet Reticulum"), b.f("N° de paquet", 1, 1, str(inner[1])),
                b.f("Fragment", 2, 1, f"{idx + 1} / {total}")]
        layers = [{"n": "EpiLink (clair)", "v": f"de {peer}, fragment {idx + 1}/{total}", "b": 1, "o": 0, "l": len(inner), "c": kids}]
        if idx == 0:
            layers += _reticulum(inner, 3)
        else:
            layers.append({"n": "Reticulum", "v": f"suite du paquet n° {inner[1]} (en-tête dans le fragment 1)",
                           "b": 1, "o": 3, "l": len(inner) - 3, "c": []})
        return layers
    if k == K_NACK and len(inner) == 4:
        miss = int.from_bytes(inner[2:4], "big")
        return [{"n": "EpiLink (clair)", "v": f"de {peer}, accusé négatif", "b": 1, "o": 0, "l": 4, "c": [
            b.f("Type", 0, 1, "accusé négatif"), b.f("N° de paquet", 1, 1, str(inner[1])),
            b.f("Fragments manquants", 2, 2, ", ".join(str(i + 1) for i in range(16) if miss >> i & 1))]}]
    if k == K_CONF:
        return [{"n": "EpiLink (clair)", "v": f"de {peer}, confirmation de session", "b": 1, "o": 0, "l": len(inner),
                 "c": [b.f("Type", 0, 1, "confirmation de session")]}]
    return [{"n": "EpiLink (clair)", "v": f"de {peer}", "b": 1, "o": 0, "l": len(inner), "c": [b.f("Données", 0, len(inner))]}]


# ---------- Reticulum ----------

def _reticulum(d, o):
    b = _B(d, 1)
    if len(d) - o < 19:
        return [{"n": "Reticulum", "v": "trop court", "b": 1, "o": o, "l": len(d) - o, "c": []}]
    fl = d[o]
    if fl & 0x80:
        return [{"n": "Reticulum", "v": "paquet avec code d'accès d'interface (IFAC)", "b": 1, "o": o, "l": len(d) - o, "c": []}]
    h2, ctxf, ptype, dtype = fl & 0x40, fl & 0x20, fl & 0x03, (fl >> 2) & 0x03
    kids = [b.f("Drapeaux", o, 1, f"0x{fl:02x}", children=[
        {"n": f"{p} = {nm} : {v}", "v": "", "b": 1, "o": o, "l": 1} for p, nm, v in _bits(fl, [
            (0x80, "IFAC", lambda v: "oui" if v else "non"),
            (0x40, "en-tête", lambda v: "HEADER_2 (en transport)" if v else "HEADER_1"),
            (0x20, "drapeau de contexte", lambda v: "levé" if v else "baissé"),
            (0x10, "transport", lambda v: "TRANSPORT" if v else "BROADCAST"),
            (0x0C, "destination", lambda v: RNS_DTYPES[v]),
            (0x03, "paquet", lambda v: RNS_PTYPES[v])])]),
            b.f("Sauts", o + 1, 1, str(d[o + 1]))]
    i = o + 2
    if h2:
        kids.append(b.f("Identifiant de transport (relais suivant)", i, 16))
        i += 16
    kids.append(b.f("Destination", i, 16))
    i += 16
    if i < len(d):
        kids.append(b.f("Contexte", i, 1, RNS_CONTEXTS.get(d[i], f"0x{d[i]:02x}")))
        i += 1
    data = d[i:]
    if ptype == 1:                                      # ANNOUNCE : public, signé
        a = [b.f("Clé publique (X25519 + Ed25519)", i, 64), b.f("Empreinte du nom", i + 64, 10),
             b.f("Aléa", i + 74, 10)]
        j = i + 84
        if ctxf:
            a.append(b.f("Clé à cliquet (ratchet)", j, 32))
            j += 32
        a.append(b.f("Signature", j, 64))
        j += 64
        if j < len(d):
            txt = d[j:]
            a.append(b.f("Données d'application", j, len(txt),
                         txt.decode("utf-8", "replace") if all(32 <= c < 127 for c in txt) else None))
        kids.append(b.f("Annonce (en clair, signée)", i, len(data), f"{len(data)} octets", children=a))
    elif dtype == 2:
        kids.append(b.f("Données (destination PLAIN : en clair)", i, len(data)))
    else:
        kids.append(b.f("Données chiffrées de bout en bout par Reticulum", i, len(data), f"{len(data)} octets", enc=True))
    v = f"{RNS_PTYPES[ptype]} vers {d[o + (18 if h2 else 2):o + (34 if h2 else 18)].hex()[:12]}…, {d[o + 1]} saut(s)"
    return [{"n": "Reticulum", "v": v, "b": 1, "o": o, "l": len(d) - o, "c": kids}]


# ---------- point d'entrée ----------

def dissect(raw, snr=None, rssi=None, clears=None, show_clear=True):
    """raw : trame MeshCore (octets). → {"buffers": [{name, hex}], "layers": [champ…]}."""
    radio = {"n": "Radio LoRa", "v": f"{len(raw)} octets", "b": 0, "o": 0, "l": 0, "c": [
        {"n": "SNR", "v": "—" if snr is None else f"{snr:g} dB", "b": 0, "o": 0, "l": 0},
        {"n": "RSSI", "v": "—" if rssi is None else f"{rssi:g} dBm", "b": 0, "o": 0, "l": 0},
        {"n": "Temps d'antenne", "v": f"≈ {airtime_ms(len(raw)):.0f} ms (SF{SF}, {BW_KHZ:g} kHz, CR 4/{CR})", "b": 0, "o": 0, "l": 0}]}
    layers, payload = _meshcore(raw)
    buffers = [{"name": "Trame MeshCore", "hex": raw.hex()}]
    if payload:
        o, frame = payload
        clear = clears.get(frame) if (clears and show_clear and frame[:1] == bytes([T_PAIR])) else None
        more, bufs = _epilink(raw, o, frame, clear)
        layers += more
        buffers += bufs
    return {"buffers": buffers, "layers": [radio] + layers}
