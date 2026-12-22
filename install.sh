#!/usr/bin/env bash
# Reticore installer — MeshCore + coresplitter + Reticulum on one LoRa radio.
#
# Installs, for the current user only (nothing system-wide except packages you approve):
#   1. Reticulum, LXMF, NomadNet (pinned versions) and EpiLink, the post-quantum Reticulum
#      interface over MeshCore (epilink/, with the node's key), capped at 8 % airtime, and the LXMF client
#      fix for fetching messages from a propagation node over LoRa (patches/lxmf_identify_delay.py)
#   2. meshcore-open (official Linux build of the MeshCore GUI, SHA256-checked)
#   3. coresplitter (MeshCore companion multiplexer), built from a pinned commit, without BLE
#   4. the `reticore` command and desktop menu entries
#   5. optional (--with-observer): the passive packet observer used by `reticore … --observe`
#   6. optional (--channel FILE): your private Reticulum channel, written into ~/.reticulum/config
#
# Usage: ./install.sh [options]
#   --yes                    answer "yes" to every question (package installs, dialout group)
#   --force                  reinstall components that are already present
#   --no-reticulum           skip step 1
#   --no-meshcore-open       skip step 2
#   --no-coresplitter        skip step 3
#   --coresplitter-bin FILE  use an already-built coresplitter binary instead of compiling
#   --with-observer          also install the packet observer (meshcore-packet-capture v2.2.1)
#   --no-lxmf-patch          do not apply the LXMF client fix (and remove it if it was applied)
#   --channel FILE           join a private Reticulum channel (file from reticore channel new)
#   --uninstall              remove Reticore (keeps your identities in ~/.reticulum, ~/.nomadnetwork)
#   -h, --help               show this help
set -euo pipefail

RETICORE_VERSION="0.5.8"

# ------------------------------------------------------------------ pinned versions
MO_VERSION="99.0.3"
MO_URL="https://github.com/zjs81/meshcore-open/releases/download/BETA-${MO_VERSION}/meshcore-open-${MO_VERSION}-linux.zip"
MO_SHA256="f2f3feada6d87083f88a127963d3d97051d198ca58a187b208d47a76c8ea4b3b"
CS_REPO="https://github.com/ogarcia/coresplitter.git"
CS_COMMIT="c05c80abb491147c647e1bac29edea594bbb58da"
RUST_MIN="1.85"
PY_MIN="3.13"

# ------------------------------------------------------------------ locations
DATA="${XDG_DATA_HOME:-$HOME/.local/share}/reticore"
CONF_DIR="${XDG_CONFIG_HOME:-$HOME/.config}/reticore"
DESKTOP_DIR="${XDG_DATA_HOME:-$HOME/.local/share}/applications"
BIN_DIR="$HOME/.local/bin"
VENV="$DATA/venv"
OBS_VENV="$DATA/obs-venv"
MO_DIR="$DATA/meshcore-open-$MO_VERSION"
MO_BIN="$MO_DIR/meshcore-open-$MO_VERSION/meshcore_open"
CS_SRC="$DATA/coresplitter-src"
CS_BIN="$DATA/bin/coresplitter"
RNS_DIR="$HOME/.reticulum"
SRC="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

# ------------------------------------------------------------------ options
YES=0; FORCE=0; DO_LXMF_PATCH=1; DO_RNS=1; DO_MO=1; DO_CS=1; CS_PREBUILT=""; UNINSTALL=0; DO_OBS=0; CHANNEL_FILE=""
while [ $# -gt 0 ]; do
  case "$1" in
    --yes|-y) YES=1; shift ;;
    --force) FORCE=1; shift ;;
    --no-reticulum) DO_RNS=0; shift ;;
    --no-meshcore-open) DO_MO=0; shift ;;
    --no-coresplitter) DO_CS=0; shift ;;
    --coresplitter-bin) CS_PREBUILT="${2:?--coresplitter-bin needs a file}"; shift 2 ;;
    --with-observer) DO_OBS=1; shift ;;
    --no-lxmf-patch) DO_LXMF_PATCH=0; shift ;;
    --channel) CHANNEL_FILE="${2:?--channel needs a channel file}"; shift 2 ;;
    --uninstall) UNINSTALL=1; shift ;;
    -h|--help) sed -n '2,25p' "$0" | sed 's/^# \{0,1\}//'; exit 0 ;;
    *) echo "Unknown option: $1 (see --help)" >&2; exit 2 ;;
  esac
