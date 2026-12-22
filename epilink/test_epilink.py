"""Tests d'EpiLinkInterface : la vraie interface, sur de fausses cartes MeshCore reliées par une radio simulée où chaque
trame brute est entendue de tous (pire cas pour la confidentialité). Lancer avec le Python de rnsd :
    ~/.local/share/reticore/venv/bin/python epilink/test_epilink.py"""
import asyncio
import math
import json
import os
import sys
import tempfile

import RNS
from RNS.Interfaces.Interface import Interface
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from meshcore import EventType

HERE = os.path.dirname(os.path.abspath(__file__))
PQDIR = os.path.join(HERE, "..", "pqtunnel")
ns = {"RNS": RNS, "Interface": Interface, "EPILINK_DIR": PQDIR, "__name__": "EpiLinkInterface"}
with open(os.path.join(HERE, "EpiLinkInterface.py")) as f:
    exec(f.read(), ns)
E, pq = ns["EpiLinkInterface"], ns["pq"]
RNS.loglevel = RNS.LOG_CRITICAL


class _Defaults:   # Interface.__init__ lit les réglages par défaut d'une instance Reticulum : pas besoin d'en lancer une
    def __getattr__(self, name):
        return lambda: 0


RNS.Reticulum.get_instance = staticmethod(lambda: _Defaults())
tmp = tempfile.mkdtemp()


class Evt:
    def __init__(self, t, payload=None):
        self.type, self.payload, self.attributes = t, payload if payload is not None else {}, {}


class Card:
    """Fausse carte companion : les commandes qu'utilise l'interface, et ses événements."""

    def __init__(self, bus, name):
        self.bus, self.name, self.key = bus, name, Ed25519PrivateKey.generate()
        self.pub = self.key.public_key().public_bytes_raw()
        self.self_info = {"name": name, "public_key": self.pub.hex(), "radio_sf": 8, "radio_bw": 62.5, "radio_cr": 8}
        self.contacts, self.subs, self.commands, self.resets = {}, {}, self, []
        self.paths_set, self.flags_set = [], []
        self.card_side = {}   # écritures d'un autre programme (meshcore-open), que la copie d'EpiLink n'a pas vues
        bus.cards.append(self)

    def prefix(self):
        return self.pub.hex()[:16]

    def subscribe(self, t, cb):
        self.subs.setdefault(t, []).append(cb)

    def emit(self, t, payload):
        for cb in list(self.subs.get(t, [])):
            cb(Evt(t, payload))

    def get_contact_by_key_prefix(self, prefix):
        return next((c for k, c in self.contacts.items() if k.startswith(prefix.lower())), None)

    async def start_auto_message_fetching(self):
        pass

    async def set_channel(self, idx, name, secret):
        self.channel = {"channel_name": name, "channel_secret": secret}
        return Evt(EventType.OK)

    async def get_channel(self, idx):
        return Evt(EventType.CHANNEL_INFO, getattr(self, "channel", {"channel_name": "", "channel_secret": b""}))

    async def get_contacts(self, *a, **k):
        self.fetched = getattr(self, "fetched", 0) + 1
        return Evt(EventType.CONTACTS, self.contacts)

    async def sign(self, data):
        return Evt(EventType.SIGNATURE, {"signature": self.key.sign(data)})

    async def send(self, data, expected=None):
        """Commande companion brute : seule CMD_SEND_RAW_DATA (25) sert à EpiLink, avec l'octet path_len codé par le
        firmware (2 bits de taille d'empreinte - 1, 6 bits de nombre de sauts)."""
        assert data[0] == 25, data[0]
        code = data[1]
        size, hops = (code >> 6) + 1, code & 63
        self.raw_codes = getattr(self, "raw_codes", []) + [code]
        return await self.send_raw_data(data[2 + size * hops:], data[2:2 + size * hops])

    async def send_raw_data(self, payload, path=b""):
        self.bus.air.append(("raw", self.name, bytes(payload)))
        if self.bus.lose(len(self.bus.air) - 1, "raw", self.name):
            return Evt(EventType.OK)   # émise, mais perdue en route
        for c in self.bus.others(self):
            c.emit(EventType.RAW_DATA, {"payload": bytes(payload).hex(), "SNR": 5.0, "RSSI": -90})
        return Evt(EventType.OK)

    async def send_msg(self, dst, msg, timestamp=None, attempt=0):
        self.bus.air.append(("text", self.name, msg))
        code = os.urandom(4)
        if self.bus.lose(len(self.bus.air) - 1, "text", self.name):
            return Evt(EventType.MSG_SENT, {"type": 0, "expected_ack": code, "suggested_timeout": 20})   # pas d'accusé
        for c in self.bus.others(self):
            if c.pub.hex() == dst["public_key"]:
                c.emit(EventType.CONTACT_MSG_RECV, {"pubkey_prefix": self.pub.hex()[:12], "text": msg})
        asyncio.get_running_loop().call_later(self.bus.ack_delay, self.emit, EventType.ACK, {"code": code.hex()})   # accusé
        return Evt(EventType.MSG_SENT, {"type": 0, "expected_ack": code, "suggested_timeout": self.bus.ack_timeout_ms})

    async def send_path_discovery(self, dst):
        """Requête inondée ; la carte visée répond par le chemin (ici direct). Rien ne s'affiche dans les conversations."""
        self.bus.air.append(("disc", self.name, b""))
        if not self.bus.lose(len(self.bus.air) - 1, "disc", self.name) and any(c.pub.hex() == dst["public_key"] for c in self.bus.cards):
            self.emit(EventType.PATH_RESPONSE, {"pubkey_pre": dst["public_key"][:12], "out_path": "", "out_path_len": 0,
                                                "out_path_hash_len": 1})
        return Evt(EventType.MSG_SENT, {"type": 1, "expected_ack": b"\0" * 4, "suggested_timeout": 1000})

    async def get_contact_by_key(self, pubkey):
        k = bytes(pubkey).hex()
        if k not in self.contacts:
            return Evt(EventType.ERROR, {})
        return Evt(EventType.NEXT_CONTACT, {**self.contacts[k], **self.card_side.get(k, {})})

    def _write(self, dst):
        """Comme le vrai firmware : une écriture de contact remplace tout le contact, drapeaux compris."""
        self.card_side.pop(dst["public_key"], None)
        self.contacts[dst["public_key"]]["flags"] = dst.get("flags", 0)

    async def change_contact_flags(self, dst, flags):
        self.flags_set.append((dst["public_key"], flags))
        self._write({**dst, "flags": flags})
        return Evt(EventType.OK)

    async def change_contact_path(self, dst, path, path_hash_mode=None):
        """Chemin écrit par la liaison série (la vraie carte l'enregistre aussi parfois d'elle-même ; pas celle-ci)."""
        self.paths_set.append((dst["public_key"], path, path_hash_mode))
        self._write(dst)
        self.contacts[dst["public_key"]].update(out_path=path, out_path_len=len(path) // 2 // ((path_hash_mode or 0) + 1),
                                                out_path_hash_mode=path_hash_mode or 0)
        return Evt(EventType.OK)

    async def reset_path(self, dst):
        self.resets.append(dst["public_key"])
        self.contacts[dst["public_key"]]["out_path_len"] = -1
        return Evt(EventType.OK)

    async def send_chan_msg(self, chan, msg):
        self.bus.air.append(("chan", self.name, msg))
        for c in self.bus.others(self):
            c.emit(EventType.CHANNEL_MSG_RECV, {"text": f"{self.name}: {msg}"})
        return Evt(EventType.OK)


