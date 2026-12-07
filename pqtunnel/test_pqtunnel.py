"""Tests de PQTunnel (sessions entre tous les nœuds). Lancer avec le Python de rnsd (cryptography avec ML-KEM, RNS
pour la 2e partie) :
    ~/.local/share/reticore/venv/bin/python test_pqtunnel.py
La 2e partie charge la vraie interface et le vrai afit21 (~/Reticulum-Smart-MeshCore-Interface, ou AFIT21=chemin)."""
import os
import shutil
import sys
import tempfile
import time

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import pqtunnel as pq  # noqa: E402

tmp = tempfile.mkdtemp()


def raises(fn, what):
    try:
        fn()
    except Exception:
        return
    raise AssertionError(f"aurait dû échouer : {what}")


class Member:
    """Un nœud de l'équipe : sa carte MeshCore (Ed25519), sa clé de tunnel, son état."""
    count = 0

    def __init__(self):
        Member.count += 1
        self.card, self.keys = Ed25519PrivateKey.generate(), pq.Keys.generate()
        self.mc = self.card.public_key().public_bytes_raw()
        self.state = os.path.join(tmp, f"m{Member.count}.state")
        self.node = None

    def prefix(self, n=16):
        return self.mc.hex()[:n]

    def start(self, peers=()):
        """(Re)démarre le nœud avec ces membres dans pq_peers."""
        self.node = pq.Node(self.keys, [(p.prefix(), None) for p in peers], state_path=self.state)
        return self

    def hello(self):
        return self.node.hello(self.mc, self.card.sign(pq.hello_sign_data(self.keys.pub(), self.node.boot)))

    def peer(self, other):
        return self.node.peer_by_mc(other.mc)


def handshake(a, b):
    """Poignée de main complète entre deux nœuds qui se connaissent par HELLO, confirmation comprise."""
    ini, res = (a, b) if a.node.initiator_for(a.peer(b)) else (b, a)
    _, resp = res.node.handle_init(ini.node.start_handshake(ini.peer(res)))
    assert ini.node.handle_resp(resp) is ini.peer(res)
    res.node.open(ini.node.seal(bytes([pq.K_CONF]), ini.peer(res)))
    return ini, res


def connect(a, b):
    assert b.node.on_hello(a.hello())[1] and a.node.on_hello(b.hello())[1]
    handshake(a, b)


def mesh(n=3):
    """n nœuds qui se listent tous les uns les autres, et une session entre chaque paire."""
    ms = [Member() for _ in range(n)]
    for m in ms:
        m.start([o for o in ms if o is not m])
    for i, a in enumerate(ms):
        for b in ms[i + 1:]:
            connect(a, b)
    return ms


# --- clé du nœud, configuration ---
kp = os.path.join(tmp, "k")
k = pq.Keys.generate()
k.save(kp)
assert oct(os.stat(kp).st_mode & 0o777) == "0o600" and pq.Keys.load(kp).pub() == k.pub()
raises(lambda: k.save(kp), "écraser une clé existante")
os.chmod(kp, 0o644)
raises(lambda: pq.Keys.load(kp), "clé lisible par d'autres")
assert pq.parse_peers("4DD7CB639C2CC483, a24d5643cde40b3b:adf1-5ae5-bc7a-79fe-45aa ,") == \
    [("4dd7cb639c2cc483", None), ("a24d5643cde40b3b", "adf1-5ae5-bc7a-79fe-45aa")]
assert pq.parse_peers(["4dd7cb639c2cc483", "a24d5643cde40b3b"])[1][0] == "a24d5643cde40b3b", "liste ConfigObj"
raises(lambda: pq.parse_peers("4dd7cb"), "préfixe MeshCore trop court")
print("clés, configuration : OK")