done
# Check the channel file now, not after a long build.
if [ -n "$CHANNEL_FILE" ]; then
  [ -f "$CHANNEL_FILE" ] && [ -r "$CHANNEL_FILE" ] || { echo "--channel: file not found or not readable: $CHANNEL_FILE" >&2; exit 2; }
  CHANNEL_FILE="$(cd "$(dirname "$CHANNEL_FILE")" && pwd)/$(basename "$CHANNEL_FILE")"
fi

# ------------------------------------------------------------------ helpers
if [ -t 1 ]; then B=$'\e[1m'; G=$'\e[32m'; Y=$'\e[33m'; R=$'\e[31m'; N=$'\e[0m'; else B=; G=; Y=; R=; N=; fi
step() { printf '\n%s==> %s%s\n' "$B" "$*" "$N"; }
info() { printf '    %s\n' "$*"; }
ok()   { printf '    %s✔ %s%s\n' "$G" "$*" "$N"; }
warn() { printf '    %s⚠ %s%s\n' "$Y" "$*" "$N" >&2; }
die()  { printf '\n%s✘ %s%s\n' "$R" "$*" "$N" >&2; exit 1; }
ask() {  # ask "question" -> 0 if yes
  [ "$YES" = 1 ] && return 0
  [ -t 0 ] || return 1
  local r; read -r -p "    $1 [y/N] " r; [[ "$r" =~ ^[yYoO] ]]
}
version_ge() { [ "$(printf '%s\n%s\n' "$2" "$1" | sort -V | head -n1)" = "$2" ]; }  # $1 >= $2
sha_ok() { [ "$(sha256sum "$1" | cut -d' ' -f1)" = "$2" ]; }
backup() {  # timestamped copy of $1 if it exists
  [ -f "$1" ] || return 0
  local b; b="$1.before-reticore-$(date +%Y%m%d-%H%M%S)"; cp -p "$1" "$b"; info "previous version saved as $b"
}

TMP="$(mktemp -d)"; trap 'rm -rf "$TMP"' EXIT
umask 077

[ "$(uname -s)" = Linux ] || die "Reticore supports Linux only."
[ "$(id -u)" != 0 ] || die "Do not run this as root: Reticore installs into YOUR home directory and asks for sudo itself when needed."
ARCH="$(uname -m)"

# ------------------------------------------------------------------ uninstall
if [ "$UNINSTALL" = 1 ]; then
  step "Uninstalling Reticore"
  [ -x "$BIN_DIR/reticore" ] && "$BIN_DIR/reticore" stop >/dev/null 2>&1 || true
  rm -rf "$DATA" "$CONF_DIR" "$BIN_DIR/reticore" \
         "$DESKTOP_DIR"/reticore-*.desktop "$DESKTOP_DIR/meshcore-open.desktop"
  ok "removed $DATA, $CONF_DIR, the reticore command and menu entries"
  info "kept: ~/.reticulum (config + identities), ~/.nomadnetwork (identity + messages),"
  info "      ~/.local/share/coresplitter (message cache). Delete them yourself if you really want to."
  exit 0
fi

