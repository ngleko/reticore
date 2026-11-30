# Duty cycle: why Reticore caps Reticulum at 6 % (5 % when the radio is shared)

## The rule

The MeshCore **EU/UK Narrow** preset transmits on 869.618 MHz (BW 62.5 kHz), inside the
**869.40–869.65 MHz** sub-band of ETSI EN 300 220. There, each transmitting device is allowed
500 mW e.r.p. and a **duty cycle of at most 10 %, measured over one hour**: 360 seconds of
transmission per hour, per device, whatever the reason for transmitting (own messages, relayed
frames, acknowledgements, adverts).

## Why the defaults are not enough

The Smart MeshCore Interface was developed in the US 915 MHz band, which has no duty-cycle limit.
Its limiter is, in its author's words, *"a self-imposed courtesy limit, not a regulatory compliance
guarantee"*. Defaults:

| Setting | Default | Reticore | Why |
| --- | --- | --- | --- |
| `duty_cycle_window` | 60 s | **3600 s** | The rule is an hourly average. A 60 s window lets bursts repeat every minute. |
| `duty_cycle_max_fraction` | 0.30 | **0.06** (0.05 shared) | See below |
| `duty_cycle_max_fraction_zero_hop` | 0.85 | **same as above** | The rule applies to the transmitter, repeater or not |
| `duty_cycle_exempt_handshake` | yes | **no** | An exempted frame is sent without budget, so it can break the limit |
| `duty_cycle_estimate_bitrate` | 1200 | **250** | Fallback used until the radio reports SF/BW/CR; 250 bit/s overestimates every frame of 9 bytes or more at SF8/BW62.5/CR4-8 |

In simulation, the defaults let a saturating sender occupy 29.6 % (relayed) and 84.2 % (zero hop)
of an hour: 3 to 8 times the legal limit.

## How the cap was chosen

The interface limits its *own estimate* of airtime. The radio firmware keeps the *real* counter
(`tx_air_secs`), which also includes what the interface never sees.

1. **8 % (first patch).** On 20 field sessions published with the interface, the firmware counter
   exceeded the interface's estimate by up to ×1.107 (median ×1.080). 8 % × 1.107 = 8.86 % real.
2. **6 % (hardware test).** In a two-radio load test, the firmware of one radio sends ACKs in answer
   to the other radio's frames. Those ACKs do not go through the limiter: about 1.4 s per minute,
   i.e. +2.3 % of the hour. 8 % + 2.3 % would exceed 10 %, so the cap was lowered to 6 %.
3. **5 % (shared radio).** In `reticore all`, the MeshCore app also transmits on the same radio
   (messages, adverts), outside Reticulum's limiter. Reticore lowers the cap to 5 % in that mode.

At 6 %, Reticulum may transmit about 216 s per hour: roughly 85 short LXMF messages (~2.5 s each at
SF8). When the budget is used up, transmissions wait; Reticulum links may time out (observed after
about 62 s). This is the price of compliance.

## Pitfalls

- **The counter lives in memory.** Restarting rnsd resets it to zero. Do not restart rnsd repeatedly
  during heavy traffic; before a load test, wait until the last hour of transmission is over.
- **Every transmitter needs the same settings.** Install Reticore (or the same configuration) on
  every radio host.
- **Stop rnsd after use.** Pending deliveries to absent peers keep consuming airtime.
- **Outside Europe** the rule may differ: set `RETICORE_DUTY_SOLO` / `RETICORE_DUTY_SHARED` to your
  regulation, never above it.

## Verifying

The firmware counter is the reference. The Smart MeshCore Interface can record it in packet captures
(`packet_capture_enabled = yes`); the verdict of a ≥ 75-minute load test must be ≤ 10 % of every
hour. A limiter driven directly by `tx_air_secs` (planned upstream contribution) would make the
margin unnecessary.

### Result (25 November 2026)

85 minutes of continuous LXMF load between two Heltec V3 radios (MeshCore 1.18.0, EU/UK Narrow,
SF8 / 62.5 kHz / CR 4/8), cap 6 %, firmware counter read every minute:

| Radio | Worst 60-minute window | Share of the hour | Limit |
| --- | --- | --- | --- |
| Sender | 228 s | 6.33 % | 10 % |
| Receiver (ACKs, proofs) | 79 s | 2.19 % | 10 % |

Verdict: **compliant**. The interface's estimate (216 s) was 5.6 % below the firmware counter, so a
6 % cap gives about 6.3 % real airtime.

What it costs: the first 11 kB message was delivered in 157 s and used most of the hour's budget.
The next ones were held by the limiter for up to 41 minutes, longer than LXMF waits, and failed
(1 of 14 delivered). Over LoRa, keep Reticulum to short messages (text, around 1 kB) and send files
over IP.