# --- sessions entre tous les nœuds ---
pi, a, b = mesh(3)
assert a.peer(pi).mc == pi.mc and pi.node.peer_by_mc(b.mc[:6]) is pi.peer(b), "afit21 : clé entière ou 6 octets"
assert all(m.peer(o).current for m in (pi, a, b) for o in (pi, a, b) if o is not m)
assert oct(os.stat(pi.state).st_mode & 0o777) == "0o600"
f = a.node.seal(b"vers B", a.peer(b))
assert f[0] == pq.T_PAIR and b.node.open(f) == (b"vers B", b.peer(a))
raises(lambda: pi.node.open(f), "le Pi lit la session A-B")
raises(lambda: b.node.open(f), "rejeu")
g = bytearray(pi.node.seal(b"vers A", pi.peer(a)))
g[-1] ^= 1
raises(lambda: a.node.open(bytes(g)), "trame modifiée")
x = Member().start([pi])
raises(lambda: x.node.seal(b"?", x.peer(pi)), "envoi sans session")
raises(lambda: a.node.seal(b"?", None), "envoi vers un nœud hors de pq_peers")
raises(lambda: x.node.open(f), "étranger")
assert a.node.peer_by_raw_dst(b.mc[:2]) is a.peer(b), "trame brute : 2 octets de la clé du destinataire"
assert a.node.peer_by_raw_dst(b"\x00\x00") is None or a.node.peer_by_raw_dst(b"\x00\x00").mc[:2] == b"\x00\x00"
print("sessions entre tous les nœuds : OK")

# --- A et B sans le Pi ---
pi, a, b = Member(), Member(), Member()
a.start([pi, b]), b.start([pi, a])   # le Pi est éteint : jamais vu
connect(a, b)
assert b.node.open(a.node.seal(b"sans le Pi", a.peer(b)))[0] == b"sans le Pi"
assert a.peer(pi).current is None
raises(lambda: a.node.seal(b"?", a.peer(pi)), "le Pi n'a pas de session")
print("A et B sans le Pi : OK")

# --- autorisations ---
pi, c = mesh(2)
intrus = Member().start([pi])
assert pi.node.on_hello(intrus.hello())[0] is None, "carte hors de pq_peers"
raises(lambda: pi.node.on_hello(pq.make_hello(intrus.keys.pub(), intrus.node.boot, c.mc, intrus.card.sign(b"x"))),
       "signature d'une autre carte")
assert pi.node.on_hello(pq.make_hello(intrus.keys.pub(), intrus.node.boot, c.mc))[0] is None, "non signé sans empreinte"
ip = intrus.node.on_hello(pi.hello())[0]
if intrus.node.initiator_for(ip):
    raises(lambda: pi.node.handle_init(intrus.node.start_handshake(ip)), "INIT sans HELLO valide")
d, h = Member(), Member()
h.node = pq.Node(h.keys, [(d.prefix(), pq.fingerprint(d.keys.pub()))])
d.start([h])
assert h.node.on_hello(d.node.hello(d.mc))[0] is not None, "carte sans SIGN admise par empreinte"
assert h.node.on_hello(pq.make_hello(pq.Keys.generate().pub(), bytes(pq.BOOT_LEN), d.mc))[0] is None, "autre clé, même carte"
print("autorisations : OK")

# --- redémarrages ---
pi, a = mesh(2)
a.start([pi])   # même clé, sessions perdues
peer, new, restarted = pi.node.on_hello(a.hello())
assert peer is pi.peer(a) and restarted and not new
assert pi.node.needs_handshake(peer, 86400) == pi.node.initiator_for(peer), "l'initiateur refait la session"
a.node.on_hello(pi.hello())
handshake(pi, a)
assert pi.node.open(a.node.seal(b"ok", a.peer(pi)))[0] == b"ok"
pi.start([a])
assert a.node.on_hello(pi.hello())[2], "a voit le redémarrage du Pi"
print("redémarrages : OK")

# --- renouvellement, RESP perdus, compteur d'INIT ---
pi, a = mesh(2)
ini, res = handshake(pi, a)
for _ in range(3):   # trois RESP perdus : le répondeur garde la dernière session confirmée
    time.sleep(0.002)
    ini.peer(res).pending = None   # INIT neuf à chaque fois (au-delà de PENDING_REUSE_S)
    res.node.handle_init(ini.node.start_handshake(ini.peer(res)))