# ------------------------------------------------------------------ 0. prerequisites
step "0. Prerequisites"
declare -A PKG=( [curl]=curl [unzip]=unzip [git]=git [python3]=python3 [sha256sum]=coreutils [ss]=iproute2 [fuser]=psmisc )
MISSING=()
for c in curl unzip python3 sha256sum ss fuser; do command -v "$c" >/dev/null || MISSING+=("${PKG[$c]}"); done
if { [ "$DO_CS" = 1 ] && [ -z "$CS_PREBUILT" ]; } || [ "$DO_OBS" = 1 ]; then command -v git >/dev/null || MISSING+=(git); fi
if { [ "$DO_RNS" = 1 ] || [ "$DO_OBS" = 1 ]; } && command -v python3 >/dev/null && ! python3 -c 'import ensurepip, venv' 2>/dev/null; then MISSING+=(python3-venv); fi
if [ "${#MISSING[@]}" -gt 0 ]; then
  warn "missing packages: ${MISSING[*]}"
  if command -v apt-get >/dev/null && ask "Install them with 'sudo apt-get install ${MISSING[*]}'?"; then
    sudo apt-get update -qq && sudo apt-get install -y "${MISSING[@]}"
  else
    die "Install them, then run this script again (Debian/Ubuntu/Kali: sudo apt install ${MISSING[*]})."
  fi
fi
ok "base tools present"
for f in config/reticulum.conf requirements.txt reticore patches/lxmf_identify_delay.py epilink/EpiLinkInterface.py epilink/epilink_peers.py pqtunnel/pqtunnel.py epidissect/epidissect.py epidissect/dissect.py epidissect/live.py; do
  [ -f "$SRC/$f" ] || die "Incomplete Reticore folder: $f is missing next to install.sh."
done

SERIAL_GROUP=dialout; getent group dialout >/dev/null || SERIAL_GROUP=uucp
if id -nG "${USER:-$(id -un)}" | tr ' ' '\n' | grep -qx "$SERIAL_GROUP"; then
  ok "you are in the '$SERIAL_GROUP' group (USB serial access)"
else
  warn "you are not in the '$SERIAL_GROUP' group: opening the radio will fail with 'Permission denied'."
  if ask "Add yourself to '$SERIAL_GROUP' (sudo usermod -aG $SERIAL_GROUP ${USER:-$(id -un)})?"; then
    sudo usermod -aG "$SERIAL_GROUP" "${USER:-$(id -un)}"
    warn "Done. LOG OUT AND BACK IN (or reboot) before using the radio."
  fi
fi
if systemctl is-active --quiet ModemManager 2>/dev/null; then
  warn "ModemManager is running: it may grab the radio for a few seconds after you plug it in."
  info "If the radio disappears: sudo systemctl stop ModemManager (or disable it if you do not use it)."
fi

# ------------------------------------------------------------------ 1. Reticulum
if [ "$DO_RNS" = 1 ]; then
  step "1. Reticulum + NomadNet + EpiLink"
  PY=""
  for c in python3.14 python3.13 python3; do
    command -v "$c" >/dev/null || continue
    v="$("$c" -c 'import sys; print("%d.%d" % sys.version_info[:2])')"
    if version_ge "$v" "$PY_MIN"; then PY="$(command -v "$c")"; break; fi
  done
  [ -n "$PY" ] || die "Python >= $PY_MIN not found. On older distributions, install uv (https://docs.astral.sh/uv/) and run 'uv python install 3.13'."
  info "Python: $PY ($("$PY" --version 2>&1))"

  if [ "$FORCE" = 1 ] || ! "$VENV/bin/python" -c 'import sys' 2>/dev/null; then
    rm -rf "$VENV"; mkdir -p "$DATA"
    "$PY" -m venv "$VENV" || die "Could not create the virtual environment (Debian/Ubuntu: sudo apt install python3-venv)."
  fi
  info "installing pinned versions: $(grep -v '^#' "$SRC/requirements.txt" | tr '\n' ' ')"
  "$VENV/bin/python" -m pip install --quiet --disable-pip-version-check --require-virtualenv -r "$SRC/requirements.txt"
  "$VENV/bin/python" - "$SRC/requirements.txt" <<'EOF' || die "Installed versions differ from requirements.txt."