class Bus:
    def __init__(self):
        self.cards, self.air = [], []
        self.ack_delay, self.ack_timeout_ms = 0, 1000   # accusé des messages directs : délai, échéance annoncée
        self.lose = lambda n, kind, sender: False   # pertes simulées : n = rang de la trame dans self.air

    def others(self, card):
        return [c for c in self.cards if c is not card]

    def meet(self):
        """Chaque carte connaît les autres, chemin direct connu (0 saut)."""
        for a in self.cards:
            for b in self.others(a):
                a.contacts[b.pub.hex()] = {"public_key": b.pub.hex(), "adv_name": b.name, "out_path_len": 0,
                                           "out_path": "", "out_path_hash_mode": 0, "flags": 0}


class Owner:
    def __init__(self):
        self.got = []

    def inbound(self, data, iface):
        self.got.append(bytes(data))


class TestIface(E):
    def _start(self):
        pass


CLOCK = [1e6]


async def nosleep(_s):
    pass


async def node(card, peers, **conf):
    key = os.path.join(tmp, card.name + ".key")
    if not os.path.exists(key):
        pq.Keys.generate().save(key)
    cfg = {"name": card.name, "pq_key": key, "pq_peers": ", ".join(p.prefix() for p in peers),
           "pq_fragment_spacing": "0", "duty_cycle": "1", **conf}
    i = TestIface(Owner(), cfg)
    i._sleep, i._clock, i._loop = nosleep, lambda: CLOCK[0], asyncio.get_running_loop()
    await i._on_connected(card)
    return i


async def settle(ifaces, rounds=12):
    for _ in range(rounds):
        CLOCK[0] += 1000
        for i in ifaces:
            await i._tick()
        for _ in range(4):
            for i in ifaces:
                await i._drain()


async def send(iface, raw, ifaces):
    iface.process_outgoing(raw)
    await asyncio.sleep(0)   # call_soon_threadsafe
    for _ in range(3):
        for i in ifaces:
            await i._drain()


def pkt(ptype, dest, dtype=0, hops=0, tid=None, data=None):
    flags = (0x50 if tid else 0) | dtype << 2 | ptype
    return bytes([flags, hops]) + (tid or b"") + dest + b"\0" + (data if data is not None else os.urandom(40))


def received(ifaces, raw):
    return sorted(i.name for i in ifaces if raw in i.owner.got)


def sessions_ok(ifaces):
    return all(p.current is not None for i in ifaces for p in i.node.peers)


def test_airtime_and_duty():
    # Référence Semtech : 20 octets, SF7, 125 kHz, CR 4/5, préambule 8 → 56,6 ms.
    assert abs(ns["lora_airtime"](20, 7, 125, 5, preamble=8) - 0.05658) < 0.0002
    d = ns["DutyCycle"](0.01, window=100)          # 1 s d'antenne par 100 s
    assert d.wait_s(0.6, 0) == 0
    d.spend(0.6, 0)
    assert d.wait_s(0.6, 10) == 90          # attendre que la 1re émission sorte de la fenêtre
    assert d.wait_s(0.6, 100) == 0
    print("temps d'antenne, duty cycle : OK")