assert res.node.open(ini.node.seal(b"ancienne", ini.peer(res)))[0] == b"ancienne"
assert ini.node.open(res.node.seal(b"retour", res.peer(ini)))[0] == b"retour", "émission sur la session confirmée"
time.sleep(0.002)
ini.peer(res).pending = None
init = ini.node.start_handshake(ini.peer(res))
assert ini.node.start_handshake(ini.peer(res)) == init, "INIT en attente renvoyé à l'identique"
_, resp = res.node.handle_init(init)
sid = res.peer(ini).current.sid
assert res.node.handle_init(init) is None, "doublon immédiat : pas de RESP (au plus un par minute, audit E8)"
res.peer(ini).answered[3] -= pq.RESP_REPEAT_GAP_S + 1   # une minute plus tard
assert res.node.handle_init(init)[1] == resp and res.peer(ini).current.sid == sid, "doublon : même RESP, même session"
for _ in range(pq.RESP_REPEAT_MAX):
    res.peer(ini).answered[3] -= pq.RESP_REPEAT_GAP_S + 1
    res.node.handle_init(init)
assert res.node.handle_init(init) is None, "au plus RESP_REPEAT_MAX RESP pour un même INIT (audit E8)"
ini.node.handle_resp(resp)
assert ini.node.start_handshake(ini.peer(res)) != init, "après le RESP : INIT neuf"
ini.peer(res).pending = None
assert res.node.open(ini.node.seal(b"nouvelle", ini.peer(res)))[0] == b"nouvelle"
res.start([ini])
res.node.on_hello(ini.hello())
raises(lambda: res.node.handle_init(init), "INIT rejoué après redémarrage (compteur dans l'état)")
print("renouvellement, RESP perdus, compteur : OK")

# --- texte d'afit21 et fragmentation ---
pi, a = mesh(2)
for t in ["R" + pq.z85_encode(os.urandom(n)) for n in (0, 1, 2, 3, 4, 117)] + ["texte libre"]:
    s = pq.seal_text(a.node, t, a.peer(pi))
    if t[0] == "R":
        assert len(s) <= len(t) + pq.TEXT_OVERHEAD, (len(s), len(t))
    assert s[0] == pq.MARKER and pq.inner_text(pi.node.open(pq.z85_decode(s[1:]))[0]) == t
ini, res = handshake(pi, a)
init = ini.node.start_handshake(ini.peer(res))
assert len(init) == pq.INIT_LEN and len(pi.hello()) == pq.HELLO_LEN
ra = pq.Reassembler()
frags = pq.fragment(init, 100)
assert len(frags) == 13
out = [ra.add(fr) for fr in reversed(frags)]
assert out[-1] == init and not any(out[:-1])
assert ra.add(frags[0]) is None and ra.add(b"") is None
ra = pq.Reassembler()   # deux envois du même INIT, chacun avec des pertes : les fragments se complètent
assert not any(ra.add(fr, now=0) for i, fr in enumerate(frags) if i % 3)
assert [ra.add(fr, now=700) for i, fr in enumerate(frags) if i % 3 == 0][-1] == init, "fusion d'un envoi à l'autre"
print("texte, fragmentation : OK")

# --- 2e partie : la vraie interface, sur le vrai afit21 ---
afit = os.environ.get("AFIT21", os.path.expanduser("~/Reticulum-Smart-MeshCore-Interface/Interface/SmartMeshCoreInterface.py"))
try:
    import RNS
    from RNS.Interfaces.Interface import Interface
except ImportError:
    RNS = None
if RNS is None or not os.path.exists(afit):
    print("interface : IGNORÉ (RNS ou afit21 absent)")
    sys.exit(0)

import asyncio  # noqa: E402
from meshcore import EventType  # noqa: E402

d = tempfile.mkdtemp()
for src in (afit, os.path.join(HERE, "pqtunnel.py")):
    shutil.copy(src, d)
RNS.Reticulum.interfacepath = d
gl = {"Interface": Interface, "RNS": RNS}
exec(open(os.path.join(HERE, "PQTunnelInterface.py")).read(), gl)
Cls, Base, afz = gl["PQTunnelInterface"], gl["_Base"], gl["_afit"]
pq = gl["pq"]   # le module chargé par l'interface (une seule classe TunnelDown, comme dans rnsd)
assert Cls.FIRMWARE_TEXT_LIMIT == 125
seen = []
Base._on_contact_msg_recv = lambda self, ev: seen.append(("direct", ev.payload["text"]))
Base._on_channel_msg_recv = lambda self, ev: seen.append(("canal", ev.payload["text"]))
Base._on_raw_data = lambda self, ev: seen.append(("brut", ev.payload["payload"]))


