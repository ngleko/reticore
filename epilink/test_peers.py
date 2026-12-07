"""Tests de epilink_peers.py : config, cache coresplitter et candidates factices. Python de Reticulum (ConfigObj)."""
import contextlib
import io
import json
import os
import sqlite3
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import epilink_peers as ep

PI, BOB, ROGUE, ME, RPT = ("aa" * 32), ("bb" * 32), ("cc" * 32), ("dd" * 32), ("ee" * 32)


def run(*args):
    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        code = ep.main(list(args))
    return code, out.getvalue()


def fails(*args):
    try:
        run(*args)
    except SystemExit as e:
        return str(e)
    raise AssertionError(f"aurait dû échouer : {args}")


with tempfile.TemporaryDirectory() as d:
    cfg, cache, cand = (os.path.join(d, n) for n in ("config", "state.db", "cand.json"))
    with open(cfg, "w") as f:
        f.write("[interfaces]\n  # bloc radio\n  [[EpiMesh LoRa]]\n    type = EpiLinkInterface\n"
                f"    pq_key = {d}/pqtunnel.key\n    pq_peers = \"\"\n")
    db = sqlite3.connect(cache)
    db.executescript("CREATE TABLE kv_store (key TEXT PRIMARY KEY, value BLOB NOT NULL);"
                     "CREATE TABLE contacts (public_key BLOB PRIMARY KEY, name TEXT NOT NULL, contact_type INTEGER NOT NULL);")
    db.executemany("INSERT INTO contacts VALUES (?, ?, ?)", [(bytes.fromhex(PI), "FR35-C4-EPITA-PI", 1),
                   (bytes.fromhex(BOB), "FR35-C2-EPITA-MESH", 1), (bytes.fromhex(ROGUE), "FR35-C9-EPITA-MESH", 1),
                   (bytes.fromhex(RPT), "FR35-EPITA-RPT", 2)])
    db.execute("INSERT INTO kv_store VALUES ('self_info_raw', ?)", (bytes(4) + bytes.fromhex(ME) + bytes(22) + b"FR35-C1-EPITA-MESH\0",))
    db.commit(); db.close()
    with open(cand, "w") as f:
        json.dump({BOB: {"fp": "1234-5678", "first": 0, "last": 0}}, f)
    opts = ("--config", cfg, "--cache", cache, "--candidates", cand)

    _, out = run("list", *opts)
    assert ME in out and "Aucune carte autorisée" in out and "FR35-C2-EPITA-MESH" in out and "1234-5678" in out
    _, out = run("add", "c2-epita", "c4", *opts)                     # par morceau de nom, sans casse
    assert "1234-5678" in out and "pas encore vue" in out
    c, block = ep.load_config(cfg)
    assert ep.peers_of(block) == [BOB, PI], "clés complètes enregistrées"
    with open(cfg) as f:
        assert "# bloc radio" in f.read(), "commentaires gardés"
    _, out = run("add", PI[:16], *opts)
    assert "déjà autorisée" in out
    assert "aucune carte" in fails("add", "EPITA-MESH-inconnu", *opts)
    open(os.path.join(d, "pqtunnel.key"), "w").close()               # config de ce nœud : sa clé est là
    assert "propre carte" in fails("add", "C1-EPITA", *opts)
    _, out = run("add", "epita-mesh", *opts)    # C1 (nous), C2 (déjà là), C9 : EpiLink vu chez C2 seulement → C2
    assert "déjà autorisée" in out
    _, out = run("remove", "c4", *opts)
    assert ep.peers_of(ep.load_config(cfg)[1]) == [BOB]
    _, out = run("list", "--contacts", *opts)
    assert "FR35-C9-EPITA-MESH" in out and "FR35-EPITA-RPT" not in out, "contacts companion seulement"
    _, out = run("add", "ab" * 8, *opts)                              # clé inconnue : préfixe gardé tel quel
    assert ep.peers_of(ep.load_config(cfg)[1]) == [BOB, "ab" * 8]
    os.remove(os.path.join(d, "pqtunnel.key"))                        # config d'un autre nœud (le Pi) : notre carte y va
    _, out = run("add", "C1-EPITA", *opts)
    assert ME in ep.peers_of(ep.load_config(cfg)[1])
print("epilink_peers : liste, ajout par nom ou par clé, doublons, notre carte refusée, retrait : OK")
