# Reticore

**MeshCore and Reticulum on one LoRa radio, installed in one command, legal in Europe.**

Reticore puts together three existing open-source projects so that a single MeshCore
companion radio (for example a Heltec V3 over USB) serves two networks at once:

| Layer | Project | What it gives you |
| --- | --- | --- |
| Community mesh messaging | [MeshCore](https://github.com/meshcore-dev/MeshCore) + [meshcore-open](https://github.com/zjs81/meshcore-open) | Chat with the local MeshCore community, channels, repeater administration |
| Radio sharing | [coresplitter](https://github.com/ogarcia/coresplitter) | Lets several programs use one companion radio at the same time |
| End-to-end encrypted transport | [Reticulum](https://reticulum.network) + [Smart MeshCore Interface](https://github.com/afit21/Reticulum-Smart-MeshCore-Interface) + [NomadNet](https://github.com/markqvist/NomadNet) | Reticulum / LXMF messaging tunnelled through the MeshCore mesh; repeaters relay it without being able to read it |

Reticore does **not** reimplement any of them. It adds what is missing to make them work
together reliably:

- an **installer** that pins every version, checks every download against a SHA256 sum,
  and installs everything in your home directory;
- a **`reticore` command** that starts the pieces in the right order, waits for each one to be
  ready, and stops everything cleanly;
- an **EU-compliant duty-cycle configuration** for the Smart MeshCore Interface (its defaults
  are tuned for the US 915 MHz band, where there is no duty-cycle limit);
- **secure defaults**: coresplitter only listens on `127.0.0.1`, identities are private (700/600).

```
             your PC (or a Raspberry Pi)
 ┌──────────────────────────────────────────────────────┐
 │  meshcore-open (GUI)            NomadNet (LXMF)       │
 │        │ TCP 127.0.0.1:5000        │ shared instance  │
 │        ▼                           ▼                  │
 │  ┌──────────────┐  TCP 5001  ┌───────────────────────┐│
 │  │ coresplitter │◄───────────│ rnsd + Smart MeshCore ││
 │  └──────┬───────┘            │ Interface (duty cycle)││
 │         │ USB serial         └───────────────────────┘│
 └─────────┼────────────────────────────────────────────┘
           ▼
   MeshCore companion radio  ~~~ LoRa, e.g. 869.618 MHz EU/UK Narrow ~~~  MeshCore repeaters
```

## Status

Reticore 0.1.1 was tested on Kali Linux (x86-64) with Heltec V3 radios running the MeshCore
companion USB firmware 1.18.0, EU/UK Narrow preset (869.618 MHz, SF8, BW 62.5 kHz, CR 4/8).

| Feature | Status |
| --- | --- |
| `reticore mesh`: meshcore-open through coresplitter | Validated (messages sent and acknowledged) |
| `reticore reticulum`: NomadNet with the radio on USB | Validated (LXMF delivered in 10-13 s at zero hop) |
| `reticore all`: both stacks on one radio | Validated end to end between two radios: at the same time, a MeshCore direct message was acknowledged in 4 s and an LXMF message was delivered in 19 s (reply in 10 s) |
| ETSI duty-cycle proof (75-min load test against the firmware airtime counter) | Pending |
| Raspberry Pi (`--headless`, arm64) | Expected to work, not yet tested (meshcore-open is x86-64 only) |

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
git clone https://github.com/<you>/reticore.git      # or unzip reticore-0.1.1.zip
cd reticore
./install.sh
```

The installer is idempotent: run it again to repair or update; it skips what is already there.

| Option | Effect |
| --- | --- |
| `--yes` | Answer "yes" to every question (package installs, `dialout` group) |
| `--force` | Reinstall components that are already present |
| `--no-reticulum`, `--no-meshcore-open`, `--no-coresplitter` | Skip a component |
| `--coresplitter-bin FILE` | Use a prebuilt coresplitter binary instead of compiling it |
| `--uninstall` | Remove Reticore; keeps your identities and messages |

What it does, step by step:

1. **Reticulum stack**: creates a virtual environment in `~/.local/share/reticore/venv`, installs the
   pinned versions of `requirements.txt` and checks them; downloads the Smart MeshCore Interface
   from its upstream repository at a pinned commit and checks its SHA256; installs it in
   `~/.reticulum/interfaces/`. If you have no `~/.reticulum/config`, it installs
   `config/reticulum.conf`. If you have one, it **keeps it** and only adds or updates the
   `[[Smart MeshCore Interface]]` block (a timestamped backup is saved next to it).
2. **meshcore-open**: downloads the official Linux build, checks its SHA256, unpacks it.
3. **coresplitter**: clones it, checks out the pinned commit, builds it with `cargo build --release --locked`
   (without Bluetooth), keeps the 7.5 MB binary and deletes the build files.
4. **`reticore`**: installs the command in `~/.local/bin` and three menu entries ("Reticore · …").

Before first use, check with the MeshCore app that the radio runs the companion USB firmware with
your region's preset, then disconnect the app.

## Use

```text
reticore <mode> [--port DEV] [--headless]
```

| Mode | Starts | When to use it |
| --- | --- | --- |
| `mesh` | coresplitter, then meshcore-open | Community MeshCore messaging only |
| `reticulum` | rnsd (radio on USB), then NomadNet | Encrypted Reticulum messaging only (the radio is not shared) |
| `all` | coresplitter, rnsd through it, meshcore-open, NomadNet | Both at the same time, on one radio |
| `splitter` | coresplitter only, in the foreground | You start your own apps (Sideband, MeshChat, another MeshCore client…) |
| `status` | — | What runs, which radio is used by whom, current Reticulum settings |
| `stop` | — | Stop everything Reticore started, from any terminal |

| Option | Effect |
| --- | --- |
| `--port /dev/ttyUSB1` | Choose the radio. Required when several radios are plugged in. |
| `--headless` | Do not open the graphical apps; keep the services running until Ctrl+C. For servers, Raspberry Pi, tests. |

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

`reticore` rewrites only these keys of the `[[Smart MeshCore Interface]]` block of `~/.reticulum/config`
at each start, and keeps your comments and other settings:

| Key | `reticulum` mode | `all` mode |
| --- | --- | --- |
| `transport` | `serial` | `tcp` |
| `port` / `host`, `tcp_port` | the radio, e.g. `/dev/ttyUSB0` | `127.0.0.1`, `5001` |
| `duty_cycle_max_fraction` (and `_zero_hop`) | `0.06` | `0.05` |
| `duty_cycle_window`, `duty_cycle_exempt_handshake` | `3600`, `no` | `3600`, `no` |

Environment variables:

| Variable | Default | Meaning |
| --- | --- | --- |
| `RETICORE_DUTY_SOLO` | `0.06` | Duty-cycle cap when Reticulum is alone on the radio |
| `RETICORE_DUTY_SHARED` | `0.05` | Duty-cycle cap when the radio is shared with the MeshCore app |
| `RETICORE_SPLITTER_HOST` | `127.0.0.1` | coresplitter listen address. `0.0.0.0` is refused on purpose. A VPN address (WireGuard) is acceptable. |
| `CORESPLITTER_DATA_DIR` | `~/.local/share/coresplitter` | coresplitter cache (contacts, messages) |
| `CORESPLITTER_LOG_LEVEL` | `info` | coresplitter log level |

Outside Europe, the legal duty cycle may differ or not exist: adjust the two `RETICORE_DUTY_*` values
to your regulation, never above it.

## Duty cycle (Europe)

In the EU sub-band 869.40–869.65 MHz used by the MeshCore EU/UK Narrow preset, each transmitter may
emit at most **10 % of the time over one hour** (ETSI EN 300 220). The Smart MeshCore Interface
defaults (30 % over 60 s, 85 % at zero hop, handshakes exempted) allow 3 to 8 times that.
Reticore caps Reticulum at **6 %** of each hour, and **5 %** when the MeshCore app shares the radio,
because the firmware's own ACKs and adverts and the app's traffic are not seen by the interface's
limiter. The full reasoning and measurements are in [docs/duty-cycle.md](docs/duty-cycle.md).

## Security

- coresplitter has **no authentication and no encryption**: whoever connects to it controls your
  radio. Reticore binds it to `127.0.0.1` and refuses `0.0.0.0`. Remote access: SSH tunnel or WireGuard.
- Reticulum and NomadNet identities (`~/.reticulum`, `~/.nomadnetwork`) are kept at 700/600 and every
  process runs under `umask 077`.
- MeshCore public channels and `#hashtag` channels are readable by anyone: use Reticulum (NomadNet)
  for anything confidential.

Details: [docs/security.md](docs/security.md).

## Files and locations

| Path | Content |
| --- | --- |
| `~/.local/bin/reticore` | The command (link) |
| `~/.local/share/reticore/` | venv, meshcore-open, coresplitter binary and sources |
| `~/.config/reticore/install.conf` | Paths written by the installer |
| `~/.local/state/reticore/` | Logs and PID files |
| `~/.reticulum/` | Reticulum configuration, Smart interface, **identity** (keep private) |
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
| Unreadable messages from "Reticulum" contacts in meshcore-open | Normal: these are encrypted Reticulum fragments carried in MeshCore messages. Do not answer them. |
| Sending pauses after a large transfer | The duty-cycle budget is used up; it frees itself within the hour. This is intended. |

## Uninstall

```bash
./install.sh --uninstall
```

Your identities (`~/.reticulum`, `~/.nomadnetwork`) and the coresplitter cache are kept; delete them
yourself only if you are sure.

## Roadmap: the complete architecture

Reticore 0.1.1 covers the **user terminal**. The goal is a complete, working off-grid network;
each part is added to Reticore once it is validated on hardware.

| Component | What it does | Status |
| --- | --- | --- |
| User terminal (`reticore mesh / reticulum / all`) | MeshCore GUI + NomadNet on one radio | Available (0.1.1) |
| Core node profile (Raspberry Pi) | rnsd as a transport node, `lxmd` store-and-forward, coresplitter, headless | Planned |
| Supervision | At least two MeshCore observers (raw RX log, never on a production repeater) → private MQTT broker (Mosquitto, TLS 1.3, one account per observer) → [Beacon](https://github.com/MeshCore-Beacon/beacon-server) (map, routes, metadata an outside observer can see), reachable only through WireGuard | Planned |
| Portable kits | Pi Zero 2 W + companion + battery, local Wi-Fi so a phone can use the MeshCore app and Sideband | Planned |
| Internet gateway | rnsd Backbone interface inside WireGuard (+ Rosenpass), default-deny firewall, on/off switch | Planned (optional) |
| Single-window client | [mesh-client](https://github.com/Colorado-Mesh/mesh-client): MeshCore and LXMF in one app | To evaluate |

Also planned: end-to-end validation of `reticore all` with two radios, and an upstream duty-cycle
limiter driven by the firmware's real airtime counter (`tx_air_secs`).

## Credits and licenses

Reticore is released under the **GNU GPL v3.0** (see `LICENSE`). It downloads and runs, without
modifying them:

- [Reticulum](https://github.com/markqvist/Reticulum), [LXMF](https://github.com/markqvist/LXMF),
  [NomadNet](https://github.com/markqvist/NomadNet) by Mark Qvist (Reticulum License);
- [Smart MeshCore Interface](https://github.com/afit21/Reticulum-Smart-MeshCore-Interface) by afit21 (GPL-3.0);
- [coresplitter](https://github.com/ogarcia/coresplitter) by Óscar García Amor (GPL-3.0);
- [meshcore-open](https://github.com/zjs81/meshcore-open) by zjs81;
- the [meshcore](https://pypi.org/project/meshcore/) Python library and the
  [MeshCore](https://github.com/meshcore-dev/MeshCore) firmware.

Reticore started as part of an EPITA engineering project (PFEE, 2026) on resilient, secure off-grid
radio networks.
