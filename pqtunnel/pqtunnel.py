"""PQTunnel : chiffrement post-quantique hybride (X25519 + ML-KEM-768) de Reticulum sur la LoRa MeshCore.

Cœur cryptographique sans entrée-sortie (aucune dépendance à RNS ni à MeshCore). L'interface Reticulum qui s'en
sert est PQTunnelInterface.py ; le protocole est décrit dans README.md.

Modèle : chaque nœud de l'équipe (PC, Pi) liste les cartes MeshCore des autres (pq_peers) et ouvre une session
avec chacun par une poignée de main X25519 + ML-KEM-768 éphémère. Toute trame d'afit21 vers un nœud est chiffrée
dans la session avec ce nœud ; il n'y a ni clé partagée par plusieurs nœuds, ni nœud central. Rien n'est copié
entre les nœuds : tout passe par MeshCore, et chaque nœud prouve son identité par la signature de sa carte (HELLO).

En ligne de commande (avec le Python de rnsd) :
    python pqtunnel.py keygen ~/.reticulum/pqtunnel.key     # crée la clé du nœud (600)
    python pqtunnel.py show ~/.reticulum/pqtunnel.key       # son empreinte
"""
import base64
import hashlib
import hmac
import json
import os
import sys
import time

from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import mlkem
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
from cryptography.hazmat.primitives.asymmetric.x25519 import X25519PrivateKey, X25519PublicKey
from cryptography.hazmat.primitives.ciphers.aead import ChaCha20Poly1305
from cryptography.hazmat.primitives.kdf.hkdf import HKDF

PROTO = b"EpiMesh-PQTunnel-v3"
# Types 5 (fragment) et 6 (HELLO) de l'ancien format abandonnés : 8 et 7 les remplacent (audit E1, E2, E9) ; 9 : R1.
T_INIT, T_RESP, T_PAIR, T_HELLO, T_FRAG, T_HNACK = 1, 2, 3, 7, 8, 9
TAG = 16
X_LEN, MC_LEN, SIG_LEN, KEM_PUB_LEN, KEM_CT_LEN = 32, 32, 64, 1184, 1088
BOOT_LEN = 8                                                # numéro de démarrage : croît à chaque démarrage (E1)
HELLO_LEN = 1 + X_LEN + BOOT_LEN + MC_LEN + SIG_LEN        # 137 octets
INIT_LEN = 1 + 4 + 4 + 8 + X_LEN + X_LEN + KEM_PUB_LEN + TAG  # 1281 octets
RESP_LEN = 1 + 4 + X_LEN + KEM_CT_LEN + TAG                # 1141 octets
PAIR_HDR = 1 + 4 + 4                                        # type, session, compteur
DATA_OVERHEAD = PAIR_HDR + 1 + TAG                          # 26 octets par trame brute (avec son type)
TEXT_OVERHEAD = 35                                          # caractères ajoutés au plus à une trame texte d'afit21
DIGEST_LEN = 4
FRAG_HEADER = 1 + DIGEST_LEN + 1 + 1                       # type, empreinte du message, n°, total
HNACK_LEN = 1 + DIGEST_LEN + 1 + 4                          # type, empreinte, total, fragments manquants (32 bits)
RESP_REPEAT_GAP_S, RESP_REPEAT_MAX = 60.0, 5               # RESP servi à nouveau pour un INIT en double (E8)
PENDING_REUSE_S = 1800.0   # un INIT sans réponse est renvoyé à l'identique pendant ce délai, puis remplacé
REKEY_AFTER_MSGS = 2 ** 31
REPLAY_WINDOW = 256
MARKER = "~"                                                # hors de l'alphabet Z85 et des marqueurs d'afit21
# Premier octet du clair d'une trame : texte d'afit21 (tel quel, ou marqueur + Z85), trame brute d'afit21, ou
# confirmation de session (envoyée par l'initiateur juste après la poignée de main).
K_TEXT, K_ZTEXT, K_RAW, K_CONF = 0, 1, 2, 3


class TunnelDown(Exception):
    """Pas de session avec le destinataire de cette trame (pas encore établie, ou nœud hors de pq_peers)."""


