# Hiding Reticulum frames from MeshCore apps (design note, not implemented)

Status: **design note, 2026-11-30**. Nothing below is implemented yet; this file records
the observed behaviour and how to filter it, so the work can be picked up later.
Target: Reticore 0.4.0.

## 1. What users see

With `reticore all` (or `reticore mesh` next to a running `rnsd`), the MeshCore app
(meshcore-open) shows unreadable messages such as:

    MY-NODE-B            Q11POM70ri330SSi2   5:27 PM
    MY-NODE-B            Q11POM80qVV#0SSi2   5:28 PM

They appear in the **direct conversation with the other team member's radio** as soon as
the two radios are MeshCore contacts of each other (for example after exchanging one
ordinary MeshCore message), and in the **private RNS channel** (`<name>: R…`, `<name>: P…`).
They are not a bug, not an attack, and must not be answered. Deleting them in the app has
no effect on Reticulum.

## 2. What they are

They are frames of the Smart MeshCore Interface (the Reticulum interface Reticore
installs, `SmartMeshCoreInterface.py`, pinned commit `5038e02`). Its wire format
(header of that file, "WIRE FORMAT"):

| Marker | Frame | How it travels | Visible in a MeshCore app? |
| --- | --- | --- | --- |
| `R` | an RNS packet or one fragment of it | channel text (`send_chan_msg`) or direct text (`send_msg`) | yes, as text |
| `P` | bind frame (peer discovery) | channel text | yes, in the channel |
| `Q` | completion QUERY / ANSWER / REPORT ("did you get all fragments of packet n?") | direct text; the QUERY is a plain ACKed text message, ANSWER and REPORT use `TXT_TYPE_CLI_DATA` | the QUERY: yes. CLI data: to check |
| (none) | raw binary data fragments | `send_raw_data` (`PAYLOAD_TYPE_RAW_CUSTOM`), no text | no |

Text frames are: one ASCII marker, then a Z85 encoding whose first character is the
pad count (`0`–`3`), then a body whose length is a multiple of 5, using only the Z85
alphabet `0-9 a-z A-Z . - : + = ^ ! / * ? & < > ( ) [ ] { } @ % $ #`.

The two strings above, decoded (2026-11-30):

    Q11POM70ri330SSi2 -> 05 00 01 01 00 ff 00 03 02 00 00
                         v5 QUERY, 1 entry, nonce 1, path_len 0, rate untried,
                         pkt_id 3, frag_total 2, complete 0, bitmap 00
    Q11POM80qVV#0SSi2 -> v5 QUERY, nonce 2, pkt_id 4, frag_total 2

i.e. the other node's interface asking "did you receive both fragments of packets 3 and 4?". The
content of LXMF messages is never in these frames in clear: it is encrypted end to end by
Reticulum, then by MeshCore for direct messages.

## 3. Why the app gets them

coresplitter shares one radio between several TCP clients (meshcore-open on port 5000,
`rnsd` on 5001). By design every client sees every message:

1. **Radio messages are stored and replayed** (`core.rs`, `store_message`, `follow_head`,
   `replay_next_missed`): whichever client pops a message from the radio
   (`CMD_GET_MSG`), coresplitter stores it and delivers it to every other client too.
2. **Outgoing messages are echoed** (`synthesize_contact_echo`,
   `synthesize_channel_echo`): when `rnsd` sends a text frame, the other clients receive a
   synthetic `CONTACT_MSG_RECV` / `CHANNEL_MSG_RECV` copy.
3. **History is replayed on reconnect** from the coresplitter database
   (`~/.local/share/coresplitter`, `/var/lib/reticulum/coresplitter` on the Pi).

## 4. Recognising a frame (no false positives on human text)

`is_rns_frame(text, channel_idx)` is true when:

