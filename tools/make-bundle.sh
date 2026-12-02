#!/usr/bin/env bash
# Builds dist/reticore-<version>.zip: the repository files plus the Smart MeshCore Interface
# (downloaded at its pinned commit and SHA256-checked), so the bundle can be shared as one file.
# Usage: tools/make-bundle.sh
set -euo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
VERSION="$(sed -n 's/^RETICORE_VERSION="\(.*\)"/\1/p' "$ROOT/install.sh")"
SMCI_URL="$(sed -n 's/^SMCI_URL="\(.*\)"/\1/p' "$ROOT/install.sh")"
SMCI_COMMIT="$(sed -n 's/^SMCI_COMMIT="\(.*\)"/\1/p' "$ROOT/install.sh")"
SMCI_SHA256="$(sed -n 's/^SMCI_SHA256="\(.*\)"/\1/p' "$ROOT/install.sh")"
SMCI_URL="${SMCI_URL//\$\{SMCI_COMMIT\}/$SMCI_COMMIT}"
NAME="reticore-$VERSION"
WORK="$(mktemp -d)"; trap 'rm -rf "$WORK"' EXIT
D="$WORK/$NAME"
mkdir -p "$D/third_party" "$ROOT/dist"

cp -r "$ROOT/install.sh" "$ROOT/reticore" "$ROOT/requirements.txt" "$ROOT/requirements-observer.txt" "$ROOT/README.md" \
      "$ROOT/LICENSE" "$ROOT/CHANGELOG.md" "$ROOT/config" "$ROOT/docs" "$D/"
[ -d "$ROOT/patches" ] && cp -r "$ROOT/patches" "$D/"   # LXMF client fix applied by install.sh (0.4.2)
curl -fsSL --proto '=https' -o "$D/third_party/SmartMeshCoreInterface.py" "$SMCI_URL"
[ "$(sha256sum "$D/third_party/SmartMeshCoreInterface.py" | cut -d' ' -f1)" = "$SMCI_SHA256" ] \
  || { echo "SHA256 mismatch for the Smart MeshCore Interface" >&2; exit 1; }
cat > "$D/third_party/README.md" <<EON
SmartMeshCoreInterface.py comes unmodified from
https://github.com/afit21/Reticulum-Smart-MeshCore-Interface (commit $SMCI_COMMIT),
licensed under the GNU GPL v3.0 (same text as ../LICENSE). SHA256: $SMCI_SHA256
EON
chmod 755 "$D/install.sh" "$D/reticore"
( cd "$D" && find . -type f ! -name SHA256SUMS -print0 | sort -z | xargs -0 sha256sum > SHA256SUMS )
rm -f "$ROOT/dist/$NAME.zip"
( cd "$WORK" && zip -qr "$ROOT/dist/$NAME.zip" "$NAME" )
echo "dist/$NAME.zip"
( cd "$ROOT/dist" && sha256sum "$NAME.zip" | tee "$NAME.zip.sha256" )