class Inner:
    def __init__(self):
        self.calls = []

    def _rec(self, x):
        self.calls.append(x)
        return "coro"

    def send_msg(self, dst, msg, **k):
        return self._rec(msg)

    def send_chan_msg(self, chan, msg):
        return self._rec(msg)

    def send_raw_data(self, data, path):
        return self._rec(data)

    def send(self, data, expected):
        return self._rec(data)


class Card:
    def __init__(self, key, good=True):
        self.key, self.good = key, good

    async def sign(self, data):
        sig = self.key.sign(data) if self.good else os.urandom(64)
        return type("Ev", (), {"type": EventType.SIGNATURE, "payload": {"signature": sig}})()


def iface(m, peers=()):
    """L'interface sans __init__ (pas de radio ni de boucle), sur le protocole réel."""
    m.state += "i"
    m.start(peers)
    n = Cls.__new__(Cls)
    n._pq, n._pq_reasm, n._pq_last_hello = m.node, pq.Reassembler(), -1e9
    n._pq_rekey_s, n._pq_hello_msg = 86400, m.hello()
    n._pq_contact_name = lambda pub_hex: "'test'"
    n.sent = []
    n._pq_send_soon = lambda *msgs: n.sent.extend(msgs)
    n.inner = Inner()
    n.cmds = gl["_SealedCommands"](n.inner, n)
    return n


def deliver(src, dst):
    """Ce que src a émis par _pq_send (HELLO, INIT, RESP fragmentés ; confirmation en une trame), reçu par dst."""
    msgs, src.sent[:] = list(src.sent), []
    for msg in msgs:
        for fr in [msg] if msg[0] == pq.T_PAIR else pq.fragment(msg, 100):
            assert dst._pq_open_text(pq.MARKER + pq.z85_encode(fr)) is None
    return msgs


def pair_up(n1, n2, m2):
    """Découverte par HELLO puis poignée de main entre deux interfaces, tout par des trames « ~ » du canal."""
    n1.sent.append(n1._pq_hello_msg)
    deliver(n1, n2)
    assert deliver(n2, n1) == [n2._pq_hello_msg], "réponse par notre HELLO"
    n1.sent.clear()
    p = n1._pq.peer_by_mc(m2.mc)
    ini, res, pi_ = (n1, n2, p) if n1._pq.initiator_for(p) else (n2, n1, n2._pq.peer_by_mc(n1._pq_hello_msg[1 + pq.X_LEN + pq.BOOT_LEN:][:pq.MC_LEN]))
    ini.sent.append(ini._pq.start_handshake(pi_))
    deliver(ini, res)
    assert [x[0] for x in deliver(res, ini)] == [pq.T_RESP]
    assert [x[0] for x in deliver(ini, res)] == [pq.T_PAIR], "l'initiateur confirme la session"
    assert p.current and n2._pq.peer_by_mc(n1._pq_hello_msg[1 + pq.X_LEN + pq.BOOT_LEN:][:pq.MC_LEN]).current.confirmed


