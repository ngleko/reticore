#!/usr/bin/env bash
# Copies EpiLink (the Reticulum interface Reticore installs) and epidissect (the frame dissector)
# from a checkout of the EpiMesh repository, branch epilink, into epilink/, pqtunnel/ and
# epidissect/, and records the source commit in epilink/SOURCE. epidissect shares its decoder and
# panel with EpiMesh's supervision (pc/supervision/dissect.py, live.py, web/): they are copied next
# to it, which is how epidissect finds them once installed.
# Usage: tools/sync-epilink.sh /path/to/EpiMesh
set -euo pipefail
SRC="${1:?usage: tools/sync-epilink.sh /path/to/EpiMesh}"
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
[ -f "$SRC/epilink/EpiLinkInterface.py" ] && [ -f "$SRC/pqtunnel/pqtunnel.py" ] || { echo "$SRC: not an EpiMesh checkout" >&2; exit 1; }
[ -f "$SRC/epidissect/epidissect.py" ] && [ -f "$SRC/pc/supervision/dissect.py" ] || { echo "$SRC: no epidissect (EpiMesh 184d626 or later)" >&2; exit 1; }
[ -z "$(git -C "$SRC" status --porcelain -- epilink pqtunnel epidissect pc/supervision)" ] || { echo "$SRC has uncommitted changes in epilink/, pqtunnel/, epidissect/ or pc/supervision/" >&2; exit 1; }
mkdir -p "$ROOT/epilink" "$ROOT/pqtunnel" "$ROOT/epidissect/web"
for f in EpiLinkInterface.py epilink_peers.py test_epilink.py test_peers.py README.md; do install -m 644 "$SRC/epilink/$f" "$ROOT/epilink/$f"; done
for f in pqtunnel.py test_pqtunnel.py; do install -m 644 "$SRC/pqtunnel/$f" "$ROOT/pqtunnel/$f"; done
for f in epidissect.py test_epidissect.py README.md; do install -m 644 "$SRC/epidissect/$f" "$ROOT/epidissect/$f"; done
for f in dissect.py live.py; do install -m 644 "$SRC/pc/supervision/$f" "$ROOT/epidissect/$f"; done
for f in index.html epidissect.js epidissect.css; do install -m 644 "$SRC/epidissect/web/$f" "$ROOT/epidissect/web/$f"; done
for f in dissector.js style.css theme.js; do install -m 644 "$SRC/pc/supervision/web/$f" "$ROOT/epidissect/web/$f"; done
commit="$(git -C "$SRC" rev-parse HEAD)"; tag="$(git -C "$SRC" describe --tags --exact-match 2>/dev/null || true)"
printf 'EpiMesh %s%s (branch epilink), synced %s\n' "${commit:0:7}" "${tag:+ ($tag)}" "$(date +%F)" > "$ROOT/epilink/SOURCE"
cat "$ROOT/epilink/SOURCE"