async def test_network():
    bus = Bus()
    cp, ca, cb = Card(bus, "Pi"), Card(bus, "A"), Card(bus, "B")
    cc = Card(bus, "Intrus")                       # carte hors de l'équipe
    bus.meet()
    pi = await node(cp, [ca, cb])
    a = await node(ca, [cp, cb])
    b = await node(cb, [cp, ca])
    c = await node(cc, [cp, ca, cb])               # l'intrus liste l'équipe, l'équipe ne le liste pas
    team, every = [pi, a, b], [pi, a, b, c]
    await settle(every)
    assert sessions_ok(team), "sessions entre tous les membres"
    assert all(p.current is None for p in c.node.peers), "aucune session pour l'intrus"
    assert set(pi._candidates) == {cc.pub.hex()}, "l'intrus, qui signe ses HELLO, est proposé au Pi comme candidat"
    with open(pi._cand_path) as f:
        assert cc.pub.hex() in json.load(f) and os.stat(pi._cand_path).st_mode & 0o077 == 0, "fichier des candidats en 600"
    hs_raw = sum(1 for k, _, f in bus.air if k == "raw" and f[0] == pq.T_FRAG)
    hs_chan = sum(1 for k, _, m in bus.air if k == "chan" and (lambda d: d[0] == pq.T_FRAG and d[pq.FRAG_HEADER - 2] == 0
                  and d[pq.FRAG_HEADER] in (pq.T_INIT, pq.T_RESP))(pq.z85_decode(m[1:])))
    assert hs_raw > 0 and hs_chan == 0, "INIT et RESP en binaire direct quand le chemin est connu"
    print("sessions entre tous les nœuds, intrus exclu (et proposé comme candidat), poignées de main en binaire : OK")

    # Annonces : vers chaque membre, illisibles sur l'air, jamais vers l'intrus.
    da, db, dp = os.urandom(16), os.urandom(16), os.urandom(16)
    bus.air.clear()
    ann_a = pkt(1, da)
    await send(a, ann_a, every)
    assert received(every, ann_a) == ["B", "Pi"]
    assert all(da not in (f if k == "raw" else f.encode()) for k, _, f in bus.air), "en-tête Reticulum lisible sur l'air"
    assert all(k == "raw" and f[0] == pq.T_PAIR for k, _, f in bus.air), "que des trames chiffrées"
    for i, d in ((b, db), (pi, dp)):
        await send(i, pkt(1, d), every)
    print("annonces chiffrées pour chaque membre, intrus exclu : OK")

    # Unicast : seul le destinataire reçoit, une seule copie part ; le Pi entend la trame mais ne peut pas la lire.
    bus.air.clear()
    to_b = pkt(0, db)
    await send(a, to_b, every)
    assert received(every, to_b) == ["B"] and len(bus.air) == 1
    print("unicast A → B, illisible pour le Pi et l'intrus : OK")

    # Paquet de 500 octets : 4 trames (500 / 142), reconstitué à l'identique.
    bus.air.clear()
    big = pkt(0, dp, data=os.urandom(500 - 19))
    await send(a, big, every)
    assert received(every, big) == ["Pi"] and len(bus.air) == math.ceil(500 / (ns["RAW_CAP"] - ns["FRAME_OVERHEAD"]))
    assert all(len(f) <= ns["RAW_CAP"] for _, _, f in bus.air)
    print(f"paquet de 500 octets en {len(bus.air)} trames brutes : OK")

    # Destination inconnue : vers chaque membre.
    unk = pkt(0, os.urandom(16))
    await send(a, unk, every)
    assert received(every, unk) == ["B", "Pi"]

    # Transport par le Pi : son annonce relayée (HEADER_2) apprend son identité de transport à B.
    tp = os.urandom(16)
    await send(pi, pkt(1, da, hops=1, tid=tp), every)
    via_pi = pkt(0, da, tid=tp)
    await send(b, via_pi, every)
    assert received(every, via_pi) == ["Pi"], "HEADER_2 vers le nœud de transport seulement"
    direct = pkt(0, da)
    await send(b, direct, every)
    assert received(every, direct) == ["A"], "l'annonce relayée n'écrase pas la route directe"
    print("destination inconnue, transport par le Pi, route directe gardée : OK")

    # Lien : demande de B vers A, puis paquets du lien (identifiant calculé par Reticulum) dans les deux sens.
    lr = pkt(2, da, data=os.urandom(64))
    await send(b, lr, every)
    assert received(every, lr) == ["A"]
    p = RNS.Packet(None, lr)
    p.unpack()
    link_id = RNS.Link.link_id_from_lr_packet(p)
    on_link = pkt(0, link_id, dtype=3)
    await send(a, on_link, every)
    assert received(every, on_link) == ["B"], "paquet du lien vers l'autre bout seulement"
    # Preuve : revient à l'émetteur du paquet prouvé.
    p = RNS.Packet(None, to_b)
    p.unpack()
    proof = pkt(3, p.getTruncatedHash())
    await send(b, proof, every)
    assert proof in a.owner.got and proof not in pi.owner.got
    print("liens et preuves routés vers le bon nœud : OK")

    # Chemin inconnu : demande de chemin, le paquet attend la réponse puis part en brut ; aucun message texte (rien ne
    # s'affiche dans les conversations de meshcore-open).
    cp.contacts[cb.pub.hex()]["out_path_len"] = -1
    bus.air.clear()
    t = pkt(0, db)
    await send(pi, t, every)
    assert received(every, t) == ["B"] and [k for k, _, _ in bus.air] == ["disc", "raw"], bus.air
    t2 = pkt(0, db)
    await send(pi, t2, every)                       # chemin désormais connu : pas de nouvelle demande
    assert received(every, t2) == ["B"] and [k for k, _, _ in bus.air] == ["disc", "raw", "raw"]
    print("chemin inconnu : demande de chemin puis brut, aucun texte : OK")

    # Demande sans réponse : le paquet attend 30 s puis est abandonné ; une seule demande par minute.
    cp.contacts[ca.pub.hex()]["out_path_len"] = -1
    bus.air.clear()
    bus.lose = lambda n, k, w: k == "disc"
    t3 = pkt(0, da)
    await send(pi, t3, every)
    await send(pi, pkt(0, da), every)
    assert [k for k, _, _ in bus.air] == ["disc"] and len(pi._held) == 2
    await later(every, s=31)
    assert not pi._held and t3 not in a.owner.got
    bus.lose = lambda n, k, w: False
    await later(every, s=60)                        # le HELLO suivant ou un nouvel envoi redemande
    await send(pi, t3, every)
    assert t3 in a.owner.got
    print("demande de chemin perdue : attente bornée, nouvelle demande plus tard : OK")

    # link_mode = text : messages directs texte chiffrés (repli si un répéteur ne relaie pas les trames brutes).
    pi.link_mode = "text"
    bus.air.clear()
    t4 = pkt(0, db)
    await send(pi, t4, every)
    assert received(every, t4) == ["B"] and bus.air[0][0] == "text" and bus.air[0][2].startswith("~")
    bus.air.clear()
    bus.lose = lambda n, k, w: k == "text" and n == 0     # 1er envoi perdu (collision) : pas d'accusé, renvoi
    t5 = pkt(0, db)
    await send(pi, t5, every)
    await asyncio.sleep(0.1)
    for _ in range(3):
        for i in every:
            await i._drain()
    bus.lose = lambda n, k, w: False
    assert received(every, t5) == ["B"] and [k for k, _, _ in bus.air] == ["text", "text"], bus.air
    bus.air.clear()                                       # accusé du 1er envoi arrivé après l'échéance, pendant le 2e
    bus.ack_delay, bus.ack_timeout_ms = 0.06, 20
    await send(pi, pkt(0, db), every)
    for _ in range(4):
        await asyncio.sleep(0.05)
        for i in every:
            await i._drain()
    await asyncio.sleep(0.1)
    for i in every:
        await i._drain()
    bus.ack_delay, bus.ack_timeout_ms = 0, 1000
    assert [k for k, _, _ in bus.air] == ["text", "text"] and not pi._acks, (bus.air, pi._acks)
    pi.link_mode = "raw"
    print("link_mode = text : texte chiffré, renvoi sans accusé de la carte : OK")

    # Une poignée de main (fragments sur le canal) ne retient pas le trafic vers un pair déjà en session.
    bus.air.clear()
    to_b2 = pkt(0, db)
    pi._queue_ctl(("hs", bytes([9]) + os.urandom(400), None))   # type inconnu : ignoré à la réception
    pi._data.append(to_b2)
    await pi._drain()
    kinds = [k for k, _, _ in bus.air]
    assert kinds[0] == "chan" and "raw" in kinds and kinds.index("raw") < len(kinds) - 1, kinds
    assert received(every, to_b2) == ["B"]
    # Sans session, les HELLO d'un pair connu ne ramènent pas la poignée de main suivante à MIN_GAP_S.
    # Une paire où le premier initie existe toujours (l'initiateur dépend de l'ordre des clés, tirées au hasard).
    ini, other = next((x, y) for x in (pi, a, b) for y in (pi, a, b) if x is not y
                      and x.node.initiator_for(next(p for p in x.node.peers if p.matches(y._own_pub))))
    peer = next(p for p in ini.node.peers if p.matches(other._own_pub))
    saved = peer.current, peer.next_hs, peer.last_hs
    peer.current, peer.next_hs, peer.last_hs = None, CLOCK[0] + 900, CLOCK[0]
    ini._control(other._hello_msg)
    assert peer.next_hs == CLOCK[0] + 900, "délai croissant gardé"
    peer.current, peer.next_hs, peer.last_hs = saved
    print("données entre les fragments d'une poignée de main ; délai des renvois gardé malgré les HELLO : OK")

    # Redémarrage de B : nouvelle interface (nouvel identifiant de démarrage), sessions refaites.
    cb.subs.clear()
    b2 = await node(cb, [cp, ca])
    team, every = [pi, a, b2], [pi, a, b2, c]
    await settle(every)
    assert sessions_ok(team)
    again = pkt(0, os.urandom(16))
    await send(a, again, every)
    assert received(every, again) == ["B", "Pi"]
    print("redémarrage d'un nœud, sessions refaites : OK")


