# Security notes

## coresplitter must only listen on 127.0.0.1

A server program *listens* on an IP address and a port. The address decides **who can connect**:

| Listen address | Who can connect |
| --- | --- |
| `127.0.0.1` (loopback) | Only programs on **the same machine**. These packets never leave it. |
| A specific address, e.g. `10.66.0.1` | Any machine that can reach that address through that network interface |
| `0.0.0.0` | Every network interface: Wi-Fi, Ethernet, VPN, containers… Anyone on the same network. |

`0.0.0.0` is coresplitter's own default. It is dangerous here because the MeshCore companion
protocol has **no password and no encryption**: whoever connects is treated exactly like your app.
On a shared Wi-Fi, someone could read your messages and contacts, send messages in your name,
change the frequency or power (and make your radio transmit illegally), or disconnect you. The
traffic also crosses the network in clear text.

Reticore therefore binds coresplitter to `127.0.0.1` and refuses `0.0.0.0` (`RETICORE_SPLITTER_HOST`).

## Remote access without exposing coresplitter

| Option | How | Verdict |
| --- | --- | --- |
| **SSH tunnel** | coresplitter stays on the remote machine's loopback. On your PC: `ssh -N -L 5000:127.0.0.1:5000 -L 5001:127.0.0.1:5001 user@host`, then connect the app to `127.0.0.1:5000` on your PC. | Recommended: encrypted, key-authenticated, nothing to install |
| **WireGuard** | VPN between the machines; set `RETICORE_SPLITTER_HOST` to the VPN address (e.g. `10.66.0.1`) | Recommended for permanent access |
| Firewall only | Keep `0.0.0.0`, allow some source addresses | Not enough: addresses can be spoofed on a LAN and traffic stays in clear |
| TLS proxy (stunnel) | TLS with client certificates in front of coresplitter | Works, but each client also needs a stunnel: heavier than SSH |
| Password in coresplitter | Patch the code | Not possible in practice: no MeshCore app could send it, the protocol has none |

## Identities and data

- `~/.reticulum/storage` (transport identity, ratchets) and `~/.nomadnetwork` (your LXMF identity)
  hold **private keys**. Reticore sets them to 700/600 and runs everything under `umask 077`.
  Never share or commit them. Encrypt the disk of portable machines.
- `~/.local/share/coresplitter` contains a SQLite cache of contacts and message history: private.
- MeshCore's public channel and `#hashtag` channels use publicly known keys: anyone can read them.
  Use Reticulum (NomadNet) for confidential exchanges.

## Known open points

- The Smart MeshCore Interface joins a discovery channel whose secret is written in its source code:
  peer announcements on it are readable by anyone. `reticore channel join --secret FILE` on **all**
  your nodes sets a private `channel_secret` (an IFAC `network_name`/`passphrase` adds a second layer).
- Downloads are pinned and SHA256-checked, but Python packages are pinned by version, not by hash.
