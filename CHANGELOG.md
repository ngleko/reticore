# Changelog

All notable changes to Reticore are documented here. Format: [Keep a Changelog](https://keepachangelog.com/en/1.1.0/); versions follow [SemVer](https://semver.org/).

## [0.5.8] - 2026-12-22

### Added
- **`reticore dissect [--port DEV] [--name NAME] [-- epidissect options]`**: the frame dissector
  epidissect, Wireshark-style: every frame the radio hears, decoded layer by layer (LoRa, MeshCore,
  EpiLink, Reticulum), its bytes linked to the fields. It joins the running coresplitter, or starts
  it and stops it on exit; on a service node it joins the services' coresplitter. Page in the
  browser on 127.0.0.1 only (other host names refused), or `--text` / `-V` in the terminal;
  `--filter`, `--write` (file mode 600), `--clear` (decrypted view, below). Listens only: it never
  transmits. `install.sh` installs it in `~/.local/share/reticore/epidissect/` with an `epidissect`
  command.
- **EpiLink `record_clear` / `record_clear_days`**, off by default: a node keeps, in a SQLite file of
  mode 600, the clear text of the frames it decrypts itself, for the decrypted view of a supervision
  console or epidissect. That file reveals the Reticulum headers EpiLink hides on air: turn it on
  only where needed, with a short retention.
- `tools/run-tests.sh`: runs the EpiLink, peers, pqtunnel and epidissect test suites.

### Fixed
- `reticore routes --contacts` and `reticore routes --service` (an option without a sub-command)
  were read as a sub-command and refused.

### Upgrade
- No format change: 0.5.8 works with 0.5.3 to 0.5.7 nodes.

## [0.5.7] - 2026-12-22

### Added
- **`reticore routes [reticulum|meshcore] [--contacts] [--service]`**: the routing tables of this
  node, read only. *Reticulum*: Reticulum's path table (`rnpath -t`), each destination with its kind
  (LXMF, NomadNet node, propagation node) and announced name, Reticulum hops, next Reticulum node,
  interface and expiry. *MeshCore*: the radio's paths, read through coresplitter only (never the
  serial port): each contact's type, hops, repeaters crossed (named from the radio's contacts, 1- or
  2-byte path hashes) and the age of its last advert, EpiLink peers first. `--contacts` also lists
  the contacts without a known path. On a service node it reads the services' config (sudo).

### Upgrade
- No format change and EpiLink unchanged: 0.5.7 works with 0.5.3 to 0.5.6 nodes.

## [0.5.6] - 2026-12-07

### Added
- **`reticore check [--fix]`**: EpiLink health of the radio, through coresplitter only (never the
  serial port): the radio's base-telemetry setting, then for every authorised peer its contact, its
  base-telemetry right and its MeshCore path. `--fix` grants the missing rights and changes nothing
  else. Exit code 1 if a problem remains. On a service node it reads the services' config (sudo).

### Fixed
- **A radio stopped answering a peer's path requests**: the firmware answers a path request only if
  the requester has the base-telemetry right (contact flag `0x02`). A MeshCore app can rewrite a
  contact with flags 0; the peer then never gets a path back and its handshake waits. EpiLink now
  grants this right to its authorised peers when the radio's setting is *per contact*: at start, on
  the HELLO of a peer without session, and every 15 min; serial link only, paths and other flags
  untouched. A radio set to *deny* is left as chosen, with a warning at start.
- **Contact writes start from the contact as the radio holds it**: the path written back by 0.5.5
  was sent from EpiLink's own copy of the contact, flags included, and could clear a right set in the
  meantime. Every contact write is now preceded by a fresh read.

### Upgrade
- No format change: 0.5.6 works with 0.5.3 to 0.5.5 nodes. Upgrade every node.

## [0.5.5] - 2026-12-07

