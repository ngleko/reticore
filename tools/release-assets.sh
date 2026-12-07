#!/usr/bin/env bash
# Builds the GitHub release files of one or more tags, from the tagged tree only (not the working
# tree): dist/releases/vX.Y.Z/reticore-X.Y.Z.zip, its .sha256 and notes.md (the CHANGELOG section).
# Up to v0.4.2 the Smart MeshCore Interface (afit21) is downloaded at the commit pinned by that
# tag's install.sh and checked against its SHA256; from v0.5.0 on, EpiLink is part of the tree.
# Usage: tools/release-assets.sh v0.4.2 [v0.4.1 …]     (no argument: every v* tag)
set -euo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"
tags=("$@"); [ ${#tags[@]} -gt 0 ] || mapfile -t tags < <(git tag -l 'v*' --sort=version:refname)
WORK="$(mktemp -d)"; trap 'rm -rf "$WORK"' EXIT
for tag in "${tags[@]}"; do
  v="${tag#v}"; name="reticore-$v"; out="$ROOT/dist/releases/$tag"; d="$WORK/$name"
  rm -rf "$out" "$d"; mkdir -p "$out" "$d"
  git archive "$tag" | tar -x -C "$d"
  rm -rf "$d/.gitignore" "$d/tools"
  get() { sed -n "s/^$1=\"\(.*\)\"/\1/p" "$d/install.sh"; }
  commit="$(get SMCI_COMMIT)"
  if [ -n "$commit" ]; then   # v0.4.2 and earlier: afit21 bundled in third_party/
    mkdir -p "$d/third_party"
    sha="$(get SMCI_SHA256)"; url="$(get SMCI_URL)"; url="${url//\$\{SMCI_COMMIT\}/$commit}"
    cache="$WORK/smci-$commit.py"
    [ -f "$cache" ] || curl -fsSL --proto '=https' -o "$cache" "$url"
    [ "$(sha256sum "$cache" | cut -d' ' -f1)" = "$sha" ] || { echo "$tag: SHA256 mismatch for the Smart MeshCore Interface" >&2; exit 1; }
    cp "$cache" "$d/third_party/SmartMeshCoreInterface.py"
    cat > "$d/third_party/README.md" <<EON
SmartMeshCoreInterface.py comes unmodified from
https://github.com/afit21/Reticulum-Smart-MeshCore-Interface (commit $commit),
licensed under the GNU GPL v3.0 (same text as ../LICENSE). SHA256: $sha
EON
  fi
  chmod 755 "$d/install.sh" "$d/reticore"
  ( cd "$d" && find . -type f ! -name SHA256SUMS -print0 | sort -z | xargs -0 sha256sum > SHA256SUMS )
  ( cd "$WORK" && zip -qrX "$out/$name.zip" "$name" )
  ( cd "$out" && sha256sum "$name.zip" > "$name.zip.sha256" )
  git show "$tag:CHANGELOG.md" | awk -v v="$v" '$0 ~ "^## \\[" v "\\]" {f=1; next} f && /^## \[/ {exit} f' \
    | sed -e '/./,$!d' > "$out/notes.md"
  printf '\n---\nInstall: `sha256sum -c %s.zip.sha256 && unzip %s.zip && cd %s && ./install.sh`\n' "$name" "$name" "$name" >> "$out/notes.md"
  echo "$tag: $(cut -d' ' -f1 "$out/$name.zip.sha256")"
done