async def later(ifaces, s=100, times=1):
    """Le temps passe sans nouvelle trame : les accusés négatifs partent, les renvois suivent."""
    for _ in range(times):
        CLOCK[0] += s
        for i in ifaces:
            await i._tick()
        for _ in range(3):
            for i in ifaces:
                await i._drain()


async def test_losses():
    bus = Bus()
    cp, ca = Card(bus, "Pi"), Card(bus, "A")
    bus.meet()
    pi, a = await node(cp, [ca]), await node(ca, [cp])
    both = [pi, a]
    await settle(both)
    assert sessions_ok(both)
    dp = os.urandom(16)
    await send(pi, pkt(1, dp), both)
    big = lambda: pkt(0, dp, data=os.urandom(500 - 19))
    nacks = lambda: sum(1 for k, who, _ in bus.air if who == "Pi" and k == "raw")
    raws = lambda: sum(1 for k, _, _ in bus.air if k == "raw")   # le Pi ne répond pas ici : des demandes de chemin

    # Aucune perte : rien ne revient, même longtemps après.
    bus.air.clear()
    p = big()
    await send(a, p, both)
    await later(both, times=3)
    assert received(both, p) == ["Pi"] and raws() == 4 and nacks() == 0
    print("sans perte : aucun accusé, 4 trames : OK")

    # Fragment du milieu perdu : un accusé négatif, un seul fragment renvoyé.
    for lost in (1, 3):   # milieu, puis dernier fragment (le total est connu par les autres)
        bus.air.clear()
        bus.lose = lambda n, k, w, lost=lost: n == lost
        p = big()
        await send(a, p, both)
        assert p not in pi.owner.got
        await later(both)
        assert received(both, p) == ["Pi"] and raws() == 6 and nacks() == 1, (lost, raws())
    print("fragment perdu (milieu, dernier) : 1 accusé négatif + 1 renvoi : OK")

    # L'accusé négatif lui-même perdu : une 2e demande au délai suivant.
    bus.air.clear()
    bus.lose = lambda n, k, w: n in (2, 4)   # le 3e fragment, puis le 1er accusé
    p = big()
    await send(a, p, both)
    await later(both)
    assert p not in pi.owner.got
    await later(both)
    assert received(both, p) == ["Pi"] and nacks() == 2
    print("accusé négatif perdu : 2e demande, paquet reçu : OK")

    # Fragment perdu à chaque renvoi : 3 demandes puis abandon (Reticulum renverra), pas de boucle.
    bus.air.clear()
    bus.lose = lambda n, k, w: w == "A" and n != 0 and n != 1 and n != 3 and k == "raw"
    p = big()
    await send(a, p, both)
    await later(both, times=6)
    assert p not in pi.owner.got and nacks() == 3
    await later(both, s=1000, times=2)   # l'entrée incomplète expire, sans nouvel accusé
    assert nacks() == 3 and not pi._rx
    print("perte persistante : 3 demandes puis abandon : OK")

    # Renvoi en double arrivé après coup : ignoré, pas de nouvel accusé.
    bus.lose = lambda n, k, w: False
    bus.air.clear()
    p = big()
    await send(a, p, both)
    a._queue_ctl(("resend", a.node.peers[0], next(reversed(a._sent.values()))[2][:1]))
    await later(both, times=3)
    assert pi.owner.got.count(p) == 1 and nacks() == 0
    print("fragment en double après coup : ignoré : OK")

    # 20 % de pertes au hasard (fragments, accusés, renvois) sur 40 paquets de 500 octets.
    import random
    rng = random.Random(7)
    bus.lose = lambda n, k, w: rng.random() < 0.2
    bus.air.clear()
    ok = 0
    for _ in range(40):
        p = big()
        await send(a, p, both)
        await later(both, times=4)
        ok += p in pi.owner.got
    frames = raws()
    plain = 0.8 ** 4
    print(f"20 % de pertes : {ok}/40 paquets livrés ({frames / 40:.1f} trames par paquet) ; "
          f"sans accusé : {plain:.0%} attendus, puis renvoi complet par Reticulum")
    assert ok >= 34, ok   # 85 % au moins (sans accusé : 41 %)