### Fixed
- **A path found again is written back to the radio**: when a peer stops answering, EpiLink forgets
  its path, on the radio too, and asks for a new one. The answer was kept by EpiLink only: the radio
  stayed without a path, so supervision showed the peer with no link and the MeshCore app sent its
  direct messages flooded. EpiLink now writes the new path to the radio too (serial link only,
  nothing sent on air), only for the answer to its own request (within 2 min): a path set by hand is
  never overwritten.
- **Handshake reply with its first fragment lost**: the initiator now recognises the incomplete
  reply by its size and asks for the missing fragments only, instead of starting a whole new
  handshake.

### Upgrade
- No format change: 0.5.5 works with 0.5.3 and 0.5.4 nodes. Upgrade every node to get both fixes.

## [0.5.4] - 2026-12-07

### Changed
- **lxmd waits for EpiLink on a service node (Raspberry Pi)**: Reticulum sends nothing on an
  interface that is not online yet, and EpiLink comes online about 10 s after rnsd starts (once
  connected to coresplitter). `reticore service install` now makes lxmd wait until rnsd reports
  EpiLink online (`/usr/local/lib/reticore/wait_epilink.py`, asked through `rnstatus`, which never
  starts its own instance), 2 min at most; after that lxmd starts anyway. The propagation node
  announce, made about 30 s after lxmd starts, already came after EpiLink was online: this is a
  precaution.

### Upgrade
- Service node only: rerun `reticore service install`. Nothing changes on the PCs: `reticore all`
  already starts NomadNet once EpiLink is online, as the service node now does for lxmd.

## [0.5.3] - 2026-12-07

### Fixed
- **Announces made before the post-quantum sessions**: EpiLink sends a Reticulum announce only to
  peers it already has a session with. The announces rnsd and NomadNet make at start-up come one to
  three minutes before the sessions open, so no peer received them: the other nodes had no path to
  this node's destinations, and an LXMF message to it stayed at 1 % until someone ran `rnpath`.
  EpiLink now keeps its own announces (0 hops: made by this node or a local program, never the ones
  it relays) for each peer without a session, one per destination (the latest), 32 at most, for
  10 minutes, and sends them to that peer, in its session, as soon as it opens. Checked on air: a
  node learned another node's NomadNet address 27 s after their session opened, without `rnpath`.

### Upgrade
- No format change: a 0.5.3 node works with 0.5.2 nodes. Each node only keeps and sends its own
  announces, so upgrade every node to get the fix for all of them.

## [0.5.2] - 2026-12-07

### Fixed
- **EpiLink with a private channel** (`reticore channel join`): at start-up EpiLink loaded the radio's
  contacts only on the default public channel. With a private channel it knew no contact, so it had
  no path to any peer and opened no post-quantum session. It now loads them in both cases.
- **Service node (Raspberry Pi)**: `reticore peers` and `reticore channel status | join | leave` read
  the terminal config of the logged-in user, left by `install.sh` (its own key, no peers, public
  channel), instead of the services' config: the peer list looked empty. On a service node they now
  use the services' config unless `--name` or `--rns-config` is given or this user's rnsd is running.

### Upgrade
- Upgrade every node **before** joining a private channel: a 0.5.1 node that joins one stops
  opening sessions. All nodes must use the same channel (same secret, service nodes included with
  `--service`); a node left on the public channel no longer exchanges HELLOs with the others.

## [0.5.1] - 2026-12-07