import sys
from importlib.metadata import version
bad = []
for line in open(sys.argv[1]):
    line = line.split("#")[0].strip()
    if "==" in line:
        name, want = line.split("==")
        if version(name) != want: bad.append(f"{name} {version(name)} (expected {want})")
if bad: print("    " + ", ".join(bad)); sys.exit(1)
EOF
  ok "rns, lxmf, nomadnet, meshcore, cryptography installed in $VENV"

  # LXMF client fix (fetching messages from a propagation node over LoRa): the list request is sent
  # 12 s after identify, so that it cannot overtake the 2-fragment identify packet. Re-applied after
  # --force (fresh venv). An unexpected LXMF version is left untouched, with a warning.
  if [ "$DO_LXMF_PATCH" = 1 ]; then
    set +e; out="$("$VENV/bin/python" -I "$SRC/patches/lxmf_identify_delay.py" apply 2>&1)"; rc=$?; set -e
    case "$rc" in
      0) ok "LXMF client fix: $out" ;;
      3) warn "LXMF client fix: $out" ;;
      *) die "LXMF client fix failed: $out" ;;
    esac
  else
    set +e; out="$("$VENV/bin/python" -I "$SRC/patches/lxmf_identify_delay.py" remove 2>&1)"; rc=$?; set -e
    [ "$rc" = 0 ] && ok "LXMF client fix not used: $out" || warn "LXMF client fix: $out"
  fi

  # EpiLink: the Reticulum interface (raw MeshCore frames, post-quantum sessions per pair of nodes),
  # shipped in this folder (epilink/, pqtunnel/). Its libraries must offer ML-KEM and raw frames.
  "$VENV/bin/python" -I -c 'from cryptography.hazmat.primitives.asymmetric import mlkem' 2>/dev/null \
    || die "the cryptography library in $VENV has no ML-KEM (needs 47 or later; requirements.txt pins it)."
  "$VENV/bin/python" -I -c 'from meshcore.commands.messaging import MessagingCommands as M; assert M.send_raw_data' 2>/dev/null \
    || die "the meshcore library in $VENV is too old for EpiLink (send_raw_data)."
  mkdir -p "$RNS_DIR/interfaces" "$DATA/epilink"
  for f in epilink/EpiLinkInterface.py epilink/epilink_peers.py pqtunnel/pqtunnel.py; do
    b="$(basename "$f")"
    if [ -f "$RNS_DIR/interfaces/$b" ] && ! cmp -s "$SRC/$f" "$RNS_DIR/interfaces/$b"; then backup "$RNS_DIR/interfaces/$b"; fi
    install -m 600 "$SRC/$f" "$RNS_DIR/interfaces/$b"
    install -m 644 "$SRC/$f" "$DATA/epilink/$b"   # source for 'reticore service install' and named instances
  done
  ok "EpiLink installed in $RNS_DIR/interfaces ($(cat "$SRC/epilink/SOURCE" 2>/dev/null | cut -d, -f1))"
  # The node's post-quantum key: made once, never copied from another node, kept on reinstall.
  if [ -f "$RNS_DIR/pqtunnel.key" ]; then
    ok "EpiLink key kept: $RNS_DIR/pqtunnel.key ($("$VENV/bin/python" -I "$RNS_DIR/interfaces/pqtunnel.py" show "$RNS_DIR/pqtunnel.key" | tail -1))"
  else
    "$VENV/bin/python" -I "$RNS_DIR/interfaces/pqtunnel.py" keygen "$RNS_DIR/pqtunnel.key" >/dev/null || die "could not create $RNS_DIR/pqtunnel.key"
    ok "EpiLink key created: $RNS_DIR/pqtunnel.key ($("$VENV/bin/python" -I "$RNS_DIR/interfaces/pqtunnel.py" show "$RNS_DIR/pqtunnel.key" | tail -1))"
  fi
  # epidissect: the frame dissector (EpiMesh), run by `reticore dissect` or `epidissect`. Listens only:
  # it reads the radio's receive log through coresplitter and never transmits; its page is served on
  # 127.0.0.1 only. Same decoder as the supervision console (dissect.py, live.py, web/).
  install -d -m 755 "$DATA/epidissect" "$DATA/epidissect/web"
  install -m 644 "$SRC/epidissect/epidissect.py" "$SRC/epidissect/dissect.py" "$SRC/epidissect/live.py" "$DATA/epidissect/"
  install -m 644 "$SRC"/epidissect/web/* "$DATA/epidissect/web/"
  printf '#!/bin/sh\nexec "%s" -I "%s/epidissect.py" "$@"\n' "$VENV/bin/python" "$DATA/epidissect" > "$DATA/epidissect/epidissect"
  chmod 755 "$DATA/epidissect/epidissect"
  mkdir -p "$BIN_DIR"; ln -sf "$DATA/epidissect/epidissect" "$BIN_DIR/epidissect"
  rm -f "$DATA/reticore.before-epidissect"   # left by EpiMesh's epidissect/install.sh: 'dissect' is built in now
  ok "epidissect installed (reticore dissect, or epidissect)"
  # afit21 (Smart MeshCore Interface), used up to 0.4.2: its block is turned off below; the file is
  # left in place (harmless once its block is off) so that going back stays possible.

  if [ ! -f "$RNS_DIR/config" ]; then
    install -m 600 "$SRC/config/reticulum.conf" "$RNS_DIR/config"
    ok "Reticulum configuration installed: $RNS_DIR/config"
  else
    # Existing configuration: keep everything, write only the EpiLink block, turn afit21 off.
    cp -p "$RNS_DIR/config" "$TMP/config.old"
    "$VENV/bin/python" - "$RNS_DIR/config" "$SRC/config/reticulum.conf" <<'EOF' || die "Could not merge into the existing ~/.reticulum/config."
import sys
from RNS.vendor.configobj import ConfigObj
cur = ConfigObj(sys.argv[1], encoding="utf-8")
ref = ConfigObj(sys.argv[2], encoding="utf-8")
ifs = cur.setdefault("interfaces", {})
for name, s in ifs.items():
    if isinstance(s, dict) and str(s.get("type", "")).strip() == "SmartMeshCoreInterface" and s.get("interface_enabled") != "no":
        s["interface_enabled"] = "no"
        print(f"    afit21 block [[{name}]] turned off (EpiLink replaces it)")
mine = [n for n, s in ifs.items() if isinstance(s, dict) and str(s.get("type", "")).strip() == "EpiLinkInterface"]
name = mine[0] if mine else "EpiMesh LoRa"
sec = ifs.setdefault(name, {})
for k, v in ref["interfaces"]["EpiMesh LoRa"].items():
    if k in ("type", "interface_enabled", "duty_cycle") or k not in sec:
        sec[k] = v   # everything else already set stays: radio, peers, key, private channel
cur.write()
EOF
    if cmp -s "$TMP/config.old" "$RNS_DIR/config"; then
      ok "existing $RNS_DIR/config already up to date"
    else
      cp -p "$TMP/config.old" "$RNS_DIR/config.before-reticore-$(date +%Y%m%d-%H%M%S)"
      ok "existing $RNS_DIR/config kept; EpiLink block written (backup saved next to it)"
    fi
  fi
  chmod 600 "$RNS_DIR/config"
  chmod 700 "$RNS_DIR" "$RNS_DIR/interfaces"
  [ -d "$RNS_DIR/storage" ] && chmod -R go-rwx "$RNS_DIR/storage"
  [ -d "$HOME/.nomadnetwork" ] && chmod -R go-rwx "$HOME/.nomadnetwork"
  ok "identities protected (700/600); EpiLink capped at 8 % airtime per hour (docs/duty-cycle.md)"
  grep -qE '^\s*pq_peers\s*=\s*\S' "$RNS_DIR/config" \
    || warn "no other node is authorised yet: reticore peers, then reticore peers add NAME (compare fingerprints in person)"
fi

# ------------------------------------------------------------------ 2. meshcore-open
if [ "$DO_MO" = 1 ]; then
  step "2. meshcore-open $MO_VERSION (MeshCore GUI)"
  if [ "$ARCH" != x86_64 ]; then
    warn "meshcore-open is only published for x86-64 Linux (this machine: $ARCH): skipped."
    DO_MO=0
  elif [ -x "$MO_BIN" ] && [ "$FORCE" = 0 ]; then
    ok "already installed: $MO_BIN"
  else
    info "downloading (~120 MB)…"
    if [ -t 2 ]; then PROGRESS=(--progress-bar); else PROGRESS=(-sS); fi
    curl -fL --proto '=https' "${PROGRESS[@]}" -o "$TMP/mo.zip" "$MO_URL"
    sha_ok "$TMP/mo.zip" "$MO_SHA256" || die "meshcore-open: SHA256 mismatch (corrupted download or modified file)."
    ok "SHA256 verified"
    rm -rf "$MO_DIR"; mkdir -p "$MO_DIR"
    unzip -q "$TMP/mo.zip" -d "$MO_DIR"
    [ -f "$MO_BIN" ] || die "Unexpected archive layout: $MO_BIN not found."
    chmod 755 "$MO_BIN"
    ok "installed in $MO_DIR"
  fi
  if [ "$DO_MO" = 1 ]; then
    LIBS="$(ldd "$MO_BIN" 2>/dev/null | grep 'not found' || true)"
    if [ -z "$LIBS" ]; then ok "no missing shared library"; else warn "missing shared libraries:"$'\n'"$LIBS"; fi
  fi
fi

# ------------------------------------------------------------------ 3. coresplitter
if [ "$DO_CS" = 1 ]; then
  step "3. coresplitter (commit ${CS_COMMIT:0:7}, no BLE)"
  mkdir -p "$DATA/bin"
  if [ -n "$CS_PREBUILT" ]; then
    [ -f "$CS_PREBUILT" ] || die "File not found: $CS_PREBUILT"
    install -m 755 "$CS_PREBUILT" "$CS_BIN"
    "$CS_BIN" --help >/dev/null 2>&1 || die "This binary does not run here (older glibc?). Run again without --coresplitter-bin to build it."
    ok "binary copied and tested: $CS_BIN"
  elif [ -x "$CS_BIN" ] && [ "$FORCE" = 0 ] && [ "$(cat "$CS_BIN.commit" 2>/dev/null)" = "$CS_COMMIT" ]; then
    ok "already installed: $CS_BIN (commit ${CS_COMMIT:0:7})"
  else
    CARGO=""
    for c in cargo "$HOME/.cargo/bin/cargo"; do
      command -v "$c" >/dev/null || continue
      v="$("$c" --version | awk '{print $2}')"
      if version_ge "$v" "$RUST_MIN"; then CARGO="$(command -v "$c")"; break; fi
      warn "Rust $v found ($c): too old (need >= $RUST_MIN)."
    done
    if [ -z "$CARGO" ] && ! command -v cargo >/dev/null && command -v apt-get >/dev/null \
       && ask "Install Rust with 'sudo apt-get install cargo'?"; then
      sudo apt-get install -y cargo
      v="$(cargo --version | awk '{print $2}')"; version_ge "$v" "$RUST_MIN" && CARGO="$(command -v cargo)"
    fi
    if [ -z "$CARGO" ] && ask "Install a recent Rust with rustup (official installer, in ~/.cargo, no sudo)?"; then
      curl --proto '=https' --tlsv1.2 -sSf https://sh.rustup.rs -o "$TMP/rustup.sh"
      sh "$TMP/rustup.sh" -y --profile minimal --no-modify-path
      CARGO="$HOME/.cargo/bin/cargo"
    fi
    [ -n "$CARGO" ] || die "Rust >= $RUST_MIN is needed to build coresplitter (or pass --coresplitter-bin with a binary built elsewhere)."
    info "Rust: $("$CARGO" --version)"
    if [ -d "$CS_SRC/.git" ]; then git -C "$CS_SRC" fetch --quiet origin
    else rm -rf "$CS_SRC"; git clone --quiet "$CS_REPO" "$CS_SRC"; fi
    git -C "$CS_SRC" -c advice.detachedHead=false checkout --quiet "$CS_COMMIT"
    info "building (1-2 min, ~500 MB of temporary files)…"
    ( cd "$CS_SRC" && "$CARGO" build --release --locked --quiet )
    install -m 755 "$CS_SRC/target/release/coresplitter" "$CS_BIN"
    echo "$CS_COMMIT" > "$CS_BIN.commit"   # a later pin change triggers a rebuild
    ( cd "$CS_SRC" && "$CARGO" clean --quiet ) || true
    ok "built: $CS_BIN"
  fi
fi

# ------------------------------------------------------------------ 4. reticore command
step "4. The 'reticore' command"
mkdir -p "$BIN_DIR" "$CONF_DIR" "$DATA"
install -m 755 "$SRC/reticore" "$DATA/reticore"
[ -f "$SRC/requirements-observer.txt" ] && install -m 644 "$SRC/requirements-observer.txt" "$DATA/requirements-observer.txt"   # used by service install --observe
ln -sfn "$DATA/reticore" "$BIN_DIR/reticore"
cat > "$CONF_DIR/install.conf" <<EOF
# Written by Reticore $RETICORE_VERSION install.sh on $(date '+%F %T'). Read by 'reticore'.
RETICORE_VENV="$VENV"
RETICORE_MESHCORE_OPEN="$MO_BIN"
RETICORE_CORESPLITTER="$CS_BIN"
RETICORE_OBSERVER_VENV="$OBS_VENV"
EOF
chmod 600 "$CONF_DIR/install.conf"

mkdir -p "$DESKTOP_DIR"
entry() {  # entry file "Name" "args" "comment" terminal
  cat > "$DESKTOP_DIR/$1.desktop" <<EOF
[Desktop Entry]
Type=Application
Name=$2
Comment=$4
Exec=$DATA/reticore $3
Icon=network-transmit-receive
Terminal=$5
Categories=Network;
EOF
}
if [ "$DO_MO" = 1 ] && [ -x "$MO_BIN" ]; then
  cat > "$DESKTOP_DIR/meshcore-open.desktop" <<EOF
[Desktop Entry]
Type=Application
Name=MeshCore Open
Comment=MeshCore GUI alone (USB, BLE or TCP)
Exec=$MO_BIN
Path=$(dirname "$MO_BIN")
Icon=$(dirname "$MO_BIN")/data/flutter_assets/assets/images/mesh-icon.png
Terminal=false
Categories=Network;
EOF
fi
[ -x "$MO_BIN" ] && [ -x "$CS_BIN" ] && entry reticore-mesh "Reticore · MeshCore" mesh "coresplitter + meshcore-open" true
[ "$DO_RNS" = 1 ] && entry reticore-reticulum "Reticore · Reticulum (NomadNet)" reticulum "rnsd on the USB radio + NomadNet" true
[ "$DO_RNS" = 1 ] && [ -x "$MO_BIN" ] && [ -x "$CS_BIN" ] && entry reticore-all "Reticore · MeshCore + Reticulum" all "both stacks on one radio" true
command -v update-desktop-database >/dev/null && update-desktop-database -q "$DESKTOP_DIR" 2>/dev/null || true
ok "'reticore' command and 'Reticore · …' menu entries installed"
case ":$PATH:" in *":$BIN_DIR:"*) ;; *) warn "$BIN_DIR is not in your PATH: add  export PATH=\"\$HOME/.local/bin:\$PATH\"  to ~/.bashrc or ~/.zshrc." ;; esac

# ------------------------------------------------------------------ 5. Packet observer (optional)
if [ "$DO_OBS" = 1 ]; then
  step "5. Packet observer (meshcore-packet-capture, passive)"
  [ -f "$SRC/requirements-observer.txt" ] || die "Incomplete Reticore folder: requirements-observer.txt is missing."
  OPY="${PY:-}"
  if [ -z "$OPY" ]; then
    for c in python3.14 python3.13 python3.12 python3.11 python3; do
      command -v "$c" >/dev/null || continue
      v="$("$c" -c 'import sys; print("%d.%d" % sys.version_info[:2])')"
      if version_ge "$v" 3.11; then OPY="$(command -v "$c")"; break; fi
    done
  fi
  [ -n "$OPY" ] || die "Python >= 3.11 is needed for the observer."
  if [ "$FORCE" = 1 ] || ! "$OBS_VENV/bin/python" -c 'import sys' 2>/dev/null; then
    rm -rf "$OBS_VENV"; mkdir -p "$DATA"; "$OPY" -m venv "$OBS_VENV" || die "Could not create $OBS_VENV."
  fi
  info "installing pinned versions (observer at upstream commit d797e43 = v2.2.1)…"
  "$OBS_VENV/bin/python" -m pip install --quiet --disable-pip-version-check --require-virtualenv -r "$SRC/requirements-observer.txt"
  "$OBS_VENV/bin/python" -I -c 'import meshcore_packet_capture' || die "The observer did not install correctly."
  ok "observer installed in $OBS_VENV"
  mkdir -p "$CONF_DIR"
  if [ ! -f "$CONF_DIR/observer.conf" ]; then
    cat > "$CONF_DIR/observer.conf" <<'OBSEOF'
# Packet observer settings, read by 'reticore … --observe'. Fill in once.
# The observer is passive (no adverts, no neighbour queries) and signs its broker token ON the radio.
OBS_IATA=""                    # 3-letter area code shown by the dashboard, e.g. RNS for Rennes
OBS_BROKER_HOST="127.0.0.1"    # your MeshCore MQTT broker (keep it private: loopback, SSH tunnel or WireGuard)
OBS_BROKER_PORT=8883
OBS_TRANSPORT="websockets"     # websockets or tcp
OBS_WEBSOCKET_PATH="/"
OBS_TLS=false                  # true when the broker is reached over the network with TLS
OBS_AUDIENCE=""                # JWT audience expected by the broker (its AUTH_EXPECTED_AUDIENCE)
OBSEOF
    chmod 600 "$CONF_DIR/observer.conf"
    warn "edit $CONF_DIR/observer.conf (OBS_IATA, OBS_AUDIENCE, broker) before using --observe"
  else
    ok "existing $CONF_DIR/observer.conf kept"
  fi
fi

# ------------------------------------------------------------------ 6. private channel
if [ -n "$CHANNEL_FILE" ]; then
  step "6. private Reticulum channel"
  [ -f "$RNS_DIR/config" ] || die "$RNS_DIR/config is missing (installed with --no-reticulum?): cannot join the channel."
  "$DATA/reticore" channel join --secret "$CHANNEL_FILE" || die "could not join the channel (see above)."
fi

step "Done — Reticore $RETICORE_VERSION"
cat <<EOF
    Plug in the companion (MeshCore companion USB firmware, EU/UK Narrow preset), then:

      reticore mesh        MeshCore GUI through coresplitter
      reticore reticulum   NomadNet (Reticulum) on the USB radio
      reticore all         both at the same time, on one radio
      reticore status      what is running, which radio
      reticore stop        stop everything
      reticore all --name c2 --port DEV --port-meshcore 5010 --port-reticulum 5011
                           a second radio on the same computer
      reticore --help      all options
EOF