async def test_stale_paths():
    bus = Bus()
    cp, ca = Card(bus, "Pi"), Card(bus, "A")
    bus.meet()
    pi, a = await node(cp, [ca]), await node(ca, [cp])
    both = [pi, a]
    await settle(both)
    dp, da = os.urandom(16), os.urandom(16)
    await send(pi, pkt(1, dp), both)
    await send(a, pkt(1, da), both)
    discs = lambda who: sum(1 for k, w, _ in bus.air if k == "disc" and w == who)

    # Le pair répond (preuves, liens) : aucune remise en cause, même longtemps après.
    bus.air.clear()
    for _ in range(3):
        await send(a, pkt(0, dp), both)
        await send(pi, pkt(0, da), both)            # sa réponse
    await later(both, s=200, times=2)
    assert discs("A") == 0 and not ca.resets
    print("pair qui répond : chemin gardé, aucune émission en plus : OK")

    # Long chemin (8 sauts) : trames plus petites, délais de l'accusé et du silence allongés.
    peer = a.node.peers[0]
    ca.contacts[cp.pub.hex()]["out_path"] = "11" * 8
    r = a._route_to(peer)
    assert r[0] == "raw" and r[2] == ns["RAW_TX_LIMIT"] - 8 and a._stale_s(peer) > a.STALE_S > a._stale_s(pi.node.peers[0]) - 1
    assert a._gap_s(peer, 4) > 4 * a._gap_s(pi.node.peers[0], 4) / 2
    bus.air.clear()
    p = pkt(0, dp, data=os.urandom(481))
    await send(a, p, both)
    assert p in pi.owner.got and sum(1 for k, _, _ in bus.air if k == "raw") == 4
    ca.contacts[cp.pub.hex()]["out_path"] = ""
    print("chemin de 8 sauts : trames adaptées, délais allongés : OK")

    # Chemin devenu faux : les trames de A n'arrivent plus. Après 3 min sans réponse, A oublie le chemin (firmware
    # compris, par la liaison série) et le redemande ; la réponse donne le nouveau chemin et le trafic repart.
    bus.lose = lambda n, k, w: w == "A" and k == "raw"
    bus.air.clear()
    for _ in range(2):
        await send(a, pkt(0, dp), both)
    await later(both, s=100)
    assert discs("A") == 0, "trop tôt pour conclure"
    bus.lose = lambda n, k, w: False                 # le nouveau chemin fonctionne
    ca.card_side[cp.pub.hex()] = {"flags": 3}       # droit donné entre-temps par un autre programme
    await later(both, s=100)
    assert ca.contacts[cp.pub.hex()]["flags"] == 3, "réécrire le chemin garde les drapeaux que la carte tient"
    ca.contacts[cp.pub.hex()]["flags"] = 0
    assert discs("A") == 1 and ca.resets == [cp.pub.hex()]
    assert ca.paths_set == [(cp.pub.hex(), "", 0)] and ca.contacts[cp.pub.hex()]["out_path_len"] == 0, \
        "le chemin retrouvé est réécrit dans la carte (console, meshcore-open)"
    CLOCK[0] += a.PATH_TO_CARD_S + 1                # réponse qui n'est pas la nôtre (chemin imposé à la main ailleurs)
    a._on_path_response(Evt(EventType.PATH_RESPONSE, {"pubkey_pre": cp.pub.hex()[:12], "out_path": "4a32",
                                                      "out_path_len": 1, "out_path_hash_len": 2}))
    await later(both, s=1)
    assert len(ca.paths_set) == 1, "une réponse qui ne suit pas notre demande ne réécrit jamais la carte"
    p = pkt(0, dp)
    await send(a, p, both)
    assert p in pi.owner.got
    print("chemin devenu faux (silence) : oublié, redemandé, réécrit dans la carte, trafic repris : OK")

    # Pair éteint : au plus une remise en cause toutes les 5 min.
    bus.lose = lambda n, k, w: w == "A" and k == "raw"
    bus.air.clear()
    for _ in range(4):
        await send(a, pkt(0, dp), both)
        await later(both, s=100)

    # Accusés négatifs sans effet : le 1er fragment de A se perd, puis chaque accusé du Pi aussi. Après 3 demandes,
    # le Pi remet en cause son chemin vers A.
    assert discs("A") <= 2, "pair éteint : au plus une remise en cause toutes les 5 min"
    bus.air.clear()
    first = len(bus.air)
    bus.lose = lambda n, k, w: k == "raw" and (w == "Pi" or n == first)
    cp.resets.clear()
    await send(a, pkt(0, dp, data=os.urandom(400)), both)
    await later(both, s=100, times=4)
    assert cp.resets == [ca.pub.hex()] and discs("Pi") == 1
    print("pair éteint : remises en cause espacées ; accusés négatifs sans effet : le Pi oublie et redemande : OK")


