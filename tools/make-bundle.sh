#!/usr/bin/env bash
# Builds dist/reticore-<version>.zip from the working tree (EpiLink included: epilink/, pqtunnel/; epidissect/),
# so the bundle can be shared as one file and installed offline (packages apart).
# Usage: tools/make-bundle.sh
set -euo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
VERSION="$(sed -n 's/^RETICORE_VERSION="\(.*\)"/\1/p' "$ROOT/install.sh")"
NAME="reticore-$VERSION"
WORK="$(mktemp -d)"; trap 'rm -rf "$WORK"' EXIT
D="$WORK/$NAME"
mkdir -p "$D" "$ROOT/dist"

cp -r "$ROOT/install.sh" "$ROOT/reticore" "$ROOT/requirements.txt" "$ROOT/requirements-observer.txt" "$ROOT/README.md" \
      "$ROOT/LICENSE" "$ROOT/CHANGELOG.md" "$ROOT/config" "$ROOT/docs" "$D/"
[ -d "$ROOT/patches" ] && cp -r "$ROOT/patches" "$D/"   # LXMF client fix applied by install.sh (0.4.2)
cp -r "$ROOT/epilink" "$ROOT/pqtunnel" "$ROOT/epidissect" "$D/"            # EpiLink, installed by install.sh (0.5.0)
find "$D" -name __pycache__ -prune -exec rm -rf {} +
chmod 755 "$D/install.sh" "$D/reticore"
( cd "$D" && find . -type f ! -name SHA256SUMS -print0 | sort -z | xargs -0 sha256sum > SHA256SUMS )
rm -f "$ROOT/dist/$NAME.zip"
( cd "$WORK" && zip -qr "$ROOT/dist/$NAME.zip" "$NAME" )
echo "dist/$NAME.zip"
( cd "$ROOT/dist" && sha256sum "$NAME.zip" | tee "$NAME.zip.sha256" )
