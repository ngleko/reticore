#!/usr/bin/env bash
# Copies EpiLink (the Reticulum interface Reticore installs) from a checkout of the EpiMesh
# repository, branch epilink, into epilink/ and pqtunnel/, and records the source commit in
# epilink/SOURCE. Usage: tools/sync-epilink.sh /path/to/EpiMesh
set -euo pipefail
SRC="${1:?usage: tools/sync-epilink.sh /path/to/EpiMesh}"
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
[ -f "$SRC/epilink/EpiLinkInterface.py" ] && [ -f "$SRC/pqtunnel/pqtunnel.py" ] || { echo "$SRC: not an EpiMesh checkout" >&2; exit 1; }
[ -z "$(git -C "$SRC" status --porcelain -- epilink pqtunnel)" ] || { echo "$SRC has uncommitted changes in epilink/ or pqtunnel/" >&2; exit 1; }
mkdir -p "$ROOT/epilink" "$ROOT/pqtunnel"
for f in EpiLinkInterface.py epilink_peers.py test_epilink.py test_peers.py README.md; do install -m 644 "$SRC/epilink/$f" "$ROOT/epilink/$f"; done
for f in pqtunnel.py test_pqtunnel.py; do install -m 644 "$SRC/pqtunnel/$f" "$ROOT/pqtunnel/$f"; done
commit="$(git -C "$SRC" rev-parse HEAD)"; tag="$(git -C "$SRC" describe --tags --exact-match 2>/dev/null || true)"
printf 'EpiMesh %s%s (branch epilink), synced %s\n' "${commit:0:7}" "${tag:+ ($tag)}" "$(date +%F)" > "$ROOT/epilink/SOURCE"
cat "$ROOT/epilink/SOURCE"