P, A, B = Member(), Member(), Member()
npi, na, nb = iface(P, [A, B]), iface(A, [P, B]), iface(B, [P, A])
pair_up(na, npi, P)
pair_up(nb, npi, P)
frame = "R" + afz["_z85_encode"](os.urandom(96))
assert len(frame) <= Cls.FIRMWARE_TEXT_LIMIT, "afit21 découpe à cette taille"
# DIRECT vers le Pi (dépôt d'un message LXMF) : session A-Pi, illisible pour B.
assert na.cmds.send_msg(P.mc.hex(), frame, attempt=1) == "coro"
wire = na.inner.calls[-1]
assert wire[0] == "~" and frame[1:] not in wire and len(wire) <= 160 and pq.z85_decode(wire[1:])[0] == pq.T_PAIR
npi._on_contact_msg_recv(type("E", (), {"payload": {"text": wire, "pubkey_prefix": A.prefix(12)}})())
assert seen == [("direct", frame)]
nb._on_contact_msg_recv(type("E", (), {"payload": {"text": wire}})())
assert len(seen) == 1, "B ne lit pas la session A-Pi"
# A → B avant leur session : refusé, rien ne part en clair. Puis A et B ouvrent leur session, sans le Pi.
coro = na.cmds.send_msg({"public_key": B.mc.hex()}, frame)
raises(lambda: coro.send(None), "envoi vers B sans session")
n_calls = len(na.inner.calls)
pair_up(na, nb, B)
na.cmds.send_msg({"public_key": B.mc.hex()}, frame)
assert len(na.inner.calls) == n_calls + 1
nb._on_contact_msg_recv(type("E", (), {"payload": {"text": na.inner.calls[-1]}})())
assert seen[-1] == ("direct", frame)
n_seen = len(seen)
npi._on_contact_msg_recv(type("E", (), {"payload": {"text": na.inner.calls[-1]}})())
assert len(seen) == n_seen, "le Pi ne lit pas la session A-B"
# Rapport de complétion construit à la main (CMD_SEND_TXT_MSG) vers le Pi : session A-Pi.
cli = bytes([0x02, 1, 0]) + b"\x00" * 4 + P.mc[:6]
na.cmds.send(cli + frame.encode(), ["MSG_SENT"])
sent = na.inner.calls[-1]
assert sent[:13] == cli and frame.encode() not in sent and pq.z85_decode(sent[13:].decode()[1:])[0] == pq.T_PAIR
npi._on_contact_msg_recv(type("E", (), {"payload": {"text": sent[13:].decode()}})())
assert seen[-1] == ("direct", frame)
na.cmds.send(b"\x16appstart", ["SELF_INFO"])
assert na.inner.calls[-1] == b"\x16appstart", "les autres commandes passent telles quelles"
# Trame brute vers B : session choisie par les 2 octets du destinataire dans l'en-tête d'afit21.
raw = bytes([0x20]) + B.mc[:2] + A.mc[:2] + b"\x00\x01\x00\x01" + b"charge RNS"
na.cmds.send_raw_data(raw, b"")
assert raw not in na.inner.calls[-1]
nb._on_raw_data(type("E", (), {"payload": {"payload": na.inner.calls[-1].hex()}})())
assert seen[-1] == ("brut", raw)
n_seen = len(seen)
npi._on_raw_data(type("E", (), {"payload": {"payload": na.inner.calls[-1].hex()}})())
assert len(seen) == n_seen, "le Pi ne lit pas la trame brute A-B"
# Canal : les trames bind (« P… ») passent en clair dans les deux sens ; toute autre diffusion est refusée.
bind = "P" + afz["_z85_encode"](bytes([1, 1, 0, 0]) + A.mc[:6])
assert na.cmds.send_chan_msg(0, bind) == "coro" and na.inner.calls[-1] == bind
nb._on_channel_msg_recv(type("E", (), {"payload": {"text": "Abel PC: " + bind}})())
assert seen[-1] == ("canal", "Abel PC: " + bind)
coro = na.cmds.send_chan_msg(0, frame)
raises(lambda: coro.send(None), "diffusion RNS sur le canal")
n_seen = len(seen)
nb._on_channel_msg_recv(type("E", (), {"payload": {"text": "Abel PC: " + frame}})())
npi._on_contact_msg_recv(type("E", (), {"payload": {"text": frame}})())
assert len(seen) == n_seen, "trame RNS en clair : ignorée"
# HELLO d'une carte non autorisée : ignoré, pas de réponse.
X = Member()
nx = iface(X, [P])
nx.sent.append(nx._pq_hello_msg)
deliver(nx, npi)
assert npi.sent == []
# Signature du HELLO au démarrage par une (fausse) carte : bonne → HELLO signé ; mauvaise → HELLO non signé.
for good in (True, False):
    m = Member()
    n = iface(m, [P])
    n._own_pubkey_hex = m.mc.hex()
    n._EventType_impl, n._command_lock_impl = EventType, asyncio.Lock()
    n._mc = type("MC", (), {"commands": type("C", (), {"_inner": Card(m.card, good)})()})()
    asyncio.run(n._pq_sign_hello())
    assert pq.parse_hello(n._pq_hello_msg)[2:] == (m.mc, good)
print("interface (afit21 réel) : OK")