# --- Z85, identique à celui d'afit21 (chiffre de bourrage 0-3 en tête) : même texte après un aller-retour ---
_Z85 = "0123456789abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ.-:+=^!/*?&<>()[]{}@%$#"
_Z85_DEC = {c: i for i, c in enumerate(_Z85)}


def z85_encode(data: bytes) -> str:
    pad = (-len(data)) % 4
    data += b"\x00" * pad
    out = []
    for i in range(0, len(data), 4):
        v = int.from_bytes(data[i:i + 4], "big")
        out.append("".join(_Z85[v // 85 ** k % 85] for k in range(4, -1, -1)))
    return str(pad) + "".join(out)


def z85_decode(text: str) -> bytes:
    if not text or text[0] not in "0123" or (len(text) - 1) % 5:
        raise ValueError("Z85 invalide")
    out = bytearray()
    for i in range(1, len(text), 5):
        v = 0
        for ch in text[i:i + 5]:
            if ch not in _Z85_DEC:
                raise ValueError("Z85 invalide")
            v = v * 85 + _Z85_DEC[ch]
        if v > 0xFFFFFFFF:
            raise ValueError("Z85 invalide")
        out += v.to_bytes(4, "big")
    pad = int(text[0])
    if pad > len(out):
        raise ValueError("Z85 invalide")
    return bytes(out[:len(out) - pad])


# --- clé du nœud ---
class Keys:
    """Clé statique du nœud : X25519 (identité dans le tunnel). Le post-quantique vient du ML-KEM éphémère."""

    def __init__(self, x_priv: bytes):
        self.x = X25519PrivateKey.from_private_bytes(x_priv)
        self._raw = x_priv

    @classmethod
    def generate(cls):
        return cls(X25519PrivateKey.generate().private_bytes_raw())

    def pub(self) -> bytes:
        return self.x.public_key().public_bytes_raw()

    def save(self, path: str) -> None:
        """Création seulement (O_EXCL) : une clé existante n'est jamais écrasée."""
        _write_private(path, json.dumps({"x25519": base64.b64encode(self._raw).decode()}), exclusive=True)

    @classmethod
    def load(cls, path: str):
        if os.stat(path).st_mode & 0o077:
            raise PermissionError(f"{path} est lisible par d'autres comptes : chmod 600")
        with open(path) as f:
            return cls(base64.b64decode(json.load(f)["x25519"]))


def _write_private(path: str, text: str, exclusive: bool = False) -> None:
    flags = os.O_WRONLY | os.O_CREAT | (os.O_EXCL if exclusive else os.O_TRUNC)
    with os.fdopen(os.open(path, flags, 0o600), "w") as f:
        f.write(text + "\n")


def fingerprint(pub: bytes) -> str:
    h = hashlib.sha256(PROTO + pub).hexdigest()[:20]
    return "-".join(h[i:i + 4] for i in range(0, 20, 4))


# --- primitives ---
def _hkdf(ikm: bytes, salt: bytes, info: bytes, n: int) -> bytes:
    return HKDF(hashes.SHA256(), n, salt, info).derive(ikm)


def _dh(priv: X25519PrivateKey, pub: bytes) -> bytes:
    return priv.exchange(X25519PublicKey.from_public_bytes(pub))


def _mac(key: bytes, data: bytes) -> bytes:
    return hmac.new(key, data, hashlib.sha256).digest()[:TAG]


def _tag4(pub: bytes) -> bytes:
    return hashlib.sha256(PROTO + b"/to/" + pub).digest()[:4]


class Replay:
    """Fenêtre anti-rejeu sur un compteur : accepte le désordre jusqu'à REPLAY_WINDOW en arrière."""

    def __init__(self):
        self.max, self.seen = -1, 0

    def check(self, ctr: int) -> None:
        if ctr <= self.max - REPLAY_WINDOW or (ctr <= self.max and self.seen >> (self.max - ctr) & 1):
            raise ValueError("trame rejouée")

    def mark(self, ctr: int) -> None:
        if ctr > self.max:
            self.seen = ((self.seen << (ctr - self.max)) | 1) & ((1 << REPLAY_WINDOW) - 1)
            self.max = ctr
        else:
            self.seen |= 1 << (self.max - ctr)


class Session:
    """Session par paire : une clé par sens, un identifiant de 4 octets, compteur d'émission, anti-rejeu."""

    def __init__(self, sid: bytes, k_send: bytes, k_recv: bytes, confirmed: bool):
        self.sid, self.sent, self.created, self.confirmed = sid, 0, time.monotonic(), confirmed
        self._tx, self._rx, self._replay = ChaCha20Poly1305(k_send), ChaCha20Poly1305(k_recv), Replay()

    def seal(self, pt: bytes) -> bytes:
        if self.sent >= REKEY_AFTER_MSGS:
            raise TunnelDown("compteur épuisé, renouvellement nécessaire")
        hdr = bytes([T_PAIR]) + self.sid + self.sent.to_bytes(4, "big")
        self.sent += 1
        return hdr + self._tx.encrypt(b"\x00" * 8 + hdr[5:9], pt, hdr)

    def open(self, frame: bytes) -> bytes:
        ctr = int.from_bytes(frame[5:9], "big")
        self._replay.check(ctr)
        pt = self._rx.decrypt(b"\x00" * 8 + frame[5:9], frame[PAIR_HDR:], frame[:PAIR_HDR])
        self._replay.mark(ctr)
        self.confirmed = True   # le pair a cette session
        return pt


# --- HELLO : clé du tunnel + démarrage, signés par la carte MeshCore ---
def hello_sign_data(x_pub: bytes, boot: bytes) -> bytes:
    """Ce que la carte signe (commande companion SIGN) : jamais réutilisable hors de ce protocole."""
    return PROTO + b"/hello2/" + x_pub + boot


def make_hello(x_pub: bytes, boot: bytes, mc_pub: bytes, sig: bytes = None) -> bytes:
    """Sans signature (firmware sans SIGN) : 64 zéros, accepté seulement avec une empreinte configurée."""
    return bytes([T_HELLO]) + x_pub + boot + mc_pub + (sig or bytes(SIG_LEN))


def parse_hello(msg: bytes):
    """→ (clé du tunnel, démarrage, clé MeshCore, signé). Signature présente mais fausse : ValueError."""
    if len(msg) != HELLO_LEN or msg[0] != T_HELLO:
        raise ValueError("HELLO mal formé")
    b, m = 1 + X_LEN + BOOT_LEN, 1 + X_LEN + BOOT_LEN + MC_LEN
    x_pub, boot, mc_pub, sig = msg[1:1 + X_LEN], msg[1 + X_LEN:b], msg[b:m], msg[m:]
    if sig == bytes(SIG_LEN):
        return x_pub, boot, mc_pub, False
    try:
        Ed25519PublicKey.from_public_bytes(mc_pub).verify(sig, hello_sign_data(x_pub, boot))
    except Exception:
        raise ValueError("signature MeshCore invalide") from None
    return x_pub, boot, mc_pub, True


class Peer:
    """Un nœud autorisé, désigné par (le début de) la clé publique de sa carte MeshCore."""

    def __init__(self, mc_prefix: str, fp: str = None):
        self.mc_prefix, self.fp = mc_prefix.lower(), fp
        self.mc = self.x = self.boot = None
        self.current = self.previous = self.pending = self.answered = None
        self.next_hs, self.last_hs, self.backoff, self.forced, self.last_hello = 0.0, -1e9, None, False, -1e9

    def name(self) -> str:
        return (self.mc.hex() if self.mc else self.mc_prefix)[:16] + "…"

    def matches(self, mc_pub: bytes) -> bool:
        return mc_pub.hex().startswith(self.mc_prefix)

    def tx_session(self):
        """La session à utiliser en émission : la plus récente que le pair a confirmée. Aucune (None) tant qu'il n'en a
        confirmé aucune : le répondeur n'émet pas dans une session que l'initiateur n'a peut-être pas reçue (audit E7) ;
        elle se confirme à la confirmation de session (K_CONF) ou à la première trame du pair."""
        for s in (self.current, self.previous):
            if s is not None and s.confirmed:
                return s
        return None


def parse_peers(value) -> list:
    """« 4dd7cb639c2cc483, a24d5643cde40b3b:adf1-5ae5-bc7a-79fe-45aa » (ou liste ConfigObj) → [(préfixe, empreinte)]."""
    items = value if isinstance(value, (list, tuple)) else str(value or "").split(",")
    out = []
    for item in (str(i).strip().lower() for i in items):
        if not item:
            continue
        prefix, _, fp = item.partition(":")
        if len(prefix) < 16 or any(c not in "0123456789abcdef" for c in prefix):
            raise ValueError(f"{item!r} : au moins 16 caractères hexadécimaux de la clé publique MeshCore")
        out.append((prefix, fp or None))
    return out


class Node:
    """État post-quantique du nœud : ses pairs autorisés et leurs sessions. Aucune E/S : les méthodes renvoient les
    messages à émettre."""

    def __init__(self, keys: Keys, peers: list, state_path: str = None):
        self.keys, self.state_path = keys, state_path
        self.clock = time.monotonic   # l'interface y met la sienne : une seule horloge pour tous les délais
        self.peers = [Peer(p, fp) for p, fp in peers]
        self.state = {"peers": {}, "boot": 0}
        if state_path and os.path.exists(state_path):
            with open(state_path) as f:
                saved = json.load(f)
            self.state["peers"], self.state["boot"] = saved.get("peers", {}), int(saved.get("boot", 0))
        # Numéro de démarrage (E1) : heure en ms, et toujours plus grand que le précédent même si l'horloge recule.
        self.state["boot"] = max(int(time.time() * 1000), self.state["boot"] + 1)
        self.boot = self.state["boot"].to_bytes(BOOT_LEN, "big")
        self._save()

    # ---- état persistant : compteurs d'INIT par pair (600) ----
    def _save(self) -> None:
        if self.state_path:
            _write_private(self.state_path + ".tmp", json.dumps(self.state))
            os.replace(self.state_path + ".tmp", self.state_path)

    def _peer_state(self, peer: Peer) -> dict:
        return self.state["peers"].setdefault(peer.mc_prefix, {"sent": 0, "seen": 0})

    # ---- pairs ----
    def peer_by_mc(self, mc) -> "Peer":
        """Destinataire d'un envoi DIRECT d'afit21 (clé MeshCore en hexadécimal, ou son début) → pair, ou None."""
        h = (mc.hex() if isinstance(mc, (bytes, bytearray)) else str(mc or "")).lower()
        if len(h) < 12:
            return None
        for p in self.peers:
            if (p.mc and p.mc.hex().startswith(h)) or (not p.mc and (h.startswith(p.mc_prefix) or p.mc_prefix.startswith(h))):
                return p
        return None

    def peer_by_raw_dst(self, prefix: bytes):
        """Destinataire d'une trame brute d'afit21 : les 2 premiers octets de sa clé MeshCore, dans l'en-tête de la
        trame. Ambigu (deux pairs les partagent) ou inconnu : None."""
        found = [p for p in self.peers if p.mc is not None and p.mc[:len(prefix)] == prefix]
        return found[0] if len(found) == 1 else None

    def initiator_for(self, peer: Peer) -> bool:
        return peer.x is not None and self.keys.pub() < peer.x

    def needs_handshake(self, peer: Peer, rekey_s: float) -> bool:
        if not self.initiator_for(peer):
            return False
        s = peer.current
        return peer.forced or peer.pending is not None or s is None or \
            self.clock() - s.created > rekey_s or s.sent > REKEY_AFTER_MSGS // 2

    def hello(self, mc_pub: bytes, sig: bytes = None) -> bytes:
        return make_hello(self.keys.pub(), self.boot, mc_pub, sig)

    def on_hello(self, msg: bytes):
        """HELLO reçu → (pair, nouveau, redémarré), ou (None, …) s'il ne vient pas d'un nœud autorisé.
        Accepté si signé par la carte d'un pair autorisé, ou, sans signature, si l'empreinte configurée correspond."""
        x_pub, boot, mc_pub, signed = parse_hello(msg)
        peer = next((p for p in self.peers if p.matches(mc_pub)), None)
        if peer is None or x_pub == self.keys.pub():
            return None, False, False
        if peer.fp and fingerprint(x_pub) != peer.fp:
            return None, False, False
        if not signed and not peer.fp:
            return None, False, False
        new = peer.x != x_pub
        if not new and peer.boot is not None and boot < peer.boot:
            return None, False, False   # HELLO plus ancien que le dernier accepté : rejoué (audit E1)
        restarted = peer.boot is not None and boot > peer.boot and not new
        if new or restarted:
            # Le pair a perdu sa mémoire de nos échanges : un INIT en attente lui serait refusé comme rejoué, et un RESP
            # déjà servi ne correspond plus à rien (audit E10). Une nouvelle poignée de main repart de zéro.
            peer.pending = peer.answered = None
        if new:
            peer.current = peer.previous = None
        peer.mc, peer.x, peer.boot = mc_pub, x_pub, boot
        if restarted and self.initiator_for(peer):
            peer.forced = True   # il a perdu nos sessions : en refaire une
        return peer, new, restarted

    # ---- poignée de main ----
    def _ck0(self, peer_x: bytes) -> bytes:
        own = self.keys.pub()
        return hashlib.sha256(PROTO + min(own, peer_x) + max(own, peer_x)).digest()

    def start_handshake(self, peer: Peer) -> bytes:
        """INIT = [1][id 4][destinataire 4][n 8][SI 32][eI 32][pk ML-KEM éphémère 1184][étiquette 16]."""
        assert self.initiator_for(peer), "seul l'initiateur ouvre une poignée de main"
        # INIT encore sans réponse : renvoyer les mêmes octets, pour que le pair complète ses fragments d'un envoi à
        # l'autre (sur la LoRa, perdre 1 fragment sur 14 est courant). Le pair répond au doublon par le même RESP.
        p = peer.pending
        if p is not None and p[4][5:9] == _tag4(peer.x) and self.clock() - p[5] < PENDING_REUSE_S:
            return p[4]
        st = self._peer_state(peer)
        n = max(st["sent"] + 1, int(time.time() * 1000))   # croît strictement, même si l'état est perdu
        st["sent"] = n
        self._save()
        e, kem = X25519PrivateKey.generate(), mlkem.MLKEM768PrivateKey.generate()
        hs_id = os.urandom(4)
        body = (bytes([T_INIT]) + hs_id + _tag4(peer.x) + n.to_bytes(8, "big") + self.keys.pub()
                + e.public_key().public_bytes_raw() + kem.public_key().public_bytes_raw())
        ikm1 = _dh(e, peer.x) + _dh(self.keys.x, peer.x)
        msg = body + _mac(_hkdf(ikm1, self._ck0(peer.x), b"init", 32), body)
        peer.pending, peer.forced = (hs_id, e, kem, ikm1, msg, self.clock()), False
        return msg

    def handle_init(self, msg: bytes):
        """→ (pair, RESP) ; None si l'INIT ne nous est pas adressé. INIT d'un nœud dont on n'a pas reçu de HELLO
        valide : ValueError (il faut d'abord se présenter)."""
        if len(msg) != INIT_LEN or msg[0] != T_INIT:
            raise ValueError("INIT mal formé")
        if msg[5:9] != _tag4(self.keys.pub()):
            return None
        hs_id, n, s_i, e_i, kem_pub = msg[1:5], int.from_bytes(msg[9:17], "big"), msg[17:49], msg[49:81], msg[81:81 + KEM_PUB_LEN]
        peer = next((p for p in self.peers if p.x == s_i), None)
        if peer is None:
            raise ValueError("INIT d'un nœud sans HELLO valide")
        if self.initiator_for(peer):
            raise ValueError("INIT d'un nœud qui devrait répondre")
        ikm1 = _dh(self.keys.x, e_i) + _dh(self.keys.x, s_i)
        if not hmac.compare_digest(msg[-TAG:], _mac(_hkdf(ikm1, self._ck0(s_i), b"init", 32), msg[:-TAG])):
            raise ValueError("INIT non authentique")
        if peer.answered is not None and peer.answered[0] == msg:
            # Doublon (notre RESP s'est perdu) : mêmes octets, session inchangée. Limité (audit E8) : un INIT enregistré
            # et rejoué en boucle ne fait plus émettre ce nœud sans fin.
            a, now = peer.answered, self.clock()
            if a[2] >= RESP_REPEAT_MAX or now - a[3] < RESP_REPEAT_GAP_S:
                return None
            a[2], a[3] = a[2] + 1, now
            return peer, a[1]
        st = self._peer_state(peer)
        if n <= st["seen"]:
            raise ValueError("INIT rejoué")
        st["seen"] = n
        self._save()
        ss, ct = mlkem.MLKEM768PublicKey.from_public_bytes(kem_pub).encapsulate()
        e = X25519PrivateKey.generate()
        body = bytes([T_RESP]) + hs_id + e.public_key().public_bytes_raw() + ct
        k_i2r, k_r2i, k_conf, sid = self._derive(peer, ikm1 + _dh(e, e_i) + _dh(e, s_i) + ss, msg)
        self._install(peer, sid, send=k_r2i, recv=k_i2r, confirmed=False)   # confirmée à la 1re trame du pair
        peer.current.created = self.clock()
        peer.answered = [msg, body + _mac(k_conf, body), 1, self.clock()]
        return peer, peer.answered[1]

    def handle_resp(self, msg: bytes):
        """→ le pair dont la session vient d'être établie ; None si ce RESP ne répond à aucune de nos poignées."""
        if len(msg) != RESP_LEN or msg[0] != T_RESP:
            raise ValueError("RESP mal formé")
        peer = next((p for p in self.peers if p.pending and p.pending[0] == msg[1:5]), None)
        if peer is None:
            return None
        hs_id, e, kem, ikm1, init, _ = peer.pending
        e_r, ct = msg[5:37], msg[37:37 + KEM_CT_LEN]
        ss = kem.decapsulate(ct)   # rejet implicite : un faux texte chiffré donne un secret aléatoire
        k_i2r, k_r2i, k_conf, sid = self._derive(peer, ikm1 + _dh(e, e_r) + _dh(self.keys.x, e_r) + ss, init)
        if not hmac.compare_digest(msg[-TAG:], _mac(k_conf, msg[:-TAG])):
            raise ValueError("RESP non authentique")
        peer.pending = None
        self._install(peer, sid, send=k_i2r, recv=k_r2i, confirmed=True)
        peer.current.created = self.clock()
        return peer

    def _derive(self, peer: Peer, ikm: bytes, init: bytes):
        okm = _hkdf(ikm, self._ck0(peer.x) + hashlib.sha256(init).digest(), b"session", 100)
        return okm[:32], okm[32:64], okm[64:96], okm[96:100]

    @staticmethod
    def _install(peer: Peer, sid: bytes, send: bytes, recv: bytes, confirmed: bool) -> None:
        # L'ancienne session déchiffre encore les trames en vol. Si des RESP se perdent, le répondeur enchaîne des
        # sessions que le pair n'a jamais reçues : on garde alors en réserve la dernière qu'il a vraiment utilisée.
        if peer.current is not None and (peer.current.confirmed or peer.previous is None):
            peer.previous = peer.current
        peer.current = Session(sid, send, recv, confirmed)

    # ---- trames ----
    def seal(self, inner: bytes, peer: Peer) -> bytes:
        """Chiffre dans la session avec ce pair. Pas de pair (nœud hors de pq_peers) ou pas encore de session :
        TunnelDown, la trame ne part pas (jamais en clair)."""
        s = peer.tx_session() if peer is not None else None
        if s is None:
            raise TunnelDown(f"pas de session avec {peer.name() if peer else 'ce destinataire (hors de pq_peers)'}")
        return s.seal(inner)

    def open(self, frame: bytes):
        """→ (clair, pair). Trame qui ne nous concerne pas, rejouée ou modifiée : ValueError."""
        if len(frame) >= PAIR_HDR + TAG and frame[0] == T_PAIR:
            sid = frame[1:5]
            for p in self.peers:
                for s in (p.current, p.previous):
                    if s is not None and s.sid == sid:
                        return s.open(frame), p
            raise ValueError("session inconnue (trame pour un autre nœud)")
        raise ValueError("pas une trame de données")


# --- trames texte d'afit21 : marqueur d'un caractère + Z85. On chiffre les octets décodés, pas le texte ---
def text_inner(text: str) -> bytes:
    try:
        return bytes([K_ZTEXT]) + text[0].encode("ascii") + z85_decode(text[1:])
    except (ValueError, UnicodeEncodeError, IndexError):
        return bytes([K_TEXT]) + text.encode()   # repli : texte tel quel (aucune trame d'afit21 connue n'y passe)


def inner_text(inner: bytes) -> str:
    return inner[1:2].decode("ascii") + z85_encode(inner[2:]) if inner[0] == K_ZTEXT else inner[1:].decode()


def seal_text(node: Node, text: str, peer: Peer) -> str:
    return MARKER + z85_encode(node.seal(text_inner(text), peer))


# --- fragmentation de la poignée de main et du HELLO (aucune session ne peut encore les porter) ---
def digest(msg: bytes) -> bytes:
    return hashlib.sha256(msg).digest()[:DIGEST_LEN]


def fragment(msg: bytes, chunk: int) -> list:
    """[T_FRAG][empreinte du message 4][n°][total] + morceau. L'empreinte sépare deux messages qui se ressemblent (deux
    HELLO d'un même nœud, audit E9) et permet de vérifier le message reconstitué (audit E2)."""
    parts = [msg[i:i + chunk] for i in range(0, len(msg), chunk)]
    if len(parts) > 32:
        raise ValueError("message trop long")
    d = digest(msg)
    return [bytes([T_FRAG]) + d + bytes([i, len(parts)]) + p for i, p in enumerate(parts)]


def make_hnack(dig: bytes, total: int, missing: int) -> bytes:
    """Accusé négatif d'un message de poignée de main incomplet : fragments manquants (bit i = fragment i)."""
    return bytes([T_HNACK]) + dig + bytes([total]) + missing.to_bytes(4, "big")


def parse_hnack(frame: bytes):
    """→ (empreinte, total, fragments manquants). Non authentifié (aucune session encore) : l'émetteur le limite."""
    if len(frame) != HNACK_LEN or frame[0] != T_HNACK:
        raise ValueError("accusé négatif mal formé")
    return frame[1:1 + DIGEST_LEN], frame[1 + DIGEST_LEN], int.from_bytes(frame[2 + DIGEST_LEN:], "big")


class Reassembler:
    """Reconstitue HELLO, INIT et RESP. Les fragments sont regroupés par (empreinte du message, total) : deux messages
    ne se mélangent plus (audit E9), un faux fragment n'occupe que son propre groupe ou échoue à la vérification de
    l'empreinte (audit E2). Les envois successifs d'un même message se complètent (délai compté depuis son dernier
    fragment) ; pour chaque n°, le premier fragment reçu est gardé."""

    def __init__(self, ttl_s: float = 1200.0, max_msgs: int = 16):
        self.ttl, self.max, self.buckets = ttl_s, max_msgs, {}   # (empreinte, total) → [premier, dernier, {n°: morceau}]

    def add(self, frag: bytes, now: float = None):
        now = time.monotonic() if now is None else now
        if len(frag) <= FRAG_HEADER or frag[0] != T_FRAG:
            return None
        dig, idx, total = frag[1:1 + DIGEST_LEN], frag[1 + DIGEST_LEN], frag[2 + DIGEST_LEN]
        if not total or idx >= total:
            return None
        self.buckets = {k: v for k, v in self.buckets.items() if now - v[1] < self.ttl}
        key = (dig, total)
        if key not in self.buckets and len(self.buckets) >= self.max:
            self.buckets.pop(min(self.buckets, key=lambda k: self.buckets[k][1]))
        b = self.buckets.setdefault(key, [now, now, {}])
        b[1] = now
        b[2].setdefault(idx, frag[FRAG_HEADER:])
        if len(b[2]) < total:
            return None
        del self.buckets[key]
        msg = b"".join(b[2][i] for i in range(total))
        return msg if digest(msg) == dig else None   # faux fragment dans le groupe : message jeté, le vrai sera renvoyé

    def incomplete(self, now: float, quiet_s: float):
        """Messages incomplets dont le dernier fragment date d'au moins quiet_s : (empreinte, total, fragments reçus,
        bits des manquants), pour l'accusé négatif de poignée de main (R1)."""
        for (dig, total), (_, last, parts) in self.buckets.items():
            if now - last >= quiet_s and now - last < self.ttl:
                yield dig, total, parts, sum(1 << i for i in range(total) if i not in parts)


def _main(argv):
    if len(argv) == 3 and argv[1] == "keygen":
        k = Keys.generate()
        k.save(argv[2])
        print(f"Clé du nœud : {argv[2]} (600, ne jamais la copier)\nEmpreinte : {fingerprint(k.pub())}")
    elif len(argv) == 3 and argv[1] == "show":
        print(f"Empreinte : {fingerprint(Keys.load(argv[2]).pub())}")
    else:
        print(__doc__)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(_main(sys.argv))