async def test_handshake_nack():
    """Audit R1 : un fragment d'INIT et de RESP perdu → accusé négatif, seul ce fragment est renvoyé, sans nouvel envoi
    complet du message."""
    bus = Bus()
    ca, cb = Card(bus, "A"), Card(bus, "B")
    bus.meet()
    lost = set()

    def lose(n, kind, sender):
        f = bus.air[n][2]
        if kind != "raw" or f[0] != pq.T_FRAG or f[pq.FRAG_HEADER - 2] != 2:
            return False
        dig = f[1:1 + pq.DIGEST_LEN]
        if dig in lost:
            return False
        lost.add(dig)            # le 3e fragment de chaque message de poignée de main, perdu une fois
        return True
    bus.lose = lose
    a, b = await node(ca, [cb], pq_fragment_spacing="3"), await node(cb, [ca], pq_fragment_spacing="3")
    await later([a, b], s=15, times=40)
    assert sessions_ok([a, b]), "session établie malgré la perte d'un fragment de l'INIT et du RESP"
    hnacks = sum(1 for k, _, f in bus.air if k == "raw" and f[0] == pq.T_HNACK)
    firsts = sum(1 for k, _, f in bus.air if k == "raw" and f[0] == pq.T_FRAG and f[pq.FRAG_HEADER - 2] == 0
                 and f[pq.FRAG_HEADER] in (pq.T_INIT, pq.T_RESP))
    resent = sum(1 for k, _, f in bus.air if k == "raw" and f[0] == pq.T_FRAG and f[pq.FRAG_HEADER - 2] == 2) - 2
    assert len(lost) == 2 and hnacks == 2 and resent == 2, (len(lost), hnacks, resent)
    assert firsts == 2, f"INIT et RESP envoyés une seule fois en entier ({firsts} premiers fragments)"
    print("poignée de main : fragment perdu → accusé négatif, seul ce fragment renvoyé : OK")


async def test_handshake_nack_first_lost():
    """Régression : le 1er fragment du RESP perdu (celui qui dit de quel pair il vient) → accusé négatif
    quand même, au lieu de renvoyer tout l'INIT 2, 4, 8 min plus tard."""
    bus = Bus()
    ca, cb = Card(bus, "A"), Card(bus, "B")
    bus.meet()
    lost = set()

    def lose(n, kind, sender):
        f = bus.air[n][2]
        if kind != "raw" or f[0] != pq.T_FRAG or f[pq.FRAG_HEADER - 2] != 0 or f[pq.FRAG_HEADER] != pq.T_RESP:
            return False
        if lost:
            return False
        lost.add(n)              # le 1er fragment du RESP, perdu une fois
        return True
    bus.lose = lose
    a, b = await node(ca, [cb], pq_fragment_spacing="3"), await node(cb, [ca], pq_fragment_spacing="3")
    await later([a, b], s=15, times=40)
    assert lost and sessions_ok([a, b]), "session établie malgré la perte du 1er fragment du RESP"
    inits = sum(1 for k, _, f in bus.air if k == "raw" and f[0] == pq.T_FRAG and f[pq.FRAG_HEADER - 2] == 0
                and f[pq.FRAG_HEADER] == pq.T_INIT)
    hnacks = sum(1 for k, _, f in bus.air if k == "raw" and f[0] == pq.T_HNACK)
    assert inits == 1 and hnacks == 1, f"INIT envoyé une seule fois ({inits}), un accusé négatif ({hnacks})"
    print("poignée de main : 1er fragment du RESP perdu → accusé négatif quand même : OK")


def chan_kinds(bus, who=None):
    """Messages de canal émis, par type du message porté (lu dans le 1er fragment) : {T_HELLO: n, T_INIT: n, …}."""
    out = {}
    for k, w, m in bus.air:
        if k != "chan" or (who and w != who):
            continue
        d = pq.z85_decode(m[1:])
        if d[0] == pq.T_FRAG and d[pq.FRAG_HEADER - 2] == 0:
            out[d[pq.FRAG_HEADER]] = out.get(d[pq.FRAG_HEADER], 0) + 1
    return out


async def test_private_channel_contacts():
    """Régression : avec un channel_secret privé, les contacts n'étaient jamais chargés (aucune poignée de main)."""
    bus = Bus()
    card = Card(bus, "PRIV")
    await node(card, [], channel_secret="00" * 16)
    assert getattr(card, "fetched", 0) >= 1, "contacts de la carte non chargés avec un canal privé"
    print("canal privé : contacts de la carte chargés au démarrage : OK")


