# Interface Reticulum « EpiLinkInterface » : Reticulum sur MeshCore, chiffré en post-quantique, en une seule interface
# et un seul bloc de configuration. Remplace afit21 + PQTunnelInterface. Voir README.md.
#
# - Parle directement à la carte companion (série ou TCP, par exemple coresplitter) avec la bibliothèque meshcore.
# - Chaque paquet Reticulum est chiffré dans la session X25519 + ML-KEM-768 avec le nœud qui doit le recevoir
#   (pqtunnel.py : HELLO signé par la carte, poignée de main, sessions). Rien ne part en clair, sauf le HELLO (public,
#   signé).
# - Temps d'antenne minimal : trames brutes binaires (CMD_SEND_RAW_DATA : ni encodage texte, ni bourrage AES du
#   firmware, ni accusé de réception radio), en-tête de 3 octets, unicast vers le seul nœud concerné grâce aux routes
#   apprises ; seules les annonces, demandes de chemin et destinations inconnues partent vers chaque nœud.
# - Chemin MeshCore inconnu : demande de chemin au firmware (petite requête inondée, rien ne s'affiche dans
#   meshcore-open), le paquet attend la réponse quelques secondes puis part en brut.
# - Fiabilité : accusé négatif ciblé, seulement s'il manque un fragment.
# - Chemin devenu faux : repéré au silence du pair ou aux accusés négatifs sans effet, oublié puis redemandé.
#
# Chargée par rnsd avec exec() : pqtunnel.py doit être dans le même dossier <config>/interfaces/.
import asyncio
import collections
import hashlib
import importlib.util
import json
import math
import os
import random
import sqlite3
import threading
import time

from meshcore import EventType, MeshCore

_DIR = globals().get("EPILINK_DIR") or RNS.Reticulum.interfacepath
_spec = importlib.util.spec_from_file_location("pqtunnel", os.path.join(_DIR, "pqtunnel.py"))
pq = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(pq)

# Clair d'une trame de données : [K_PKT][n° de paquet][fragment << 4 | total] + morceau du paquet Reticulum.
K_PKT = 0x10
# Accusé négatif : [K_NACK][n° de paquet][fragments manquants, 2 octets, bit i = fragment i]. Envoyé seulement s'il
# manque un fragment : rien ne revient quand tout arrive.
K_NACK = 0x11
NACK_ROUNDS = 3
PKT_HDR = 3
FRAME_OVERHEAD = pq.PAIR_HDR + pq.TAG + PKT_HDR     # 28 octets par trame
MAX_FRAGS = 15
# Limites du firmware MeshCore pour les trames brutes, relevées sur le terrain par afit21 : 172 en réception,
# 174 - longueur du chemin en émission ; afit21 plafonne à 170.
RAW_CAP, RAW_TX_LIMIT = 170, 174
CMD_SEND_RAW_DATA = 25                              # commande companion (firmware MeshCore, MyMesh.cpp)
TEXT_ATTEMPTS = 3   # message direct texte : 1 envoi + 2 renvois si l'accusé de la carte destinataire manque
TEXT_LIMIT = 160                                    # caractères d'un message texte MeshCore
CHAN_MARGIN = 4
# En-tête Reticulum
ANNOUNCE, LINKREQUEST = 1, 2
DEST_PLAIN, DEST_LINK = 2, 3


def lora_airtime(n: int, sf: int, bw_khz: float, cr: int, preamble: int = 16) -> float:
    """Temps d'antenne (s) d'une trame LoRa de n octets (formule Semtech, en-tête explicite, CRC). cr : 5 à 8 (4/5 à
    4/8). Préambule de 16 symboles : on surestime plutôt que de dépasser le duty cycle."""
    tsym = (2 ** sf) / (bw_khz * 1000.0)
    de = 1 if tsym > 0.016 else 0
    payload = 8 + max(math.ceil((8 * n - 4 * sf + 28 + 16) / (4 * (sf - 2 * de))) * cr, 0)
    return (preamble + 4.25 + payload) * tsym


def pad16(n: int) -> int:
    return (n + 15) // 16 * 16


class DutyCycle:
    """Fenêtre glissante : la somme des temps d'antenne sur `window` secondes ne dépasse pas fraction × window."""

    def __init__(self, fraction: float, window: float = 3600.0):
        self.budget, self.window, self.log = fraction * window, window, collections.deque()

    def wait_s(self, airtime: float, now: float) -> float:
        while self.log and now - self.log[0][0] >= self.window:
            self.log.popleft()
        excess = sum(a for _, a in self.log) + airtime - self.budget
        for t, a in self.log:
            if excess <= 0:
                break
            excess -= a
            if excess <= 0:
                return t + self.window - now
        return 0.0 if excess <= 0 else self.window

    def spend(self, airtime: float, now: float) -> None:
        self.log.append((now, airtime))


def rns_header(raw: bytes):
    """→ (type de paquet, type de destination, sauts, id de transport ou None, destination), ou None (IFAC, trop court)."""
    if len(raw) < 19 or raw[0] & 0x80:
        return None
    flags, h2 = raw[0], raw[0] & 0x40
    if h2 and len(raw) < 35:
        return None
    tid, dest = (raw[2:18], raw[18:34]) if h2 else (None, raw[2:18])
    return flags & 3, (flags >> 2) & 3, raw[1], tid, dest


