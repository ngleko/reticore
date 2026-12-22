# Reticore

[![Release](https://img.shields.io/github/v/release/ngleko/reticore?style=flat-square&color=e4002b)](https://github.com/ngleko/reticore/releases/latest)
[![License: GPL-3.0](https://img.shields.io/badge/license-GPL--3.0-blue?style=flat-square)](LICENSE)
![Platform](https://img.shields.io/badge/platform-Linux_·_Raspberry_Pi-333333?style=flat-square&logo=linux&logoColor=white)

![Bash](https://img.shields.io/badge/Bash-4EAA25?style=flat-square&logo=gnubash&logoColor=white)
![Python](https://img.shields.io/badge/Python_3-3776AB?style=flat-square&logo=python&logoColor=white)
![Rust](https://img.shields.io/badge/Rust-coresplitter-000000?style=flat-square&logo=rust&logoColor=white)
![systemd](https://img.shields.io/badge/systemd-services-333333?style=flat-square&logo=linux&logoColor=white)
![Raspberry Pi](https://img.shields.io/badge/Raspberry_Pi-A22846?style=flat-square&logo=raspberrypi&logoColor=white)
![MeshCore](https://img.shields.io/badge/MeshCore-companion-2b6cb0?style=flat-square)
![Reticulum](https://img.shields.io/badge/Reticulum-LXMF_·_NomadNet-5a3e99?style=flat-square)
![LoRa](https://img.shields.io/badge/LoRa-EU_868_MHz-0b7a75?style=flat-square)
![Post-quantum](https://img.shields.io/badge/post--quantum-X25519_%2B_ML--KEM--768-e4002b?style=flat-square)
![MQTT](https://img.shields.io/badge/MQTT-supervision-660066?style=flat-square&logo=mqtt&logoColor=white)

**MeshCore and Reticulum on one LoRa radio, installed in one command, legal in Europe.**

Reticore puts together three existing open-source projects so that a single MeshCore
companion radio (for example a Heltec V3 over USB) serves two networks at once:

| Layer | Project | What it gives you |
| --- | --- | --- |
| Community mesh messaging | [MeshCore](https://github.com/meshcore-dev/MeshCore) + [meshcore-open](https://github.com/zjs81/meshcore-open) | Chat with the local MeshCore community, channels, repeater administration |
| Radio sharing | [coresplitter](https://github.com/ogarcia/coresplitter) | Lets several programs use one companion radio at the same time |
| End-to-end encrypted transport | [Reticulum](https://reticulum.network) + [NomadNet](https://github.com/markqvist/NomadNet) | Reticulum / LXMF messaging carried by the MeshCore mesh; repeaters relay it without being able to read it |
| Radio link for Reticulum | **EpiLink** (in this repository, `epilink/`) | Reticulum packets in raw MeshCore frames, encrypted per pair of nodes with a hybrid post-quantum key exchange (X25519 + ML-KEM-768) |

Reticore does **not** reimplement the first three. It adds what is missing to make them work
together reliably:

- an **installer** that pins every version, checks every download against a SHA256 sum,
  and installs everything in your home directory;
- a **`reticore` command** that starts the pieces in the right order, waits for each one to be
  ready, and stops everything cleanly;
- **EpiLink**, the Reticulum interface over MeshCore: one session per pair of nodes, authenticated
  by each node's radio, raw binary frames (nothing shows in the MeshCore app), unicast to the one
  node concerned, and an **EU-compliant duty-cycle cap** computed from the real LoRa airtime;
- **secure defaults**: coresplitter only listens on `127.0.0.1`, identities are private (700/600);
- **several radios on one computer** (`--name`, chosen ports) and an optional **passive observer**
  for a private supervision server reading a MeshCore MQTT broker (`--observe`).

<p align="center">
  <img src="docs/img/architecture.png" alt="Reticore on one computer: meshcore-open, epidissect, NomadNet and the observer share one MeshCore companion radio through coresplitter; rnsd with EpiLink carries Reticulum over the MeshCore network" width="860">
</p>

<sub>Diagram source: [`docs/img/architecture.drawio`](docs/img/architecture.drawio) (open it in [draw.io](https://app.diagrams.net)).</sub>

## Status

Reticore 0.5.8 was tested on Kali Linux (x86-64) with Heltec V3 radios running the MeshCore
companion USB firmware 1.18.0, EU/UK Narrow preset (869.618 MHz, SF8, BW 62.5 kHz, CR 4/8).

| Feature | Status |
| --- | --- |
| `reticore mesh`: meshcore-open through coresplitter | Validated (messages sent and acknowledged) |
| `reticore reticulum`: NomadNet with the radio on USB | Validated in 0.4.x (LXMF delivered in 10-13 s at zero hop); to be measured again with EpiLink |
| `reticore all`: both stacks on one radio | Validated end to end between two radios: at the same time, a MeshCore direct message was acknowledged in 4 s and an LXMF message was delivered in 19 s (reply in 10 s) (0.4.x); with EpiLink, see below |
| ETSI duty-cycle proof (85-min load test against the firmware airtime counter) | Validated in 0.4.x: 6.33 % of the hour on air, under the 10 % limit; EpiLink counts the real airtime of each frame (8 % cap), load test to be run again |
| Two radios on one computer (`--name`, `--port-meshcore`, `--port-reticulum`) | Validated in 0.4.x: two instances side by side, LXMF delivered in 17 s between them (reply in 8.5 s) |
| Private Reticulum channel (`reticore channel`, `install.sh --channel`) | Tested on a copy of the config and with a full install in an empty home directory; an existing channel is read back with the expected channel hash |
| `--observe`: passive packet observer on the same radio | Validated with Beacon 2.2.0 and CoreScope 3.19 (November 2026), then with a private supervision console; restarted automatically 10 s after a crash, or after 3 min without a link to coresplitter (watchdog, 0.3.1) |
| Raspberry Pi service mode (`reticore service install`, arm64, Debian 13) | Validated on a Pi 4: relay and store-and-forward over radio, full restart in 15 s after a reboot |
| EpiLink (0.5.0): Reticulum over raw MeshCore frames, post-quantum sessions | Validated on air between three nodes (two PCs and a Raspberry Pi): sessions established, LXMF delivered over one repeater with 2-byte path hashes; unit and attack tests in `epilink/`, `pqtunnel/` |

## Requirements

- Linux, 64-bit. A desktop session for the graphical apps (or `--headless`).
- Python ≥ 3.13 with `venv`; `curl`, `unzip`, `git`, `ss` (iproute2), `fuser` (psmisc).
  The installer offers to install missing packages with `apt`.
- To build coresplitter: Rust ≥ 1.85 (the installer offers `apt` or `rustup`), or a prebuilt binary.
- A MeshCore **companion USB** radio, a data-capable USB cable, and membership of the
  `dialout` group (`uucp` on Arch).
- About 400 MB of disk space (meshcore-open is 338 MB).

## Install

```bash
git clone https://github.com/ngleko/reticore.git
cd reticore
./install.sh                                         # add --channel FILE to join your private channel
```

Or take the self-contained archive of the [latest release](https://github.com/ngleko/reticore/releases/latest):

```bash
wget https://github.com/ngleko/reticore/releases/latest/download/reticore-0.5.8.zip{,.sha256}
sha256sum -c reticore-0.5.8.zip.sha256 && unzip reticore-0.5.8.zip && cd reticore-0.5.8 && ./install.sh
```

The installer is idempotent: run it again to repair or update; it skips what is already there.

| Option | Effect |
| --- | --- |
| `--yes` | Answer "yes" to every question (package installs, `dialout` group) |
| `--force` | Reinstall components that are already present |
| `--no-reticulum`, `--no-meshcore-open`, `--no-coresplitter` | Skip a component |
| `--coresplitter-bin FILE` | Use a prebuilt coresplitter binary instead of compiling it |
| `--with-observer` | Also install the passive packet observer used by `--observe` (own virtual environment, pinned versions in `requirements-observer.txt`) |
| `--no-lxmf-patch` | Do not apply the LXMF client fix (step 1), and remove it if it was applied |
| `--channel FILE` | Join your group's private Reticulum channel (file made by `reticore channel new`, see [Private channel](#private-channel)) |
| `--uninstall` | Remove Reticore; keeps your identities and messages |

What it does, step by step:

1. **Reticulum stack**: creates a virtual environment in `~/.local/share/reticore/venv`, installs the
   pinned versions of `requirements.txt` and checks them (cryptography must offer ML-KEM, meshcore
   raw frames); installs **EpiLink** (`EpiLinkInterface.py`, `pqtunnel.py`, `epilink_peers.py`) in
   `~/.reticulum/interfaces/` and creates this node's key `~/.reticulum/pqtunnel.key` (mode 600,
   kept on reinstall, never copied to another node). If you have no `~/.reticulum/config`, it installs
   `config/reticulum.conf`. If you have one, it **keeps it**, adds or updates the `[[EpiMesh LoRa]]`
   block (your radio, authorised peers and private channel are kept) and turns off the radio
   interface block written by Reticore 0.4.x, which EpiLink replaces (a timestamped backup is saved
   next to it).
   It then applies a small **LXMF client fix** (`patches/lxmf_identify_delay.py`): when you fetch
   your messages from a propagation node over LoRa, LXMF sends its identify packet (2 fragments)
   and immediately the message-list request, which can overtake the second fragment; the node then
   answers "no identity" (NomadNet: *Remote got no identity*). The fix sends the request 12 s later
   (`LXMF_IDENTIFY_DELAY`). A copy of the original file is kept; an unexpected LXMF version is left
   untouched; `--no-lxmf-patch` removes it.
2. **meshcore-open**: downloads the official Linux build, checks its SHA256, unpacks it.
3. **coresplitter**: clones it, checks out the pinned commit, builds it with `cargo build --release --locked`
   (without Bluetooth), keeps the 7.5 MB binary and deletes the build files.
4. **`reticore`**: installs the command in `~/.local/bin` and three menu entries ("Reticore · …").
5. **Packet observer** (only with `--with-observer`): creates `~/.local/share/reticore/obs-venv`,
   installs meshcore-packet-capture at a pinned upstream commit, and writes
   `~/.config/reticore/observer.conf` for you to fill in (area code, broker, token audience).
6. **Private channel** (only with `--channel FILE`): runs `reticore channel join --secret FILE`.

Before first use, check with the MeshCore app that the radio runs the companion USB firmware with
your region's preset, then disconnect the app.

## Use

```text
reticore <mode> [--port DEV] [--headless] [--name NAME] [--port-meshcore N] [--port-reticulum N]
                [--observe] [--port-observer N] [--rns-config DIR]
reticore service install --port DEV [--observe] | service uninstall      # always-on node
reticore start | restart | logs [COMPONENT]                               # service mode
reticore logs pq                                                          # EpiLink only (both modes)
reticore channel new | join | leave | status [--secret FILE] [--service] # private channel
reticore peers [list] [--contacts] | peers add NAME|KEY… | peers remove NAME|KEY… [--service]
reticore check [--fix] [--service]                                        # EpiLink health of the radio
reticore routes [reticulum|meshcore] [--contacts] [--service]             # routing tables, read only
reticore dissect [--port DEV] [--name NAME] [-- epidissect options]       # frame dissector, listens only
```

| Mode | Starts | When to use it |
| --- | --- | --- |
| `mesh` | coresplitter, then meshcore-open | Community MeshCore messaging only |
| `reticulum` | rnsd (radio on USB), then NomadNet | Encrypted Reticulum messaging only (the radio is not shared) |
| `all` | coresplitter, rnsd through it, meshcore-open, NomadNet | Both at the same time, on one radio |
| `splitter` | coresplitter only, in the foreground | You start your own apps (Sideband, MeshChat, another MeshCore client…) |
| `status` | — | What runs in every instance, which radio is used by whom, current Reticulum settings |
| `stop` | — | Stop everything Reticore started (every instance, or only `--name NAME`), from any terminal |
| `peers` | — | EpiLink's authorised radios: our radio and fingerprint, the authorised ones, the candidates seen on air (see [Authorising the other nodes](#authorising-the-other-nodes-epilink)) |
| `routes` | — | The routing tables of this node, read only (see [Reading the routes](#reading-the-routes-reticore-routes)) |
| `dissect` | coresplitter, if not running | The frame dissector epidissect on this radio (see [Dissecting frames](#dissecting-frames-reticore-dissect)) |

| Option | Effect |
| --- | --- |
| `--port DEV` | Choose the radio. Required when several radios are plugged in. Prefer `/dev/serial/by-path/…` (named after the USB socket, created by Linux) to `/dev/ttyUSB1`, whose number depends on the plug-in order. |
| `--headless` | Do not open the graphical apps; keep the services running until Ctrl+C. For servers, Raspberry Pi, tests. |
| `--name NAME` | A separate instance, to run a second radio on the same computer (see below). |
| `--port-meshcore N`, `--port-reticulum N` | coresplitter ports for the MeshCore app and for rnsd (default 5000 and 5001). |
| `--observe` | Also start a passive packet observer on the same radio, publishing to a MeshCore MQTT broker (see below). |
| `--port-observer N` | coresplitter port for the observer (default: `--port-reticulum` + 1). |
| `--rns-config DIR` | Reticulum config directory (default `~/.reticulum`, or `~/.reticulum-NAME`). Remembered by the instance. |

A typical session:

```bash
reticore all
# 1. meshcore-open opens: choose TCP/IP, Endpoint 127.0.0.1, Port 5000, Connect.
# 2. NomadNet opens in the terminal: Network tab → Announce, then write to an LXMF address.
# 3. Quit NomadNet: meshcore-open, rnsd and coresplitter are stopped too.
```

Good practice:

- **Start with `reticore`, stop with `reticore`.** Quitting the app or pressing Ctrl+C stops every
  part in the right order (app, rnsd, coresplitter). In another terminal, `reticore stop` does the same.
- **Always stop rnsd after use.** A running rnsd keeps retrying deliveries to absent peers, which
  spends your airtime budget for nothing.
- **Do not restart rnsd in a loop.** Its airtime counter lives in memory: a restart resets it to zero
  (see [docs/duty-cycle.md](docs/duty-cycle.md)).
- Logs are in `~/.local/state/reticore/` (`coresplitter.log`, `rnsd.log`, `meshcore-open.log`).

### Two radios on the same computer

Ports 5000 and 5001 are Reticore's defaults, not coresplitter's: coresplitter opens whatever ports
it is given, and any MeshCore app can use any of them. A port can only be opened once per computer,
so a second radio needs its own ports and a name:

```bash
reticore all --port /dev/serial/by-path/…usb-0:2…                     # radio 1: ports 5000/5001
reticore all --name c2 --port /dev/serial/by-path/…usb-0:4.4… \
             --port-meshcore 5010 --port-reticulum 5011              # radio 2
reticore status                 # both instances
reticore stop --name c2         # only radio 2; 'reticore stop' alone stops everything
```

A named instance has its own logs (`~/.local/state/reticore/NAME/`), coresplitter cache, NomadNet
profile (`~/.nomadnetwork-NAME`) and Reticulum directory. On first use, `~/.reticulum-NAME` is created
from `~/.reticulum/config` (same interface block, duty cycle and private channel) with its own
`instance_name`; the identity is not copied, so each radio has its own Reticulum address.

### Authorising the other nodes (EpiLink)

EpiLink only opens a session with the radios listed in `pq_peers`. Nothing is ever authorised on its
own: each member authorises the others, after comparing fingerprints by voice.

```bash
reticore peers                  # our radio (key to hand over), our fingerprint, authorised radios, candidates
reticore peers --contacts       # also the radio's MeshCore contacts
reticore peers add ALICE BOB    # by contact name or key prefix; then restart rnsd
reticore peers remove BOB
reticore peers --service        # the services' config (sudo); on a service node, the default (0.5.2)
```

A *candidate* is a radio seen sending signed EpiLink HELLOs but not authorised yet. Sessions are
renewed every 24 h; a node that restarts announces it in its HELLO (boot counter) and the session is
re-established. Protocol and security notes: [epilink/README.md](epilink/README.md) (French).

### Checking a radio (`reticore check`)

```bash
reticore check          # read only: telemetry setting, and each authorised peer's contact, right and path
reticore check --fix    # also grants the missing base-telemetry rights (nothing else is changed)
```

A radio answers a path request only from a contact that has the **base-telemetry right** (contact
flag `0x02`, with the radio's base telemetry set to *per contact*). Without it, the peer never gets a
path to this radio and its EpiLink handshake waits. meshcore-open can clear this flag when it
rewrites a contact; EpiLink restores it for its peers by itself since 0.5.6.

### Reading the routes (`reticore routes`)

```bash
reticore routes                 # both tables
reticore routes reticulum       # Reticulum's path table only (rnsd must be running)
reticore routes meshcore        # the radio's MeshCore paths only (through coresplitter)
reticore routes --contacts      # also the MeshCore contacts without a known path
reticore routes --service       # the services' config and storage (sudo); on a service node, the default
```

Two tables, because the network routes at two levels:

- **Reticulum**: every destination this node can reach (LXMF address, NomadNet node, propagation
  node), its name when an announce gave one, the number of **Reticulum hops**, the next Reticulum
  node and the interface. An EpiLink peer is always 1 hop, whatever the repeaters crossed on air.
- **MeshCore**: for every contact of the radio, the repeaters a frame crosses to reach it (named
  from the radio's contacts), the number of hops and the age of its last advert. EpiLink peers come
  first, marked `*`. A contact without a known path is reached by flood.

The path shown is the one from this radio to the contact; the way back is held by the other radio.
`routes` changes nothing and never opens the serial port: the radio is read through coresplitter.
`check` talks to the radio through coresplitter only (it refuses if coresplitter is not running),
reads the services' config on a service node (sudo), and exits with code 1 if a problem remains.

### Dissecting frames (`reticore dissect`)

```bash
reticore dissect                         # browser page on http://127.0.0.1:8770: live table + dissector
reticore dissect -- --text               # one line per frame in the terminal; -V: the full tree
reticore dissect -- --filter "advert"    # only frames holding all these words
reticore dissect -- --write capture.jsonl
epidissect --read capture.jsonl          # read a capture again
```

epidissect (from the EpiMesh repository) decodes every frame the radio hears, layer by layer
(LoRa, MeshCore, EpiLink, Reticulum), with its bytes in hexadecimal linked to the fields, like
Wireshark. It reads the radio's receive log through coresplitter and **never transmits**. It joins
the running coresplitter, or starts it (and stops it on exit); on a service node it joins the
services' coresplitter. Its page listens on 127.0.0.1 only and refuses any other host name.

Without `--clear`, you see what any antenna hears: EpiLink frames stay encrypted. `--clear FILE`
adds the decrypted view of the frames this node decrypted itself, from EpiLink's `record_clear`
file (off by default; see `epilink/README.md`). That file reveals the Reticulum headers EpiLink
hides on air: keep it to the nodes that need it, with a short retention (`record_clear_days`).

### Packet observer (`--observe`)

The observer feeds a **MeshCore MQTT broker** with every packet its radio receives. Any tool that
reads such a broker can use it: a private supervision console, or your own dashboard. With `--observe`,
Reticore opens a third coresplitter port and runs
[meshcore-packet-capture](https://github.com/agessaman/meshcore-packet-capture) on it, so the same
radio serves the MeshCore app, Reticulum and the supervision at once. The observer never transmits
(no adverts, no neighbour queries) and signs its broker token on the radio: the private key never
leaves it. It is restarted automatically if it exits (for example after the radio was unplugged).

```bash
./install.sh --with-observer          # once: separate Python environment, pinned versions
$EDITOR ~/.config/reticore/observer.conf   # once: OBS_IATA, OBS_AUDIENCE, broker address
reticore all --headless --observe     # e.g. on the always-on Raspberry Pi
```

An observer only records what its radio **receives**: its own transmissions are not in the broker.
A watchdog restarts it when its link to coresplitter, or since 0.5.0 its link to the broker, is gone
for 3 minutes (`RETICORE_OBS_GRACE`): an observer started before its broker was ready never retried.
Keep the broker private (loopback, SSH tunnel or WireGuard).

### Private channel

EpiLink sends its HELLOs (public keys signed by the radio, one every 5 to 30 minutes) in a MeshCore
group channel, n°35 "EpiLink". With the default key, anyone can see which radios run EpiLink
(Reticulum traffic itself stays in encrypted raw frames). A private channel is a secret shared by
your group:

```bash
reticore channel new --secret channel.txt --channel-name MY-GROUP   # once, by one member
reticore channel join --secret channel.txt                          # every member (or install.sh --channel)
reticore channel status                                             # which channel, and its check code
reticore channel leave                                              # back to the public default
```

Hand the file over in person (USB key), never by mail, chat or Git, and delete the copies you do not
need. `join` prints a **check code** (e.g. `3fa1-09c2`): compare it by voice with the member who gave
you the file. Restart rnsd to apply it (`reticore stop`, then start again; `reticore restart` for the
services, with `channel join --service`). Nodes with another secret no longer see yours.

### Always-on node: service mode (Raspberry Pi)

On a node that must keep running without a terminal (the core Raspberry Pi), coresplitter, rnsd,
lxmd and the observer run as **systemd services** under a dedicated system user:

```bash
./install.sh                                       # as your normal user: builds coresplitter
reticore service install --port /dev/serial/by-path/…   # asks for sudo
reticore status          # services, ports, radio (no sudo needed)
reticore logs rnsd       # follow rnsd's own log file (sudo); lxmd likewise
reticore logs pq         # EpiLink only: sessions, HELLO, handshakes, rejected messages
reticore restart         # stop / start / restart, in order (sudo)
```

If an `rnsd.service` already exists, it is **adopted**: its user, virtual environment and config
directory are kept, its unit file is not modified (Reticore adds drop-ins in `rnsd.service.d/` and
`lxmd.service.d/` for ordering and restart policy). Reticore adds `reticore-coresplitter.service`
(and `reticore-observer.service` with `--observe`), sets the radio clock before coresplitter opens
the radio, installs EpiLink for the service user (with its own key, made once), and points the
`[[EpiMesh LoRa]]` block at coresplitter with the EU duty-cycle cap (a dated backup of the config is kept). It also removes empty lxmd ratchet files, which stop lxmd
at every start, and caps propagated messages at 16 KB for LoRa. `rnsd` waits 60 s before a restart,
because its duty-cycle counter starts from zero at each start. `lxmd` starts once rnsd reports EpiLink online (2 min at most), so that its start-up announces reach the peers. `--dry-run DIR` writes every file under
`DIR` instead of the system, to review them first. `reticore service uninstall` removes what Reticore
added and leaves the rnsd/lxmd units and configs in place.

### Using a radio plugged into another machine (e.g. a Raspberry Pi)

Never expose coresplitter on the network (see [docs/security.md](docs/security.md)). Run it on the Pi
and reach it through SSH:

```bash
# on the Pi
reticore all --headless
# on your PC: forward the two ports through SSH (encrypted and authenticated)
ssh -N -L 5000:127.0.0.1:5000 -L 5001:127.0.0.1:5001 pi@raspberrypi.local
# then connect meshcore-open on the PC to 127.0.0.1:5000
```

## Configuration

`reticore` rewrites only these keys of the `[[EpiMesh LoRa]]` block (type `EpiLinkInterface`) of
`~/.reticulum/config` (or of the instance's directory) at each start, and keeps your comments and
other settings (`pq_peers`, private channel…):

| Key | `reticulum` mode | `all` mode |
| --- | --- | --- |
| `transport` | `serial` | `tcp` |
| `port` / `host`, `tcp_port` | the radio, e.g. `/dev/ttyUSB0` | `127.0.0.1`, `5001` (or `--port-reticulum`) |
| `duty_cycle` | `0.08` | `0.08` |

EpiLink's other keys (`pq_key`, `pq_peers`, `channel_*`, `pq_rekey_interval`, `pq_hello_interval`,
`link_mode`…) are described in [epilink/README.md](epilink/README.md).

Environment variables:

| Variable | Default | Meaning |
| --- | --- | --- |
| `RETICORE_DUTY_SOLO` | `0.08` | Duty-cycle cap when Reticulum is alone on the radio |
| `RETICORE_DUTY_SHARED` | `0.08` | Duty-cycle cap when the radio is shared with the MeshCore app |
| `RETICORE_OBS_GRACE` | `180` | Seconds without a link to coresplitter or to the broker before the observer is restarted |
| `RETICORE_SPLITTER_HOST` | `127.0.0.1` | coresplitter listen address. `0.0.0.0` is refused on purpose. A VPN address (WireGuard) is acceptable. |
| `CORESPLITTER_DATA_DIR` | `~/.local/share/coresplitter` | coresplitter cache (contacts, messages) of the default instance; `~/.local/share/coresplitter-NAME` for a named one |
| `CORESPLITTER_LOG_LEVEL` | `info` | coresplitter log level |

Outside Europe, the legal duty cycle may differ or not exist: adjust the two `RETICORE_DUTY_*` values
to your regulation, never above it.

## Duty cycle (Europe)

In the EU sub-band 869.40–869.65 MHz used by the MeshCore EU/UK Narrow preset, each transmitter may
emit at most **10 % of the time over one hour** (ETSI EN 300 220). EpiLink computes the LoRa airtime
of every frame it sends from the radio's real settings (SF, bandwidth, coding rate) and caps Reticulum
at **8 %** of each hour, leaving room for the MeshCore app and the firmware's own ACKs and adverts.
The counter lives in memory: do not restart rnsd in a loop. The full reasoning and measurements are
in [docs/duty-cycle.md](docs/duty-cycle.md).

## Security

- coresplitter has **no authentication and no encryption**: whoever connects to it controls your
  radio. Reticore binds it to `127.0.0.1` and refuses `0.0.0.0`. Remote access: SSH tunnel or WireGuard.
- Reticulum and NomadNet identities (`~/.reticulum`, `~/.nomadnetwork`) are kept at 700/600 and every
  process runs under `umask 077`.
- MeshCore public channels and `#hashtag` channels are readable by anyone: use Reticulum (NomadNet)
  for anything confidential.
- EpiLink encrypts every Reticulum packet on air in a session per pair of nodes (X25519 +
  ML-KEM-768, ChaCha20-Poly1305): a recording of the air stays unreadable, even for a future quantum
  computer; Reticulum's own end-to-end encryption stays underneath. Only its HELLOs travel in a
  channel, whose default key is public: anyone can then see which radios run EpiLink. Use a private
  channel: `reticore channel join --secret FILE` on every node of the group (see
  [Private channel](#private-channel)). The secret stays in your config (mode 600), never in a
  repository; `reticore` and `install.sh` keep it when they update the config.

Details: [docs/security.md](docs/security.md).

## Files and locations

| Path | Content |
| --- | --- |
| `~/.local/bin/reticore` | The command (link) |
| `~/.local/share/reticore/` | venv, meshcore-open, coresplitter binary and sources |
| `~/.config/reticore/install.conf` | Paths written by the installer |
| `~/.config/reticore/observer.conf` | Packet observer settings (`--observe`) |
| `/etc/reticore/service.conf`, `/usr/local/lib/reticore/`, `/etc/systemd/system/reticore-*.service`, `rnsd.service.d/reticore.conf` | Service mode (no secret in them) |
| `~/.local/state/reticore/` | Logs and PID files (default instance); `…/NAME/` for a named instance |
| `~/.reticulum-NAME/`, `~/.nomadnetwork-NAME/`, `~/.local/share/coresplitter-NAME/` | A named instance's own Reticulum, NomadNet and coresplitter data (private) |
| `~/.reticulum/` | Reticulum configuration, EpiLink (`interfaces/`), **identity** and EpiLink key `pqtunnel.key` (keep private) |
| `~/.local/share/reticore/epilink/` | EpiLink files used by `service install` and named instances |
| `~/.local/share/reticore/epidissect/`, `~/.local/bin/epidissect` | The frame dissector (`reticore dissect`) |
| `~/.nomadnetwork/` | NomadNet **identity** and messages (keep private) |
| `~/.local/share/coresplitter/` | coresplitter cache: contacts and message history (private) |

## Troubleshooting

| Symptom | Likely cause → fix |
| --- | --- |
| `No radio found` | Charge-only cable, wrong USB port, radio not booted → change cable or port, press RST |
| `… is already used by another program` | Another rnsd, an app connected over USB, a browser using Web Serial → close it; `fuser -v /dev/ttyUSB0` shows who |
| `No permission on /dev/ttyUSB0` | Not in `dialout` → `sudo usermod -aG dialout $USER`, then log out and in |
| The radio disappears a few seconds after plugging it in | ModemManager probes new serial ports → `sudo systemctl stop ModemManager` |
| meshcore-open: TCP connection refused | coresplitter not running or still reading the radio → look at `reticore status` |
| Messages starting with `~` in the channel "EpiLink" (n°35) in meshcore-open | Normal: EpiLink HELLOs (public keys signed by each radio), one every 5 to 30 minutes per node. Reticulum traffic itself never shows: it travels in raw frames. Mute the channel if it bothers you. |
| A node stays at `poignée de main vers …` (handshake), console shows it "sans lien connu" | The other radio does not answer path requests: run `reticore check` **on that node**, then `reticore check --fix` |
| `EpiLinkInterface…: pq_peers est vide` or no session with a node | Authorise it: `reticore peers`, `reticore peers add NAME`, then restart rnsd; check that the other side authorised you too |
| `Port 5000 is already taken (another reticore instance?…)` | Another instance or program uses the port → `reticore status`; give the second radio `--name` and other ports |
| `A coresplitter left over from an interrupted reticore holds ports …` | `reticore stop` removes it |
| `observer watchdog: no link to coresplitter` in `observer.log` | coresplitter was stopped or restarted: the observer is restarted automatically; if it repeats, check `reticore status` |
| `observer watchdog: no link to the MQTT broker` in `observer.log` | The broker is down or unreachable (VPN off?): the observer is restarted every 3 min until it connects |
| The observer is not connected to the broker | Check `observer.conf` (`OBS_AUDIENCE` must match the broker) and `~/.local/state/reticore/NAME/observer.log` |
| Sending pauses after a large transfer | The duty-cycle budget is used up; it frees itself within the hour. This is intended. |

## Uninstall

```bash
./install.sh --uninstall
```

Your identities (`~/.reticulum`, `~/.nomadnetwork`) and the coresplitter cache are kept; delete them
yourself only if you are sure.

## Roadmap: the complete architecture

Reticore 0.5.8 covers the **user terminal**, the supervision observer and the **core node** (service mode). The goal is a complete, working off-grid network;
each part is added to Reticore once it is validated on hardware.

| Component | What it does | Status |
| --- | --- | --- |
| User terminal (`reticore mesh / reticulum / all`) | MeshCore GUI + NomadNet on one radio; several radios per computer | Available (0.2.0) |
| Core node profile (Raspberry Pi) | rnsd as a transport node, `lxmd` store-and-forward, coresplitter, as systemd services | Available (0.3.0, `reticore service install`) |
| Supervision | Observer: `--observe` (available, 0.2.0). Server side: at least two MeshCore observers (raw RX log, never on a production repeater) → private MQTT broker ([meshcore-mqtt-broker](https://github.com/michaelhart/meshcore-mqtt-broker), token signed by each observer's radio, loopback only) → a supervision console (map, routes, metadata an outside observer can see). Running on an always-on Raspberry Pi | Available |
| Portable kits | Pi Zero 2 W + companion + battery, local Wi-Fi so a phone can use the MeshCore app and Sideband | Planned |
| Internet gateway | rnsd Backbone interface inside WireGuard (+ Rosenpass), default-deny firewall, on/off switch | Planned (optional) |
| Reticulum frames out of MeshCore apps | EpiLink sends Reticulum in raw frames, which MeshCore apps never show; only its HELLOs remain, in their own channel | Done (0.5.0) |
| Post-quantum radio link | EpiLink: X25519 + ML-KEM-768 sessions per pair of nodes | Available (0.5.0) |
| Single-window client | [mesh-client](https://github.com/Colorado-Mesh/mesh-client): MeshCore and LXMF in one app | To evaluate |

Also planned: an upstream duty-cycle limiter driven by the firmware's real airtime counter (`tx_air_secs`).

## Credits and licenses

Reticore is released under the **GNU GPL v3.0** (see `LICENSE`). It downloads and runs, without
modifying them (except the one-function LXMF client fix described in step 1 of the installer,
applied to your local copy only):

- [Reticulum](https://github.com/markqvist/Reticulum), [LXMF](https://github.com/markqvist/LXMF),
  [NomadNet](https://github.com/markqvist/NomadNet) by Mark Qvist (Reticulum License);
- EpiLink (`epilink/`, `pqtunnel/`) and the frame dissector epidissect (`epidissect/`), written by the
  EPITA MESH team (GPL-3.0, like Reticore); EpiLink follows
  the idea of the [Smart MeshCore Interface](https://github.com/afit21/Reticulum-Smart-MeshCore-Interface)
  by afit21: carrying Reticulum in MeshCore;
- [coresplitter](https://github.com/ogarcia/coresplitter) by Óscar García Amor (GPL-3.0);
- [meshcore-open](https://github.com/zjs81/meshcore-open) by zjs81;
- [meshcore-packet-capture](https://github.com/agessaman/meshcore-packet-capture) by agessaman (MIT),
  only with `--with-observer`;
- the [meshcore](https://pypi.org/project/meshcore/) Python library and the
  [MeshCore](https://github.com/meshcore-dev/MeshCore) firmware.

Reticore started as part of an EPITA engineering project (PFEE, 2026) on resilient, secure off-grid
radio networks.
