#!/usr/bin/env python3
"""Gérer pq_peers (cartes autorisées par EpiLink) sans recopier de clés à la main.

    epilink_peers.py                     liste : notre carte, les cartes autorisées, les candidates
    epilink_peers.py list --contacts     ajoute les contacts companion de la carte
    epilink_peers.py add NOM|CLÉ …       autorise une carte (nom de contact, ou début de sa clé publique)
    epilink_peers.py remove NOM|CLÉ …    retire une carte

Options : --config FICHIER (défaut ~/.reticulum/config ; pi/reticulum.config pour préparer le Pi depuis un PC),
--cache state.db de coresplitter (contacts et notre carte), --candidates FICHIER (défaut : pq_key + .candidates).

Candidates : les cartes qui font tourner EpiLink (HELLO signé par la carte) sans être dans pq_peers, relevées par
EpiLinkInterface. Rien n'est jamais autorisé tout seul : seul `add` modifie pq_peers. Comparer de vive voix
l'empreinte affichée avec celle que le propriétaire de la carte lit dans son propre `epilink_peers.py`.
Redémarrer rnsd ensuite.
"""
import argparse
import json
import os
import sqlite3
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
COMPANION = 1   # contact_type d'un companion MeshCore (les répéteurs ne font pas tourner Reticulum)


def load_config(path):
    try:
        from RNS.vendor.configobj import ConfigObj
    except ImportError:
        sys.exit("RNS introuvable : lancer avec le Python de Reticulum (~/.local/share/reticore/venv/bin/python)")
    if not os.path.exists(path):
        sys.exit(f"{path} introuvable")
    c = ConfigObj(path, encoding="utf-8")
    blocks = [s for s in c.get("interfaces", {}).values()
              if isinstance(s, dict) and str(s.get("type", "")).strip() == "EpiLinkInterface"]
    if not blocks:
        sys.exit(f"{path} : aucun bloc EpiLinkInterface (lancer reticore une fois, ou voir epilink/README.md)")
    return c, blocks[0]


def peers_of(block):
    v = block.get("pq_peers", "")
    items = v if isinstance(v, (list, tuple)) else str(v).split(",")
    return [i.strip().lower() for i in items if i.strip()]


def read_cache(path):
    """→ (notre carte (nom, clé hex) ou None, {clé hex: (nom, type)}) d'après le cache de coresplitter."""
    if not path or not os.path.exists(path):
        return None, {}
    db = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
    try:
        contacts = {k.hex(): (n, t) for k, n, t in db.execute("SELECT public_key, name, contact_type FROM contacts")}
        row = db.execute("SELECT value FROM kv_store WHERE key = 'self_info_raw'").fetchone()
    finally:
        db.close()
    me = None
    if row and len(row[0]) > 58:   # SELF_INFO : clé en 4..36, nom à partir de 58
        me = (row[0][58:].split(b"\0")[0].decode(errors="replace"), row[0][4:36].hex())
    return me, contacts


def read_json(path):
    try:
        with open(path) as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


def own_fingerprint(block):
    try:
        sys.path[:0] = [HERE, os.path.join(HERE, "..", "pqtunnel")]
        import pqtunnel
        return pqtunnel.fingerprint(pqtunnel.Keys.load(os.path.expanduser(str(block["pq_key"]))).pub())
    except Exception:
        return None


def resolve(token, contacts, candidates):
    """Nom de contact (morceau, sans casse) ou début de clé (≥ 16 hex) → clé complète si connue, sinon le préfixe."""
    t = token.strip().lower()
    known = set(contacts) | set(candidates)
    if len(t) >= 16 and all(c in "0123456789abcdef" for c in t):
        full = [k for k in known if k.startswith(t)]
        return full[0] if len(full) == 1 else t
    hits = [k for k in known if t in (contacts.get(k, ("",))[0] or "").lower()]
    if len(hits) > 1:   # plusieurs noms : préférer ceux qui font tourner EpiLink, puis les companions
        hits = [k for k in hits if k in candidates] or [k for k in hits if contacts.get(k, (None, 0))[1] == COMPANION] or hits
    if len(hits) != 1:
        names = ", ".join(sorted(f"{contacts.get(k, ('?',))[0]} ({k[:16]})" for k in hits)) or "aucun"
        sys.exit(f"« {token} » : {'plusieurs cartes' if hits else 'aucune carte'} ({names}) ; préciser le nom ou donner le début de la clé")
    return hits[0]


def label(key, contacts):
    return contacts.get(key, ("(pas dans les contacts)",))[0] if len(key) == 64 else \
        next((n for k, (n, _) in contacts.items() if k.startswith(key)), "(pas dans les contacts)")