class EpiLinkInterface(Interface):
    MIN_GAP_S = 60.0          # au plus une poignée de main par pair et par minute, un HELLO de réponse par minute
    MAX_BACKOFF_S = 900.0
    ROUTES_MAX = 1024
    QUEUE_MAX = 64            # paquets Reticulum en attente (duty cycle) ; au-delà, les plus anciens sont jetés
    REASM_TTL_S = 120.0       # paquet incomplet oublié, et fragments gardés pour un renvoi
    SENT_MAX = 32
    HELD_MAX, HELD_S = 16, 30.0   # paquets en attente d'un chemin
    ANN_HELD_MAX, ANN_HELD_S = 32, 600.0   # nos annonces en attente de la session d'un pair (au démarrage)
    PATH_TO_CARD_S = 120.0       # une réponse de chemin à notre demande, au plus 2 min après, est écrite dans la carte
    TELEM_BASE = 0x02            # drapeau de contact MeshCore : droit à la télémétrie de base (firmware onContactRequest)
    RIGHT_GAP_S = 60.0           # au plus une vérification de ce droit par pair et par minute (liaison série seulement)
    RIGHT_EVERY_S = 900.0        # revérifié tous les quarts d'heure : meshcore-open peut le retirer à tout moment
    HS_HELD_S = 120.0             # poignée de main en attente d'un chemin ; au-delà, la relance suivante redemande
    HELLO_MAX_S = 1800.0          # intervalle maximal des HELLO tant qu'un pair manque
    STALE_S = 180.0           # silence d'un pair à qui l'on envoie des paquets qui appellent une réponse
    SUSPECT_GAP_S = 300.0     # au plus une remise en cause du chemin par pair toutes les 5 min
    DEFAULT_CHANNEL_SECRET = hashlib.sha256(b"EpiMesh-EpiLink-v1").hexdigest()[:32]

    def __init__(self, owner, configuration):
        super().__init__()
        c = configuration
        self.owner, self.name = owner, c.get("name", "EpiLink")
        self.IN = self.OUT = True
        self.HW_MTU = RNS.Reticulum.MTU
        self.bitrate = int(c.get("bitrate", 80))
        if not hasattr(self, "ifac_size"):
            self.ifac_size = None   # lu par Transport à chaque réception ; posé par Reticulum sous rnsd
        self.transport = str(c.get("transport", "serial"))
        self.port, self.baudrate = c.get("port"), int(c.get("baudrate", 115200))
        self.host, self.tcp_port = c.get("host", "127.0.0.1"), int(c.get("tcp_port", 5000))
        self.channel_idx = int(c.get("channel_idx", 35))
        self.channel_name = str(c.get("channel_name", "EpiLink"))
        self.channel_secret = bytes.fromhex(str(c.get("channel_secret", self.DEFAULT_CHANNEL_SECRET)))
        self._public_channel = "channel_secret" not in c
        self.link_mode = str(c.get("link_mode", "raw"))   # raw, ou text si un répéteur ne relaie pas les trames brutes
        self.duty = DutyCycle(float(c.get("duty_cycle", 0.1)))
        key = os.path.expanduser(c["pq_key"])
        self.node = pq.Node(pq.Keys.load(key), pq.parse_peers(c.get("pq_peers", "")), state_path=key + ".state")
        self.node.clock = lambda: self._clock()   # délais du protocole sur l'horloge de l'interface
        # Cartes qui envoient des HELLO signés sans être dans pq_peers : candidates, listées par epilink_peers.py
        self._cand_path = key + ".candidates"
        try:
            with open(self._cand_path) as f:
                self._candidates = json.load(f)
        except (OSError, ValueError):
            self._candidates = {}
        self.rekey_s = float(c.get("pq_rekey_interval", 86400))
        self.retry_s = float(c.get("pq_handshake_retry", 120))
        self.hello_s = float(c.get("pq_hello_interval", 300))
        self._hello_iv = self.hello_s   # double à chaque HELLO périodique tant qu'un pair manque
        self._hs_held = {}              # pair → (heure, poignée de main) en attente de son chemin
        self.spacing_s = float(c.get("pq_fragment_spacing", 3))
        # Désassembleur de la supervision : clair des trames que CE nœud déchiffre, gardé record_clear_days jours.
        # Désactivé par défaut : ce fichier révèle les en-têtes Reticulum qu'EpiLink cache à l'écoute.
        self.clear_path = os.path.expanduser(str(c["record_clear"])) if c.get("record_clear") else None
        self.clear_days = float(c.get("record_clear_days", 7))
        self._clear_purge = 0.0

        self._mc = self._loop = None
        self._lock = asyncio.Lock()        # la bibliothèque associe une réponse à sa commande par son seul type
        self._wake = asyncio.Event()
        self._ctl, self._data = collections.deque(), collections.deque()
        self._routes = collections.OrderedDict()
        self._rx = {}                      # (pair, n°) → [début, dernier fragment, total, morceaux, demandes faites]
        self._done = {}                    # (pair, n°) → heure : paquets reconstitués, fragments en double ignorés
        self._paths, self._discovery_at, self._held = {}, {}, []   # chemins obtenus par demande, et attente
        self._ann_held = {}   # (pair, destination) → (heure, pair, annonce) : nos annonces faites avant sa session
        self._waiting = {}                 # pair → [envoi le plus ancien resté sans réponse, nombre de paquets]
        self._suspected = {}               # pair → dernière remise en cause de son chemin
        self._right_at = {}                # pair → dernière vérification de son droit de télémétrie de base
        self._telem_mode = None            # réglage telemetry_mode_base de notre carte (0 refuse, 1 par drapeaux, 2 tous)
        self._sent = collections.OrderedDict()   # (pair, n°) → (heure, pair, clairs des fragments) pour les renvois
        self._mid = int.from_bytes(os.urandom(1), "big")
        self._reasm = pq.Reassembler()
        self._hs_sent = collections.OrderedDict()   # empreinte → [heure, pair, fragments, renvois faits, dernier renvoi] (R1)
        self._hnack_at = {}                         # empreinte → [accusés envoyés, dernier] (R1)
        self._acks, self._early_acks, self._ack_tasks = {}, collections.deque(maxlen=32), set()
        self._hello_msg, self._next_hello, self._last_hello = None, 0.0, -1e9
        self._radio = (8, 62.5, 8)         # préréglage EU étroit de MeshCore, jusqu'à ce que la carte donne le sien
        self._own_name, self._own_pub = "", None
        self._contacts_due, self._contacts_at = False, -1e9
        self._sleep, self._clock = asyncio.sleep, time.monotonic
        self.detached = False
        RNS.log(f"{self}: post-quantique, empreinte {pq.fingerprint(self.node.keys.pub())}, "
                f"{len(self.node.peers)} pair(s) autorisé(s), mode {self.link_mode}", RNS.LOG_NOTICE)
        if not self.node.peers:
            RNS.log(f"{self}: pq_peers est vide : aucun nœud ne pourra être joint", RNS.LOG_ERROR)
        self._start()

    def __str__(self):
        return f"EpiLinkInterface[{self.name}]"

    CANDIDATES_MAX, CANDIDATE_REFRESH_S = 64, 600

    def _note_candidate(self, msg: bytes) -> None:
        """Garde trace d'une carte non autorisée qui fait tourner EpiLink (HELLO signé par elle) : rien n'est accepté,
        mais `epilink_peers.py` (ou `reticore peers`) la propose pour pq_peers."""
        try:
            x_pub, _, mc_pub, signed = pq.parse_hello(msg)
        except ValueError:
            return
        if not signed or x_pub == self.node.keys.pub() or any(p.matches(mc_pub) for p in self.node.peers):
            return   # non signé, notre écho, ou pair autorisé dont l'empreinte épinglée ne correspond pas
        k, fp, now = mc_pub.hex(), pq.fingerprint(x_pub), int(time.time())
        old = self._candidates.get(k)
        if old and old.get("fp") == fp and now - old.get("last", 0) < self.CANDIDATE_REFRESH_S:
            return
        if not old or old.get("fp") != fp:
            RNS.log(f"{self}: la carte {k[:16]}… (empreinte {fp}) fait tourner EpiLink mais n'est pas dans pq_peers ; "
                    f"pour l'autoriser : reticore peers add {k[:16]}", RNS.LOG_NOTICE)
        self._candidates[k] = {"fp": fp, "first": old["first"] if old else now, "last": now}
        while len(self._candidates) > self.CANDIDATES_MAX:
            del self._candidates[min(self._candidates, key=lambda c: self._candidates[c]["last"])]
        try:
            pq._write_private(self._cand_path + ".tmp", json.dumps(self._candidates))
            os.replace(self._cand_path + ".tmp", self._cand_path)
        except OSError as e:
            RNS.log(f"{self}: {self._cand_path} non écrit ({e})", RNS.LOG_WARNING)

    # ---- boucle et connexion ----
    def _start(self) -> None:
        self._loop = asyncio.new_event_loop()
        threading.Thread(target=self._loop.run_until_complete, args=(self._supervise(),), daemon=True, name=str(self)).start()

    async def _supervise(self) -> None:
        tasks = [asyncio.get_running_loop().create_task(t) for t in (self._worker(), self._ticker())]
        while not self.detached:
            mc = None
            try:
                mc = await (MeshCore.create_tcp(self.host, self.tcp_port) if self.transport == "tcp"
                            else MeshCore.create_serial(self.port, self.baudrate))
                if mc is not None:
                    lost = asyncio.Event()
                    mc.subscribe(EventType.DISCONNECTED, lambda e: lost.set())
                    await self._on_connected(mc)
                    await lost.wait()
                    RNS.log(f"{self}: connexion MeshCore perdue, reconnexion", RNS.LOG_WARNING)
            except Exception as e:
                RNS.log(f"{self}: connexion MeshCore impossible ({e})", RNS.LOG_ERROR)
            self.online, self._mc = False, None
            if mc is not None:
                try:
                    await mc.disconnect()
                except Exception:
                    pass
            if not self.detached:
                await asyncio.sleep(10)
        for t in tasks:
            t.cancel()

    async def _on_connected(self, mc) -> None:
        self._mc = mc
        info = mc.self_info or {}
        self._own_name = info.get("name", "") or ""
        self._own_pub = bytes.fromhex(info["public_key"])
        try:
            sf, bw, cr = int(info["radio_sf"]), float(info["radio_bw"]), int(info["radio_cr"])
            if 5 <= sf <= 12 and 7 <= bw <= 500 and 5 <= cr <= 8:
                self._radio = (sf, bw, cr)
        except (KeyError, TypeError, ValueError):
            pass
        for et, cb in ((EventType.RAW_DATA, self._on_raw), (EventType.CONTACT_MSG_RECV, self._on_contact_msg),
                       (EventType.CHANNEL_MSG_RECV, self._on_channel_msg), (EventType.PATH_UPDATE, self._contacts_changed),
                       (EventType.NEW_CONTACT, self._contacts_changed), (EventType.ADVERTISEMENT, self._contacts_changed),
                       (EventType.PATH_RESPONSE, self._on_path_response), (EventType.ACK, self._on_ack)):
            mc.subscribe(et, cb)
        own = [p for p in self.node.peers if p.matches(self._own_pub)]
        if own:   # notre carte ne peut pas être un pair (aucune session possible, HELLO sans fin)
            RNS.log(f"{self}: notre propre carte {self._own_pub.hex()[:16]}… est dans pq_peers : ignorée", RNS.LOG_WARNING)
            self.node.peers = [p for p in self.node.peers if p not in own]
        async with self._lock:
            cur = await mc.commands.get_channel(self.channel_idx)
            info = (cur.payload or {}) if cur is not None and cur.type == EventType.CHANNEL_INFO else {}
            name, secret = info.get("channel_name", ""), bytes(info.get("channel_secret", b"") or b"")
            if name and (name, secret) != (self.channel_name, self.channel_secret):
                RNS.log(f"{self}: le canal n°{self.channel_idx} de la carte (« {name} ») est remplacé par « {self.channel_name} » "
                        f"pour les HELLO ; choisir un autre channel_idx s'il servait à autre chose", RNS.LOG_WARNING)
            self._check(await mc.commands.set_channel(self.channel_idx, self.channel_name, self.channel_secret), "set_channel")
        if self._public_channel:
            RNS.log(f"{self}: canal des HELLO avec le secret public d'EpiLink : n'importe qui peut y écrire. Mettre le "
                    f"secret privé de l'équipe (channel_secret, ou reticore channel join) sur tous les nœuds", RNS.LOG_WARNING)
        await mc.commands.get_contacts()   # canal privé ou public : sans contacts, ni chemin ni poignée de main
        self._telem_mode = (mc.self_info or {}).get("telemetry_mode_base")
        if self._telem_mode == 0:
            RNS.log(f"{self}: notre carte refuse toute télémétrie (telemetry_mode_base = 0) : elle ne répondra à aucune "
                    f"demande de chemin, et nos pairs ne pourront pas ouvrir de session avec nous. Régler la télémétrie "
                    f"de base sur « par contact » (meshcore-open) : EpiLink donnera alors ce droit à ses seuls pairs",
                    RNS.LOG_WARNING)
        for peer in self.node.peers:
            self._check_right(peer)
        if self._hello_msg is None:
            await self._sign_hello()
        await mc.start_auto_message_fetching()
        self.online = True
        RNS.log(f"{self}: en ligne, carte {self._own_pub.hex()[:16]}…, radio SF{self._radio[0]} "
                f"BW{self._radio[1]} CR4/{self._radio[2]}, duty cycle {self.duty.budget / self.duty.window:.0%}", RNS.LOG_NOTICE)

    @staticmethod
    def _check(evt, what: str):
        if evt is None or evt.type == EventType.ERROR:
            raise RuntimeError(f"{what} refusé par la carte ({getattr(evt, 'payload', None)})")
        return evt

    async def _sign_hello(self) -> None:
        """Fait signer notre clé de tunnel par la carte (commande SIGN), puis vérifie la signature nous-mêmes."""
        x_pub, boot = self.node.keys.pub(), self.node.boot
        try:
            async with self._lock:   # sign() enchaîne trois commandes
                evt = await self._mc.commands.sign(pq.hello_sign_data(x_pub, boot))
            sig = bytes((evt.payload or {}).get("signature", b"")) if evt.type == EventType.SIGNATURE else b""
            msg = pq.make_hello(x_pub, boot, self._own_pub, sig)
            if not pq.parse_hello(msg)[3]:
                raise ValueError("signature vide")
            self._hello_msg = msg
            RNS.log(f"{self}: HELLO signé par notre carte MeshCore {self._own_pub.hex()[:16]}…", RNS.LOG_NOTICE)
        except Exception as e:
            self._hello_msg = pq.make_hello(x_pub, boot, self._own_pub)
            RNS.log(f"{self}: la carte n'a pas pu signer le HELLO ({e}) : il part sans signature, et les autres nœuds "
                    f"ne l'accepteront que si notre empreinte {pq.fingerprint(x_pub)} suit notre carte dans leur pq_peers.",
                    RNS.LOG_ERROR)

    def detach(self) -> None:
        self.detached, self.online = True, False
        if self._loop is not None:
            self._loop.call_soon_threadsafe(self._wake.set)

    # ---- contacts et chemins MeshCore ----
    def _contacts_changed(self, _evt=None) -> None:
        self._contacts_due = True

    def _contact(self, peer):
        key = peer.mc.hex() if peer.mc else peer.mc_prefix
        return self._mc.get_contact_by_key_prefix(key) if self._mc is not None else None

    async def _fresh_contact(self, peer):
        """Le contact tel que la carte le tient à l'instant (à appeler sous self._lock). Toute écriture de contact
        renvoie le contact entier, drapeaux compris : écrire depuis une copie périmée efface ce qu'un autre programme a
        changé entre-temps (droit de télémétrie d'un pair perdu). None si la carte ne le connaît pas."""
        c = self._contact(peer)
        if c is None:
            return None
        get = getattr(self._mc.commands, "get_contact_by_key", None)
        if get is None:
            return c
        r = await get(bytes.fromhex(c["public_key"]))
        if r is None or r.type == EventType.ERROR or not isinstance(r.payload, dict) or "public_key" not in r.payload:
            return None
        c.update({k: v for k, v in r.payload.items() if k in ("flags", "out_path", "out_path_len", "out_path_hash_mode",
                                                               "adv_name", "last_advert", "adv_lat", "adv_lon", "type")})
        return r.payload

    def _check_right(self, peer) -> None:
        """Une carte ne répond à une demande de chemin que si le demandeur a le droit de télémétrie de base. Sans lui,
        le pair n'obtient jamais de chemin vers nous et sa poignée de main reste en attente. Avec le réglage « par
        contact » (1), on donne ce droit à nos seuls pairs autorisés ; « tous » (2) n'en a pas besoin ; « refuser » (0)
        n'est pas changé (avertissement au démarrage)."""
        if self._telem_mode != 1:
            return
        now = self._clock()
        if now - self._right_at.get(peer.mc_prefix, -1e9) < self.RIGHT_GAP_S:
            return
        self._right_at[peer.mc_prefix] = now
        self._queue_ctl(("right", peer))

    def _route_to(self, peer):
        """→ ("raw", chemin, octets par trame, mode d'empreinte) si le chemin MeshCore est connu ; ("text", contact, octets
        par trame) en link_mode = text ; None si le chemin est inconnu (il faut le demander) ou la carte absente."""
        c = self._contact(peer)
        if c is None:
            return None
        path = mode = None
        plen = c.get("out_path_len", -1)
        if plen is not None and plen >= 0:
            path, mode = bytes.fromhex(c.get("out_path", "") or ""), c.get("out_path_hash_mode", 0)
        elif c["public_key"][:12] in self._paths:
            path, mode = self._paths[c["public_key"][:12]]
        # brut avec toutes les tailles d'empreinte de saut (1, 2 ou 3 octets ; 2 sur notre réseau) ; le
        # texte (visible dans meshcore-open) ne sert plus qu'en link_mode = text, ou pour un chemin incohérent.
        mode = int(mode or 0)
        if self.link_mode == "text" or (path is not None and (not 0 <= mode <= 2 or len(path) % (mode + 1))):
            return "text", c, (TEXT_LIMIT - 2) // 5 * 4
        if path is None:
            return None
        return "raw", path, min(RAW_CAP, RAW_TX_LIMIT - len(path)), mode

    # ---- demandes de chemin : un chemin inconnu se demande au firmware, sans rien afficher dans meshcore-open ----
    def _discover(self, peer) -> None:
        c = self._contact(peer)
        if c is None:
            RNS.log(f"{self}: {peer.name()} n'est pas dans les contacts de la carte", RNS.LOG_DEBUG)
            return
        now, key = self._clock(), c["public_key"][:12]
        if now - self._discovery_at.get(key, -1e9) >= self.MIN_GAP_S:
            self._discovery_at[key] = now
            self._queue_ctl(("discover", peer))

    def _on_path_response(self, evt) -> None:
        p = evt.payload or {}
        try:
            key = str(p["pubkey_pre"])[:12]
            self._paths[key] = (bytes.fromhex(p.get("out_path", "") or ""), int(p.get("out_path_hash_len", 1)) - 1)
        except (KeyError, ValueError, TypeError):
            return
        self._path_to_card(key)
        self._release()

    def _path_to_card(self, key: str) -> None:
        """Réponse à notre propre demande (moins de 2 min) pour un pair : le chemin est aussi écrit dans la carte, s'il y
        manque ou diffère. Sinon, après une remise en cause (_suspect efface le chemin du firmware), la carte reste en
        inondation : la console n'y voit plus de lien et les messages directs de meshcore-open partent inondés. Par la
        liaison série seulement, aucune émission radio. Un chemin imposé à la main n'est jamais réécrit : on ne touche
        qu'à la réponse d'une demande d'EpiLink."""
        if self._clock() - self._discovery_at.get(key, -1e9) > self.PATH_TO_CARD_S:
            return
        path, mode = self._paths[key]
        for peer in self.node.peers:
            c = self._contact(peer)
            if c is None or c["public_key"][:12] != key:
                continue
            plen = c.get("out_path_len", -1)
            if plen is None or plen < 0 or c.get("out_path", "") != path.hex() or int(c.get("out_path_hash_mode", 0) or 0) != mode:
                self._queue_ctl(("setpath", peer, path, mode))
            return

    def _hold(self, peer, raw: bytes) -> None:
        """Paquet pour un pair dont on attend le chemin : gardé 30 s au plus."""
        self._held.append((self._clock(), peer, raw))
        del self._held[:-self.HELD_MAX]
        self._discover(peer)

    def _defer_announce(self, raw: bytes) -> None:
        """Notre annonce (0 saut : faite par ce nœud ou un programme local, pas relayée) part aux seuls pairs en session.
        Celles qu'émettent rnsd et NomadNet au démarrage précèdent les sessions de 1 à 3 min : gardées pour chaque pair
        sans session, une par destination (la plus récente), et envoyées à l'ouverture de sa session, en direct."""
        h = rns_header(raw)
        if h is None or h[0] != ANNOUNCE or h[2] != 0:
            return
        now, dest = self._clock(), bytes(h[4])
        for peer in self.node.peers:
            if peer.tx_session() is None:
                self._ann_held[(peer.mc_prefix, dest)] = (now, peer, raw)
        while len(self._ann_held) > self.ANN_HELD_MAX:
            del self._ann_held[min(self._ann_held, key=lambda k: self._ann_held[k][0])]

    def _release(self) -> None:
        now, keep = self._clock(), []
        for k, (t, peer, raw) in list(self._ann_held.items()):
            if now - t >= self.ANN_HELD_S:
                del self._ann_held[k]   # trop vieille : l'annonce suivante, ou une demande de chemin, prendra le relais
            elif peer.tx_session() is not None:
                del self._ann_held[k]
                self._data.append((peer, raw))
                self._wake.set()
        for k, (t, peer, msg) in list(self._hs_held.items()):   # poignées de main qui attendaient un chemin
            if now - t >= self.HS_HELD_S:
                del self._hs_held[k]   # pas de chemin : la relance suivante de la poignée de main redemandera
            elif self._route_to(peer) is not None:
                del self._hs_held[k]
                self._queue_ctl(("hs", msg, peer))
        for t, peer, raw in self._held:
            if now - t >= self.HELD_S:
                continue   # trop tard : Reticulum renverra
            if self._route_to(peer) is not None:
                self._data.append((peer, raw))
                self._wake.set()
            else:
                keep.append((t, peer, raw))
        self._held = keep

    # ---- routes Reticulum apprises (le support est partagé : sans elles, tout irait à tout le monde) ----
    def _route_put(self, key: bytes, peer) -> None:
        self._routes[bytes(key)] = peer
        self._routes.move_to_end(bytes(key))
        while len(self._routes) > self.ROUTES_MAX:
            self._routes.popitem(last=False)

    def _learn(self, raw: bytes, peer) -> None:
        """Paquet reçu de `peer` : ce qui doit lui revenir passera par lui seul."""
        h = rns_header(raw)
        if h is None:
            return
        ptype, dtype, hops, tid, dest = h
        if tid is not None:
            self._route_put(tid, peer)            # son identité de transport (annonces qu'il relaie)
        if ptype == ANNOUNCE:
            if hops == 0 or dest not in self._routes:
                self._route_put(dest, peer)       # annonce émise par lui : la destination est chez lui
        elif dtype == DEST_LINK:
            self._route_put(dest, peer)           # un lien a le même identifiant dans les deux sens
        try:
            p = RNS.Packet(None, raw)
            p.unpack()
            self._route_put(p.getTruncatedHash(), peer)    # la preuve de ce paquet lui revient
            if ptype == LINKREQUEST:
                self._route_put(RNS.Link.link_id_from_lr_packet(p), peer)
        except Exception:
            pass

    def _recipients(self, raw: bytes) -> list:
        h = rns_header(raw)
        if h is not None:
            ptype, dtype, _, tid, dest = h
            if ptype != ANNOUNCE and dtype != DEST_PLAIN:
                p = self._routes.get(bytes(tid if tid is not None else dest))
                if p is not None and p.tx_session() is not None:
                    return [p]
        return [p for p in self.node.peers if p.tx_session() is not None]   # annonce, diffusion, inconnu

    # ---- émission ----
    def process_outgoing(self, data) -> None:
        if self.online and self._loop is not None:
            self._loop.call_soon_threadsafe(self._enqueue, bytes(data))
            self.txb += len(data)

    def _enqueue(self, raw: bytes) -> None:
        self._data.append(raw)
        while len(self._data) > self.QUEUE_MAX:
            self._data.popleft()   # Reticulum renverra ce qui compte
        self._wake.set()

    def _queue_ctl(self, *items) -> None:
        self._ctl.extend(items)
        self._wake.set()

    async def _worker(self) -> None:
        while not self.detached:
            await self._wake.wait()
            self._wake.clear()
            await self._drain()

    async def _drain(self) -> None:
        while (self._ctl or self._data) and self._mc is not None:
            try:
                if self._ctl:
                    await self._send_ctl(self._ctl.popleft())
                else:
                    item = self._data.popleft()
                    await (self._send_packet(item[1], only=item[0]) if isinstance(item, tuple) else self._send_packet(item))
            except Exception as e:
                RNS.log(f"{self}: envoi échoué : {e}", RNS.LOG_WARNING)

    def _air(self, n: int) -> float:
        return lora_airtime(n, *self._radio)

    async def _transmit(self, airtime: float, command, what: str) -> None:
        """Attend le duty cycle, envoie, puis attend la fin de l'émission (la carte ne file pas en avance)."""
        while True:
            w = self.duty.wait_s(airtime, self._clock())
            if w <= 0:
                break
            await self._sleep(min(w, 60))
        async with self._lock:
            evt = self._check(await command(), what)
        self.duty.spend(airtime, self._clock())
        await self._sleep(airtime)
        return evt

    async def _send_frame(self, route, frame: bytes) -> None:
        if route[0] == "raw":
            path, mode = route[1], route[3]
            if mode == 0 or not path:   # voisin direct : chemin vide, rien à coder (validé sur l'air)
                send = lambda: self._mc.commands.send_raw_data(frame, path)
            else:
                # l'octet path_len de CMD_SEND_RAW_DATA est codé (firmware : 2 bits de taille d'empreinte - 1, 6 bits
                # de nombre de sauts). La bibliothèque y met len(path), juste seulement pour des empreintes d'un octet.
                cmd = bytes([CMD_SEND_RAW_DATA, mode << 6 | len(path) // (mode + 1)]) + path + frame
                send = lambda: self._mc.commands.send(cmd, [EventType.OK, EventType.ERROR])
            await self._transmit(self._air(2 + len(path) + len(frame)), send, "send_raw_data")
        else:
            await self._send_text(route[1], pq.MARKER + pq.z85_encode(frame))

    async def _send_text(self, contact, text: str, ts: int = None, attempt: int = 0, fut=None) -> None:
        """Message direct, renvoyé tant que la carte destinataire n'en accuse pas réception (TEXT_ATTEMPTS envois au
        plus), comme le font les applications MeshCore : un message perdu dans une collision ne l'est plus pour de bon.
        L'attente de l'accusé ne retient pas la file : le renvoi est remis en file à l'échéance. L'accusé de n'importe
        quel envoi du message compte (une carte occupée accuse parfois après l'échéance, vu sur l'air). Même
        horodatage à chaque essai, le numéro d'essai distingue les envois ; un doublon reçu est écarté par la session."""
        ts = int(time.time()) if ts is None else ts
        fut = asyncio.get_running_loop().create_future() if fut is None else fut
        if fut.done():
            return   # accusé arrivé entre-temps
        evt = await self._transmit(self._air(2 + 4 + pad16(5 + len(text))),
                                   lambda: self._mc.commands.send_msg(contact, text, ts, attempt=attempt), "send_msg")
        code = bytes((evt.payload or {}).get("expected_ack", b"")).hex()
        if not code or code in self._early_acks:
            fut.done() or fut.set_result(True)
            return
        self._acks[code] = fut
        task = asyncio.ensure_future(self._await_ack(contact, text, ts, attempt, fut,
                                                     (evt.payload or {}).get("suggested_timeout", 8000) / 1000))
        self._ack_tasks.add(task)
        task.add_done_callback(self._ack_tasks.discard)

    async def _await_ack(self, contact, text, ts, attempt, fut, timeout) -> None:
        try:
            await asyncio.wait_for(asyncio.shield(fut), timeout)
        except asyncio.TimeoutError:
            if fut.done():
                return
            RNS.log(f"{self}: pas d'accusé de {contact.get('adv_name', '?')} pour un message direct "
                    f"(essai {attempt + 1}/{TEXT_ATTEMPTS})", RNS.LOG_DEBUG)
            if attempt + 1 < TEXT_ATTEMPTS:
                self._queue_ctl(("text", contact, text, ts, attempt + 1, fut))
                return
            await asyncio.sleep(timeout)   # dernier envoi : un accusé tardif est encore attendu un délai de plus
        finally:
            if fut.done() or attempt + 1 >= TEXT_ATTEMPTS:
                for k in [k for k, f in self._acks.items() if f is fut]:
                    del self._acks[k]

    def _on_ack(self, evt) -> None:
        code = (evt.payload or {}).get("code") or getattr(evt, "attributes", {}).get("code")
        fut = self._acks.pop(code, None)
        if fut is None:
            self._early_acks.append(code)   # arrivé avant que l'envoi ait rendu son code
        elif not fut.done():
            fut.set_result(True)

    async def _send_packet(self, raw: bytes, only=None) -> None:
        if only is None:
            self._defer_announce(raw)
        self._mid = (self._mid + 1) & 0xFF
        for peer in [only] if only is not None else self._recipients(raw):
            route = self._route_to(peer)
            if route is None:
                self._hold(peer, raw)
                continue
            chunk = route[2] - FRAME_OVERHEAD
            parts = [raw[i:i + chunk] for i in range(0, len(raw), chunk)]
            if len(parts) > MAX_FRAGS:
                continue
            inners = [bytes([K_PKT, self._mid, i << 4 | len(parts)]) + part for i, part in enumerate(parts)]
            if len(inners) > 1:
                self._remember(peer, self._mid, inners)
            await self._send_inners(peer, route, inners)
            if self._expects_reply(raw, peer):
                w = self._waiting.setdefault(peer.mc_prefix, [self._clock(), 0])
                w[1] += 1

    async def _send_inners(self, peer, route, inners) -> None:
        for inner in inners:
            try:
                frame = self.node.seal(inner, peer)   # nouveau compteur à chaque envoi, renvois compris
            except pq.TunnelDown:
                return   # session perdue entre-temps
            await self._send_frame(route, frame)

    def _remember(self, peer, mid: int, inners: list) -> None:
        now = self._clock()
        self._sent[(peer.mc_prefix, mid)] = (now, peer, inners)
        while self._sent and (len(self._sent) > self.SENT_MAX or now - next(iter(self._sent.values()))[0] > self.REASM_TTL_S):
            self._sent.popitem(last=False)

    async def _send_ctl(self, item) -> None:
        """("hs", msg, pair ou None) : HELLO, INIT ou RESP ; ("conf", pair) : confirmation de session."""
        if item[0] == "right":
            peer = item[1]
            async with self._lock:   # liaison série seulement : aucune émission radio
                fresh = await self._fresh_contact(peer)
                if fresh is None or int(fresh.get("flags", 0) or 0) & self.TELEM_BASE:
                    return
                flags = int(fresh.get("flags", 0) or 0) | self.TELEM_BASE   # les autres drapeaux (favori…) restent
                r = await self._mc.commands.change_contact_flags(fresh, flags)
            if r is not None and r.type != EventType.ERROR:
                c = self._contact(peer)
                if c is not None:
                    c["flags"] = flags
                RNS.log(f"{self}: droit de télémétrie de base rendu à {peer.name()} (sans lui, notre carte ne répond "
                        f"pas à ses demandes de chemin)", RNS.LOG_NOTICE)
            return
        if item[0] == "setpath":
            peer, path, mode = item[1:]
            c = self._contact(peer)
            if c is not None:
                async with self._lock:   # liaison série seulement : aucune émission radio
                    fresh = await self._fresh_contact(peer)   # drapeaux et nom tels que la carte les tient
                    r = None if fresh is None else \
                        await self._mc.commands.change_contact_path(fresh, path.hex(), path_hash_mode=mode)
                if r is not None and r.type != EventType.ERROR:
                    c.update(out_path=path.hex(), out_path_len=len(path) // (mode + 1), out_path_hash_mode=mode)
                    RNS.log(f"{self}: chemin vers {peer.name()} écrit dans la carte ("
                            f"{len(path) // (mode + 1)} saut(s))", RNS.LOG_NOTICE)
            return
        if item[0] == "reset":
            c = self._contact(item[1])
            if c is not None:
                async with self._lock:   # liaison série seulement : aucune émission radio
                    await self._mc.commands.reset_path(c)
            return
        if item[0] == "text":   # renvoi d'un message direct resté sans accusé
            await self._send_text(*item[1:])
            return
        if item[0] == "discover":
            c = self._contact(item[1])
            if c is not None:
                RNS.log(f"{self}: demande de chemin vers {item[1].name()}", RNS.LOG_DEBUG)
                await self._transmit(self._air(2 + 1 + 1 + 2 + 32), lambda: self._mc.commands.send_path_discovery(c),
                                     "send_path_discovery")
            return
        if item[0] in ("conf", "nack", "resend"):
            peer = item[1]
            route = self._route_to(peer)
            if route is None:
                self._discover(peer)   # perdu cette fois ; l'accusé négatif ou Reticulum redemanderont
                return
            if item[0] == "conf":
                await self._send_frame(route, self.node.seal(bytes([pq.K_CONF]), peer))
            elif item[0] == "nack":
                await self._send_frame(route, self.node.seal(bytes([K_NACK, item[2]]) + item[3].to_bytes(2, "big"), peer))
            else:
                await self._send_inners(peer, route, item[2])
            return
        if item[0] == "hnack":   # accusé négatif d'une poignée de main (R1) : petite trame, en direct seulement
            route = self._route_to(item[1])
            if route is None:
                self._discover(item[1])
            else:
                await self._send_frame(route, item[2])
            return
        if item[0] == "hsfrags":   # fragments manquants d'une poignée de main, demandés par le pair (R1)
            route = self._route_to(item[1])
            if route is None:
                self._discover(item[1])   # jamais inondés : le pair redemandera
                return
            await self._send_frags(route, item[2])
            return
        _, msg, peer = item
        route = self._route_to(peer) if peer is not None else None
        if peer is not None and route is None:
            # une poignée de main (INIT 14 messages, RESP 12) ne part jamais sur le canal, que tous les répéteurs du
            # voisinage réémettraient. Elle attend le chemin (petite demande inondée) puis part en direct.
            self._hs_held[peer.mc_prefix] = (self._clock(), peer, msg)
            RNS.log(f"{self}: poignée de main vers {peer.name()} en attente de son chemin", RNS.LOG_DEBUG)
            self._discover(peer)
            return
        budget = TEXT_LIMIT - len(self._own_name) - 2 - CHAN_MARGIN
        frags = pq.fragment(msg, (route[2] if route is not None else (budget - 2) // 5 * 4) - pq.FRAG_HEADER)
        if peer is not None:   # INIT ou RESP : gardés pour renvoyer seulement les fragments perdus (R1)
            self._hs_sent[pq.digest(msg)] = [self._clock(), peer, frags, 0, -1e9]
            while len(self._hs_sent) > 8:
                self._hs_sent.popitem(last=False)
        await self._send_frags(route, frags)

    async def _send_frags(self, route, frags) -> None:
        """Fragments de HELLO ou de poignée de main : vers un pair, par sa route (brut, ou message direct texte), jamais
        sur le canal (une route texte inondait la poignée de main) ; sans destinataire (HELLO) : sur le canal."""
        for i, f in enumerate(frags):
            if route is not None:
                await self._send_frame(route, f)
            else:
                text = pq.MARKER + pq.z85_encode(f)
                await self._transmit(self._air(2 + 1 + 2 + pad16(5 + len(self._own_name) + 2 + len(text))),
                                     lambda t=text: self._mc.commands.send_chan_msg(self.channel_idx, t), "send_chan_msg")
            if i < len(frags) - 1:
                await self._gap()

    async def _gap(self) -> None:
        """Entre deux fragments d'une poignée de main : un paquet de données en attente part à la place de la pause.
        Une poignée de main (14 fragments, plus d'une minute) ne retient plus le trafic vers les pairs déjà en
        session, que Reticulum abandonnerait sinon (lien non établi au bout d'environ 60 s)."""
        if not self._data:
            await self._sleep(self._spacing())
            return
        item = self._data.popleft()
        try:
            await (self._send_packet(item[1], only=item[0]) if isinstance(item, tuple) else self._send_packet(item))
        except Exception as e:
            RNS.log(f"{self}: envoi échoué : {e}", RNS.LOG_WARNING)

    def _spacing(self) -> float:
        # Pause aléatoire autour de pq_fragment_spacing : deux nœuds qui fragmentent au même rythme fixe entrent en
        # collision fragment après fragment (vu sur l'air) ; le hasard les décale.
        return self.spacing_s * random.uniform(0.5, 1.5)

    # ---- HELLO, poignées de main ----
    async def _ticker(self) -> None:
        while not self.detached:
            try:
                if self.online:
                    await self._tick()
            except Exception as e:
                RNS.log(f"{self}: {e}", RNS.LOG_WARNING)
            await asyncio.sleep(1)   # les accusés négatifs se décident à la seconde près

    async def _tick(self) -> None:
        now = self._clock()
        self._check_gaps(now)
        self._check_handshake_gaps(now)
        for peer in self.node.peers:
            w = self._waiting.get(peer.mc_prefix)
            if w and w[1] >= 2 and now - w[0] > self._stale_s(peer):
                self._suspect(peer, f"aucune réponse à {w[1]} paquets en {now - w[0]:.0f} s")
        self._release()
        if self._contacts_due and now - self._contacts_at > 10:
            self._contacts_due, self._contacts_at = False, now
            async with self._lock:
                await self._mc.commands.get_contacts()
        for peer in self.node.peers:
            if now - self._right_at.get(peer.mc_prefix, -1e9) >= self.RIGHT_EVERY_S:
                self._check_right(peer)
        node = self.node
        if any(p.current is None for p in node.peers) and now >= self._next_hello and self._hello_msg:
            self._next_hello, self._last_hello = now + self._hello_iv, now
            self._hello_iv = min(self._hello_iv * 2, self.HELLO_MAX_S)   # pair absent → HELLO de plus en plus rares
            self._queue_ctl(("hs", self._hello_msg, None))
        for peer in node.peers:   # une poignée de main par passage : la radio est lente
            if now >= peer.next_hs and node.needs_handshake(peer, self.rekey_s):
                peer.backoff = min((peer.backoff or self.retry_s / 2) * 2, self.MAX_BACKOFF_S)
                peer.last_hs, peer.next_hs = now, now + peer.backoff
                RNS.log(f"{self}: poignée de main vers {peer.name()}", RNS.LOG_NOTICE)
                self._queue_ctl(("hs", node.start_handshake(peer), peer))
                return

    HS_NACK_MAX, HS_NACK_GAP_S, HS_RESEND_GAP_S, HS_SENT_TTL_S = 3, 60.0, 30.0, 1800.0

    def _hs_sender(self, parts: dict, total: int = 0):
        """Pair qui nous envoie ce message de poignée de main, d'après son premier fragment : la clé de l'initiateur
        dans un INIT, l'identifiant de notre poignée de main dans un RESP. HELLO : None.
        Premier fragment perdu : un RESP se reconnaît à sa taille (morceaux pleins × total), et ne peut venir que du
        seul pair dont on attend un RESP ; sinon None (RESP jamais complété, INIT renvoyé en entier)."""
        first = parts.get(0, b"")
        if first[:1] == bytes([pq.T_INIT]) and len(first) >= 49:
            return next((p for p in self.node.peers if p.x == first[17:49]), None)
        if first[:1] == bytes([pq.T_RESP]) and len(first) >= 5:
            return next((p for p in self.node.peers if p.pending and p.pending[0] == first[1:5]), None)
        chunk = next((len(v) for i, v in parts.items() if i < total - 1), 0)   # un morceau plein (pas le dernier)
        if 0 in parts or not chunk or -(-pq.RESP_LEN // chunk) != total or -(-pq.INIT_LEN // chunk) == total:
            return None
        waiting = [p for p in self.node.peers if p.pending]
        return waiting[0] if len(waiting) == 1 else None

    def _check_handshake_gaps(self, now: float) -> None:
        """Audit R1 : INIT ou RESP incomplet depuis un moment → accusé négatif listant les fragments manquants, au lieu
        d'attendre que le pair renvoie tout. Au plus 3 par message, espacés d'une minute."""
        quiet = 3 * self.spacing_s * 1.5 + 2 * self._air(RAW_TX_LIMIT) + 5
        for dig, total, parts, missing in list(self._reasm.incomplete(now, quiet)):
            peer = self._hs_sender(parts, total)
            if peer is None or not missing:
                continue
            n, last = self._hnack_at.get(dig, (0, -1e9))
            if n >= self.HS_NACK_MAX or now - last < self.HS_NACK_GAP_S:
                continue
            self._hnack_at[dig] = (n + 1, now)
            RNS.log(f"{self}: poignée de main de {peer.name()} incomplète ({total - bin(missing).count('1')}/{total}) : "
                    f"demande des fragments manquants", RNS.LOG_DEBUG)
            self._queue_ctl(("hnack", peer, pq.make_hnack(dig, total, missing)))
        if len(self._hnack_at) > 64:
            self._hnack_at.clear()

    def _on_hnack(self, frame: bytes) -> None:
        """Accusé négatif d'un pair pour une de nos poignées de main : renvoyer seulement ces fragments. Non authentifié
        (pas encore de session) : limité à 3 renvois par message, espacés de 30 s."""
        try:
            dig, total, missing = pq.parse_hnack(frame)
        except ValueError:
            return
        e, now = self._hs_sent.get(dig), self._clock()
        if e is None or len(e[2]) != total or now - e[0] > self.HS_SENT_TTL_S:
            return
        if e[3] >= self.HS_NACK_MAX or now - e[4] < self.HS_RESEND_GAP_S:
            return
        frags = [f for i, f in enumerate(e[2]) if missing >> i & 1]
        if frags:
            e[3], e[4] = e[3] + 1, now
            self._queue_ctl(("hsfrags", e[1], frags))

    def _control(self, msg: bytes) -> None:
        node = self.node
        try:
            if msg[0] == pq.T_HELLO:
                peer, new, restarted = node.on_hello(msg)
                if peer is None:
                    self._note_candidate(msg)   # pas un nœud autorisé, ou signature/empreinte non conforme
                    return
                if new or restarted:
                    self._hello_iv = self.hello_s   # un nœud apparaît, retour à l'intervalle de base
                    RNS.log(f"{self}: {'nœud' if new else 'redémarrage de'} {peer.name()} (empreinte "
                            f"{pq.fingerprint(peer.x)}, {'nous initions' if node.initiator_for(peer) else 'il initie'})",
                            RNS.LOG_NOTICE)
                # Seulement pour un pair nouveau ou redémarré : sans session, deux nœuds s'échangent un HELLO par minute,
                # qui ramènerait sinon chaque renvoi à MIN_GAP_S et annulerait le délai croissant (vu sur l'air).
                if node.initiator_for(peer) and (new or restarted):
                    peer.next_hs = min(peer.next_hs, peer.last_hs + self.MIN_GAP_S)
                if new or restarted or peer.current is None:
                    self._check_right(peer)   # il cherche à nous joindre : sans ce droit, notre carte ne lui répond pas
                if self._route_to(peer) is None:
                    self._discover(peer)   # on aura besoin de son chemin
                if peer.current is None or restarted:
                    self._hello_back(peer)
            elif msg[0] == pq.T_INIT:
                res = node.handle_init(msg)
                if res is not None:
                    peer, resp = res
                    RNS.log(f"{self}: session établie avec {peer.name()} (répondeur)", RNS.LOG_NOTICE)
                    self._hello_iv = self.hello_s
                    self._queue_ctl(("hs", resp, peer))
            elif msg[0] == pq.T_RESP:
                peer = node.handle_resp(msg)
                if peer is not None:
                    peer.backoff, peer.next_hs = None, self._clock() + self.rekey_s
                    RNS.log(f"{self}: session établie avec {peer.name()} (initiateur)", RNS.LOG_NOTICE)
                    self._hello_iv = self.hello_s
                    self._queue_ctl(("conf", peer))   # confirme la session chez le répondeur
        except ValueError as e:
            RNS.log(f"{self}: message rejeté : {e}", RNS.LOG_WARNING)
            if msg[0] == pq.T_INIT:
                self._hello_back()   # il ne nous connaît peut-être pas encore

    def _hello_back(self, peer=None) -> None:
        """Notre HELLO en réponse : au plus un par minute et par pair (un INIT d'inconnu compte pour un pair)."""
        now = self._clock()
        last = peer.last_hello if peer is not None else self._last_hello
        if self._hello_msg and now - last > self.MIN_GAP_S:
            if peer is not None:
                peer.last_hello = now
            else:
                self._last_hello = now
            self._queue_ctl(("hs", self._hello_msg, None))

    # ---- réception ----
    def _on_raw(self, evt) -> None:
        try:
            self._on_frame(bytes.fromhex((evt.payload or {}).get("payload", "")))
        except ValueError:
            pass

    def _on_contact_msg(self, evt) -> None:
        frame = self._unz85((evt.payload or {}).get("text", ""))
        if frame:
            self._on_frame(frame)

    def _on_channel_msg(self, evt) -> None:
        _, sep, rest = (evt.payload or {}).get("text", "").partition(": ")   # le firmware préfixe « nom: »
        frame = self._unz85(rest) if sep else None
        if frame:
            self._on_frame(frame)

    @staticmethod
    def _unz85(text: str):
        if not text.startswith(pq.MARKER):
            return None   # autre trafic (messages humains, autre application) : ignoré
        try:
            return pq.z85_decode(text[1:])
        except ValueError:
            return None

    def _on_frame(self, frame: bytes) -> None:
        if frame[:1] == bytes([pq.T_HNACK]):
            self._on_hnack(frame)
            return
        if frame[:1] == bytes([pq.T_FRAG]):
            msg = self._reasm.add(frame, now=self._clock())   # même horloge que les accusés négatifs (R1)
            if msg:
                self._control(msg)
            return
        try:
            inner, peer = self.node.open(frame)
        except Exception:
            return   # pour une autre paire, rejouée ou modifiée
        self._waiting.pop(peer.mc_prefix, None)   # il nous entend et nous l'entendons : le chemin fonctionne
        if self.clear_path:
            self._record_clear(frame, inner, peer)
        if inner[:1] == bytes([K_NACK]) and len(inner) == 4:
            self._on_nack(peer, inner[1], int.from_bytes(inner[2:4], "big"))
            return
        if inner[:1] != bytes([K_PKT]) or len(inner) <= PKT_HDR:
            return   # confirmation de session : open() l'a déjà prise en compte
        idx, total = inner[2] >> 4, inner[2] & 0x0F
        if not total or idx >= total:
            return
        now = self._clock()
        self._rx = {k: v for k, v in self._rx.items() if now - v[1] < self.REASM_TTL_S}
        self._done = {k: t for k, t in self._done.items() if now - t < self.REASM_TTL_S}
        key = (peer.mc_prefix, inner[1])
        if key in self._done:
            return   # renvoi arrivé après coup : le paquet est déjà passé
        e = self._rx.setdefault(key, [now, now, total, {}, 0])
        if e[2] != total:
            e = self._rx[key] = [now, now, total, {}, 0]   # numéro réutilisé : nouveau paquet
        e[1] = now
        e[3][idx] = inner[PKT_HDR:]
        if len(e[3]) < total:
            return
        del self._rx[key]
        self._done[key] = now
        parts = e[3]
        raw = b"".join(parts[i] for i in range(total))
        self._learn(raw, peer)
        self.rxb += len(raw)
        self.owner.inbound(raw, self)


    def _record_clear(self, frame: bytes, inner: bytes, peer) -> None:
        """Clé : 16 premiers octets du SHA-256 de la trame (la supervision la recalcule sur la trame entendue)."""
        try:
            os.makedirs(os.path.dirname(self.clear_path) or ".", mode=0o700, exist_ok=True)
            db = sqlite3.connect(self.clear_path, timeout=2)
            try:
                os.chmod(self.clear_path, 0o600)
                db.execute("CREATE TABLE IF NOT EXISTS clear (digest BLOB PRIMARY KEY, ts REAL, peer TEXT, inner BLOB)")
                now = time.time()
                db.execute("INSERT OR REPLACE INTO clear VALUES (?, ?, ?, ?)",
                           (hashlib.sha256(frame).digest()[:16], now, peer.name(), inner))
                if now - self._clear_purge > 3600:
                    db.execute("DELETE FROM clear WHERE ts < ?", (now - self.clear_days * 86400,))
                    self._clear_purge = now
                db.commit()
            finally:
                db.close()
        except Exception as e:   # le désassembleur ne doit jamais gêner la réception
            RNS.log(f"{self}: clair non enregistré ({e})", RNS.LOG_WARNING)

    # ---- accusés négatifs ----
    def _gap_s(self, peer, total: int) -> float:
        """Silence au-delà duquel un fragment est tenu pour perdu : le temps d'émettre tout le paquet, relayé à chaque
        saut, avec de la marge."""
        r = self._route_to(peer)
        hops = len(r[1]) // (r[3] + 1) if r is not None and r[0] == "raw" else 2
        return 2.0 + 1.5 * total * self._air(RAW_TX_LIMIT) * (1 + hops)

    def _stale_s(self, peer) -> float:
        """Silence au-delà duquel le chemin est suspect : 3 min, plus sur un long chemin (une réponse de Reticulum y met
        plus de temps : chaque saut réémet chaque fragment)."""
        return max(self.STALE_S, 3 * self._gap_s(peer, 4))

    def _check_gaps(self, now: float) -> None:
        self._rx = {k: v for k, v in self._rx.items() if now - v[1] < self.REASM_TTL_S}
        for (prefix, mid), e in list(self._rx.items()):
            peer = next((p for p in self.node.peers if p.mc_prefix == prefix), None)
            if peer is None or now - e[1] < self._gap_s(peer, e[2]):
                continue
            if e[4] >= NACK_ROUNDS:
                if e[4] == NACK_ROUNDS:   # abandon : l'entrée expire, Reticulum renverra le paquet
                    e[4] += 1
                    self._suspect(peer, "accusés négatifs restés sans effet")
                continue
            missing = sum(1 << i for i in range(e[2]) if i not in e[3])
            e[1], e[4] = now, e[4] + 1
            self._queue_ctl(("nack", peer, mid, missing))

    def _on_nack(self, peer, mid: int, missing: int) -> None:
        sent = self._sent.get((peer.mc_prefix, mid))
        if sent is None:
            return   # trop ancien : Reticulum s'en chargera
        inners = [f for i, f in enumerate(sent[2]) if missing >> i & 1]
        if inners:
            self._queue_ctl(("resend", peer, inners))


    # ---- chemins devenus faux (répéteur déplacé ou éteint) ----
    def _expects_reply(self, raw: bytes, peer) -> bool:
        """Paquet unicast qui appelle une réponse de Reticulum : données (preuve, lien) ou demande de lien."""
        h = rns_header(raw)
        if h is None or h[0] not in (0, LINKREQUEST) or h[1] == DEST_PLAIN:
            return False
        return self._routes.get(bytes(h[3] if h[3] is not None else h[4])) is peer

    def _suspect(self, peer, why: str) -> None:
        """Oublie le chemin du pair (chez nous et dans le firmware), puis le redemande. Sans émission tant que tout va
        bien : seuls le silence du pair ou des accusés négatifs sans effet y mènent."""
        self._waiting.pop(peer.mc_prefix, None)
        now = self._clock()
        if now - self._suspected.get(peer.mc_prefix, -1e9) < self.SUSPECT_GAP_S:
            return
        self._suspected[peer.mc_prefix] = now
        c = self._contact(peer)
        if c is None:
            return
        RNS.log(f"{self}: chemin vers {peer.name()} remis en cause ({why}) : nouvelle demande", RNS.LOG_NOTICE)
        self._paths.pop(c["public_key"][:12], None)
        c["out_path_len"], c["out_path"] = -1, ""
        self._discovery_at.pop(c["public_key"][:12], None)   # la demande part tout de suite
        self._queue_ctl(("reset", peer))
        self._discover(peer)


interface_class = EpiLinkInterface