1. on a channel message: `channel_idx` is the Reticulum channel (index of `channel_name`
   from the `[[Smart MeshCore Interface]]` block, for example 35 / `MY-GROUP`) — then
   every message there is Reticulum, strip the firmware's `"<name>: "` prefix before the
   next checks; or
2. on a direct message, the whole text matches all of:
   - length ≥ 7; `text[0]` in `R P Q`; `text[1]` in `0 1 2 3`;
   - `(len(text) - 2) % 5 == 0`; every character in the Z85 alphabet;
   - the Z85 body decodes, and its header is valid for the marker:
     `R`: `body[0] & 0x3F == 1`; `P`: length 10, `body[0] == 1`, `body[1] in {0,1}`;
     `Q`: `body[0] in 1..5`, `body[1] in {0,1}`.

A human message has to hit an exact length class, use only Z85 characters and carry a
valid version byte to be hidden by mistake: negligible, and the tests below include
near misses.

## 5. Where to filter

### Option A — in coresplitter (recommended)

A per-port flag: clients on the listed ports never see Reticulum frames; `rnsd` (5001)
sees everything. Proposed environment variable, set by Reticore when it starts
coresplitter (PC) or in `reticore-coresplitter.service` (Pi):

    CORESPLITTER_HIDE_RNS_FRAMES_ON=5000

Changes (Rust, on top of the pinned commit `c05c80a`):

1. `protocol`: `is_rns_frame()` (section 4) with unit tests on golden vectors (the two
   strings above, `R` and `P` frames from the interface's `tests/golden/wire_format.json`,
   and near-miss human texts).
2. Message store: a boolean column `rns_frame`, set in `store_message`; the replay query
   for a filtered session adds `AND NOT rns_frame`.
3. Live `CMD_GET_MSG` from a filtered client: when the radio answers with a frame, store it
   (so `rnsd` still gets it through replay) and pop the next message for that client
   (another `GET_MSG`), until a non-frame or `NO_MORE_MSGS`. **The message must never be
   dropped**: the radio hands each message out once.
4. Echoes (`broadcast_to_others`): skip filtered clients when the text is a frame.
5. `MESSAGES_WAITING` to a filtered client only when something it may see is pending.

Reticore side: pass the variable in `start_splitter` and in the unit written by
`svc_install`; `--show-rns-frames` to turn it off for debugging; `reticore status` prints
whether filtering is on. Keep the patch in `pfee-v2/patchs/` and offer it upstream
(github.com/ogarcia/coresplitter) as a pull request; bump the pinned commit once merged.

### Option B — a filtering proxy in Reticore (fallback)

Reticore starts a small Python proxy on port 5000 for the apps, in front of a private
coresplitter port (5002). It parses the companion protocol both ways, and handles the same
cases as A (frame popped by the app → fetch the next one; echoes dropped). No Rust, but one
more process, a second parser of the protocol to maintain, and a little latency. Choose it
only if Option A cannot be merged or maintained.

### Option C — no code (workaround, today)

Ignore or delete these messages. Do **not** remove the other radio from the MeshCore
contacts to hide them: the interface would lose direct delivery (ACKs, raw fragments) and
fall back to the channel, which is slower and still visible.

## 6. Tests to pass (Option A or B)

| # | Test | Expected |
| --- | --- | --- |
| F1 | LXMF exchange C1 ↔ C3 with meshcore-open open on both sides | no `Q…`, `R…`, `P…` message in meshcore-open; LXMF delivered as before |
| F2 | A human direct message, and near misses (`Rapide`, `Q1abcde`, `R0zzzzz`) | shown normally |
| F3 | Close and reopen meshcore-open (replay from the coresplitter database) | still no frames |
| F4 | private RNS channel in meshcore-open during traffic | empty (or the channel hidden) |
| F5 | `rnsd` restarted while meshcore-open stays connected | no message lost: LXMF still delivered |
| F6 | Filter off (`--show-rns-frames`) | frames visible again (debug) |

Measure that delivery times (B6, P2) do not change.