### Added
- `reticore logs pq`: follows EpiLink's lines only (post-quantum sessions, signed HELLO, handshakes,
  restarted peers, rejected messages), the last 50 then new ones. Works on a PC (`~/.local/state/
  reticore/[NAME/]rnsd.log`) and in service mode (rnsd's log file, read with sudo).

### Fixed
- Service mode: `reticore logs rnsd` and `reticore logs lxmd` showed only systemd's start and stop
  lines. Started with `--service`, both daemons write to their own log file
  (`<Reticulum dir>/logfile`, `<lxmd dir>/logfile`), which these commands now follow.

### Changed
- README: the radio interface used up to 0.4.2 is no longer described; results measured with 0.4.x
  are labelled as such until they are measured again with EpiLink.

## [0.5.0] - 2026-12-05

### Changed
- **EpiLink replaces the Smart MeshCore Interface** as Reticulum's radio interface. EpiLink
  (`epilink/`, `pqtunnel/`, synced with `tools/sync-epilink.sh`) carries Reticulum packets in raw
  MeshCore frames (no text encoding, invisible in MeshCore apps), unicast to the one node concerned,
  each encrypted in a session per pair of nodes: X25519 + ML-KEM-768 key exchange,
  ChaCha20-Poly1305, replay window; each node is authenticated by its radio's signature. Validated
  on air between three nodes, over one repeater with 2-byte path hashes.
- `install.sh` installs EpiLink in `~/.reticulum/interfaces/` (and `~/.local/share/reticore/epilink/`),
  creates the node's key `~/.reticulum/pqtunnel.key` (mode 600, kept on reinstall), writes the
  `[[EpiMesh LoRa]]` block (type `EpiLinkInterface`) and turns off a `[[Smart MeshCore Interface]]`
  block left by 0.4.x (file kept, backup of the config next to it). `requirements.txt` pins
  `cryptography==50.0.2` (ML-KEM).
- Duty-cycle cap: **8 %** in both modes (was 6 % / 5 %): EpiLink counts the real LoRa airtime of every
  frame from the radio's settings instead of an estimated bitrate (docs/duty-cycle.md).
- `reticore service install` installs EpiLink for the service user and creates its key once.
- `reticore status` shows the active EpiLink block (transport, duty cycle, peers, channel) instead of
  raw config lines.

### Added
- `reticore peers [list] [--contacts] | add NAME|KEY… | remove NAME|KEY… [--service]`: EpiLink's
  authorised radios (`pq_peers`), our radio and fingerprint, and the candidates seen on air. Nothing is
  ever authorised on its own.
- Named instances (`--name`) get EpiLink and their own EpiLink key (never a copy of the first one).
- Observer watchdog: it also checks the link to the MQTT broker (by the observer's own process) and
  restarts the observer after `RETICORE_OBS_GRACE` seconds without it. An observer started before its
  broker was ready never retried and published nothing.

### Fixed
- `reticore --help` printed only the first 47 lines of the help: the last options were missing.

### Removed
- The Smart MeshCore Interface download (pinned commit and SHA256) and `third_party/` from the
  release archive: EpiLink is part of the tree. `tools/release-assets.sh` still rebuilds the archives
  of 0.4.2 and earlier.
- `docs/hide-rns-frames.md`: the unreadable `Q…`/`R…`/`P…` messages it described were frames of the
  previous interface; with EpiLink, Reticulum traffic never shows in MeshCore apps (only signed
  HELLOs, in their channel).

## [0.4.2] - 2026-12-02

### Added
- `install.sh` applies the LXMF client fix for fetching messages from a propagation node over LoRa
  (`patches/lxmf_identify_delay.py`): the message-list request is sent 12 s after identify
  (`LXMF_IDENTIFY_DELAY`), so it can no longer overtake the 2-fragment identify packet ("Remote got no
  identity"). It was a separate script before; it is now applied at every install, including after
  `--force`. Idempotent, original file kept, unexpected LXMF versions left untouched with a warning.
  New option `--no-lxmf-patch` (does not apply it, and removes it if present).

## [0.4.1] - 2026-12-02

### Fixed
- `reticore stop` and Ctrl+C now stop the observer started with `--observe`. Since 0.3.1 the recorded
  process is the restart loop around `observer-run`, which the process check did not recognise: the PID
  file was dropped and the observer kept running (and restarting) after everything else had stopped.
- The observer always runs from the folder of its configuration (private state folder, or
  `/etc/reticore` for the service), never from the folder `reticore` was started in. meshcore-packet-capture
  reads a `.env` file from its current folder, and it crashed at start, in a loop, when that folder had
  been deleted.

### Changed
- The observer is described, in `install.sh`, `reticore`, its systemd unit, the README and
  `requirements-observer.txt`, as working with any MeshCore MQTT broker; the broker entry of the
  generated observer configuration is named `broker` (a label only).

## [0.4.0] - 2026-12-02

### Added
- Private Reticulum channel in one command. `reticore channel new --secret FILE [--channel-name NAME]`
  creates a channel file (name + 16 random bytes, mode 600) to hand over in person;
  `reticore channel join --secret FILE` writes it into the `[[Smart MeshCore Interface]]` block of
  the Reticulum config (this instance, `--name`, `--rns-config`, or the services with `--service`),
  with a timestamped backup; `channel leave` goes back to the public default; `channel status`
  shows the current one. Each command prints the channel hash and a check code (first 4 bytes of
  SHA-256 of the secret) that two members compare by voice. The secret is never taken from the
  command line (`ps`, shell history): from the file, or typed hidden. A file holding only the
  32 hex characters is accepted.
- `install.sh --channel FILE`: install and join the private channel in one step (the file is
  checked before the long steps).

### Changed
- `--observe` is described as what it is: a passive observer publishing to any MeshCore MQTT broker,
  not a feature tied to one dashboard.

### Fixed
- `install.sh` and `reticore` no longer stop with "USER: unbound variable" when `USER` is not set
  (cron, systemd, `env -i`).

## [0.3.1] - 2026-12-01

### Fixed
- The observer could stay alive but deaf: over TCP, meshcore-packet-capture leaves reconnection to
  the meshcore library and skips its own health check meanwhile, so when coresplitter stopped it
  logged nothing and published nothing until its broker token expired. It now runs under a watchdog
  (`observer-run`, also installed as `/opt/reticore-observer/bin/reticore-observer-run` in service
  mode) that checks every 30 s for an established connection to the observer's coresplitter port
  and stops the observer after 180 s without one (`RETICORE_OBS_GRACE`); the restart loop, or
  systemd, starts it again. Needs `ss` (iproute2); without it the observer runs unwatched, with a
  warning in its log.

### Documentation
- `docs/hide-rns-frames.md`: why meshcore-open shows unreadable `Q…`/`R…`/`P…` messages
  (Reticulum interface frames shared by coresplitter with every app) and the design of a
  per-port filter in coresplitter, with its tests.
- README: troubleshooting entry and roadmap line for this filter.

## [0.3.0] - 2026-11-30

### Added
- Service mode for always-on nodes (Raspberry Pi): `reticore service install --port DEV [--observe]`
  runs coresplitter, rnsd, lxmd and the observer as systemd services under a dedicated user. An
  existing `rnsd.service` is adopted (user, virtual environment and config kept; only drop-ins are
  added). The coresplitter unit sets the radio clock first, listens on 127.0.0.1 only and uses the
  same hardening as a typical rnsd unit. `--dry-run DIR` writes everything under DIR for review;
  `reticore service uninstall` removes it.
- `reticore start | restart | logs [COMPONENT]`; `status` and `stop` include the services.
- Running `reticore all|mesh|reticulum` on the radio used by the services is refused.

### Fixed
- lxmd stopped at every start on an empty ratchet file (and exited with status 0, so it was never
  restarted): `service install` removes empty ratchet files and the lxmd drop-in restarts it always.

## [0.2.0] - 2026-11-30

### Added
- Several radios on one computer: `--name NAME` starts a separate instance with its own ports, logs
  (`~/.local/state/reticore/NAME/`), coresplitter cache, NomadNet profile and Reticulum directory
  (`~/.reticulum-NAME`, created on first use from `~/.reticulum/config` with its own `instance_name`
  and identity). `--rns-config DIR` uses an existing directory, remembered by the instance.
- `--port-meshcore N` and `--port-reticulum N` choose the coresplitter ports (default 5000 and 5001).
  Ports already in use, or equal, are refused with a clear message.
- `--observe` (and `--port-observer N`): a passive packet observer (meshcore-packet-capture) on a
  third coresplitter port, so one radio serves the MeshCore app, Reticulum and the supervision. It
  never transmits, signs its broker token on the radio, and is restarted 10 s after it exits.
  Installed with `./install.sh --with-observer` in its own virtual environment (pinned versions in
  `requirements-observer.txt`); settings in `~/.config/reticore/observer.conf`.
- `reticore status` shows every instance and the `/dev/serial/by-path` name of each radio;
  `reticore stop` stops every instance, `reticore stop --name NAME` only one.

### Changed
- coresplitter pinned to `c05c80a` (was `1a92a9c`): six upstream fixes, including client requests
  that no longer wait behind the radio sync queue. Validated on two radios: a MeshCore direct message
  acknowledged in 2.6 s and an LXMF message delivered in 20.5 s at the same time.

### Fixed
- Each component now writes its own PID just before it becomes the program. Reticore used to record
  the PID of the `setsid` wrapper; when `setsid` forked, that PID died at once, Reticore reported
  "coresplitter exited" and left the real coresplitter running as an orphan holding the radio.
- `reticore stop` run from another terminal now closes NomadNet too (it only stopped
  meshcore-open, rnsd and coresplitter, leaving NomadNet open without Reticulum). NomadNet gets a PID
  file, is stopped first, and the terminal it ran in is restored afterwards. `reticore status`
  lists it.
- A coresplitter left over from an interrupted run (its PID file gone) kept the radio and ports
  5000/5001: `reticore all` then failed with "Port 5000 is already taken" and `reticore stop` said
  nothing was running. It is now recognised by its executable (Reticore's own binary, same user) and by
  serving Reticore's ports, so a coresplitter started on purpose for another radio is left alone:
  `reticore stop` stops it, `reticore status` reports it, and the start error says what to do.
- `install.sh` rebuilt coresplitter only when no binary existed, so a new pin was silently
  ignored. The installed commit is now recorded next to the binary and a different pin rebuilds it.

### Documentation
- README, Security: how to use a private tunnel channel (`channel_name` / `channel_secret`) instead of
  the interface's public default key, which lets any observer decrypt the channel.

## [0.1.1] - 2026-11-25

### Fixed
- The radio clock is set from the computer before coresplitter or rnsd opens the radio. MeshCore
  companions have no battery-backed clock: after a power cycle they restart from the last saved
  time, so their adverts carry an old timestamp and other nodes and maps drop them (replay
  protection). meshcore-open fixed the clock, rnsd and coresplitter did not. Disable with
  `RETICORE_NO_CLOCK_SYNC=1`.
- An rnsd started with another `--config` (e.g. a second radio for tests) no longer blocks
  `reticore`, and shells whose command line mentions rnsd are no longer reported as rnsd.

### Validated
- `reticore all` end to end with two radios: a MeshCore direct message (acknowledged in 4 s) and an
  LXMF message (delivered in 19 s, reply in 10 s) at the same time on one radio.

## [0.1.0] - 2026-11-20

### Added
- `install.sh`: per-user installer for Reticulum 1.5.7, LXMF 1.2.1, NomadNet 1.4.4, meshcore 2.3.17,
  the Smart MeshCore Interface (upstream commit `5038e02`), meshcore-open 99.0.3 and coresplitter
  (commit `1a92a9c`, built without BLE). Every download is SHA256-checked; an existing
  `~/.reticulum/config` is kept and only its Smart MeshCore Interface block is updated.
- `reticore` command with the `mesh`, `reticulum`, `all`, `splitter`, `status` and `stop` modes,
  `--port` and `--headless` options, ordered start-up with readiness checks and ordered shutdown.
- EU/ETSI duty-cycle configuration: 1-hour window, 6 % cap (5 % when the radio is shared),
  handshakes not exempted, 250 bit/s fallback estimate.
- coresplitter bound to 127.0.0.1; `0.0.0.0` refused.
- Documentation: README, `docs/duty-cycle.md`, `docs/security.md`.
- `tools/make-bundle.sh`: offline-friendly release archive.