def ago(ts):
    s = int(time.time() - ts)
    return f"{s // 86400} j" if s >= 86400 else f"{s // 3600} h" if s >= 3600 else f"{s // 60} min"


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("action", nargs="?", default="list", choices=["list", "add", "remove"])
    ap.add_argument("cards", nargs="*")
    ap.add_argument("--config", default=os.path.expanduser("~/.reticulum/config"))
    ap.add_argument("--cache", default=os.path.expanduser("~/.local/share/coresplitter/state.db"))
    ap.add_argument("--candidates")
    ap.add_argument("--contacts", action="store_true")
    a = ap.parse_args(argv)

    c, block = load_config(a.config)
    cand_path = a.candidates or os.path.expanduser(str(block.get("pq_key", ""))) + ".candidates"
    if not a.candidates and not os.path.exists(cand_path):   # config du Pi préparée depuis un PC : nos candidates
        cand_path = os.path.expanduser("~/.reticulum/pqtunnel.key.candidates")
    candidates = read_json(cand_path)
    me, contacts = read_cache(a.cache)
    # Config de ce nœud (sa clé est ici) : notre carte n'y a pas sa place. Config d'un autre nœud (pi/reticulum.config
    # préparée depuis un PC) : notre carte est l'un de ses pairs.
    local = os.path.exists(os.path.expanduser(str(block.get("pq_key", ""))))
    peers = peers_of(block)

    if a.action == "list":
        if me:
            print(f"Notre carte : {me[0]}  {me[1]}   ← à donner aux autres pour leur pq_peers")
        fp = own_fingerprint(block)
        if fp:
            print(f"Notre empreinte post-quantique : {fp}   ← à lire aux autres pour qu'ils vérifient")
        print(f"\nAutorisées ({a.config}, pq_peers) :" if peers else f"\nAucune carte autorisée dans {a.config}.")
        for p in peers:
            k = p.split(":")[0]
            print(f"  {k[:16]}  {label(k, contacts)}")
        waiting = {k: v for k, v in candidates.items() if not any(k.startswith(p.split(":")[0]) for p in peers)}
        if waiting:
            print("\nCandidates : font tourner EpiLink, pas encore autorisées :")
            for k, v in sorted(waiting.items(), key=lambda kv: -kv[1].get("last", 0)):
                print(f"  {k[:16]}  {label(k, contacts):30}  empreinte {v.get('fp')}  vue il y a {ago(v.get('last', 0))}")
            print("\nPour en autoriser une : add NOM (ou le début de la clé), après avoir vérifié l'empreinte de vive voix.")
        if a.contacts:
            others = [(k, n) for k, (n, t) in contacts.items() if t == COMPANION and not any(k.startswith(p.split(":")[0]) for p in peers)]
            print("\nContacts companion de la carte :" if others else "\nAucun autre contact companion.")
            for k, n in sorted(others, key=lambda x: x[1].lower()):
                print(f"  {k[:16]}  {n}{'   (fait tourner EpiLink)' if k in candidates else ''}")
        return 0

    if not a.cards:
        sys.exit(f"{a.action} : donner au moins un nom de contact ou un début de clé")
    changed = False
    for token in a.cards:
        if a.action == "add":
            k = resolve(token, {**contacts, **({me[1]: (me[0], COMPANION)} if me else {})}, candidates)
            if me and k == me[1] and local:
                sys.exit(f"« {token} » est notre propre carte")
            if any(k.startswith(p.split(":")[0]) or p.split(":")[0].startswith(k) for p in peers):
                print(f"déjà autorisée : {k[:16]}  {label(k, contacts)}")
                continue
            peers.append(k)
            changed = True
            fp = candidates.get(k, {}).get("fp")
            print(f"autorisée : {k[:16]}  {label(k, contacts)}" +
                  (f"  — empreinte {fp} : la faire confirmer par son propriétaire" if fp else
                   "  — pas encore vue faire tourner EpiLink : vérifier la clé auprès de son propriétaire"))
        else:
            t = token.strip().lower()
            gone = [p for p in peers if p.startswith(t) or (len(t) < 16 and t in label(p.split(":")[0], contacts).lower())]
            if len(gone) != 1:
                sys.exit(f"« {token} » : {len(gone)} cartes autorisées correspondent ; préciser le nom ou donner le début de la clé")
            peers.remove(gone[0])
            changed = True
            print(f"retirée : {gone[0][:16]}  {label(gone[0].split(':')[0], contacts)}")
    if changed:
        block["pq_peers"] = peers if len(peers) > 1 else (peers[0] if peers else "")
        c.write()
        print(f"\n{a.config} mis à jour ({len(peers)} carte(s) autorisée(s)). Redémarrer rnsd pour l'appliquer.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