async def test_no_flooded_handshake():
    """chemins MeshCore inconnus au départ → demande de chemin, puis poignées de main en direct ; aucun INIT ni RESP
    sur le canal (que tous les répéteurs du voisinage réémettraient). Un pair absent : HELLO de plus en plus rares."""
    bus = Bus()
    cp, ca, cb = Card(bus, "Pi"), Card(bus, "A"), Card(bus, "B")
    bus.meet()
    for c in bus.cards:
        for k in c.contacts:
            c.contacts[k]["out_path_len"] = -1        # aucun chemin connu
    lost = []

    def lose(n, kind, sender):                    # les 3 premières demandes de chemin se perdent, comme sur l'air
        if kind == "disc" and len(lost) < 3:
            lost.append(n)
            return True
        return False
    bus.lose = lose
    pi, a, b = await node(cp, [ca, cb]), await node(ca, [cp, cb]), await node(cb, [cp, ca])
    await later([pi, a, b], s=15, times=60)
    assert len(lost) == 3 and sessions_ok([pi, a, b]), "sessions établies malgré des chemins inconnus au départ"
    kinds = chan_kinds(bus)
    assert not kinds.get(pq.T_INIT) and not kinds.get(pq.T_RESP), f"aucun INIT ni RESP sur le canal : {kinds}"
    assert sum(1 for k, _, _ in bus.air if k == "disc") > 0, "des demandes de chemin"
    print(f"chemins inconnus : demandes de chemin puis poignées de main en direct, 0 INIT/RESP sur le canal : OK")

    # empreintes de chemin sur 2 octets (notre réseau). Voisin direct (chemin vide) : brut ; chemin d'un saut :
    # messages directs texte. Jamais d'INIT ni de RESP sur le canal.
    for path, expect in (("", "raw"), ("abcd", "raw")):
        bus = Bus()
        ca, cb = Card(bus, "A"), Card(bus, "B")
        bus.meet()
        for c in bus.cards:
            for k in c.contacts:
                c.contacts[k].update(out_path_hash_mode=1, out_path=path, out_path_len=len(path) // 4)
        a, b = await node(ca, [cb]), await node(cb, [ca])
        await later([a, b], s=15, times=40)
        kinds = chan_kinds(bus)
        hs = sum(1 for k, _, f in bus.air if k == expect)
        assert sessions_ok([a, b]) and not kinds.get(pq.T_INIT) and not kinds.get(pq.T_RESP) and hs > 0, (path, kinds, hs)
        assert not any(k == "text" for k, _, _ in bus.air), "aucun message direct texte"
        if path:   # 1 saut, empreintes de 2 octets → path_len codé 0x41
            assert set(ca.raw_codes) | set(cb.raw_codes) == {0x41}, (ca.raw_codes, cb.raw_codes)
    print("empreintes de 2 octets : voisin direct et chemin d'un saut en brut (path_len codé 0x41), 0 INIT/RESP sur le canal : OK")

    bus = Bus()
    ca, cb = Card(bus, "A"), Card(bus, "B")       # B n'a pas EpiLink : il ne répondra jamais
    bus.meet()
    a = await node(ca, [cb], pq_hello_interval="300")
    await later([a], s=60, times=120)               # 2 heures
    hellos = chan_kinds(bus, "A").get(pq.T_HELLO, 0)
    assert 3 <= hellos <= 7, f"HELLO espacés (5, 10, 20, puis 30 min) : {hellos} en 2 h au lieu de 24"
    print(f"pair absent : {hellos} HELLO en 2 h (24 avec un intervalle fixe de 5 min) : OK")


async def test_announce_before_sessions():
    """Régression : l'annonce de NomadNet, faite avant l'ouverture des sessions, ne partait vers personne."""
    bus = Bus()
    cp, ca, cb, cc = Card(bus, "Pi"), Card(bus, "A"), Card(bus, "B"), Card(bus, "Intrus")
    bus.meet()
    pi, a, b = await node(cp, [ca, cb]), await node(ca, [cp, cb]), await node(cb, [cp, ca])
    c = await node(cc, [cp, ca, cb])               # l'intrus liste l'équipe, l'équipe ne le liste pas
    every = [pi, a, b, c]
    own, relayed, old = pkt(1, os.urandom(16)), pkt(1, os.urandom(16), hops=2), pkt(1, os.urandom(16))
    d = os.urandom(16)
    first, latest = pkt(1, d), pkt(1, d)          # deux annonces de la même destination : seule la plus récente compte
    for raw in (own, relayed, first, latest):
        await send(a, raw, every)
    assert not any(received(every, r) for r in (own, relayed, first, latest)), "rien ne part sans session"
    await later(every, s=10, times=30)            # 5 min, par petits pas : les sessions s'ouvrent
    assert sessions_ok([pi, a, b]), "sessions entre les membres"
    assert received(every, own) == ["B", "Pi"], "notre annonce part à chaque pair dès sa session, jamais à l'intrus"
    assert received(every, latest) == ["B", "Pi"] and not received(every, first), "une seule annonce par destination"
    assert not received(every, relayed), "une annonce relayée (sauts > 0) n'est pas gardée"
    assert not a._ann_held, "plus rien en attente"
    bus = Bus()                                    # délai de garde : un pair qui ne répond jamais
    ca, cb = Card(bus, "A"), Card(bus, "B")        # B n'a pas EpiLink
    bus.meet()
    a = await node(ca, [cb])
    await send(a, old, [a])
    assert len(a._ann_held) == 1
    await later([a], s=60, times=11)               # 11 min
    assert not a._ann_held, "une annonce gardée plus de 10 min est oubliée"
    print("annonces faites avant les sessions : envoyées à l'ouverture de chacune (les nôtres seulement, une par "
          "destination, 10 min au plus), intrus exclu : OK")


async def test_telemetry_right():
    """Régression : meshcore-open a remis à 0 les drapeaux du Pi sur la carte A ; A ne répondait plus aux
    demandes de chemin du Pi, dont la poignée de main restait en attente. EpiLink rend ce droit à ses pairs."""
    bus = Bus()
    cp, ca, cx = Card(bus, "Pi"), Card(bus, "A"), Card(bus, "Autre")
    bus.meet()
    for c in (cp, ca):
        c.self_info["telemetry_mode_base"] = 1     # « par contact », notre réglage
    pi_on_a, a_on_pi, x_on_a = cp.pub.hex(), ca.pub.hex(), cx.pub.hex()
    cp.contacts[a_on_pi]["flags"] = 1             # favori : doit rester
    ca.contacts[pi_on_a]["out_path"], ca.contacts[pi_on_a]["out_path_len"] = "4a32", 1
    pi, a = await node(cp, [ca]), await node(ca, [cp])
    await later([pi, a], s=1)
    assert ca.contacts[pi_on_a]["flags"] == 2 and cp.contacts[a_on_pi]["flags"] == 3, "droit donné, favori gardé"
    assert ca.contacts[pi_on_a]["out_path"] == "4a32" and not ca.paths_set, "chemin jamais touché"
    assert ca.contacts[x_on_a]["flags"] == 0, "un contact qui n'est pas un pair ne reçoit rien"
    n = len(ca.flags_set)
    await later([pi, a], s=a.RIGHT_EVERY_S)
    assert len(ca.flags_set) == n, "droit déjà là : aucune écriture"
    ca.card_side[pi_on_a] = {"flags": 0}           # meshcore-open le retire, sans que la copie d'EpiLink le voie
    await later([pi, a], s=a.RIGHT_EVERY_S)
    assert ca.contacts[pi_on_a]["flags"] == 2 and len(ca.flags_set) == n + 1, "retiré : rendu au quart d'heure suivant"
    for mode in (0, 2):                            # « refuser » : on ne change pas le choix ; « tous » : rien à faire
        bus = Bus()
        cp, ca = Card(bus, "Pi"), Card(bus, "A")
        bus.meet()
        ca.self_info["telemetry_mode_base"] = mode
        a = await node(ca, [cp])
        await later([a], s=a.RIGHT_EVERY_S, times=2)
        assert not ca.flags_set
    print("droit de télémétrie de base : donné aux seuls pairs, rendu s'il est retiré, chemin et favori intacts, "
          "réglages « refuser » et « tous » respectés : OK")


async def test_record_clear():
    """Désassembleur : le Pi garde le clair de ce qu'il déchiffre (option record_clear), la supervision le retrouve à
    partir de la seule trame entendue sur l'air. Désactivé par défaut ; trame d'une autre paire : rien."""
    import sqlite3
    sys.path.insert(0, os.path.join(HERE, "..", "pc", "supervision"))
    import dissect
    bus = Bus()
    cp, ca, cb = Card(bus, "Pi"), Card(bus, "A"), Card(bus, "B")
    bus.meet()
    db_path = os.path.join(tmp, "clair", "clear.db")
    pi = await node(cp, [ca, cb], record_clear=db_path)
    a, b = await node(ca, [cp, cb]), await node(cb, [cp, ca])
    await settle([pi, a, b])
    dp = os.urandom(16)
    bus.air.clear()
    to_pi = pkt(0, dp)
    await send(a, to_pi, [pi, a, b])
    assert os.stat(db_path).st_mode & 0o077 == 0, "fichier du clair en 600"
    db = sqlite3.connect(db_path)
    found = [(f, db.execute("SELECT digest, peer, inner FROM clear WHERE digest = ?", (dissect.frame_digest(f),)).fetchone())
             for _, _, f in bus.air]   # destination inconnue : une copie par membre, le Pi ne lit que la sienne
    found = [(f, r) for f, r in found if r]
    assert len(found) == 1 and found[0][1][2][3:] == to_pi, "clair retrouvé par l'empreinte de la trame entendue"
    frame, rows = found[0][0], [found[0][1]]
    raw = bytes([15 << 2 | 2, 0]) + frame                      # paquet MeshCore RAW_CUSTOM direct, tel qu'entendu
    names = lambda r: [l["n"] for l in r["layers"]]
    seen = dissect.dissect(raw, clears=dissect.ClearStore(db_path))
    assert names(seen) == ["Radio LoRa", "MeshCore", "EpiLink", "EpiLink (clair)", "Reticulum"]
    rns = seen["layers"][-1]
    assert any(c["n"] == "Destination" and c["v"] == dp.hex() for c in rns["c"]), "destination retrouvée"
    assert seen["buffers"][1]["hex"] == rows[0][2].hex()
    assert names(dissect.dissect(raw, clears=dissect.ClearStore(db_path), show_clear=False))[-1] == "EpiLink"
    bus.air.clear()
    to_b = pkt(0, os.urandom(16))
    b_dest = to_b[2:18]
    await send(b, pkt(1, b_dest), [pi, a, b])                  # B annonce sa destination
    await send(a, to_b, [pi, a, b])                            # A → B : le Pi l'entend mais ne peut pas la lire
    rows = sqlite3.connect(db_path).execute("SELECT inner FROM clear").fetchall()
    assert not any(r[0][3:] == to_b for r in rows), "trame d'une autre paire : jamais de clair"
    seen_ab = dissect.dissect(bytes([15 << 2 | 2, 0]) + bus.air[-1][2], clears=dissect.ClearStore(db_path))
    assert names(seen_ab)[-1] == "EpiLink" and "non déchiffrée" in seen_ab["layers"][-1]["note"]
    print("clair des trames déchiffrées par le Pi, retrouvé par le désassembleur (vue écoute sans) : OK")


if __name__ == "__main__":
    test_airtime_and_duty()
    asyncio.run(test_network())
    asyncio.run(test_losses())
    asyncio.run(test_stale_paths())
    asyncio.run(test_handshake_nack())
    asyncio.run(test_handshake_nack_first_lost())
    asyncio.run(test_no_flooded_handshake())
    asyncio.run(test_private_channel_contacts())
    asyncio.run(test_announce_before_sessions())
    asyncio.run(test_telemetry_right())
    asyncio.run(test_record_clear())
    print("tous les tests passent")
