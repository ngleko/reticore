#!/usr/bin/env bash
# Runs the test suites shipped with Reticore (EpiLink, peers, pqtunnel, epidissect) with Reticore's
# Python. Usage: tools/run-tests.sh [PYTHON]   (default: ~/.local/share/reticore/venv/bin/python3)
# EpiLink's record_clear test reads its decoder from epidissect/ (in EpiMesh: pc/supervision/).
# epidissect's test_mode_dissect is left out: it checks EpiMesh's own copy of reticore, absent here
# ('dissect' is built into this reticore).
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
PY="${1:-${XDG_DATA_HOME:-$HOME/.local/share}/reticore/venv/bin/python3}"
[ -x "$PY" ] || { echo "$PY not found: install Reticore first, or give a Python with RNS and meshcore" >&2; exit 1; }
echo "== EpiLink";   ( cd "$ROOT/epilink" && PYTHONPATH="$ROOT/epidissect" "$PY" test_epilink.py | tail -1 )
echo "== peers";     ( cd "$ROOT/epilink" && "$PY" test_peers.py | tail -1 )
echo "== pqtunnel";  ( cd "$ROOT/pqtunnel" && "$PY" test_pqtunnel.py | tail -1 )
echo "== epidissect"
( cd "$ROOT/epidissect" && "$PY" -B -m unittest -k decode -k enregistrement -k api -k pages -k autre_hote test_epidissect )
echo "all suites passed"
