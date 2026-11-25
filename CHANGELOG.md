# Changelog

All notable changes to Reticore are documented here. Format: [Keep a Changelog](https://keepachangelog.com/en/1.1.0/); versions follow [SemVer](https://semver.org/).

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
