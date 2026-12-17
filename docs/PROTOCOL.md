# xTool Device Protocols

Network protocol reference for every xTool laser, engraver, fiber-laser
welder and inkjet printer covered here. Two primary sources:

- **xTool Studio** Windows app (`resources/exts.zip/<model>/index.js`,
  v3.70.90 at the time of writing) — current, ships per-model JS bundles
  for all 20 known devices including the recent P3, F2 family, MetalFab
  (HJ003), F1 Ultra V2 (GS003), Apparel Printer (DT001). The auto-extracted
  api tables in each family section come straight from these bundles.
  Cloud firmware IDs use the `atomm` domain with `xTool-*` prefixes (see
  [Cloud content IDs](#cloud-content-ids-and-machine_type-per-model)).
- **Live probes against an xTool S1** — the only hardware on hand. Used
  to confirm command/response shapes (e.g. M1109/M1113/M2240 replies)
  and to validate flash flows.

Older xTool **XCS Android** APK bundles (`assets/exts/<model>/index.js`)
were the earliest source and remain useful for cross-checking the
legacy `xcs-*-firmware` cloud namespace; they're no longer the primary
reference. Cross-checks against community projects
([Doormat1/XTool_D1_HA](https://github.com/Doormat1/XTool_D1_HA),
[BassXT/xtool](https://github.com/BassXT/xtool),
[1RandomDev/xTool-Connect](https://github.com/1RandomDev/xTool-Connect/blob/master/XTOOL_PROTOCOL.md))
filled in the few bits encrypted in the XCS APK by Pairip.

## Protocol families

Four transport flavours. Studio's own naming uses `S1` / `V1` / `V2`
(per `protocolName` field in the `connectWithRetry` factory) plus the
D-series HTTP-write + WS-status-push hybrid that Studio bundles with
V1 via different `connectConfigs` flags (`channelType: "serial"` on
USB, `needConnectAlive: false`, no heartbeat).

| Family | Studio name | Models | Transport | Port(s) |
|---|---|---|---|---|
| `s1` | `S1` | S1 | bidirectional WebSocket G-code RPC + HTTP fallback | 8081 (WS), 8080 (HTTP) |
| `d_series` | `V1` (variant) | D1, D1 Pro, D1 Pro 2.0 | HTTP write + read-only status-push WebSocket | 8080 (HTTP), 8081 (WS) |
| `rest` | `V1` | F1, F1 Ultra, F1 Ultra V2 (GS003), F1 Lite (GS005), F2 (GS006), F2 Ultra (GS004-CLASS-4), F2 Ultra Single (GS007-CLASS-4), F2 Ultra UV (GS009-CLASS-4), M1, M1 Ultra, MetalFab (HJ003), P1, P2, P2S, P3, Apparel Printer (DT001), Apparel Printer Plus (DT003) — V1-firmware path | HTTP REST (JSON) | 8080 (main), 8087 (firmware), 8329 (camera) |
| `ucp` | `UCP` | C1 (DQ003, cutting plotter with a print head) — see [UCP protocol](#ucp-protocol-c1-dq003) | Connect-RPC (JSON) over HTTPS; unary calls and server streams | 23333 (https) |
| `ws_v2` | `V2` | V2-firmware line — see [WS-V2 firmware activation thresholds](#ws-v2-firmware-activation-thresholds) below; includes Retail Marker (GS008), F2 Ultra UV Class 1 (GS009-CLASS-1), and M2 (JS002, multi-tool laser + inkjet — see [M2 protocol](#m2-protocol)) all added in Studio v1.7.23; O1 Omni (DT002, UV / DTG printer — see [O1 Omni protocol](#o1-omni-protocol-dt002)); X1 (JS001, see [X1 protocol](#x1-protocol-js001)) | TLS WebSocket request/response API + push events; three concurrent channels (`function=instruction` / `file_stream` / `media_stream`) | 28900 (wss); M2 additionally serves a live camera stream on 8089 |

V1- and V2-firmware lines for the same hardware coexist. Studio's
discover worker tells them apart by the reply alone: the encrypted V2
reply means V2 firmware, the legacy UDP (or HTTP) reply V1. It never
probes port 28900, which a V1 firmware can open too (F1 40.51.013). See
[WS-V2 protocol](#ws-v2-protocol-tls-websocket-rpc--push) below for the
full V2 wire contract.

All four are **local-only**. The cloud is only contacted for firmware
update checks and firmware-image downloads.

### WS-V2 firmware activation thresholds

The V2 communication framework rolled out per-model on different
firmware versions. Devices on or above the listed version answer the
encrypted multicast discovery + WS-V2 request/response API on port
28900; devices below stay on the legacy REST family on port 8080.
Versions sourced from the cloud's "Communication Framework Upgrade"
release notes published on `api.xtool.com/efficacy/v1/package/version/latest`.

| Model | Min V2 firmware | Notes |
|---|---|---|
| F1 | `40.51.020.04` | Communication framework upgrade. Breaks LightBurn + XCS Mobile. |
| F1 Ultra | `40.52.016.05` | Communication framework upgrade. Breaks LightBurn + XCS Mobile. |
| F1 Ultra V2 (GS003) | `40.53.007.05` | Communication framework upgrade. Breaks LightBurn + XCS Mobile. |
| F1 Lite (GS005) | `40.55.020.04` | Communication framework upgrade. Breaks LightBurn + XCS Mobile. |
| F2 (GS006) | `40.56.021.08` | Numbering aligned with the V2 family; release notes mention only flame-detection + bug-fixes. |
| F2 Ultra (GS004-CLASS-4) | `40.54.020.05` | Core system framework + protocol upgrade. Studio v1.4+ required. |
| F2 Ultra Single (GS007-CLASS-4) | `40.57.020.05` | Core system framework + protocol upgrade. Studio v1.4+ required. |
| F2 Ultra UV (GS009-CLASS-4) | `40.130.021.02` | Numbering aligned with the V2 family. |
| M1 | `40.18.x` | Communication framework upgrade observed on `40.18.026.00.ht3`. Exact rollout threshold not published — Studio bundle exposes the V2 surface (`/v1/parts/control`, `/v1/peripheral/param`, `/v1/platform/accessories`). |
| M1 Ultra | `40.41.017` | Communication framework upgrade. Breaks XCS Mobile. |
| P2 | `40.x` | Studio bundle exposes the V2 surface alongside the legacy REST one. Exact rollout threshold not published. |
| P2S | `40.22.011.06` | Communication framework upgrade. Breaks LightBurn + XCS Mobile. |
| P3 | `40.23.006.03` | Ships V2-only. ⚠️ Update can take 10–15 min. |
| MetalFab (HJ003) | `40.70.013.4` | Studio v1.6+ required. |
| Apparel Printer (DT001) | `40.100.025.03` | Includes manual ink-stack calibration + alignment-reset features. |
| Apparel Printer Plus (DT003) | — | V1 and V2 firmware. Studio's DT003 bundle uses the DT001 routes, without `/peripheral/powder_loop`, `/peripheral/speaker` and `/inkStackCali/start` (each with and without `/v1`). |

V1-firmware lines that have **not** moved to V2 yet: D1 / D1 Pro /
D1 Pro 2.0 (D-series stays on legacy REST + push-WS), P1, S1
(S1 has its own `ws_mcode` family unrelated to V1/V2).


## Discovery

xTool Studio runs **two** discovery flows in parallel — V1 (legacy
plain UDP) and V2 (encrypted multicast). Source of truth:
`xTool Studio/resources/app.asar` →
`.vite/build/discover-worker.d0392b78.cjs`. Two classes coexist:
`LegacyMulticastServer` (V1) and `MulticastServer` (V2). Either may
fire first, so a robust client mirrors both and dedupes by IP.

### Discovery V1 (legacy plain UDP, port 20000)

V1-firmware devices (S1, D-series, plus any F1/M1/P2/F2 still on V1
firmware) listen on UDP/20000 for a JSON probe. Studio's
`LegacyMulticastServer` class is the reference implementation.

#### Targets

- Multicast: `224.0.1.77:20000` (`MULTICAST_ADDRESS` in Studio's
  source — primary path).
- Broadcast: `255.255.255.255:20000` (fallback / supplementary; some
  network setups drop multicast).
- Unicast: `<targetIP>:20000` (manual-IP probe — Studio's
  `sendUnicastMessage` helper).

#### Request

Studio's `createDiscoveryMessage` produces the full envelope:

```json
{
  "ip":        "192.168.1.42",
  "port":      54218,
  "requestId": 1735063457123
}
```

- `ip` is the host machine's own LAN address (useful to the device
  if it ever has to send something other than the unicast reply).
- `port` is the local UDP socket's ephemeral port (the device
  echoes the reply back to it).
- `requestId` is a millisecond-precision timestamp; the response
  must echo the same value so the client can correlate.

A bare `{"requestId": <n>}` also works — older firmware revisions
ignore `ip`/`port` and reply to the UDP source address regardless.

#### Reply (unicast back from device)

```json
{
  "requestId": 1735063457123,
  "ip":        "192.168.1.10",
  "name":      "xTool S1",
  "version":   "V40.32.013.2224.01"
}
```

#### Retry pattern

Studio repeats the probe **3 times with a 3 s delay between
attempts** (`CONFIG.UDP_COUNT=3, UDP_DELAY=3000`). The total
discovery window is ~9 s. A `TCP_TIMEOUT=1500` is used by the
parallel HTTP-version sanity check on the unicast manual-IP flow.

#### Response correlation

The client maintains a set of in-flight `requestId` values and
ignores replies whose `requestId` is not in the set. This lets the
4-way multi-fire (broadcast + multicast + unicast retries) coexist
without double-counting devices.

### Discovery V2 (encrypted multicast)

V2-firmware devices (per-model thresholds in
[WS-V2 firmware activation thresholds](#ws-v2-firmware-activation-thresholds)
above) **do not** answer the plain V1 probe. They expect an
AES-256-CBC encrypted `deviceFind` envelope on the multicast network.

#### Targets

Broadcast — send to all four:

```
224.0.0.251:5353     link-local, TTL 1
224.0.0.252:5354     link-local, TTL 1
239.0.1.251:25353    private,    TTL 4
239.0.1.252:25354    private,    TTL 4
```

Unicast (manual IP) — send to both:

```
<targetIP>:25353
<targetIP>:25454       (note: 25454, NOT 25354)
```

#### Socket layout

xTool Studio's `MulticastServer.initReceivers` binds **four RX sockets**
— one per multicast port — each joined to its corresponding group via
`IP_ADD_MEMBERSHIP` and using `SO_REUSEADDR`. A separate **TX socket**
on a random ephemeral port handles outbound sends + receives unicast
replies.

```
RX 0.0.0.0:5353   join 224.0.0.251
RX 0.0.0.0:5354   join 224.0.0.252
RX 0.0.0.0:25353  join 239.0.1.251
RX 0.0.0.0:25354  join 239.0.1.252
TX 0.0.0.0:<rand>           (sends + accepts unicast replies)
```

Without the four RX sockets bound to the well-known ports, the kernel
silently drops multicast replies destined for `5353` etc. — group
membership alone is not enough. The TX socket alone catches only the
unicast leg of a reply.

#### Encryption

- AES-256-CBC, PKCS#7 padding.
- 16-byte random IV prepended to ciphertext (sent over the wire as
  `IV ‖ ciphertext`).
- **Two distinct 32-byte AES-256 keys**:

  ```
  primaryKey = "makeblockmakeblockmakeblock-2025"   // outbound encrypt
  commonKey  = "makeblocsdbfjssjkkejqbcsdjfbqlla"   // inbound decrypt
  ```

  Studio's `MulticastServer.encryptData(json, primaryKey)` /
  `decryptData(msg, commonKey)` use them asymmetrically. Encrypting
  the outbound handshake with `commonKey` (or decrypting the response
  with `primaryKey`) yields a packet the device silently drops.

  The body's `data.key` field stays at `commonKey` — that is the key
  the device will use to encrypt its reply. Only the outer AES
  wrapping on the outbound leg uses `primaryKey`.

#### Request payload (plaintext, encrypted with `primaryKey` before send)

```json
{
  "type": "deviceFind",
  "method": "request",
  "data": {
    "version":    "1.0",
    "clientType": "atomnClient",
    "requestId":  <uint32 random>,
    "key":        "makeblocsdbfjssjkkejqbcsdjfbqlla"
  }
}
```

#### Response payload (decrypted with `commonKey`)

```json
{
  "type":   "deviceFind",
  "method": "response",
  "data": {
    "requestId":       <echo>,
    "ip":              "192.168.x.x",
    "deviceIp":        "<usually same as ip>",
    "deviceName":      "xTool F1",
    "version":         "1.0",
    "deviceCode":      "F1",
    "deviceId":        "<uuid>",
    "deviceSn":        "<serial>",
    "key":             "<per-device key, informational>",
    "netType":         "WIFI",
    "firmwareVersion": "40.51.xxx",
    "platformVersion": "..."
  }
}
```

`deviceName` may separate words with underscores instead of spaces
(`xTool_F1_Ultra` on F1 Ultra firmware 40.52.018).

The device's per-response `key` field is informational — Studio
decrypts everything with the static `commonKey`. The richer field set
(`deviceSn`, `deviceCode`, `firmwareVersion`) lets a client populate
the config entry's `unique_id` straight from discovery.

#### Deployment caveats

Common LAN-side reasons V2 discovery fails:

- **Docker without `network_mode: host`** — multicast does not cross
  the bridge to a container. Either run HAOS / supervised, or expose
  the container on the host network.
- **Multi-NIC host** — `INADDR_ANY` joins the multicast group on the
  default route's interface. On a host with both Docker bridge and
  LAN, the join can land on the wrong NIC. Workaround: explicit
  `IP_MULTICAST_IF` per RX socket.
- **Firewalls / managed switches** that block IGMP or drop traffic on
  the V2 multicast ports.
- **Sleep / power state** — V2 firmware may pause the encrypted
  responder while the device is in the deepest sleep tier. Wake the
  device first.

When discovery cannot identify a device, fall back to a manual model
picker: the user supplies the IP and selects a model + firmware-
generation entry (e.g. ``F2UltraUV`` on V2 firmware) from a
registry-driven dropdown, and the client jumps straight to the
per-protocol handshake (port-28900 TLS WS for V2, REST/8080 for V1,
M-code WS/8081 for S1, …). UDP discovery is a hint, not a hard
requirement.


---

## WS M-code protocol (S1)

The S1 exposes:

- WebSocket on port 8081 — bidirectional G-code dialect
- HTTP on port 8080 — system queries, firmware upload, command fallback

### WebSocket framing

Each frame is one line of ASCII text terminated with `\n`. Requests are
M-codes (e.g. `M222`); replies start with the same M-code echo. Push frames
arrive unprompted whenever device state changes.

Push frames currently handled (cached in `_push_state`):

- `M222 S{n}` — work-state changes
- `M810 "<name>"` — job filename changes
- `M340 A{n}` — alarm state changes
- `M15 A{n} S{n}` — air assist + light active

Sending `M2211` triggers the device to push a full state burst (all
M-codes listed above) — useful as a cheap state refresh without a full
`M2003` round-trip.

### XCS Compatibility Mode

The XCS desktop app holds the WebSocket exclusively — when it connects,
the device kicks any other WS client. A typical detection / fallback
strategy:

- ≥ 3 disconnects within 30 s while a session lasted < 10 s ⇒ assume
  XCS has taken over the WS slot.
- While XCS holds the WS, control writes still work via `POST /cmd` over
  HTTP (port 8080) — see the HTTP endpoints section below.
- A recovery probe (e.g. every 60 s) tests whether the WS is free
  again; two clean status queries in a row are a reliable signal.

### M-code reference (S1)

Conventions: `{x}` = integer, `{x.y}` = float, `"…"` = quoted string.
Codes marked **(WS-only)** do not work via HTTP `/cmd`.

#### Queries

| Code | Response | Meaning |
|---|---|---|
| `M222` | `M222 S{n}` + push burst of state | Work state code (see status table below) |
| `M2003` | JSON: `{"M310":..., "M100":..., "M116":..., "M99":..., "M1199":..., "M2099":..., "M1098":[...]}` | Full device info dump |
| `M100` | `M100 "<name>"` | Device name |
| `M99` | `M99 V<x>.<y>...` | Main MCU firmware version |
| `M1199` | (in M2003 only) | Laser MCU firmware version |
| `M2099` | `M2099 V<x>.<y>... B<n>` | ESP32 / Wi-Fi firmware version |
| `M310` | `M310 "<serial>"` | Serial number |
| `M2002` | `M2002 "<ip>"` | Device IP |
| `M223` | `M223 X<mm> Y<mm> Z<mm>` | Workspace dimensions (S1: `498 × 330 × 58`) |
| `M116` | `M116 X<type> Y<watts> B<producer> P<process_type> L<laser_tube>` | Laser module info |
| `M27` | `M27 X<mm> Y<mm> Z<mm> U<mm>` | Current head position (int) |
| `M105` | `M105 X<mm.mm>Y<mm.mm>Z<mm.mm>` | Current position (float) |
| `M303` | (similar) | Laser coordinates |
| `M13` | `M13 A<0–100> B<0–100>` | Fill light brightness (A/B channels) |
| `M15` | `M15 A<0/1> S<0–4>` | Light active + air-assist gear |
| `M340` | `M340 A<0/1/2>` | Flame alarm sensitivity (0=high, 1=low, 2=off) |
| `M343` | `M343 S<n>` | Fire-detection level |
| `M7` | `M7 S<0/1> N<0/1> D<seconds>` | Smoking fan state |
| `M21` | `M21 S<0/1>` | Buzzer state |
| `M318` | `M318 N<0/1>` | Move stop state |
| `M1099` | `M1099 T<seconds>` | Air-assist close delay |
| `M810` | `M810 "<filename>"` | Current job filename |
| `M815` | `M815 T<seconds>` | Job time |
| `M321` | `M321 S<0/1>` | SD card present |
| `M362` | `M362 S<0/1>` | "xTouch" connected — refers to S1's **built-in** 3.5" touch panel, not an accessory; in practice always `S1`. Constant retained as documentation; no entity. |
| `M1098` | `M1098 "<v0>","<v1>",...` | Accessories with firmware versions (10-element array) |
| `M54` | `M54 T<0/1/2>` | Riser base / heightening kit |
| `M2008 A1` | `M2008 A<work_s> B<jobs> C<standby_s> D<runtime_s>` | Lifetime statistics. **Bare `M2008` returns nothing — needs `A1` (or any single param)** |
| `M9098` | `M9098 [...]` JSON-ish list | Bluetooth dongle: connected-accessories snapshot. ⚠️ Used by Studio on V2 / REST / D-series via the `/passthrough` tunnel. **S1 firmware does not expose this M-code in a usable shape over raw WS**.

#### Control

| Code | Effect |
|---|---|
| `M22 S0` | Resume job |
| `M22 S1` | Pause job |
| `M22 S3` | Enter firmware-upgrade mode |
| `M108` | Cancel job |
| `M111 S2` / `S3` / `S7` | Home Z / XY / all axes |
| `M340 A<0/1/2>` | Set flame-alarm sensitivity |
| `M343 S<n>` | Set fire level |
| `M21 S<0/1>` | Beeper on/off |
| `M318 N<0/1>` | Move stop on/off |
| `M7 N<0/1> D<seconds>` | Smoking fan on/off + duration |
| `M1099 T<seconds>` | Set air-assist close delay |
| `M13 A<0–100> B<0–100>` | Fill light brightness |
| `M2211` | Trigger full-state push (cheap refresh) |

#### Z-probe / measure-mode M-codes (not implemented)

The S1 has a motorized Z-probe pin behind the laser carriage. The XCS app
exposes it via a `measure()` flow:

```
M312 S1            # enterMeasureMode
M311 S0            # startMeasure (device pushes M313 X<>Y<>Z<> + M311 S2)
# afterMeasure:
G0 Z-2 F900
G0 X<rx> Y<ry> F12000   # park at xTouchResetPos (M366 reply)
M311 R0            # resetFocusModel
M312 S0            # exitMeasureMode
```

Relevant M-codes are `M311 S0/R0`, `M312 S0/S1`, `M313`, `M366`, `M110`.
On the live S1 the full sequence could not be reliably reproduced over
either the WebSocket or HTTP `/cmd` channel — the measurement either
silently no-ops or partially executes without retracting the pin.

#### M222 work-state codes

| Code | Status | Notes |
|---|---|---|
| 0 | initializing | |
| 1, 3 | idle | |
| 2 | wifi_setup | Soft-bricked into setup mode if accidentally triggered |
| 4 | error_limit | |
| 7, 22 | error_laser_module | |
| 9, 20 | error_limit | also fire-alarm trigger |
| 10 | measuring | |
| 11 | frame_ready | |
| 12 | framing | |
| 13 | processing_ready | |
| 14 | processing | |
| 15 | paused | |
| 16 | firmware_update | |
| 17 | sleeping | |
| 18 | cancelling | |
| 19 | finished | |
| 21 | error_laser_control | |
| 24 | measure_area | |
| (TBD) | error_fire_warning | Stage-1 flame detect (firmware logs `fire first happened alarm`) — exact S-code unconfirmed |

#### Codes present in firmware but not on the documented wire path

| Code | Format | Likely meaning |
|---|---|---|
| `M105` | `X<mm.mm>Y<mm.mm>Z<mm.mm>` | Float position (alt to M27) |
| `M223` | `X<mm> Y<mm> Z<mm>` | Workspace dims (now used) |
| `M307` | `X<n> Y<n>` | Steps/mm or motion config |
| `M315` | `N<float>` | Sensor reading |
| `M319` | `X<n> Y<n> Z<n>` | Origin offset |
| `M326` | `N<n>` | State |
| `M346` | `S<n>` | State |
| `M365` | `A<f> B<f>` | Calibration values |
| `M370` | `N<n>` | State |
| `M535 S1` | `M535 U<float>` | Voltage / sensor |
| `M2005` | `S<n>` | Counter (uptime?) |
| `M2009` | `A<n> B<n> C<n> D<n> E<n>` | Multi-state |
| `M2033`, `M2036`, `M2109` | `S<n>` | Settings |

#### S1 M-codes mapped to xTool Studio API names (newly identified)

xTool Studio's `exts/S1/index.js` exposes named axios apis whose `cmd:`
strings reveal the purpose of many otherwise-opaque codes:

| Code | xTool Studio api name | Notes |
|---|---|---|
| `M345 T<n>` | (in M2003 dump) | flag; default `T=1` — usbKey/USB connected? |
| `M362 S<n>` | xTouchConnected | always `S1` on built-in touch panel |
| `M363 S0/S2/S3/S4/S5` | multi-point measurement state | `S0`=reset, `S2`=success, `S4`=failure |
| `M366 X<f> Y<f>` | xTouchResetPos | parked-pin coordinates for Z-probe (see Z-probe section) |
| `M372` | handleReceiveMultiPoint | multi-point measurement result push |
| `M1109` | getRedCrossInfo | Red-cross laser pointer calibration. Live S1 reply: `M1109 A<bottomX> B<bottomY> C<topX> D<topY> E<maxZ>` (e.g. `A-0.399 B21.641 C0.241 D20.281 E58.000`). X/Y offsets at Z=0 and Z=`maxZ` (workspace height in mm); used to compensate parallax of the red-cross pointer. |
| `M1113` | getZOffset (xtouchOffsetStr) | xTouch (Z-probe pin) X/Y offset from the laser nozzle. Live S1 reply: `M1113 X<x> Y<y>` (e.g. `X21.761 Y21.479`). The pin sits offset from the laser axis; this value lets the host compensate position when reporting/storing the measured Z. |
| `M2240` | lightInterference | Ambient-light interference detector configuration. Live S1 reply: `M2240 A<f> B<f> C<n> D<n> M<f> P<f> I<n>` (e.g. `A0.500000 B0.800000 C50 D50 M300.0 P0.6 I0`). Read-only PID-style coefficients used by the flame-alarm subsystem to discriminate real flame from ambient light flicker. |
| `M322` | canWriteData | gate for file uploads (`R0`/`R1` reply) |
| `M325 S<n>` | setFileTransferStatus | multi-block upload control |
| `M328` | cancelWriteFile | abort in-flight upload |
| `M329` | exportLog | trigger device-side log export |
| `M2503` | (literal constant) | placeholder/test |
| `M807 N<n>` | enterBoot / loginOutBoot | bootloader entry/exit |
| `M9032` | getPurifierV3RCVersion | **V3** AP2 purifier remote-controller version (newer than V2) |
| `M9033` | getPurifierInfo | V3 purifier full status (replaces M9039 V2 push) |
| `M9039` | getPurifierState | **V2** AP2 purifier |
| `M9043` | (V3 purifier reserved) | unknown |
| `M9046 S<n>` | setPurifierV3Buzzer | toggle V3 purifier buzzer |
| `M9055 W<n> A<n> B<n> C<n>` | filter usage report | which / total / used (V3) |
| `M9064 <A\|B><gear>` / `M9064 <A\|B><gear> C<mode>` | setFanGear / setFanGearV3 | duct-fan gear (IF2 / IF2 2.0; see the IF2 2.0 notes below) |
| `M9066` | updateOptimizeFan | (re)trigger fan optimisation |
| `M9079 S<n>` | setFanBuzzer | duct-fan buzzer |
| `M9081` | setDuctMotorStallDebug | debug stall detection |
| `M9082` | getFanInfo | duct-fan diagnostic snapshot |
| `M9085 T<seconds>` | setFanV3RunDuration | V3 fan post-run timer |
| `M9091 E0/E1` | BLE scan | dongle |
| `M9092 T<ms>` | BLE list nearby | dongle (already documented) |
| `M9093 A<MAC> B<n>` | BLE pair | dongle |
| `M9097 A<MAC>` | BLE probe | dongle |
| `M9098` | BLE connected snapshot | dongle (V2 / REST / D-series only — S1 firmware doesn't serve this in a usable shape) |
| `M9112` | setBluetoothUnbind | dongle: forget paired device |
| `M9258` | resetFilterWorkTime | reset purifier filter timer |

Studio sends most V3-purifier / duct-fan codes wrapped in the
`uart485` + F0F7 `/passthrough` tunnel (see the BT accessory
subsystem section). **The S1 firmware does not expose
`/passthrough`** — on this family BT-accessory M-codes have to
ride the raw M-code WS directly, and most of the codes below
the firmware silently rejects over that channel. Listed here
for completeness; only `M9039` push frames + the `M1098` slot
array are actually serviceable on S1.

#### Codes verified dangerous — DO NOT SEND

| Code | Effect |
|---|---|
| `M341 S1` | Sends device into `wifi_setup` state (must power-cycle) |
| `M9006 A1` | Crashed WebSocket / forced reboot |
| `M120 A1.1`, `M2810` | Suspicious responses, avoid |
| `M9097` (no MAC) | BLE probe expects ``A<MAC>`` argument — observed to kick the WS / require a reconnect when invoked bare. Only call with a valid paired MAC. |

#### Codes still unverified (do not call blindly)

The following S1 M-codes appear in xTool Studio's bundle but have
not been exercised on a live device. Empirically one of them in
the set kicks the WS — pending bisection. Treat as
"unsafe to call without a controlled retest":

- `M2000`, `M2001`, `M2008` — version / config queries (purpose
  not yet decoded)
- `M9006`, `M9043`, `M9046`, `M9055`, `M9066`, `M9085`,
  `M9091`/`M9092`/`M9093`, `M9112` — accessory / pairing flow
  helpers. ``M9006 A1`` is already flagged as crashing the WS;
  the rest haven't been tested.

#### HTTP probes verified dangerous

- `GET /system?action=<unknown>` (e.g. `list` / `info` /
  `status` / `get_alarm` / `get_dev_info` / `get_machine_info`).
  The WiFi-MCU drops the connection (empty reply) and one of
  these calls was observed to flip S1 into `FIRMWARE_UPDATE`
  status (code 16) for ~6 seconds before it returned to `IDLE`
  on its own. Stick to the four whitelisted actions documented
  in the `/system?action=<name>` table — `version`,
  `socket_conn_num`, `get_upgrade_progress`, `get_dev_name`.

### HTTP endpoints (S1, port 8080)

#### `POST /cmd` — fire-and-forget M-code execution

Used by XCS Compatibility Mode for writes only. Body is the raw M-code
text. Response is always `{"result":"ok"}` regardless of what the M-code
actually did. **Replies (state values) come back via WebSocket push frames,
never on the HTTP response.** Don't use this for queries.

#### `GET /system?action=<name>`

| `action` | Response | Used? |
|---|---|---|
| `version` | ESP32/Wi-Fi firmware version (NOT main MCU — same as M2099) | yes (only as fallback) |
| `socket_conn_num` | active WS connection count | yes |
| `get_upgrade_progress` | `{"curr_progress":"<n>","total_progress":"<n>"}` | **yes** (real flash progress during install) |
| `get_dev_name` | (forwards to WS, garbled) | no |

Other `get_*` actions return empty.

#### Other endpoints

| Path | Method | Purpose | Used? |
|---|---|---|---|
| `/index.html`, `/favicon.ico` | GET | Web UI | no |
| `/burn` | POST multipart | Multi-board firmware flash with `burnType` + `M22 S3` prelude | **yes** (S1) |
| `/upgrade` | POST multipart / GET HTML | Single-blob firmware upload (alternative to `/burn`) | **yes** (REST models, fallback path) |
| `/upload`, `/gcode/*`, `/delete/gcode/*`, `/frame.gcode`, `/tmp.gcode` | POST/DELETE | Job file workflow — upload G-code, set frame, run | no (not implemented yet) |
| `/parts` (GET) | GET | Always returns `{"result":"ok"}`. POST → `405 "Request method for this URI is not handled by server"`. Stub with no data surface — confirmed on S1 40.32.x. | no |
| `/peripherals` (GET) | GET | Same shape as `/parts` — unconditional `{"result":"ok"}`, no data. | no |
| `/system` (no `action`) | GET | Unconditional `{"result":"ok"}` — only the explicit `action=...` variants above carry data; unknown actions drop the connection (empty reply). | no |
| `/sdcard` | GET | `404 "This URI does not exist"`. The `/sdcard/` prefix is for file-server transfers (`/sdcard/<file>`), not a directory listing. | no |
| `/net/get_ap_list`, `/net/set_wifi`, `/net/setWifi`, `/net/wifi_mode` | GET/POST | Wi-Fi reconfiguration | no (risky) |
| `/dev/console`, `/dev/uart`, `/dev/secondary` | n/a | Internal device file paths | no |

#### Firmware-level structure (decompile)

S1 firmware is a three-binary bundle distributed through xTool's
cloud-update API as `xTool-d2-firmware`:

| Board ID | File | Size | Hardware | Notes |
|---|---|---|---|---|
| `xTool-d2-0x20` | `xtool_d2_gd470_*.bin` | ~430 kB | GD32 Cortex-M (Main MCU) | M-code parser + motion / peripheral state machine |
| `xTool-d2-0x21` | (laser-mcu) | ~30 kB | Laser MCU co-processor | Small set of M-codes (`M115`/`M116`/`M340`/`M1100`-`M1116`/`M1198`-`M1199`/`M98`); firmware-version reporting |
| `xTool-d2-0x22` | `xtool_d2_esp32_s3_app_*.bin` | ~930 kB | ESP32-S3 (Wi-Fi MCU) | Runs the actual HTTP + WebSocket server via ESP-IDF `httpd_ws` |

The Wi-Fi MCU exposes the HTTP routes listed above. The Main MCU
holds the symbolic state-token table that maps `M222 S<n>` codes
to readable names. Tokens visible in the decompile (some still
unmapped to documented semantics):

- Standard work states: `IDLE`, `WORKING`, `FINISH`, `PAUSE`,
  `START`, `SLEEP`, `WORK_READY`, `FRAME_READY`, `FRAME_ONLINE`,
  `PREPARE_DATA`, `PREPARE_STOP`, `TESTING`, `UPGRADE`,
  `MEASURING` / `MEASURE_AREA` (via `BASEPLATE`).
- Errors / faults: `ERROR`, `FLAME_WARNING`, `MACHINE_TILT`,
  `MACHINE_MOVING`, `TROGGER_LIMIT` (sic — firmware typo for
  TRIGGER), `LIGHTBURN` (LightBurn-mode flag).
- Comm-state pushes: `LASER_COMM_STATE`, `WIFI_COMM_STATE`,
  `NETWORK_STATE`, `WIFI_CONFIG` — fired by the Main MCU as
  unsolicited WS frames when the corresponding subsystem changes
  state.
- Capability flags: `FACILITY_SUPPORT_BLE_PURIFIER_V2` — Main
  MCU exposes a capability hint for V2-protocol BT purifiers
  (separate from the older `M9039` push path).
- Mode helpers: `ACTIVE_REPORT` (active-reporting flag),
  the M-code-handler module name, `SYSTEM_MODE_IDLE`,
  `UPGRADE_MODE_STATE_IDLE`, `ERROR_MODE_STATE_IDLE`,
  `TRANSFER_FILE`, `POSITION`, `POWERON`.

#### Studio `/v1/*` envelopes on S1 — Studio doesn't actually send them

xTool Studio's S1 bundle (`/tmp/xtool-exts/S1/index.js`) *contains*
a number of `/v1/*` envelope routes (`/v1/device/configs`,
`/v1/peripheral/param`, `/v1/platform/accessories/list`, the
`/v1/project/*` namespace with `accessory/list`, `accessory/status`,
`accessory/link_status`, `accessory/message`,
`accessory/message_update`, `accessory/upgrade-progress`,
`device/accessory/control`, `api/mcode`).

These routes are gated by `useV2Platform()` which resolves to
`kF.includes(this.channel.deviceCode)` with
`kF = ["JS002", "JS001"]`. S1's `deviceCode` is `MD2`, so
`useV2Platform()` is **always false on S1** and Studio never
actually emits any of these envelopes during an S1 session — they
are shared-bundle scaffolding for the genuinely V2-platform
devices.

Live-probed regardless against S1 firmware 40.32.x — every route
returns `HTTP 404 "This URI does not exist"` across all method
combinations (GET / POST / PUT) and body shapes (`{}`, full
payload, raw M-code text). JSON envelopes of the form
`{"path":"/v1/...","method":"GET"}` sent over the M-code WS
(port 8081) are silently dropped too. The S1 firmware exposes
neither shape.

Implication: every accessory / device-info query on S1 rides the
raw M-code WS or one of the documented HTTP routes (`/cmd`,
`/system?action=...`, `/burn`, `/upgrade`, `/upload`, `/net/...`).

#### Studio "push" mechanics (client-side)

Studio's S1 bundle uses several names that look like firmware
push channels but are mostly internal Electron message-bus
plumbing. Documented here only so an audit doesn't mistake them
for new firmware events:

| Studio name | What it actually does |
|---|---|
| `pushAlarmModal` | Stacks alarm codes into an in-memory error-table for the UI's modal |
| `pushProcessingStatusToMessageCenter` | Renderer-side notification (job finish / disconnect) |
| `notifyFirmwareUpgrade` | IPC into the Electron main process to confirm a firmware upload |
| `broadcastEvent` / `broadcastEventToAllTabs` | Pub-sub between Studio renderer tabs |
| `messageChannel`, `messageType`, `messageUuid` | Identifiers for the in-app message center |
| `SocketReport` / `_handleReportedData` | Real firmware-side push entry point — wraps the unsolicited WS frames (`M222`, `M340`, `M810`, `M9039`, …) |
| `_handleReportedDataForV2Platform` | Alt path used when Studio detects the device speaks V2 envelopes; routes accessory-progress / message-report into the same UI surface |
| `triggerReport` | Studio API verb that forces the firmware to emit a `SocketReport` burst (equivalent of sending `M2211`) |
### Data parsing (S1)

#### M2003 — full device info

Body is JSON keyed by M-code numbers:

```json
M2003{
  "M310": "MXDK0DD3...",
  "M100": "xTool S1",
  "M116": "X0Y20B1P1L3",
  "M99":  "V40.32.013.2224.01",
  "M1199": "V40.208.003.3D28.01 B1",
  "M2099": "V40.32.013.2224.01 B1",
  "M1098": ["", "", "V40.208.003.3D28.01 B1", "", ...]
}
```

#### M116 — laser module info

`X{type}Y{watts}B{producer}P{process_type}L{laser_tube}` — for example
`X0Y20B1P1L3` = type 0 (Diode), 20 W, producer 1, process type 1, laser
tube 3. `type` and `power_watts` together produce a human-readable
description (e.g. `"20W Diode"`, `"2W Infrared"`).

#### M2008 — lifetime statistics

Two formats observed in firmware:

```
M2008 A<work_s> B<jobs> C<standby_s> D<runtime_s>
M2008 A<curr>:<total> B<curr>:<total> C<curr>:<total> D<curr>:<total>
```

The simple form is what the device emits in response to a bare
`M2008 A1` query. The paired form appears in firmware strings but the
exact command argument that emits it has not been confirmed.

#### M1098 — accessories

Comma-separated quoted strings. Each position represents a fixed accessory
slot:

| Index | Accessory |
|---|---|
| 0 | Purifier |
| 1 | Fire extinguisher |
| 2 | Air pump 1.0 |
| 3 | Air pump 2.0 |
| 4 | Fire extinguisher v1.5 |

Non-empty values are firmware version strings (`Vx.y.z`) for that
accessory; empty string means absent.

### Stored config (S1 NVS)

The S1's main MCU stores a large JSON config blob (`S1_CONFIG`) in NVS.
Discovered fields include:

- Per-laser-power lifetime: `acc_2w_laserworktime`, `acc_10w_laserworktime`,
  `acc_20w_laserworktime`, `acc_40w_laserworktime`,
  `acc_default_laserworktime`, `acc_sys_runtime`, `acc_workcount`
- Temperature thresholds (write-time only): `laser_2w_preheat_temp`,
  `laser_2w_over_heat_temp`, `laser_default_preheat_temp`,
  `laser_default_over_heat_temp`, `laser_temp_report` (boolean toggle)
- Motion calibration: `motion_x_soft_limit`, `motion_y_soft_limit`,
  `motion_z_soft_limit`, `home_x/y/z_distance`, `bl_*` (BLTouch),
  `motion_micro_step`, `hold_current`, `run_current`
- Misc: `fan_off_delaytime`, `fill_light_brightness`,
  `mc3416_threshold` (G-sensor), `print_prepare_time`

No M-code or HTTP endpoint to read this dump has been found. The values
appear to be write-only via individual M-codes. **Live laser temperature
in particular is logged internally (`%dw laser temp less than %.3f`) but
not exposed.**

### Hardware features hinted at in firmware (not yet implemented)

- **Cover/lid sensor** — `plugin_cover.c` in main MCU, "cover open" cancels
  the running job. Probably reachable as a push frame; M-code unknown.
- **G-sensor / accelerometer** — mc3416 / da215s for tilt/movement detect.
- **Two-stage flame detection** — firmware logs `fire first happened alarm`
  (warning) before `fire second happened and fire box work` (full alarm).
  Could expose as a separate `error_fire_warning` status (enum value
  reserved, but the M222 S-code that emits it is not yet confirmed).


---

## D-series protocol (D1 / D1 Pro / D1 Pro 2.0)

### HTTP REST API on port 8080

| Endpoint | Method | Returns / Effect |
|---|---|---|
| `/ping` | GET | `{"result":"ok"}` — liveness check |
| `/getmachinetype` | GET | `{"result":"ok","type":"xTool D1Pro"}` |
| `/getlaserpowertype` | GET | `{"result":"ok","power":10}` |
| `/getlaserpowerinfo` | GET | `{"result":"ok","type":0,"power":10}` (type: 0=diode, 1=infrared) |
| `/peripherystatus` | GET | sdCard + safety flags + thresholds + flame sensitivity (see below) |
| `/progress` | GET | `{"progress":<float>,"working":<ms>,"line":<n>}` |
| `/system?action=mac` | GET | MAC address |
| `/system?action=version` | GET | `{"sn":"...","version":"V40.31.006.01 B2"}` |
| `/system?action=get_working_sta` | GET | `{"working":"0"}` (`0` idle, `1` API job, `2` button job) |
| `/system?action=offset` | GET | `{x,y}` work-area offset |
| `/system?action=get_dev_name` / `set_dev_name&name=<n>` | GET | Read or write user-set device name |
| `/system?action=setLimitStopSwitch&limitStopSwitch=0/1` | GET | Toggle limit-switch safety |
| `/system?action=setTiltStopSwitch&tiltStopSwitch=0/1` | GET | Toggle tilt-sensor safety |
| `/system?action=setMovingStopSwitch&movingStopSwitch=0/1` | GET | Toggle motion-sensor safety |
| `/system?action=setTiltCheckThreshold&tiltCheckThreshold=N` | GET | Tilt threshold (0–255, default 15) |
| `/system?action=setMovingCheckThreshold&movingCheckThreshold=N` | GET | Movement threshold (default 40) |
| `/system?action=setFlameAlarmMode&flameAlarmMode=N` | GET | Flame algorithm |
| `/system?action=setFlameAlarmSensitivity&flameAlarmSensitivity=1/2/3` | GET | High / Low / Off |
| `/cmd?cmd=<gcode>` | GET | Single G-code |
| `/cmd` | POST plain text | Multi-line G-code |
| `/cnc/data?action=pause/resume/stop` | GET | Job control |
| `/list?dir=…` / `/delete?file=…` | GET | SD card files |
| `/upload` or `/cnc/data` | POST multipart | Upload G-code |
| `/upgrade` | POST multipart | Firmware upload (used by Update entity) |
| `/updater` | GET | Web UI for firmware uploads |

`/peripherystatus` JSON shape:

```json
{
  "result": "ok",
  "status": "normal",
  "sdCard": 1,
  "limitStopFlag": 1,
  "tiltStopFlag": 1,
  "movingStopFlag": 1,
  "tiltThreshold": 15,
  "movingThreshold": 40,
  "flameAlarmMode": 3,
  "flameAlarmSensitivity": 1
}
```

D-series flame sensitivity values are `1=high`, `2=low`, `3=off` —
inverse of the S1 mapping (`0/1/2`).

The `status` string is **not consumed by xTool Studio** —
`LegacyMulticastServer` and the `deviceInfo` composite probe both
strip it. Only known value in the wild is `"normal"`; semantics
unverified. Treat as an opaque diagnostic field.

`/progress` JSON shape:

```json
{
  "progress": 100.00,
  "working":  56197,
  "line":     0
}
```

- `progress` is a 0.0–100.0 percent (float).
- `working` is the elapsed time since the current job started, in
  milliseconds.
- `line` is the current G-code line index being executed.

All three are populated only while a job is running; the endpoint
still returns the JSON envelope when idle but the values reflect
the last completed job.

`/cnc/data?action=pause|resume|stop` returns `{"result":"ok"}` on
success, `{"result":"fail"}` if the action is not valid in the
current state (e.g. `pause` while idle).

#### Additional endpoints (full list from D1 Pro firmware binary)

| Endpoint | Method | Purpose |
|---|---|---|
| `/index.htm` | GET | Built-in web UI |
| `/cnc/data` | GET / POST | Pause / resume / stop / receive G-code |
| `/cmd` | GET ?cmd=... / POST | Single or multi-line G-code |
| `/system` | GET ?action=… | Multi-action endpoint (mac, version, working_sta, offset, dev_name, set/get-* switches) |
| `/peripherystatus` | GET | All sensor flags (sd, tilt, moving, limit, flame mode + sensitivity) |
| `/list` / `/delete` | GET | SD-card file list / delete |
| `/read` | GET | Read raw file |
| `/spiffs` | GET | Internal flash filesystem |
| `/upload` / `/upgrade` / `/unpack` / `/updater` | POST / GET | File / firmware upload |
| `/setwifi` / `/net` | GET | Wi-Fi management |
| `/framing` | GET | Trigger framing mode |
| `/from` | GET | (unknown, possibly origin set) |
| `/ping` | GET | Liveness |
| `/tmp.gcode` / `/tran.gcode` / `/frame.gcode` | GET | Cached G-code paths (D1 Pro) |
### Status-event WebSocket on port 8081

Plain `ws://<ip>:8081/`. The device pushes single-line text frames
whenever its state changes. There is **no command channel** — every
write goes via HTTP `/cmd`.

| Frame | Mapped status |
|---|---|
| `ok:IDLE` | `idle` |
| `ok:WORKING_ONLINE` | `processing` |
| `ok:WORKING_ONLINE_READY` | `processing_ready` |
| `ok:WORKING_OFFLINE` | `working_button` |
| `ok:WORKING_FRAMING` | `framing` |
| `ok:WORKING_FRAME_READY` | `frame_ready` |
| `ok:PAUSING` | `paused` |
| `WORK_STOPPED` | `cancelling` |
| `ok:ERROR` | `error_limit` |
| `err:flameCheck` | `error_fire_warning` |
| `err:tiltCheck` | `error_tilt` |
| `err:movingCheck` | `error_moving` |
| `err:limitCheck` | `error_limit` |

The WS push channel is purely advisory — `GET /peripherystatus` and
`GET /system?action=get_working_sta` always provide the basic state if
the WS is unavailable.

### M-code reference (D-series)

D-series uses the *exact* M-code set listed in the firmware binary; XCS / xTool Studio dispatches each as `POST /cmd` (or `GET /cmd?cmd=…`).

#### Queries

| Code | Format | Effect |
|---|---|---|
| `M2000` | — | List Wi-Fi APs (returns `"ssid1" "ssid2" …`) |
| `M2002 %s` | — | Read serial number |
| `M2003 %d` | — | Device info JSON |
| `M2004 S%d` | — | Read setting key |
| `M96 N%d` | — | Get working state (replaces `/system?action=get_working_sta` for some firmwares) |
| `M99 V%s` | — | Firmware version |
| `M100 %s` | — | Device name |
| `M116 X%d Y%d` | — | Laser power info |
| `M125 / M126 X%d Y%d` | — | Work-area limits |
| `M2010 N%d S%d` | — | Read laser calibration |

#### Control

| Code | Effect |
|---|---|
| `M22 S0/S1/S2` | Resume / pause / cancel job (also `M22 S3` upgrade mode) |
| `M30 N%d` | Set fire level |
| `M66` | Query key-lock status |
| `M97 S0` / `M97 S1` | Cross-laser pointer / low-light mode |
| `M98 X%.3f Y%.3f` | Set red-cross offset |
| `M108` | Cancel job |
| `M204 X%.3f Y%.3f U%.3f` | Motion acceleration |
| `M205 X%.3f Y%.3f` | Motion velocity limits |
| `M309 N%d` | Set flame-alarm sensitivity |
| `M310 N%d` | Toggle flame alarm |
| `M311 L%d R%d U%d D%d` | Set work-area limits (left / right / up / down) |
| `M312 N%d` | Set Z-probe enabled — present in firmware, **not** wired up in the XCS / Studio app (D-series has no probe pin) |
| `M313 %f` | Z-probe reading — present in firmware, **not** wired up in the XCS / Studio app (D-series has no probe pin) |
| `M314 N%d` | Probe / measure mode (N=2/3/4 = different points) |
| `M315 N%d` | Sensor reading |
| `M316–M324` | Calibration / homing / SD-card actions (`M321` SD card, `M318` move stop, `M317` tilt stop, `M319` limit switch, `M320` X/Y point, `M323/M324` reserved) |
| `M8 N%d` | Set status mode (N1 work, N11/N13 framing modes) |
| `M2001 "%s" "%s"` | Set Wi-Fi credentials (ssid, passwd) |
| `M2006/M2007 N%d` | Per-axis enable |
| `M2009 N%.3f` | Probe height |

---

## WS-V2 protocol (TLS WebSocket RPC + push)

V2 firmware (per-model thresholds in
[WS-V2 firmware activation thresholds](#ws-v2-firmware-activation-thresholds)
above — F1 ≥ 40.51, F1 Ultra ≥ 40.52, GS003 ≥ 40.53, F2 Ultra ≥ 40.54,
GS005 ≥ 40.55, F2 ≥ 40.56, F2 Ultra Single ≥ 40.57, M1 Ultra ≥ 40.41,
P2S ≥ 40.22.011, P3 ≥ 40.23, F2 Ultra UV ≥ 40.130, MetalFab ≥ 40.70,
Apparel Printer ≥ 40.100) replaces the legacy HTTP REST transport
with a **full request/response API tunneled over three parallel TLS
WebSocket connections** on port 28900. xTool Studio calls this the
`V2` protocol (`protocolName: "V2"` in the `createV2ProtocolInstance`
factory of `atomm-sharedworker`). Older community docs described it
as "listener-only" because they observed only the broadcast event
channel — the actual API surface is full bidirectional and rivals
the legacy REST family in scope.

### Connection

Three concurrent WebSocket connections to the same endpoint, each
with a different `function=` query parameter:

```
wss://<ip>:28900/websocket?id=<timestamp>&function=instruction
wss://<ip>:28900/websocket?id=<timestamp>&function=file_stream
wss://<ip>:28900/websocket?id=<timestamp>&function=media_stream
```

- TLS with self-signed device cert (verification disabled in clients).
- `id` = `Date.now()` at connect time (millisecond timestamp), reused
  across all three connections to tie them to the same client session.
- `function=instruction` carries the JSON request/response API plus
  the unsolicited push events.
- `function=file_stream` carries firmware/G-code uploads + log
  downloads (POST blob frames with `fileType` + `fileName` query
  params; see [File transfer](#file-transfer-f1-v2)).
- `function=media_stream` carries the camera / live-preview frames.
- Heartbeat: enabled on all three with `useHeartBeat: true`. V2
  expects a heartbeat **response** (`needHeartBeatResponse: true`),
  which differs from the V1 fallback below.
- `dataStream: true` flag on V2 indicates the connection multiplexes
  multiple in-flight requests by `transactionId`.

A V1 fallback connection profile is also published in the device's
extension bundle (USB + WIFI, `useHeartBeat: true`,
`needHeartBeatResponse: false`) — used by older firmware. The
extension picks the highest mutually supported version at connect
time.

### Frame parsing

V2 firmware sends and expects every JSON payload wrapped in a
**CRC-16-protected binary envelope** on the WebSocket. Studio's
`MessageEncoder.encodeFrame` / `MessageParser.extractCompletePackets`
are gated by `dataStream: true` — the V2 connection profile sets that
flag, so raw TEXT JSON is silently dropped by the firmware. The
`/v1/user/parity` handshake will never reach the device unless every
frame uses this envelope.

**Envelope layout** (10-byte header + payload):

```
byte 0-1   : 0xBA 0xBE                          frame magic
byte 2-4   : payload length, big-endian (3 B)
byte 5     : protocol_type (low 7 bits) | (CRC enabled ? 0 : 0x80)
byte 6-7   : payload CRC-16/ARC, big-endian
byte 8-9   : header CRC-16/ARC of bytes 0-7, big-endian
byte 10-…  : payload bytes
```

`protocol_type` values from Studio's `ProtocolCode` enum:

| Code | Meaning |
|---|---|
| 1 | F0F7 — legacy M-code framing |
| 2 | F3F4 |
| 3 | F8F9 |
| 4 | JSON — V2 instruction channel uses this |
| 5 | BUFFER |
| 32 | NETWORK_CONFIG |
| 33 | FILE_TRANSFER |
| 34 | MEDIA_STREAM |

CRC-16/ARC: poly 0xA001 (reflected 0x8005), init 0, no xorout — same
algorithm as the `crc` npm package's `crc16` export and Studio's
`crc16_default`.

Reader-side: aggregate inbound BINARY messages into a buffer, scan
for the `0xBA 0xBE` magic, validate the header CRC + payload CRC,
extract the JSON payload. A bad CRC means resync at the next byte —
do not drop the buffer, the device may have split a frame across
multiple WS messages.

Two distinct JSON-payload shapes coexist on the wire:

**1. Push event (broadcast / unsolicited):**

```json
{
  "url": "<path>",
  "data": {"module": "...", "type": "...", "info": <varies>},
  "timestamp": 1700000000000
}
```

**2. Request / response (initiated by client):**

The newer V2 surface mirrors a REST API one-to-one — every named API
in the extension bundle has a `url`, `method`, optional `params`,
optional `data` (request body), optional `transformResult` (server
return shape). Frames carry a numeric `transactionId` to multiplex
concurrent calls; responses arrive on the same WS with the matching
`transactionId` (see [Connection lifecycle](#connection-lifecycle-v2)
below for the full envelope).

### Connection lifecycle (V2)

Reverse-engineered from the xTool Studio shared worker
(`atomm-sharedworker.esm.*.js`). Counters and frame templates listed
here are the live wire contract — diverging from them causes the
firmware to silently drop every response.

**Defaults applied by Studio's worker:**

| Knob | Default | Notes |
|---|---|---|
| `connectTimeout` | 3000 ms | TLS WS open timeout. |
| `heartbeatInterval` | 3000 ms | Period between pings. |
| `heartbeatTimeout` | 11000 ms | Watchdog: close WS if no pong. |
| `useHeartBeat` | true | V2 device extension override. |
| `needHeartBeatResponse` | true | V2 expects pong; close if missing. |
| `dataStream` | true | Multiplex requests by `transactionId`. |
| `userUuid` | `mk-guest` | Default for guest sessions. |
| `socketFirstMessageCode` | `bWFrZWJsb2NrLXh0b29s` | Base64 of `makeblock-xtool`. |

DT001 (Apparel Printer) extends the WS URL with `clientId=<localStorage>&type=xcs&time=<yyyy-MM-dd HH:mm:ss>`. All other V2 devices stick to `id=<Date.now()>&function=<channel>`.

**Step 1 — Open WS:**

```
wss://<ip>:28900/websocket?id=<Date.now()>&function=instruction
wss://<ip>:28900/websocket?id=<Date.now()>&function=file_stream
wss://<ip>:28900/websocket?id=<Date.now()>&function=media_stream
```

TLS, certificate verification disabled (self-signed device cert).

**Step 2 — Parity first-message handshake:**

Right after `ws.open` and before any other request, Studio's
`sendFirstMessageCode` issues a normal V2 JSON request:

```json
{
  "type": "request",
  "method": "GET",
  "url": "/v1/user/parity",
  "params": {},
  "data": {
    "userID": "<userUuid e.g. mk-guest>",
    "userKey": "bWFrZWJsb2NrLXh0b29s",
    "timezone": "<IANA timezone>",
    "token": "<permanent pairing token, empty string if none>"
  },
  "timestamp": <ms>,
  "transactionId": <auto-incrementing number>
}
```

The old "raw text frame `bWFrZWJsb2NrLXh0b29s` after connect" claim
from older docs was a misread — the key still exists, but it lives
inside the parity request body.

**Pairing (Studio 1.10+).** Studio 1.10 (`ParityService`) always
sends the `token` field — the permanent token the device issued
earlier for this serial number, or `""`. Studio versions before 1.10
sent no `token` field at all. Firmware that enforces pairing (first
seen on M2 `40.141.012.01.ht05`) answers parity by code:

| Code | Meaning | Client action |
|---|---|---|
| `0` | Accepted. `data` carries `sessionToken` and, when the device issues or rotates one, the permanent `token` | Store `token`; add `"sessionToken": "<value>"` as a top-level field to every later request frame on this connection |
| `406` | `authState:"DENIED"` — unknown or missing token, button press required | Keep the socket open, poll `GET /v1/user/auth-status` (empty `data`) once per second |
| `409` / `503` | Pairing flow blocked (Studio: device occupied / busy) | Give up |

`/v1/user/auth-status` answers non-zero codes while waiting, `410`
when the device stops waiting for the button press, `409` / `503` when
blocked, and `0` with `{token, sessionToken}` once the user confirmed
on the device.

While the device waits for the button, it reports the mode
`SecureConfirm` to every connected client (the push
`/v1/platform/device/state` `{mode: "SecureConfirm"}` on the X1 and the
O1 Omni; the P3: `P_SECURE_CONFIRM`) and the next mode when the pairing
ends. A request from another connected client in that time ends the
pairing: on an O1 Omni (`40.101.015.01.ht9`) the pairing client's
pending `auth-status` was answered `503 device is busy`, `authState:
DENIED`, 20 ms after another client's `GET
/v1/project/device/peripheral-status`, and the socket closed. With the
other clients only sending the heartbeat ping, the O1 waited the full
15 s (`410`). Studio polls auth-status once per second as described, so
it paired only when the button was pressed within about a second. Studio times out each single poll after 20 s and has no
overall limit — the device's `410` ends the window.

A first connection over USB pairs without a button press (no token
sent, code `0` with a fresh `token`). Studio caches the token per
serial number and also syncs it to the user's xTool cloud account.

Studio 1.10 additionally ships an HTTP pairing service
(`POST <base>/ucp.v1.PairingService/Pair`, body `{token?, client_info}`,
`authState` `AUTH_STATE_TOKEN_AUTHORIZED` / `AUTH_STATE_WAITING_BUTTON_CONFIRM`
/ `AUTH_STATE_TIMEOUT`) for a separate device-connection type; the
WS-V2 socket models use the parity flow above.

**Step 3 — Request/response envelope:**

Every API call sent on `function=instruction` carries:

```json
{
  "type": "request",
  "method": "GET" | "PUT" | "POST" | "DELETE",
  "url": "/v1/...",
  "params": { ... },
  "data": { ... },
  "timestamp": <Date.now()>,
  "transactionId": <number, auto-incrementing, wraps below 65500>
}
```

Responses arrive as:

```json
{
  "type": "response",
  "code": 0,
  "transactionId": <same number — top-level OR data.transactionId>,
  "data": <object>,
  "msg": "ok"
}
```

The dispatcher reads `response.transactionId ?? response.data.transactionId`,
filters on `type === "response"`, then resolves the pending Promise.
Anything else (`type` missing, or no `transactionId`) is treated as a
push event.

**Step 4 — Heartbeat:**

Every `heartbeatInterval` (3 s) Studio sends a fixed-id ping:

```json
{
  "type": "request",
  "method": "GET",
  "url": "/v1/user/ping",
  "params": {},
  "data": {},
  "timestamp": <Date.now()>,
  "transactionId": 65510
}
```

After sending, a pong-timeout timer of `heartbeatTimeout` (11 s) fires;
if no `type:"response"` frame with `transactionId 65510` arrives the
worker closes the WS with `CloseCode.PingTimeout` and flags
`needReconnect=true`. The fixed `65510` id keeps the ping pool
disjoint from the user-request rotation (which wraps at 65500).

### V2 endpoint inventory

All endpoints below are routed by the `url` field of a JSON request
frame on the `instruction` WS — the URL is a **routing key**, not an
HTTP path. The **Frame method** column is the directive carried in
the frame's `method:` field (carried as `method:"GET" \| "POST" \|
"PUT" \| "DELETE"`); **Params** is the frame's `params:{…}` object;
**Request body** is the frame's `data:{…}` object. Replies come back
tagged with the same numeric `transactionId` (see
[Connection lifecycle](#connection-lifecycle-v2) above for the full
envelope).

Tables below are cross-checked against the xTool Studio v1.7.23
per-model extension bundles (`exts.zip` shipped with the installer).
Where a model's bundle defines a route with a specific shape, that
shape is reflected in the **Frame method** / **Params** / **Request
body** columns; route variants between bundles are called out
inline. Studio v1.7.23 ships a new `/v1/platform/*` route family
that mirrors much of the surface below for newer firmware (see
[M2 protocol](#m2-protocol)); the legacy `/v1/*` surface remains
live on every existing V2-firmware device.

#### Device info / runtime

| Endpoint | Frame method | Params | Request body | Response |
|---|---|---|---|---|
| `/v1/device/machineInfo` | `GET` | — | — | `{deviceName, sn, mac, ip, machineSubType, deviceCode, firmware:{package_version, master_h3_laserservice, master_rk3568_mainservice, accessories:{…}}, laserPower:[…]}` |
| `/v1/device/runtime-infos` | `GET` | — | — | `{curMode:{desc, mode, subMode, taskId}}` — `mode` is one of the `P_*` enum (see below). |
| `/v1/device/configs` | `GET` | — | — | Full persistent config blob (`{kv:{…}}`). |
| `/v1/device/configs` | `PUT` | — | `{alias:"config", type:"user", kv:{<key>:<value>}}` | `{result:"ok"}` |
| `/v1/device/statistics` | `GET` | — | — | Model-specific keys (see [Statistics field aliases](#statistics-field-aliases)) — e.g. F1Ultra/GS003/P3: `{timeModeWorking, timeSystemWork, numOnlineWorking, numOfflineWorking, toolRuntime}`. |
| `/v1/device/bind` | `PUT` | — | `{…}` | Bind device to cloud account. |
| `/v1/env/domain` | `PUT` | — | `{domain}` | Switch device's cloud endpoint (`atomm` / `xcs` / regional). |

#### Status / processing

| Endpoint | Frame method | Params | Request body | Response |
|---|---|---|---|---|
| `/v1/processing/state` | `PUT` | `{action: "start" \| "pause" \| "stop"}` | — | Job control: `start` (also used for resume), `pause`, `stop` (also used for cancel). |
| `/v1/processing/progress` | `GET` | — | — | `{progress, workingTime, totalTime, …}` for the active job. The P3 answers `{time, total, value}`: `time` the elapsed seconds; `value` stayed 0 through whole jobs on a P3, and Studio reads only `time` (to correct a job's time after a disconnect). |
| `/v1/processing/upload/config` | `PUT` | — | `{fileType:"txt", autoStart:0, taskId?}` | Apply config after pushing a G-code blob via `file_stream`. |
| `/v1/processing/frame/replace` | `PUT` | — | `{fileType:"txt", loopPrint, gcodeType, uMoveSpeed}` | Replace the currently-loaded framing G-code. |

#### Peripherals (state via shared `/v1/peripheral/param`)

The V2 API consolidates all peripheral queries onto one path with a
`type` query param:

| `params.type` | Purpose |
|---|---|
| `ext_purifier` | External purifier status — `{current, exist, power, state}` |
| `gap` | Cover state — `{state: "on"/"off"}` (`on` = closed) |
| `machine_lock` | USB safety-key presence — `{state: "on"/"off"}` (`on` = key inserted / armed, `off` = key removed / lockout). Studio reads this as `UsbKeyLockStatus`. Not a lid lock. |
| `airassistV2` | Air-Assist V2 BLE accessory state |
| `motion_control` | Low-level motion override |
| `workhead_ID` | M1 Ultra fitted tools; needs body `{action:"get"}`. Reply `{driving, drived, drivingError, drivingLock}`. `driving` = quick-swap module (`0` none, `15` 10W laser module, `16` 20W laser module, `29` multi-function carriage, `31` inkjet module), `drived` = basic carriage tool (`41` none, `42` fine-point pen, `43` fine-point blade, `44` hot foil pen). Same IDs as the V1 firmware's `/peripheral/workhead_ID`. |
| `knife_head` | M1 Ultra blade in the multi-function carriage; needs body `{action:"get"}`. `driving`: `0` none / not synced, `22` foil transfer tip, `23` cutting blade, `24` rotary blade. The carriage identifies its blade only after `PUT` with `{action:"get_sync"}` (V1 firmware: `POST /peripheral/knife_head`), which turns it; both the read and the sync are refused with code 1 `reset is interrupt` until the axes are homed. |
| `ext_purifier`, `gap`, `machine_lock` are pre-fanned out as the `addonStatus` aggregate api |

Standalone peripheral paths (mostly carried over from V1):

| Endpoint | Frame method | Params | Request body | Response |
|---|---|---|---|---|
| `/v1/peripheral/param` | `GET` | `{type:<X>}` | — (some types require `{action:"get_coord"}` / `{index:"global"}` — see [V2 control / state surface](#v2-control--state-surface)) | Polymorphic peripheral state typed by `params.type`. |
| `/v1/peripheral/param` | `PUT` | `{type:<X>}` | `{action:<verb>, …}` (`set_bri`, `go_home`, `go_to`, `on`/`off`, …) | Actuate the peripheral. |
| `/v1/laser-head/focus/parameter` | `GET` / `PUT` | — | `{…}` on PUT | Read/write laser-head focus parameters. |
| `/v1/laser-head/focus/control` | `POST` | — | `{action:"start" \| "stop" \| "goTo" \| "auto_start" \| "auto_stop", autoHome?, stopFirst?, Z?}` | Trigger focus operation. **POST only** — PUT returns code 404 on F2 family V2 firmware. |
| `/v1/laser-head/parameter` | `GET` / `PUT` | — | `{…}` on PUT (long timeout — `600s`) | Laser-head-wide tuning parameters (power curve, focus offsets, …). |
| `/v1/motion_control/paramter` | `GET` / `PUT` | — | `{…}` on PUT | Motion control (typo `paramter` is the actual server path). |
| `/v1/extender/control` | `POST` | — | `{action, …}` | Toggle SafetyPro IF2 / AP2 / etc. extender. |

#### Net / Wi-Fi

| Endpoint | Frame method | Params | Request body | Response |
|---|---|---|---|---|
| `/v1/wifi/ap-list` | `GET` | — | — | Array of visible APs (de-duplicated by SSID, kept by highest `level`). |
| `/v1/wifi/connected-ssid` | `GET` | — | — | `{ssid}` — currently-joined SSID. |
| `/v1/wifi/credentials` | `PUT` | — | `{ssid, psk}` | Set credentials (replaces V1 `M2001`). |
| `/v1/wifi/interfaces` | `GET` | — | — | Array of interfaces (`[{iface:"wlan0", ip, …}]`). No MAC: the F2 Ultra UV (40.130.023.00.ht5) answers `[{iface:"lo", ip}, {iface:"usb0", ip}, {iface:"usb1", ip}, {iface:"wlan0", ip}]`. |
| `/v1/net/wifi_signal_strength` | `POST` | — | `{name:"wlan0"}` | `{wifi_signal_strength:<rssi-int>}` |

#### BLE accessories (parts / dongle)

| Endpoint | Frame method | Params | Request body | Response |
|---|---|---|---|---|
| `/v1/parts/control` | `POST` | — | `{link:"uart485", data_b64:<F0F7-encoded M-code>}` | Send raw M-code (`M9091`–`M9098`, `M9032`–`M9085` …) to a BLE accessory tunneled through the dongle. Response `{data_b64}` carries the F0F7-framed reply. |
| `/v1/parts/firmware/upgrade` | `POST` | — | `{…}` (10-min timeout) | Push firmware to an attached accessory. |
| `/v1/parts/firmware/upgrade-progress` | `GET` | — | — | Poll accessory-flash progress. |
| `/v1/platform/accessories/list` | `GET` | — | — | Platform accessory list (newer V2-firmware API; replaces `M9098` enumeration). Returns `{[id]:{status, version:{app_version, boot_version}, bootloader_status, …}}`. |
| `/v1/platform/accessories/control` | `POST` | `{id:<numeric-type-id>}` | `{command:"<M-code>"}` | Higher-level control wrapper. Response `{result:"<M-code reply>"}`. |
| `/v1/platform/accessories/upgrade` | `POST` | `{id:<type-id>}` | `{filename:<md5>}` | Trigger accessory firmware flash. Studio two-step flow: (1) upload blob via `file_stream` channel with `params:{fileType:2, fileName:<md5>}`, (2) POST here with the accessory's numeric type-id + the upload's md5. Device then F0F7-tunnels the firmware to the BT accessory and emits progress via the `accessory.upgradeProgressInfo` push frame. |
| `/v1/platform/device/config` | `GET` / `PUT` | — | `{…}` on PUT | Platform device config. |
| `/v1/project/accessory/list` | `GET` | — | — | Project-scoped accessory list. |
| `/v1/project/api/mcode` | `POST` | — | `{…}` | Send a raw M-code via the project API. |
| `/v1/project/device/accessory/control` | `POST` | — | `{level:1\|2}` | Set accessory power level. |

#### File transfer (WS-V2)

The file-transfer protocol uses **two channels together**: the
`instruction` channel carries a JSON handshake, and the
`function=file_stream` WS carries a **binary sliding-window
protocol** with per-transfer channel multiplexing.

**Instruction-channel handshake endpoints:**

| Endpoint | Frame method | Params | Request body | Response |
|---|---|---|---|---|
| `/v1/filetransfer/upload` | `PUT` | — | `{filetype, filename, filesize, digesttype:1 (MD5), digestdata:<md5>, channel, packetsize}` | `{packetsize}` — server-side max packet size, may be smaller than requested. |
| `/v1/filetransfer/download` | `PUT` | — | `{filetype, filename, digesttype:1 (MD5), channel, packetsize}` | `{filesize, digesttype, digestdata:<md5>, packetsize}` — server tells client the full file size + MD5 for post-download verification + actual packet size. |
| `/v1/filetransfer/finish` | `PUT` | — | `{code:0, message:"file transfer finish", channel}` | End-of-transfer ack, sent by client after all bytes received / uploaded. |

**File-stream binary frames.** Payload sits inside the standard
BABE + CRC envelope with `protocol_type = 33 (FILE_TRANSFER)`.
For outgoing `FILE_REQUEST` packets Studio sets `calCrc16=false`
(bit 7 of the protocol_type byte SET, payload-CRC bytes zeroed);
firmware seems to require this. Two opcodes:

| Opcode | Direction | Layout |
|---|---|---|
| `FILE_REQUEST = 1` | Client → device | 10-byte header: opcode(1) + channel(1) + offset(5-byte BE) + windowSize(3-byte BE) |
| `FILE_DATA = 129` | Device → client | 7-byte header + payload: opcode(1) + channel(1) + offset(5-byte BE) + content(N bytes) |

**Download flow** (Studio v1.7.23 `main.e_TJj9fA.js`
`FileDownloader.startDownload/handleFileData`):

1. Reserve single-byte channel ID (Studio `Rv.MAX_CHANNEL = 255`).
2. Client sends `PUT /v1/filetransfer/download` handshake on
   instruction channel.
3. Client opens fresh file_stream WS, sends first `FILE_REQUEST`
   with `offset=0`, `windowSize = min(5 MiB, filesize)`.
4. Server pushes `FILE_DATA` chunks on file_stream. Each chunk
   carries its own `offset`; client copies `content` into
   `buffer[offset : offset + len(content)]`.
5. When the current window has been fully received, client sends
   the next `FILE_REQUEST` at the new offset. Repeat until
   `receivedSize == filesize`.
6. Client verifies `md5(buffer) == digestdata` from the
   handshake. On mismatch Studio throws
   `Error("File MD5 verification failed")` and skips step 7 so
   firmware doesn't see the transfer as complete.
7. Client sends `PUT /v1/filetransfer/finish` on instruction
   channel.

Envelope-encoded upload flows (G-code / firmware) use the same
channel-multiplexed protocol with `FILE_REQUEST` messages coming
from the device (asking for the next slice) and `FILE_DATA`
messages coming from the client.

**Composite upload APIs** (bundle-defined chains that wrap the
protocol above):

| API name | Body / sequence | Purpose |
|---|---|---|
| `uploadGcode` | Upload `Blob(<gcode>)` as `{filetype:1, filename:"tmp.gcode"}`; then `PUT /v1/processing/upload/config` with `{fileType:"txt", autoStart:0}`. | Upload G-code job (sequential 2-step). |
| `uploadWalkBorder` | Same as `uploadGcode` but `filename:"tmpFrame.gcode"`. | Upload framing G-code. |
| `replaceWalkBorder` | Upload `Blob(<gcode>)` as `{filetype:1, filename:"tmpFrameNew.gcode"}`; then `PUT /v1/processing/frame/replace` with `{fileType:"txt", loopPrint, gcodeType, uMoveSpeed}`. | Replace framing G-code in-flight. |
| `updateFirmware` | Upload `Blob(<firmware>)` as `{filetype:2, filename:"package.img"}`. | Upload firmware image; triggered separately by `/v1/device/upgrade-mode`. |
| `exportLog` | `GET /v1/log` (returns `{filename}`) → file_stream download with `filetype:5`. | Pull device log. |

The WS-V2 firmware update is itself a 3-step API:

1. `PUT /v1/device/upgrade-mode?mode=ready` with body `{machine_type:"MXF"}` — handshake, expects `{result:"ok"}`.
2. Push the firmware blob via the file transfer protocol
   ([File transfer (WS-V2)](#file-transfer-ws-v2)) with
   `filetype=2, filename="package.img"`.
3. `PUT /v1/device/upgrade-mode?mode=upgrade` with body
   `{force_upgrade:1, action:"burn", atomm:1}` — trigger flash. Reply
   `{success:true}`.

#### Logging / debug

| Endpoint | Frame method | Params | Request body | Response |
|---|---|---|---|---|
| `/v1/log` | `GET` | — | — | `{filename}` of the next available log archive (paired with a `file_stream` download keyed by that filename + `filetype:5`). |

#### Camera capture (WS-V2 still images)

Studio's `captureGlobalImage` (and per-model siblings
`cameraNearSnap`, `cameraUpsideSnap`, etc.) is a two-step chain
that runs the [file transfer protocol](#file-transfer-ws-v2)
above with `filetype=5` (`CUSTOM`, the camera/log/snap blob
class).

| Step | Channel | Endpoint | Frame method | Params | Request body | Response |
|---|---|---|---|---|---|---|
| 1 | `instruction` | `/v1/camera/snap` (F-family) or `/v1/camera/image` (P2S/P3) or `/v1/platform/camera/snap` (M2) | `GET` on F-family, `POST` on M2 | F-family + M2: `{name:"main" \| "deep" \| "overview" \| "closeup" \| "fireRecord" \| "far" \| "near" \| "side"}` (camera name is model-specific — see the per-model step-1 variants table below). P2S/P3 pass `data:{stream:"0" \| "1" \| "near" \| "upside"}` instead of `params`. | — | `{filename:"<file-path-or-uuid>"}` (F-family returns a bare UUID; M2 returns an absolute `/tmp/<name>_<ts>.jpg` path) |
| 2 | file transfer | See [File transfer (WS-V2)](#file-transfer-ws-v2) | — | — | Download with `filetype=5`, `filename` from step 1 | Raw JPEG bytes. Content is verified against the MD5 returned in the `/v1/filetransfer/download` handshake before the client emits `/v1/filetransfer/finish`. |

Studio uses this on demand only — there is no Studio-driven
camera-refresh interval. Implementations that want a "live preview"
have to drive their own poll loop. Measured on an F2 Ultra UV
(firmware 40.130.023.00.ht5): the snap request answers in about
0.13 s and the ~200 KB download takes about 0.16 s, so one photo
takes about 0.3 s. Requested at once, the transfers of two lenses
overlap, so photos are best taken one at a time; that allows about
2.5 photos per second.

Main-camera calibration (F2 Ultra UV, GS009). Studio straightens
every main-camera photo before showing it. Its base extension's
`downLoadConfig()` downloads `global_calib.json` from the laser with
the file transfer above (`fileType` 3, `filename:"global_calib.json"`),
and `correctGlobalPhoto` runs the native `GS009_CORRECT_IMAGE_WITH_Z`
algorithm with it and the material height. The file:

| Key | Example | Meaning |
|---|---|---|
| `grid_num_w`, `grid_num_h` | 21, 21 | Grid points across and down |
| `data0` | `"[1084,644][1170,646]..."` | Grid points in the raw photo, row by row from the top |
| `image_src_w`, `image_src_h` | 4000, 3000 | Raw photo size |
| `image_dst_w`, `image_dst_h` | 2000, 2000 | Straightened image size; the grid spreads evenly over it |
| `thick_num`, `thick0` | 1, 0.0 | Calibrated material heights |
| `calib_time` | `"2025-11-09 09:41:58"` | When the laser was calibrated |

Mapping each grid cell (a quadrilateral in the photo) onto its
rectangle in the result corrects the keystone and the lens
distortion together. A mesh warp of the calibrated plane alone (no
material height) straightened an F2 Ultra UV's bed to within about
0.3 % (200 mm measured as 199.4 mm).

Per-model step-1 variants (audited from each Studio bundle):

| Firmware bundle | Step-1 endpoint | Step-1 method + query / body |
|---|---|---|
| GS003 (F1 Ultra V2) | `/v1/camera/snap` | `GET ?name=main` (single camera) |
| GS004 / GS006 / GS007 / GS009 (F2 family), HJ003 (MetalFab) | `/v1/camera/snap` | `GET ?name=main` or `?name=deep` (firmware `cameraMediaManager` exposes both — Studio bundles for some F2 models only invoke `main`, but the `deep` selector is accepted by the same code path) |
| P2S | `/v1/camera/image` | `GET`, body `{stream:"0"\|"1"}` |
| P3 | `/v1/camera/image` | `GET`, body `{stream:"near"\|"upside"}`, on `port:8329` (HTTP, not WS — V1 fallback) |
| JS002 (M2) | `/v1/platform/camera/snap` | `POST ?name=far\|near\|side` — different namespace + method vs. the F-family route |
| All of the above (V2) | `/v1/camera/snap` | `GET ?name=fireRecord` — captures the buffered frame from the most recent flame-detection event (when supported by the firmware build). |
| F1, M1 Ultra, DT001 | _no camera-snap route in bundle_ | n/a |

#### Camera live video — `media_stream` channel + WebRTC signaling

The third WS channel (`function=media_stream`) carries the live
camera video over **WebRTC**, not a simple WS-MJPEG stream.
Signaling rides the `/v1/signaling/*` and `/v1/platform/camera/*`
endpoints (see below).

On the F2 Ultra UV (firmware 40.130.023.00.ht5) the live video is not
available: `POST /v1/platform/camera/live` with `{name, action:"start"}`
answers code -1 `camera disabled` for `main`, `deep`, `far`, `upside`
and `0`, and `GET /v1/platform/camera/list` answers code -1
`getCameraList failed`. Studio's GS009 bundles never call these; they
only take photos. Only the P3 bundle and the X1's extension call
`/v1/platform/camera/live`; on the X1 the H.264 arrives on the
`media_stream` socket itself, see [X1 live video](#live-video). On a P3 the H.264 arrives the same way, with the stream byte 0 for `far`
and 2 for `upside`.

**P3 cameras.** The firmware (40.23.012) lists four: `far` (overview,
4608 × 3456 JPEG, id 0), `near` (close camera on the head, 2592 × 1944
JPEG, id 1), `upside` (1920 × 1080 NV12, id 2) and `downside`
(1920 × 1080 NV12, 10 fps, id 3). Studio's live monitor shows `far` as
the front view and `upside` as the side view. It takes photos of `near`
and `upside` with `GET /v1/camera/image` and `data:{stream:"near"|"upside"}`,
which answers `{filename}` for a file transfer of type 5, and of `far`
only straightened, through `GET /v1/camera/algorithm` with
`function:"farAdjust"` and a measured thickness. `/v1/camera/snap`
answers code -1 `get camera snap failed` on the P3.

**Firmware infrastructure** (`/tmp/f1v2-fw/apps/root/lib/libmk-host.so`,
class `streamService` + `rtc::impl::PeerConnection`):

- The device runs a libdatachannel-based WebRTC peer
  (`rtc::impl::PeerConnection`) that publishes H.264 / H.265 video
  + a SCTP/DTLS data-channel (`application 9 UDP/DTLS/SCTP
  webrtc-datachannel` in the SDP). DataChannel is used for
  control / metadata; the JPEG / video track is published as a
  standard RTC media track.
- `streamService` exposes `addClient(name, comm_base)`,
  `removeClient(name, comm_base)`, `frameCallback`,
  `jpegCallback`, `configCallback` — confirms the firmware can
  serve raw JPEG frames per client over `media_stream` once the
  WebRTC negotiation completes. The WS itself is the signaling +
  data path; raw video is then sent over the negotiated SRTP
  flow.
- Trigger API: `hostApi::call_camera_live` → endpoint
  `/v1/platform/camera/live` (`/v1/platform/*` namespace, see
  below). Failure modes in the firmware string table:
  `"call_camera_live failed, action is not string"`,
  `"action is not valid"`, `"control video failed"`,
  `"streamService not found"`, `"proxyMsgbus not found"`.

**Signaling endpoints** (firmware string table):

| Endpoint | Frame method | Params | Request body | Response |
|---|---|---|---|---|
| `/v1/signaling/offer` | `POST` | — | `{id, sdp, deviceID, mid, iceServers}` | Send WebRTC SDP offer + ICE servers list. |
| `/v1/signaling/answer` | `POST` | — | `{id, sdp}` | Receive SDP answer from the device. |
| `/v1/signaling/candidate` | `POST` | — | `{id, candidate, deviceID, mid}` | Trickle ICE candidates both directions. |

Failure modes from `hostApi::send_signaling_*`:
`"send_signaling_offer failed, type is not offer"`,
`"send_signaling_offer failed, sdp is empty"`,
`"send_signaling_offer failed, deviceID is not match"`,
`"send_signaling_offer failed, id or description or sdp or
deviceID or iceServers is not found"`,
`"send_signaling_candidate failed, mid is empty"`,
`"send_signaling_candidate failed, id or candidate or deviceID
or mid is not found"`,
`"send_signaling_candidate failed, initService not found"` —
all required fields are mandatory; partial offers are rejected.

**`/v1/platform/*` namespace.** Sits parallel to `/v1/*` on the
same transport (no separate connection / host — the firmware
serves both prefixes on the same TLS WS `instruction` channel).
The namespace mixes two concerns:

- xTool's cloud-account / device-binding SDK (atomm). Endpoints
  like `device/register`, `device/sign`, `device/timestamp`,
  `user/parity`, `user/ping`, `env/domain`, and the
  `/v1/atomm-api/...` mirror unambiguously belong to the
  cloud-account flow.
- Per-feature endpoints (`camera/*`, `accessories/*`,
  `filetransfer/*`, `log`, …) that exist alongside the
  direct-LAN `/v1/*` variants. Studio's V2-firmware dispatch
  uses the `/v1/platform/...` paths as its newer V2 API
  generation, served over the **same** local TLS WS as the
  older `/v1/...` calls.

| Endpoint | Frame method | Params | Request body | Response |
|---|---|---|---|---|
| `/v1/platform/camera/list` | `GET` | — | — | Enumerate device cameras. |
| `/v1/platform/camera/live` | `POST` | — | `{action:"start" \| "stop", name:"<camera>"}` | Start / stop the live RTC stream. |
| `/v1/platform/camera/snap` | `POST` | — | `{name:"<camera>"}` | Snap equivalent of `/v1/camera/snap`. |
| `/v1/platform/camera/calibration/params` | `GET` | — | — | Calibration metadata. |
| `/v1/platform/device/bind` | `POST` | — | `{…}` | Bind device → user account. |
| `/v1/platform/device/bind-user` | `POST` | — | `{…}` | Reverse bind (user → device). |
| `/v1/platform/device/dev-bind-code` | `POST` | — | `{…}` | Issue pairing code. |
| `/v1/platform/device/sign` | `POST` | — | `{…}` | Authenticate request signature. |
| `/v1/platform/device/timestamp` | `GET` | — | — | Time-sync for signature freshness (cloud-account flow). |
| `/v1/platform/device/register` | `POST` | — | `{…}` | Register device with xTool cloud. |
| `/v1/platform/device/state/sync` | `POST` | — | — | Push runtime state to cloud. |
| `/v1/platform/device/upgrade*` | various | — | varies | Cloud-mediated firmware update path. |
| `/v1/platform/filetransfer/{upload,download,finish}` | `PUT` | — | varies (mirrors `/v1/filetransfer/*`) | File transfer. |
| `/v1/platform/log` | `GET` | — | — | Log fetch. |
| `/v1/platform/wifi/{ap-list,connected-info,credentials}` | various | — | varies | Wi-Fi provisioning. |
| `/v1/platform/env/domain` | `GET` | — | — | Studio backend region hint — returns the URL the Studio desktop app uses to fetch its own runtime config (material database, AP2 filter-life curves, localization, etc.). Device-side it's purely a region resolver; the device itself doesn't consume this URL. |
| `/v1/platform/factory/sign-data` | `POST` | — | `{…}` | Factory-signing helper. |
| `/v1/platform/user/{parity,ping}` | various | — | varies | Account session keep-alive. |
| `/v1/atomm-api/v1/device/{bind-user,dev-bind-code,register,sign,timestamp}` | various | — | varies | Atomm-namespaced bind + sign endpoints (xTool's internal cloud SDK). |

**Studio's actual usage:** zero. A `grep -c
"RTCPeerConnection\|webrtc\|signaling\|mediasoup\|iceServer"` over
every Studio `index.js` returns `0` everywhere — Studio never
opens `media_stream` in any model bundle. Live preview appears
to be exclusive to the xTool **mobile app**, which is the only
known consumer of `/v1/platform/camera/live` + the
`/v1/signaling/*` exchange. Studio bundles don't exercise it.

### Push events

Push frames arrive on the `instruction` WS without a `transactionId`
and without `type:"response"`. Frame schema:

```json
{
  "url": "<path>",
  "data": {"module": "...", "type": "...", "info": <varies>},
  "timestamp": 1700000000000
}
```

**Modules observed:** `STATUS_CONTROLLER`, `GAP`, `MACHINE_LOCK`,
`WORK_RESULT`, `BOARDS`, `DEVID_MCODE`, `REPORT_BY_ACCESSORY_NAME`.

**Event → state mapping:**

| `url` | `module` | `type` | Notes |
|---|---|---|---|
| `/work/mode` | `STATUS_CONTROLLER` | `MODE_CHANGE` | `info.mode` is one of the `P_*` enum (table below). |
| `/device/status` | `STATUS_CONTROLLER` | `WORK_PREPARED` | `framing` when `info=="framing"` else `processing_ready`. |
| `/device/status` | `STATUS_CONTROLLER` | `WORK_STARTED` | `framing` or `processing`. |
| `/device/status` | `STATUS_CONTROLLER` | `WORK_FINISHED` | `idle` (if a framing run finished) or `finished`. |
| `/work/result` | `WORK_RESULT` | `WORK_FINISHED` | Captures `info.timeUse` (job duration in **seconds**, not milliseconds — verified against wall-clock on GS006), `info.taskId`. |
| `/gap/status` | `GAP` | `OPEN`/`CLOSE` | Cover transitions. **Inverted naming:** firmware emits `OPEN` when the cover is closed and `CLOSE` when it is opened (matches the `state:"on"` / `state:"off"` polarity of the polled `gap` peripheral). |
| `/machine_lock/status` | `MACHINE_LOCK` | `OPEN`/`CLOSE` | USB safety-key edge — `OPEN` = key removed (lockout active), `CLOSE` = key inserted (system armed). Matches the `/peripheral/machine_lock` polarity. |

The P3 (firmware 40.23.012) sends the same pushes under other URLs: `work/mode_change` (no leading slash) for `/work/mode`, with `info.timeUse` (seconds) when the mode changes to `P_WORK_DONE`, and `/work/status` for `/device/status`. It sends no `/work/result`.

### `P_*` mode enum (V2 work-state)

Used in `/v1/device/runtime-infos.curMode.mode` and the
`/work/mode → MODE_CHANGE` push:

| Mode | Meaning |
|---|---|
| `P_BOOT` | Device booting / not yet ready |
| `P_SLEEP` | Sleep / standby |
| `P_IDLE` | Idle |
| `P_READY` | Ready (older firmware) |
| `P_WORK` | Online job ready |
| `P_ONLINE_READY_WORK` | Online job loaded, awaiting start |
| `P_OFFLINE_READY_WORK` | Offline (button-mode) job loaded |
| `P_WORKING` | Actively processing |
| `P_WORK_DONE` | Job completed (transient) |
| `P_FINISH` | Finished |
| `P_MEASURE` | Measure / probe in progress |
| `P_UPGRADE` | Firmware upgrade in progress |
| `P_ERROR` | Error state |
| `P_EMERGENCY_STOP` | Emergency-stop button pressed (paired with the `/emergency/status EMERGENCY_STOP VOLTAGE_TRIGGER` push; cleared by `/emergency/status … RESUME`). |
| `Work` | A job (P3), its phase in `subMode`: `workReady` loaded, `working` processing, `workPause` paused (Studio's P3 reads `<mode>.<subMode>`). |
| `P_INIT` | Starting up (P3) |
| `P_SECURE_CONFIRM` | Waiting for the pairing button (P3; the X1's `SecureConfirm`) |
| `P_BOTTOM_BED_LEVELING` | Levelling the bottom bed (P3) |
| `P_WIFI_CONFIG` | Wi-Fi setup (P3) |
| `P_TESTING` | Factory test (P3) |
| `P_WORK_BUSY` | Busy outside a job (P3): Studio sets it itself while it stitches photos of the close camera, and shows it as a state of its own (`getCurrentStatus`) |

The P3 modes are those of its firmware's status controller (40.23.012).

`subMode` carries the working-mode classifier (e.g. `LASER_PLANE`,
`KNIFE_CUT`, `INK_PRINT`, `DTF_PRINT`, `ROTATE_ATTACHMENT`,
`CURVE_PROCESS`, …) — the full enum has ~40 entries reflecting every
job type the WS-V2 family (F1, F1 Ultra, F2 family, M1 Ultra, P2S,
P3, MetalFab, Apparel Printer, …) can run.

### Behaviour matrix (per-firmware overrides)

Some V2 device behaviour is gated by a per-model + per-firmware map
(`base + per-model overrides`). Observed flags:

| Flag | Default | Override examples |
|---|---|---|
| `wifiSetLimit` | `true` | DT001 firmware `40.100.009.00` → `false` |
| `wifiStrength` | `false` | DT001 firmware `40.100.009.00` → `true`; HJ003 some firmware → `true` |
| `heartbeat` | `false` | DT001 firmware `40.100.009.00` → `true`; HJ003 firmware `40.70.006.2020` → `true` |

Older community docs (pre xTool Studio audit) described WS-V2 as
listener-only because the bundled extension only shipped a fixed set
of push handlers — but the `function=instruction` channel in fact
accepts the full V2 request
schema. Implementations that only consume the broadcast channel will
see status / gap / lock / work-result events but miss the rich query
+ control surface above.

### V2 control / state surface

The `instruction` channel covers the full live surface of the device.
A typical client polls this set, with the cadences shown reflecting
the rate at which the underlying values change on the device:

| Endpoint | Frame method | Params | Request body | Typical cadence | Response |
|---|---|---|---|---|---|
| `/v1/device/runtime-infos` | `GET` | — | — | every tick | `{curMode:{desc, mode, subMode, taskId}}` → live status |
| `/v1/device/configs` | `GET` | — | — | minute-scale | full persistent config blob (`{kv:{…}}`) |
| `/v1/device/statistics` | `GET` | — | — | minute-to-hour scale | lifetime counters (`timeModeWorking`, `timeSystemWork`, `numOnlineWorking`, `numOfflineWorking`, `toolRuntime`) |
| `/v1/processing/progress` | `GET` | — | — | only while status ∈ {`P_WORKING`, framing} | active-job `{progress, workingTime, totalTime}` |
| `/v1/device/alarms` | `GET` | — | — | every tick | active alarm list (`{alarms:[…]}`) |
| `/v1/peripheral/param` | `GET` | `{type:<X>}` | — (some types require `{action:"get_coord"}` / `{index:"global"}`) | every tick (per type) | live state for one peripheral |

Per-peripheral `type` values (each typically applicable only when the
device model exposes the peripheral):

| `type` | Reads |
|---|---|
| `gap` | Cover state. `state:"on"` = **closed**, `state:"off"` = **open** (V1 REST convention; V2 keeps the same polarity per live MetalFab + F1 Ultra captures). |
| `machine_lock` | USB safety-key presence. `state:"on"` = key inserted (system armed), `state:"off"` = key removed (lockout). Studio's bundle reads this as `UsbKeyLockStatus`. |
| `drawer` | Drawer state. Same polarity as `gap`: `state:"on"` = closed (drawer in slot), `state:"off"` = open / pulled out. |
| `airassistV2` | Air-Assist BLE connect state. **Not exposed on V2 firmware** — HJ003 / GS003 reject the GET with `code -3: error action type !`. |
| `cooling_fan` | Cooling-fan run state. **Not exposed on HJ003** — same `code -3`. |
| `smoking_fan` | Exhaust-fan run state. **Not exposed on HJ003** — same `code -3`. On the F2 Ultra UV (GS009-CLASS-4) it answers whether the fan is installed instead: `state:"install"` or `"uninstall"` (Studio's `addonStatus` → `smokingFanStatus`). The run state is never reported; pushes with `module:"SMOKING_FAN"`, `type:"DEVICE_ADD"` / `"DEVICE_REMOVE"` announce the fan being plugged in or removed. |
| `cpu_fan` | CPU-fan run state. |
| `uv_fire_sensor` | UV flame-detector trip. |
| `water_pump` / `water_line` | Water-loop pump + flow OK. Returns `code 10: device not support` on models without water cooling. |
| `water_tmp` / `water_flow` | Water-loop temperature + flow. Same `code 10` on dry-laser models. |
| `gyro` | Accelerometer X/Y/Z (also `acc_xyz`, `pitch`, `roll`, `yaw`). |
| `laser_head` | Laser-head position X/Y/Z. **Requires `data:{action:"get_coord"}`** — plain GET returns `code 1: failed`. |
| `ir_measure_distance` | Last distance reading. |
| `digital_screen` | Display brightness. |
| `fill_light` | Fill-light brightness (A/B channels, 0-255 native scale — V2 firmware does *not* normalise to 0-100). F1 Ultra firmware 40.52.018 reads `[{idx: 1, value}]` and is set with `PUT {action:"set_bri", idx:0, value}` (`idx` 0, though the read reports 1); Studio's F1 Ultra and F1 Ultra V2 bundles keep the brightness in the `fillLightBrightness` config and send `set_bri` with it. That firmware answers a config write of `fillLightBrightFront` with `code 1: failed`. |
| `ir_led` | IR-LED state. **Requires `data:{index:"global"}`** to read — plain GET returns `code 1: failed`. |
| `ext_purifier` | External-purifier speed + on/off. |

Action paths:

| Endpoint | Frame method | Params | Request body | Response |
|---|---|---|---|---|
| `/v1/device/configs` | `PUT` | — | `{alias:"config", type:"user", kv:{<key>:<value>}}` | Set a single config key (toggles, timeouts, levels, gear). |
| `/v1/device/configs/backup` | `GET` / `PUT` | — | `{…}` on PUT | Export the full config blob (GET) or apply a previously-exported one (PUT). |
| `/v1/device/configs/restore` | `PUT` | — | — | Reset device configs to factory defaults. |
| `/v1/device/operate-log` | `GET` | — | — | Documented in Studio's route table (backed by the `/dev/operateRecord` firmware path) but **returns `code -2: invalid request` on F2 Ultra UV firmware 40.130.021** — not exposed on every model. Use with caution. |
| `/v1/device/connect` | `PUT` | — | `{action}` | Explicit transport-level connect/disconnect verb. Studio uses it during handover. |
| `/v1/peripheral/param` | `PUT` | `{type:<X>}` | `{action:<verb>, …}` | Actuate a peripheral (turn on/off, set brightness, set speed, home, measure). There is no `/v1/peripheral/control` route on V2 firmware — every peripheral write rides `/v1/peripheral/param` with `params:{type}` + `data:{action, …}`. |
| `/v1/peripherals` | `GET` | — | — | List of peripherals currently advertised by the controller. |
| `/v1/device/mode` | `PUT` | — | `{mode:"<P_*>"}` | Switch processing mode (`P_IDLE` / `P_AUTOFOCUS` / `P_MEASURE` / …). Reserved for non-job mode transitions — job control (pause / resume / cancel) uses `/v1/processing/state` instead. |
| `/v1/camera/snap` | `GET` | `{name:"main" \| "deep" \| "overview" \| "closeup" \| "fireRecord"}` | — | Single JPEG snapshot. Returns `{filename:"<uuid>"}` over `instruction`; the JPEG arrives on the `file_stream` channel (`fileType:5`). |
| `/v1/camera/image` | `GET` | — | `{stream:"0" \| "1"}` (P2S) or `{stream:"near" \| "upside"}` (P3) | Legacy P2S/P3 snap variant. |
| `/v1/camera/power` | `PUT` | — | `{action:"on" \| "off"}` | Power-cycle the on-board camera. Same surface is also reachable through `/v1/peripheral/param?type=camera_power`. Camera is on by default after boot — Studio never calls this and `/v1/camera/snap` works without an explicit power-on. Useful for privacy or to reset a wedged stream. |
| `/v1/camera/params` | `GET` / `PUT` | — | `{…}` on PUT | Camera-wide parameter group (exposure, gain, white-balance — full param surface; live-tuning Studio does not expose). |
| `/v1/camera/fire-record` | `GET` | — | — | Most recent flame-detection frame (the snapshot also reachable as `camera_fire_record` via the `?name=fireRecord` snap path). |
| `/v1/camera/fire-record/clear` | `PUT` | — | — | Discard the cached flame-detection frame. |
| `/v1/platform/camera/snap` | `POST` | `{name:"<camera>"}` | — | `/v1/platform/*` equivalent of `/v1/camera/snap`. |
| `/v1/laser-head/control` | `PUT` | — | `{action, …}` | Laser-head verbs (move, jog, calibrate). |
| `/v1/laser-head/parameter` | `GET` / `PUT` | — | `{…}` on PUT (long timeout — `600s`) | Laser-head-wide tuning parameters (power curve, focus offsets, …). |
| `/v1/laser-head/focus/control` | `POST` | — | `{action:"start" \| "stop" \| "goTo" \| "auto_start" \| "auto_stop", autoHome?, stopFirst?, Z?}` | Autofocus run or explicit Z move. Studio's z-axis-homing button sends `{action:"goTo", autoHome:1, stopFirst:1, Z:0}` to home the Z axis on F2 Ultra UV. **POST only** — PUT returns code 404 on F2 family V2 firmware. |
| `/v1/laser-head/focus/parameter` | `GET` / `PUT` | — | `{…}` on PUT | Autofocus configuration (search range, step size, dwell). |
| `/v1/motion_control/paramter` | `GET` / `PUT` | — | `{…}` on PUT | Motion-controller-wide tuning (acceleration, max speed). **Note**: the spelling `paramter` is firmware-canonical (typo in the route table — verified across GS003/GS005/GS006/GS007/HJ003). |
| `/v1/extender/control` | `POST` | — | `{action, …}` | Extender-attachment control (conveyor / rotary table). Paired with the `/conveyor/alarm` push. |
| `/v1/processing/state` | `PUT` | `{action: "start" \| "pause" \| "stop"}` | — | Job control: `start` (also used for resume), `pause`, `stop` (also used for cancel). |
| `/v1/processing/progress` | `GET` | — | — | Current job progress (`{progress, workingTime, totalTime}` — `workingTime` increments live during a run). |
| `/v1/processing/worktime` | `GET` | — | — | Per-job work-time stats. Surface not fully audited; appears to return cumulative durations rather than a live remaining-time estimate. |
| `/v1/processing/type` | `GET` | — | — | Job-type discriminator (`engrave`, `cut`, `score`, …). |
| `/v1/processing/batch` | `GET` / `PUT` | — | `{…}` on PUT | Batch-production mode (run the same job N times). Paired with `/batch/status` push. |
| `/v1/processing/frame/replace` | `PUT` | — | `{fileType:"txt", loopPrint, gcodeType, uMoveSpeed}` | Swap the framing rectangle mid-job (Studio's "adjust framing" flow). |
| `/v1/processing/upload/config` | `PUT` | — | `{fileType:"txt", autoStart:0, taskId?}` | Apply a job-config blob to the device (separate from the file-stream payload). |
| `/v1/processing/powerResume` | `GET` / `PUT` | `action=query` (GET), `action=start \| cancel` (PUT) | — | Power-loss recovery — query whether a job stopped by a power cut can continue, then continue or discard it. Some firmware answers but never reports a job; see [Endpoints that answer but do not work](#endpoints-that-answer-but-do-not-work). |
| `/v1/parts/control` | `POST` | — | `{link:"uart485", data_b64:<F0F7-encoded M-code>}` | F0F7-tunnelled M-code to a BT-paired accessory (`M9091`–`M9098`, `M9032`–`M9085`). Response `{data_b64}` carries the F0F7-framed reply. |
| `/v1/parts/firmware/upgrade` | `POST` | — | `{…}` (10-min timeout) | Push a firmware blob to a paired accessory. |
| `/v1/parts/firmware/upgrade-progress` | `GET` | — | — | Poll the in-progress accessory flash. |
| `/v1/file-backups` | `POST` | — | `{…}` | Trigger a backup of the device's project storage. |
| `/v1/net/ssid` | `GET` | — | — | Currently-joined SSID. |
| `/v1/net/wifi_signal_strength` | `POST` | — | `{name:"wlan0"}` | `{wifi_signal_strength:<rssi-int>}` |
| `/v1/net/clear-wifi` | `PUT` | — | — | Drop stored WiFi credentials. |
| `/v1/wifi/ap-list` | `GET` | — | — | Scan result (visible APs). |
| `/v1/wifi/connected-ssid` | `GET` | — | — | Same as `/v1/net/ssid` (legacy alias). |
| `/v1/wifi/credentials` | `PUT` | — | `{ssid, psk}` | Set new WiFi credentials. |
| `/v1/wifi/interfaces` | `GET` | — | — | List network interfaces (`[{iface, ip, …}]`). |
| `/v1/display/control` | `POST` | — | `{action}` | Front-panel display control (brightness / wake / sleep). |
| `/v1/device/alarms` | `GET` | — | — | Currently-active alarm list. |
| `/v1/device/upgrade-mode` | `PUT` | `{mode:"ready" \| "upgrade"}` | `{machine_type:"MXF"}` on `ready`; `{force_upgrade:1, action:"burn", atomm:1}` on `upgrade` | Firmware-update handshake (3-step flow — see [File transfer](#file-transfer-ws-v2)). |

#### Push events (full table)

In addition to the base events listed above, the `instruction` channel
emits these push frames (all without `transactionId`):

| `url` | `module` | Notes |
|---|---|---|
| `/device/config` | `DEVICE_CONFIG` | `type:"INFO"` — `info` carries a config-blob diff (one or more keys that just changed). Keys observed in the wild: `flameAlarm` (**boolean**; Studio's `handleControlFlame` writes `true`/`false`, not an int enum), `beepEnable`, `gapCheck`, `gapCheckWithKey`, `machineLockCheck`, `autoSleepEnable`, `fillLightBrightFront`, `fillLightBrightBack` (0-255 native), `purifierTimeout`, `purifierSpeed`, `workingMode` (`NORMAL` = stationary / Stops-when-moved enabled, `HANDLE` = handheld override / disabled), `airAssistDelay`, `smokingFanDelay`, `airassistCut`, `airassistGrave`, `sleepTimeout`, `sleepTimeoutOpenGap`, `printToolType`, `fireLevel`, `globalOffsetZ`, `innerZOffset`, `secondOffsetFlag`, `zPositionCompensateSmall`, `ConveyorAngleCompensate`, `ConveyorURate`. |
| `/device/info` | `MACHINE_INFO` | `type:"INFO"` — full machine identity blob (`deviceName`, `sn`, `mac`, `firmware.package_version`, `laserPower[]`, `hardware{}`). MetalFab returns an empty body for the `GET /v1/device/machineInfo`; the same payload arrives via this push a few hundred ms after the WS opens. Consumers should fall back to it when the GET is empty. |
| `/peripheral/<type>` | varies | Per-peripheral push. Observed types: `drawer`, `water_pump`, `water_line`, `cooling_fan`, `smoking_fan`, `cpu_fan`, `uv_fire_sensor`, `ir_led`, `fill_light`, `digital_screen`, `ext_purifier`, `gyro`, `laser_head`, `ir_measure_distance`. |
| `/drawer/status` | `DRAWER` | Drawer transitions. **Note:** the `type` strings invert the obvious meaning — firmware emits `type:"OPEN"` when the drawer is pushed back into the slot, `type:"CLOSE"` when it is pulled out (matches the `state:"on"` / `state:"off"` polarity of the polled `drawer` peripheral). |
| `/emergency_stop/status` | `EMERGENCY_STOP` | `type:"VOLTAGE_TRIGGER"` (e-stop pressed) / `"RESUME"` (released). Emitted by GS002 (F1) / GS003 (F1 Ultra V2) / GS005 (F1 Lite) / GS006 (F2 Ultra UV) and the rest of the F2 family. Newer firmware spelling. |
| `/emergency/status` | `EMERGENCY_STOP` | Older spelling used **only** by HJ003 (MetalFab). Same `type` payload. Pairs with a `/work/mode MODE_CHANGE` push that sets `mode: "P_EMERGENCY_STOP"`. A consumer should subscribe to **both** URL variants. |
| `/laser_head/status` | `LASER_HEAD` | M1 Ultra (40.41.018): `type:"MODE_REPORT"` with `info:{x, y}` every second; `type:"VALUE_CHANGE"` with `info:"drivingUnLock"` / `"driving"` / `"drivingLock"` while a head is swapped on the quick-release carriage. No push names the fitted head; read `workhead_ID` after `drivingLock`. |
| `/board/link` | `BOARDS` | `type:"CONNECT"` — accessory board joined the device (e.g. `info:"weld_machine"`). |
| `/move/status` | `CONTROLLER` | `type:"AXIS_HOME_FINISHED"` — homing per axis (`info:"x"` / `"y"` / `"z"` / `"xy"`). |
| `/laserhead/status` | `LASER_HEAD` | `type:"BUSY"` / `"IDLE"` — laser-head working flag. |
| `/weld/alarm` | `WELD_DEVICE` | MetalFab welding accessory: `type:"AIR_PRESSURE"` (`info` is bar × 100), `"CONNECT"` (`info` = laser power in W), `"DISCONNECT"`. |
| `/button/status` | `BUTTON` | Physical-button event from the device's front panel. Observed `type` strings: `SHORT_PRESS`, `LONG_PRESS`, `DOUBLE_PRESS`. **Watch out** — HJ003 and the F2 family (GS006 / GS007 / GS009) firmware emit `SHOERT_PRESS` (sic) for short presses; consumers should normalise the typo. |
| `/fire/alarm` | `FIRE_RECOGNITION` | Vision-based flame detection (separate from the e-stop / `state.alarm_present` polled field). Use as the canonical trigger for a fire-warning event. |
| `/batch/status` | `BATCH_PRODUCTION` | Progress / state changes in `/v1/processing/batch` runs. |
| `/conveyor/alarm` | `CONVEYOR` | Extender / conveyor attachment errors. |
| `/display/status` | `DISPLAY` | Front-panel display events (brightness change, wake / sleep). |
| `/bluetooth_dongle/alarm` | `BLUETOOTH_DONGLE` | BT-dongle errors (disconnect / pairing failure). |
| `/boards/alarm` | `BOARDS` | Aggregate board-side alarm — distinct from `/board/link CONNECT`. |
| `/camera/alarm` | `CAMERA` | Camera subsystem error (init / restart failure). |
| `/temperature/alarm` | `CONTROLLER` | Over-temperature alarm (controller-board thermistor). `type` values include `TMP_HIGH`, `CUR_HIGH`. Surface as part of the Error Event. |
| `/gyro/alarm` | `GYRO_SENSOR` | Tilt / shock alarm. `type:"MACHINE_TILTED"`. Surface as part of the Error Event. |
| `/laser_head/alarm` | `LASER_HEAD` | Laser-head fault (not the BUSY/IDLE state push above). Surface as part of the Error Event. |
| `/z_axis/alarm` | `MOTOR_DRIVER` / `MOTOR_ALL` | Z-axis motion fault (`ELEMENT_NOT_FOUND`, `ELEMENT_ABNORMAL`, `FIND_EXCEPTION`). |
| `/u_axis/alarm` | `MOTOR_DRIVER` / `MOTOR_ALL` | U-axis (rotary) motion fault — only fires when a rotary attachment is bound. |
| `/machine_lock_for_md/status` | `MACHINE_LOCK_FOR_MD` | MetalFab-specific machine-lock variant (separate from `/machine_lock/status`). |
| `/machine_lock_for_md/alarm` | `MACHINE_LOCK_FOR_MD` | MetalFab machine-lock fault. |
| `/udisk/alarm` | `UDISK` | USB-disk-related fault (insertion-failure / read-failure). |

#### Field-presence guarantees

Many peripheral responses carry only the fields that have a meaningful
value at the moment the response is produced. A consumer should treat
absent fields as "unchanged" rather than clearing the previous value
— several V2 firmware revisions omit numeric fields when their hardware
sensor is currently warming up or unselected.

#### Per-firmware peripheral availability

Not every model accepts every `type` on `/v1/peripheral/param`. Live
captures show the firmware returning one of three error codes when the
type is unsupported:

| Code | Meaning | Behaviour |
|---|---|---|
| `-3` | `error action type !` — type recognised but state-query path missing | Stop polling for the rest of this WS connection |
| `10` | `device not support` — model does not have the hardware | Same |
| `1` | `failed` — generic, often from a `type` that needs a specific `data.action` body | Same (or retry with a known action body) |

E.g. MetalFab (HJ003) rejects `cooling_fan` / `smoking_fan` /
`airassistV2` with `-3` and the water-loop trio with `10`, while the
P-family answers all of them. A V2 client should keep a per-connection
"known-unsupported types" cache and skip the rejected ones on
subsequent polls.

#### Statistics field aliases

`/v1/device/statistics` returns model-specific keys:

| Model family | Keys observed |
|---|---|
| F1 Ultra V2 / GS003 / P3 | `timeModeWorking`, `timeSystemWork`, `numOnlineWorking`, `numOfflineWorking`, `toolRuntime` |
| MetalFab / HJ003 | `clickFlashDrive`, `clickLocalFile`, `fireboxV1_5Used`, `flashDriveGoProcessing`, `insertFlashDrive`, `lastProcessed`, `localFileGoProcessing`, `numOfflineWorking`, `numOnlineWorking` (no time-based counters) |
| F2 Ultra UV / GS009-CLASS-4 | `numOnlineWorking`, `numOfflineWorking` and other counts, no time. Its working time is `worktime` (seconds) in `/v1/device/machineInfo` and the `/device/info` push; `worktimes` there is the job count. |

Consumers should treat the absence of any key as "this firmware
doesn't track that counter" — the corresponding sensor stays
unavailable rather than reporting stale data.

#### Per-model endpoint divergences

Although every V2-capable model rides the same `instruction` channel
framing (port 28900 WSS, CRC envelope, transaction-id correlation,
push events), the actual route surface diverges across the per-model
Studio extension bundles. The audit below summarises which models
ship which alternative routes (verified against the per-model
bundles in Studio v1.7.23 `exts.zip`). Treat the base routes
documented above (`/v1/device/runtime-infos`,
`/v1/device/configs`, `/v1/device/statistics`, `/v1/device/alarms`,
`/v1/processing/state`, `/v1/camera/snap`) as the **F1 / F2 family
norm**; the divergences listed here are the firmware-specific
overrides:

| Endpoint | Models that diverge | Alternative used |
|---|---|---|
| `/v1/device/runtime-infos` | P2S | `/v1/device/runningStatus` |
| `/v1/device/configs` | P2S | `/v1/config/get` + `/v1/config/set` (legacy V1-style split) |
| `/v1/device/statistics` | P2S, DT001 | `/v1/device/workingInfo` (P2S/DT001); GS006 simply omits the route |
| `/v1/device/alarms` | F1, GS005, HJ003, M1Ultra, P2S, P3, DT001 | Not exposed — alarms surface only via push frames (`/temperature/alarm`, `/laser_head/alarm`, `/gyro/alarm`, `/fire/alarm`, …). |
| `/v1/device/mode` | F1, GS005, HJ003, M1Ultra, DT001 | Mode switch unavailable — these models ride status pushes only. |
| `/v1/processing/state` | DT001 | `/v1/processing/start`, `/v1/processing/pause`, `/v1/processing/stop` (three separate routes, no `action` param) |
| `/v1/camera/snap` | P2S, P3 | `/v1/camera/image` (with `data:{stream:"0" \| "1"}` on P2S, `{stream:"near" \| "upside"}` on P3) |
| `/v1/peripheral/param` (GET) | P3, DT001 | DT001 ships dedicated `/v1/peripheral/<type>` routes (`/v1/peripheral/fill_light`, `/v1/peripheral/ink_bottle`, `/v1/peripheral/heater_temp`, …) for the inkjet-specific sensors; P3 keeps the `/v1/peripheral/param` route but issues every state read as `PUT` with `data:{action:"get_…"}` rather than GET. |
| `/v1/device/upgrade-mode` | (none — universal across V2 models) | — |
| `/v1/filetransfer/{upload,download,finish}` | (none — universal) | — |
| `/v1/parts/control` | (none — universal) | — |

Newer firmware (Studio v1.7.23 ships M2 / JS002) introduces a
parallel `/v1/platform/*` namespace covering the same surface
(machine identity, state, config, capabilities, alarm, camera) plus
a `/v1/project/*` namespace for per-peripheral / per-tool routes.
See [M2 protocol](#m2-protocol) for the full URL set; the legacy
`/v1/*` surface above remains live on every existing V2-firmware
device (F1, F1 Ultra, F1 Lite, F2 family, M1 Ultra, P2S, P3,
MetalFab, Apparel Printer).

#### Endpoints that answer but do not work

A V2 laser answers most routes of the shared `/v1/*` surface, even for
a feature it does not have: the request gets a well-formed reply, not
an error or a 404. A route that answers is therefore no proof that the
feature works on that model. Check the feature itself on the hardware,
and check whether Studio offers it for that model, before building on
it.

Measured examples (F2 Ultra UV, firmware 40.130.023.00.ht5):

- **Power-loss resume** (`/v1/processing/powerResume`). Studio reads it
  at connect (`getPowerResume`, `GET ?action=query`) and, when it
  reports a job, shows "Unfinished processing task detected" with
  Continue and Discard (`setPowerResume`, `PUT ?action=start` or
  `?action=cancel`; after Continue, Studio asks to press the button on
  the laser).
  - The query always answered `{status: false}`, also right after the
    power was cut during a job. Three tests: a job started from the
    laser, a job started from Studio, and a longer power cut.
  - At boot the laser instead pushes `/work/result` with
    `{result: "failed", timeUse: 0}`: the job is reported as failed,
    not kept to continue.
  - Studio offers no power-loss setting for this model.
  - The `PUT` was not tried, because there was never a job to continue.
- **Live camera video** (`/v1/platform/camera/live`). It answers
  "camera disabled" for every camera name, and the live video port
  8329 is closed. Studio takes photos only (`/v1/camera/snap`, about
  0.3 s each), so a live view is built from photos.


---

## BT accessory subsystem

Cross-family wire reference for the Bluetooth-paired accessories
(IF2 / IF2 2.0 smoke purifier, AP2 air cleaner, cabinet
purifier, AirPump, FireExtinguisher, UV sensor, dongle, …) that
hang off the laser via a UART485-tunneled BLE link.

### Transport

xTool Studio talks to BT accessories through three equivalent
transports — each family exposes at least one:

| Family | Endpoint | Method | Notes |
|---|---|---|---|
| S1 | M-code over WS port 8081 + `M9039` push frames | — | **No F0F7 tunnel.** S1 firmware doesn't serve `/passthrough`; raw WS is the only path. |
| REST V1 family | `http://<host>:8080/passthrough` | POST | F0F7 envelope |
| D-series (D1 / D1 Pro / D1 Pro 2.0) | `http://<host>:8080/passthrough` | POST | F0F7 envelope |
| WS-V2 family | `/v1/parts/control` over the `instruction` WS | POST | F0F7 envelope |

Body shape for the three families that do have an F0F7 tunnel:

```json
{"link": "uart485", "data_b64": "<base64(F0F7-frame)>"}
```

Response carries the F0F7-framed reply under the same
``data_b64`` field. Studio rewrites `link` per device: `linkMotion` on
the Apparel Printer (DT001), `linkDongle` on the Apparel Printer Plus
(DT003); `uart485` everywhere else.

**S1 is the exception.** It has no `/passthrough` and no
`parts_control` channel — the BT-accessory surface reachable on
S1 is limited to:

- ``M1098`` — fixed-slot firmware-version array of directly-
  wired (USB / serial) accessories (Fire Extinguisher, Air
  Pump, Riser Base, …).
- ``M9039`` push frames — the firmware emits these whenever
  the AP2 air cleaner state changes. The latest snapshot is
  the only AP2 state available on this family.

Air-assist (`M15` / `M1099`) is **not** a BT accessory on S1 —
it's wired to the laser host. On the other families the
equivalent functionality rides the BT tunnel, but on S1 the
laser MCU drives the pump directly via the same M-code WS that
carries the rest of the laser-host commands.

### F0F7 envelope

Mirror of Studio's ``Yt`` (encode) / ``Ft`` (decode) helpers from
the minified bundle. Byte layout:

```
0xF0  prefix(5)  cmd_utf8  0x0A  checksum  0xF7
```

- ``prefix`` is the per-accessory-type discriminator. 5 bytes for
  every supported accessory. ``checksum`` is
  ``sum(prefix + cmd_utf8 + b"\n") & 0x7F``.
- Encoded payload is base64-wrapped before being put into the
  ``data_b64`` JSON field.

Common prefixes from the Studio bundles:

| Type | Prefix bytes |
|---|---|
| Dongle | `[71,115,100,1,0]` ("Gsd") |
| Purifier (cabinet) | `[69,115,96,1,0]` ("Es`") |
| LargePurifier | `[76,115,107,1,0]` ("Lsk") |
| BackpackPurifier | `[84,115,111,1,0]` ("Tso") |
| DuctFan (IF2) | `[70,115,99,1,0]` ("Fsc") |
| DuctFanV3 (IF2 2.0) | `[78,115,99,1,0]` ("Nsc") |
| AirPump / AirPumpV2 | `[70,115,99,1,0]` (shares with DuctFan) |

### Discovery — `M9098 getAllDangleConnectList`

Lists currently-paired accessories on the dongle. Only families
that have an F0F7 tunnel (V2 / REST / D-series) use this M-code.
The reply decodes into ``{type_id, sn/mac, status}`` rows.

**V2 / REST / D-series (CSV variant)** — request goes through
the F0F7 ``/passthrough`` (REST + D-series) or
``/v1/parts/control`` (V2) tunnel:

```
num,mac,type_hex,status;num,mac,type_hex,status;…
```

- ``type_hex`` is the 2-char ``Te.*`` enum value
  (e.g. ``"34"`` = 0x34 = 52 = ``Purifier``).
- ``status`` is ``"1"`` for connected. A paired accessory that is
  switched off stays in the list with ``"0"`` (an AP2 on a DT001), and
  answers no info M-code.

The numeric ``type_id_raw`` resolves through the ``Te`` enum
(see below).

**S1 — no `M9098` walk.** S1 firmware doesn't serve the F0F7
tunnel that carries the CSV reply, and the raw-WS variant of
``M9098`` is shaped differently per firmware build with no
stable type discriminator. There is no way to enumerate BT
accessories on S1; AP2 state has to be read from the `M9039`
push frames the firmware emits autonomously, and USB / serial
accessories from the `M1098` slot array (below).

### S1 ``M1098`` — directly-wired (USB / serial) accessories

Distinct from the BT-bound ``M9098`` enumeration: S1's ``M1098``
returns a fixed-position firmware-version array — one slot per
hardwired accessory class the chassis can host. Indexes are
stable across firmware revisions; the per-slot string is empty
when nothing is attached, or the accessory's firmware version
otherwise.

| Slot | Type id | Notes |
|---|---|---|
| 0 | `Purifier` | AP2 air cleaner (also surfaces via the BT path / M9039 push cache — the BT entry wins because of its richer field set) |
| 1 | `FireExtinguisher` | original Fire Extinguisher unit |
| 2 | `AirPump` | Air Pump 1.0 |
| 3 | `AirPumpV2` | Air Pump 2.0 |
| 4 | `FireExtinguisherV1_5` | Fire Extinguisher v1.5 |

A non-empty slot carries the firmware-version string only — no
serial, no per-accessory state fields. Anything richer requires
the M-code surface listed below (which on S1 is largely
unreachable; on the other families it's wrapped in the F0F7
tunnel).

Other families (REST V1 / D-series / WS-V2) don't expose
``M1098`` as a slot array; their per-accessory firmware versions
come back through individual ``M99`` / ``M9097`` info queries
tunneled via the F0F7 path above.

### Per-accessory M-codes

Each accessory advertises a single "info M-code" that returns a
flat state-snapshot line. Writers (gear set, buzzer toggle,
filter reset) ride the same transport with a different M-code.

> Laser-host M-codes — `M15`, `M1099`, `M1100` — do **not**
> travel through the F0F7 tunnel even though they read /
> write what looks like accessory state. They target the
> laser MCU directly over the family's main API (raw WS on
> S1; HTTP `/cmd` on REST / D-series; the `instruction` WS
> on V2). The "AirPump" rows below combine BT-side info
> (`M9082` reply) with laser-host writes (`M15` + `M1099`)
> on families where both apply; S1 only has the laser-host
> half.

| Accessory type | Info M-code | Reply tokens | Writers |
|---|---|---|---|
| `DuctFan` / `DuctFanV3` | `M9082` | DuctFan: ``<v1> <v2> A<gear> C<ctrl> Z<buzzer> E:"<sn>"``. DuctFanV3 (IF2 2.0, verified live on F2 Ultra UV firmware 40.130.021 against a 14-action Studio click trace): ``A<firmware-version-string> B<current_gear> C<c_state> D<mode_class> E:"<sn>" S<buzzer> Z<connected>``. **Field semantics:** `A` = full dotted firmware version (parse positionally, not via `num()`). `B` = current motor speed; in Manual mode this is the gear (1–4); in Manual Off it holds the residual RPM of the prior gear; in Auto modes it reports the ramping speed. `D` = mode_class — authoritative mode discriminator: `2` = Manual Off, `3` = Manual running, `4` = Auto running. `C` = transient state indicator (alternates 2/3 across mode transitions; semantics unclear, ignore unless debugging). `Z` = buzzer flag (Studio reads `fanBuzzerEnable` from `Z`). **Caveat:** `D=4` does NOT distinguish Auto Regular from Auto Quiet — both yield the same poll. The Auto gear and preset are not in the reply; the M9064 push carries the Auto gear (`B`), and Studio's quiet preset is one gear below its regular one (`M9064 B3 C4` regular, `M9064 B2 C4` quiet by default). | DuctFan: `M9064 <mode><gear>` (mode = `A` Manual / `B` Auto). DuctFanV3: `M9064 <A\|B><gear> C<2\|3\|4>` (see the IF2 2.0 write table below), `M9079 S<0\|1>` (buzzer), `M9085 T<seconds>` (post-run timer), `M9258 A0` (reset filter) |
| `Purifier` / `BigPurifierV3` / `LargePurifier` | `M9033` | ``<v1> <v2> <gear> H<H> I<I> J<J> K<K> L<L> E:"<sn>"`` (H/I/J/K/L = pre / medium / carbon / dense_carbon / hepa filter % per AP2 datasheet) | `M9039 <gear>` (gear), `M9258 0` (reset filter) |
| `BackpackPurifier` | `M9033` | `<vA> H<H> I<I> L<L> E:"<sn>"` (3-filter variant) | `M9258 <filterType>0` (reset filter) |
| `AirPump` / `AirPumpV2` | `M9082` | reuses the DuctFan parser (sn + gear) | — |
| `Dongle` | `M9097` | `<version> E:"<sn>"` | — |
| `FireExtinguisher` / `SafetyFireBoxPro` / `UvSensor` / `MultiFunctionalBase` / `Feeder` / `HotStampingPen` / `UltrasonicKnife` | (stub) | sn + version only | — |

Filter wear semantics: the AP2 datasheet names the cabinet
purifier's 5 filters
``pre`` / ``medium`` / ``carbon`` / ``dense_carbon`` / ``hepa``.
Studio's anonymous tokens H/I/J/K/L map onto these names in
order.

### `/accessory/status` push (V2 only)

The WS-V2 ``instruction`` channel emits an ``/accessory/status``
push event whenever a paired accessory's gear, buzzer, or filter-
wear state changes. Observed shape on F2 Ultra UV (GS006) with an
IF2 2.0 paired:

```
{
  "url": "/accessory/status",
  "module": "DEVID_MCODE",
  "type": "VALUE_CHANGE",
  "info": { "mcode": "M9064 A1 B3 C4 D0 S0" }
}
```

``info.mcode`` carries the full M-code body of the accessory's
info reply (same shape Studio polls via the F0F7 tunnel — see
"Per-accessory M-codes" below). Consumers route by the M-code
opcode (e.g. ``M9064`` → DuctFan / DuctFanV3, ``M9039`` →
Purifier family) and merge the parsed fields into the paired
accessory's cached state without waiting on the next BT walk.

**DuctFanV3 ``M9064`` push body** (Studio's M9064 report handler):
``A<gear> B<auto_gear> C<mode> D<d> S<alert>``, for example
``M9064 A4 B3 C4 D0 S0``. ``C`` is the mode: ``2`` = Manual Off,
``3`` = Manual, ``4`` = Auto. ``A`` is the Manual gear (kept while
in Auto or Off), ``B`` is the gear Auto runs at, and ``D`` is
always ``0``. ``S`` carries alerts: ``1`` fan stall, ``2`` cleaning
reminder, ``3`` both. The M9082 poll reports the mode in ``D``
instead (see the table above); the push does not.

**DuctFanV3 ``M9064`` write** (Studio's ``setFanGearV3``):
``M9064 ${ctr}${gear} ${mode}`` with ``ctr`` = ``A`` (Manual) or
``B`` (Auto) and ``mode`` = ``C3`` (Manual), ``C4`` (Auto) or
``C2`` (Manual gear 0, Off):

| Action | Command |
|---|---|
| Off | `M9064 A0 C2` |
| Manual gear n (1-4) | `M9064 A<n> C3` |
| Auto (Studio's default gear 3) | `M9064 B3 C4` |
| Auto, quiet work mode (one gear less) | `M9064 B2 C4` |

Without the ``C`` token the IF2 2.0 stores the gear but keeps its
mode, so a gear set while Off leaves the fan off. Studio's Auto
gear is the gear of the current processing mode (default 3);
neither the poll nor the push names the regular or quiet preset.

### `M9098` reply shape per family

Two shapes are observed in the wild. Both ride the same F0F7
tunnel and a parser has to auto-detect them per row:

| Family | Carrier | Reply tokens |
|---|---|---|
| WS-V2 (older firmware: F1 Ultra V2) | `/v1/parts/control` (F0F7) | V2 ``A<type> B<status> E:"<sn>"`` tokens |
| WS-V2 (newer firmware: F2 Ultra UV, …) | `/v1/parts/control` (F0F7) | CSV variant ``num,mac,type_hex,status;`` per row (see [Discovery](#discovery--m9098-getalldangleconnectlist) above) |
| REST V1 | `/passthrough` port 8080 (F0F7) | V2 token shape (firmware mirrors REST and V2); newer V1 builds may also emit the CSV variant |
| D-series | `/passthrough` port 8080 (F0F7) | V2 token shape |
| S1 | — | No usable `M9098`. AP2 derives from `M9039` push frames; USB/serial accessories from `M1098`. |

The CSV row's ``type_hex`` is the first byte of the
``Te.F0F7``-prefix array (the same enum used by the token
shape — table below); the remaining hex chars are the rest of
the prefix bytes (e.g. ``4E736300`` → ``0x4E`` = 78 =
``DuctFanV3``, followed by ``Nsc\0``).

### `Te` enum (numeric type-id mapping)

The 2-char hex token in the `M9098` CSV identifies the
accessory type. Only the WS-V2 / REST / D-series Studio
bundles use this — they all share the ``Te.*`` enum:

| Hex | Type id |
|---|---|
| 0x32 (50) | FireExtinguisherV1_5 |
| 0x34 (52) | Purifier |
| 0x3D (61) | AirPump |
| 0x40 (64) | AirPumpV2 |
| 0x45 (69) | LargePurifier (SafetyPro AP2, prefix `[69,115,96,1,0]`; seen as `45736000` on a DT001) |
| 0x46 (70) | DuctFan |
| 0x4A (74) | Dongle |
| 0x4B (75) | UvSensor |
| 0x4C (76) | LargePurifierV3 (AP2 Max) |
| 0x4E (78) | DuctFanV3 |
| 0x52 (82) | SafetyFireBoxPro |
| 0x53 (83) | MultiFunctionalBase |
| 0x54 (84) | BackpackPurifier |

Unknown ids are logged once and skipped; the registry extends
as accessories with live logs land in the issue tracker.

### Brand-name mapping (Studio `bF` table)

Studio's `bF` firmware-id → marketing-name dict:

| Type id | Brand label |
|---|---|
| `DuctFan` | xTool SafetyPro IF2 |
| `DuctFanV3` | xTool SafetyPro IF2 2.0 |
| `Purifier` | xTool SafetyPro AP2 |
| `LargePurifier` | xTool SafetyPro AP2 (firmware `xTool-bigPurifier-firmware`) |
| `LargePurifierV3` | xTool SafetyPro AP2 Max |
| `BackpackPurifier` | xTool Backpack Purifier |
| `AirPump` | xTool Smart Air Assist |
| `AirPumpV2` | xTool Air-Compress Assist |
| `FireExtinguisher` | xTool Fire Safety Set |
| `FireExtinguisherV1_5` | xTool Fire Safety Set v1.5 |
| `SafetyFireBoxPro` | xTool Fire Safety Set 2 (Studio: `accessory.safetyFireBoxPro.name`) |
| `UvSensor` | xTool Firesense Hub |
| `Dongle` | xTool Bluetooth Dongle |
| `MultiFunctionalBase` | xTool MultiFunctional Base |
| `Feeder` | xTool Feeder |
| `HotStampingPen` | xTool Hot Stamping Pen |
| `UltrasonicKnife` | xTool Ultrasonic Knife |

### Semantics gotchas

**M15 air-assist flags (laser host).** `M15 A<n> S<gear>`
carries two independent fields:

- `A` — accessory plug state. `A=1` means the air-assist pump
  is wired up to the laser; `A=0` means no hardware detected.
  Raw connectivity flag only.
- `S` — commanded gear (0 … N). `S=0` means the pump is idle
  even if `A=1`.

Air is actually flowing only when both `A=1` **and** `S>0`.
Watching `A` alone reports "running" the moment the hardware
is plugged in.

**`M1098` carries no serial numbers.** Slot index is the only
stable per-accessory discriminator. Anything richer (firmware
version, gear, filter wear, …) requires the M-code surface
above — which on S1 is largely unreachable.

**Cross-variant reply shapes.** The cabinet `Purifier` and the
S1 AP2 share `M9033` as their info M-code but their replies
diverge: the AP2 push frame carries the running flag plus the
two `purifier_sensor_d` / `purifier_sensor_s` particle
counters; a plain cabinet `Purifier` reply does not. Field-
presence (rather than accessory type) is the reliable
discriminator.


---

## REST API family (F1 / F1 Ultra / F1 Ultra V2 / F1 Lite / F2 / F2 Ultra / F2 Ultra Single / F2 Ultra UV / M1 / M1 Ultra / MetalFab / P1 / P2 / P2S / P3 / Apparel Printer)

JSON over HTTP. Verified against the per-model `index.js` bundles in the XCS APK and the newer xTool Studio Windows app (`exts.zip/<model>/index.js`).

### M1 dialect — mixed text/JSON shapes

The original M1 uses a distinct V1 REST surface (separate from the F-series, P-series and M1 Ultra "modern" V1 dialect). Its device-identity bootstrap stitches **multiple endpoints with mixed response shapes** — some return bare text, some JSON.

| Endpoint | Return | Field used |
|---|---|---|
| `GET /system?action=get_dev_name` | plain string | device name |
| `GET /getmachinetype` | plain string | serial / machine-type code |
| `GET /getlaserpowertype` | JSON `{result:"<W>"}` | laser power (W) |
| `GET /system?action=version_v2` | JSON `{package_version, master_h3_laserservice, …}` | firmware version |
| `GET /net?action=ifconfig&t=<ms>` | JSON `{mac, wlan0-ip, eth0-0-ip, …}` | MAC + IPs |

Other V1 models expose a single `GET /device/machineInfo` endpoint that returns the full identity blob as one JSON object. M1 doesn't implement that path — hitting it returns an empty body / non-JSON. Clients calling `/device/machineInfo` against M1 will see `Expecting value: line 1 column 1` parse errors.

The M1 also uses different action paths for job control (`/cnc/cmd?cmd=<M-code>` for homing/light/lock, `/cnc/data?action=start|pause|stop` for processing) and fill-light (`/setfilllight?bright=<n>` GET-with-query instead of POST-body). The same legacy dialect applies to P1 (oldest Laserbox firmware).

Studio's M1 reads a job's progress with `POST /cnc/data?query=progress`
(`queryProcessPercent`), which answers `{progress}` in percent;
`/cnc/data?action=progress` and `/progress` do not answer. Its camera
photo is `GET :8329/snap?stream=0` (`captureImage`), a JPEG. Every
`/cnc/status` reply carries `CPU_TEMP`, the CPU temperature in °C as a
string; Studio does not read it.

### Ports

| Port | Purpose |
|---|---|
| 8080 | Main HTTP API — device info, running status, peripherals |
| 8087 | Firmware upload (`/upgrade_version` handshake + `/package` flash) |
| 8329 | Camera (`/camera/snap`, `/camera/exposure`) |

### Main API on port 8080

| Endpoint | Method | Purpose |
|---|---|---|
| `/device/machineInfo` | GET | Serial, model, name, firmware |
| `/device/runningStatus` | GET | Job state, mode |
| `/cnc/status` | GET | Status code mappable to M222 codes |
| `/cnc/data?action=upload&zip=false&id=-1` | POST | Upload G-code |
| `/processing/upload` | POST multipart | Upload processing G-code (P2 family) |
| `/peripheral/fill_light` | POST `{action:"set_bri",idx,value}` | Fill light brightness. **Note:** on F2 family V2 firmware this endpoint accepts the PUT but never persists the value — Studio writes brightness through `/v1/device/configs` with `fillLightBrightFront` / `fillLightBrightBack` keys instead. The peripheral endpoint is read-only on those models. |
| `/peripheral/laser_head` | POST | `{action:"go_to",x,y,waitTime}` move head, `{action:"get_coord"}` query |
| `/peripheral/ir_led` | POST `{action:"on/off",index}` | IR LED (1=close camera, 2=global) — P2/P2S |
| `/peripheral/gap` | GET | Cover state — `data.state==="off"` means cover closed (Studio's `isCover`; checked on the P2) |
| `/peripheral/airassist?action=get` | GET | Air-Assist V2 connect state — `state==="on"` means accessory attached. Used by M1 Ultra. |
| `/config/get` (`type:"user", kv:["airassistCut","airassistGrave"]`) | POST | M1 Ultra default Air-Assist gear for cut and engrave operations. |
| `/config/set` (`type:"user", kv:{airassistCut: <gear>}` or `airassistGrave`) | POST | Set the default Air-Assist gear (applied to next job). |
| `/peripheral/digital_lock` | POST `{action:"on/off"}` | Lock (`on`) or unlock the cover (P2) |
| `/peripheral/ir_measure_distance` | POST `{action:"get_distance",type:"single"}` | IR reading (P2): `{distance, coord_x, coord_y}`, where `distance` is the material's **thickness** (`laserMeasureOffset` Z minus the sensor's distance; measured on a P2, firmware 40.21.025). The sensor reads only while the close red dot (`ir_led` index 1) is on; with it off the reply is always Z (the sensor read nothing). The reply cannot tell "no reading" from a real one; the next row can. |
| `/peripheral/quest/ir_measure_distance` | GET | The IR sensor's own distance (P2): `{distance, coord_x, coord_y}`. `distance` is 0 while the sensor has no reading (dot off, or within about 0.2 s of the dot turning on) and -1 when the P2 could not talk to it. The sensor starts when the dot turns on: asked in the first 0.2 s, the P2 sometimes fails to reach it (about 1 time in 15 measured), replies -1 (thickness Z + 1 on the row above) and raises the warning `MEASURE_DISTANCE_SENSOR` / `COMMUNI_ABNORMAL` in `/device/runningStatus`, which stays until the P2 restarts. From 0.3 s after, 90 of 90 readings were good. |
| `/device/modeSwitch` | POST | Switch mode |
| `/parts` | POST multipart, port **8080** | Upload accessory firmware |
| `/partsProgress` | GET, port **8080** | Accessory firmware update progress |
| `/file?action=…` | GET | Download device files (calibration, machinetype.txt, …) |

### Firmware endpoints (port 8087)

| Endpoint | Method | Notes |
|---|---|---|
| `/upgrade_version?force_upgrade=1[&machine_type=<code>]` | GET | Handshake. `machine_type` per model — see [Cloud content IDs](#cloud-content-ids-and-machine_type-per-model). |
| `/package?action=burn` | POST raw blob | Upload + flash main firmware. |
| `/script` | POST raw blob | Upload firmware script (M1 four-step flow only). |
| `/burn?reboot=true` | POST | Trigger reboot after script + package upload (M1 only). |

Full per-family flash sequence is documented under
[Firmware update protocol → Flash flow](#flash-flow).

### Camera on port 8329

P2/P2S/F1/F1 Ultra:

| Endpoint | Method | Notes |
|---|---|---|
| `/camera/snap?stream=0` | GET, blob | Global / overview camera |
| `/camera/snap?stream=1` | GET, blob | Local / close camera |
| `/camera/exposure?stream=0/1` | POST `{value:<int>}` | Set exposure |
| `/camera/fireRecord` | POST, blob | Recorded flame snapshot (F1 Ultra) |


### Endpoint map (Linux `laserservice` HTTP daemon, port 8080)

The Linux-based REST family shares the same `laserservice` HTTP daemon, but each model exposes a slightly different subset. The tables below catalogue every path observed in the binary across all REST models.

#### Status & control

| Path | Notes |
|---|---|
| `/cnc/status` | Live status (mode + subMode) |
| `/cnc/data` | G-code stream / job pump |
| `/cnc/data_owner` | Job owner — used to detect XCS-vs-mobile conflict |
| `/cnc/cmd` | One-shot G-code |
| `/cnc/light` | Built-in fill-light bri (`{action:set_bri,value}`) |
| `/cnc/fan` | Cooling fan control |
| `/cnc/reset` | Soft reset |
| `/cnc/resetfirmware` | Reset MCU firmware |
| `/system` | mac / version / sn / dev_name (same as D-series) |
| `/peripherystatus` | Aggregated peripheral state |
| `/peripherals` / `/parts` / `/partsProgress` | Multi-part / kit accessory job info |

#### Device info / mode

| Path | Notes |
|---|---|
| `/device/machineInfo` | Returns `{deviceName,sn,mac,ip,laserPower,firmware,…}` |
| `/device/runningStatus` | Job running mode JSON |
| `/device/workingInfo` | `{taskId}` plus job stats |
| `/device/modeSwitch` | Toggle laser mode (cut / engrave / dot etc.) |
| `/device/upgrade` | Firmware OTA |
| `/getmachineID` / `/getmachineinfo` / `/getmachinetype` | Various ID/info paths (some redundant for legacy clients) |
| `/gethardwaretype` | Hardware revision |
| `/getmode` / `/setmode` | Working mode get/set |
| `/getofflinemode` / `/setofflinemode` | Offline button-button mode |
| `/getprintToolType` / `/setprintToolType` | Tool type (laser, knife, …) |

#### Peripherals (each `/peripheral/<x>` accepts `?action=get` for state)

| Path | Notes |
|---|---|
| `/peripheral/fill_light` | Brightness 0-255 (REST integer scale) |
| `/peripheral/ir_led` | IR LEDs (close camera + global on P2) |
| `/peripheral/digital_lock` | Cover digital lock |
| `/peripheral/gap` | Cover open detection |
| `/peripheral/drawer` | Front-drawer position |
| `/peripheral/laser_head` | Coordinate query / move |
| `/peripheral/ir_measure_distance` | IR distance probe |
| `/peripheral/quest/ir_measure_distance` | Same as above with averaging |
| `/peripheral/gyro` | 3-axis accelerometer (`gyro_x/y/z`) |
| `/peripheral/beep` | Buzzer toggle / pattern |
| `/peripheral/button` | Last physical button event (short / long / long-long / double) |
| `/peripheral/cooling_fan` | CPU + laser cooling |
| `/peripheral/smoking_fan` | Smoke extraction |
| `/peripheral/air_pump` | V1 air-pump |
| `/peripheral/airassist` | V2 Air-Assist on/off (M1 Ultra only) |
| `/peripheral/airassistV2` | V2 Air-Assist Bluetooth pairing |
| `/peripheral/ext_purifier` | External purifier |
| `/peripheral/fire_extinguisher` / `/peripheral/fire_extinguisherV1_5` | Fire suppressor (two HW revisions) |
| `/peripheral/fire_sensor` / `/peripheral/uv_fire_sensor` | UV-based + IR-based fire detect |
| `/peripheral/water_flow` / `/peripheral/water_pump` / `/peripheral/water_tmp` / `/peripheral/water_line` | Water cooling — F1 Ultra fiber laser |
| `/peripheral/machine_lock` | Lock state |
| `/peripheral/digital_screen` | Built-in display |
| `/peripheral/camera_power` | Camera power |
| `/peripheral/motion_control` | Low-level motion override |
| `/peripheral/ui_led` | Front status LED ring |
| `/peripheral/led_on_board` | M1 Ultra board LEDs |
| `/peripheral/Z_ntc_temp` / `/peripheral/Z_firedetect` / `/peripheral/Z_firedetect_temp` | M1 Ultra Z-axis temp & fire sensors |
| `/peripheral/heighten` | M1 Ultra raise/lower stage |
| `/peripheral/conveyor` | F1 Ultra conveyor accessory |
| `/peripheral/inkjet_printer` | M1 Ultra inkjet head |
| `/peripheral/knife_cut_plate` / `/peripheral/knife_head` | M1 Ultra knife head accessory |
| `/peripheral/coaxial_Ir` | P2S coaxial IR |
| `/peripheral/flame_process` | P2S flame-handling state |
| `/peripheral/encoder` | M1 Ultra rotary encoder |
| `/peripheral/ultrason` | M1 Ultra ultrasonic probe |
| `/peripheral/attitude` | M1 Ultra IMU attitude vector |
| `/peripheral/adsorption_mat` | M1 Ultra vacuum bed |
| `/peripheral/calibrate_area` | Calibration area |
| `/peripheral/crossred` / `/peripheral/crossred_Offset` | Cross-laser pointer + offset |
| `/peripheral/laser_height_offset` | Z height calibration |
| `/peripheral/workhead_ID` / `/peripheral/workhead_ZHeight` / `/peripheral/workhead_Zchange` | Workhead identity / height |
| `/peripheral/z_tmc_current` | Z-axis stepper current |
| `/peripheral/position` | Job-absolute position |

#### Camera / measure (P2 / P2S / F1 Ultra)

| Path | Notes |
|---|---|
| `/camera/snap?stream=<0/1>` | JPEG snapshot (port **8329**) |
| `/camera/exposure?stream=<0/1>` | Exposure config |
| `/camera/fireRecord` | Last flame snapshot (F1 Ultra) |
| `/measure/getDistance` | IR-distance probe result |
| `/measure/circleCode` / `/measure/qrCode` | Calibration codes |
| `/measure/recogniseProfile` | Auto-profile detection |
| `/opencamera` / `/openir` / `/openelock` | Power gates for camera, IR LEDs and electronic lock |

#### Job / processing

| Path | Notes |
|---|---|
| `/processing/start` / `/pause` / `/resume` / `/stop` / `/restart` / `/replace` | Job control |
| `/processing/upload` | Push G-code |
| `/processing/download` | Pull G-code |
| `/processing/progress` | Poll `{progress,workingTime,…}` |
| `/processing/print_type` | Vector / raster / mixed |
| `/processing/batch` / `/processing/backup` / `/processing/powerResume` / `/processing/worktime` | F1 Ultra extras |
| `/parts` / `/partsProgress` | Multi-part jobs |

#### Firmware / config / debug

| Path | Notes |
|---|---|
| `/firmware/handshake` | Pre-flash handshake (replaces port 8087 path on newer FW) |
| `/firmware/upgradeAll` | Multi-MCU upgrade trigger |
| `/config/get` (POST `{type:"user",kv:[…]}`) | Read user config keys (e.g. `airassistCut/Grave`, `EXTPurifierTimeout`, `purifierSpeed`, `beepEnable`, `flameLevelHLSelect`) |
| `/config/set` (POST same shape) | Write user config |
| `/config/operate` / `/config/resume` / `/config/back_to_factory` / `/config/reset_to_factory` / `/config/delete` | Factory reset / recovery |
| `/alarm/control` / `/alarm/getRecord` | Alarm enable + history |
| `/extender/control` | Toggle SafetyPro IF2 / AP2 |
| `/focus/control` | Auto-focus |
| `/debug/loglevel` / `/debug/running` | Runtime debug |
| `/setdate` | Set device clock |
| `/reboot` / `/sleepwakeup` | Power management |
| `/headbackhome` | Home laser head |
| `/recoveryfactory` / `/backupfactory` / `/recoveryCamCali` / `/recoveryCutoffsiteCali` / `/recoveryIrCali` / `/recoveryMotionoffsiteCali` / `/recoveryConfigKeyValue` | Factory backup / restore |
| `/openCPUFan` | M1 only: force CPU fan |
| `/simulate_open_door` / `/simulate_close_door` / `/simulate_press_button` / `/simulate_alarm` / `/simulate_fire` | F1 Ultra: hardware-event simulator (testing) |
| `/passthrough` | Raw G-code → MCU |
| `/time/sync` | NTP-style time sync |
| `/setBeepEnable` / `/getBeepEnable` | Buzzer toggle |
| `/setFilllightAutoClosetimout` / `/getFilllightAutoClosetimout` | Fill-light auto-off |
| `/setIrlightAutoClosetimout` / `/getIrlightAutoClosetimout` | IR-light auto-off |
| `/setsleeptimeout` / `/getsleeptimeout` | Idle sleep timeout |
| `/setsleeptimeoutopengap` / `/getsleeptimeoutopengap` | Sleep timeout when cover open |
| `/getlaserpower` / `/setlaserpower` / `/getlaserpowertype` / `/setlaserpowertype` | Laser power info |
| `/getfilllight` / `/setfilllight` | Fill-light brightness |
| `/getinfraredlight` / `/setinfraredlight` | IR illumination |
| `/getdotlaserpower` / `/setdotlaserpower` | Red-dot pointer power (M1) |
| `/getdrawercheck` / `/setdrawercheck` | Drawer-presence enforcement |
| `/getfiltercheck` / `/setfiltercheck` | Filter-presence enforcement (purifier) |
| `/getpurifiercheck` / `/setpurifiercheck` / `/getpurifiercontinue` / `/setpurifiercontinue` | Purifier-state + auto-continue |
| `/getheadhomestatus` / `/headbackhome` | Home status / trigger home |
| `/get_status` | Aggregated heartbeat |

### REST status mapping

The REST `/cnc/status` JSON uses different codes than the S1's M222.
Both can be normalised onto the same status set with a small lookup
table (see `_REST_STATUS_MAP` in the bundles).

The M1 (firmware 40.18.026) answers its state in an upper-case `STATUS`
key instead, as a P_* code, which is what Studio's M1 reads:
`{"CPU_TEMP":"37","WATER_TEMP":"0.000000","STATUS":"P_SLEEP","Purifier":"normal","taskId":"…"}`.
Studio's codes: `P_IDLE`, `P_ONLINE_READY_WORK` (job loaded), `P_WORKING`,
`P_HUNG` (paused), `P_FINISH`, `P_SLEEP`. Its `/device/runningStatus`
answers `invalid request`.


---

### P2 (as xTool Studio's P2 extension talks to it)

Measured on a P2 with firmware 40.21.025 (2026-11-07) and read from Studio's
`P2/index.js`.

**Push channel.** Studio keeps `ws://<laser>:8081/` open and sends the text
`ping` every 3 s; it treats 11 s without a frame as a lost laser. The laser
sends a 10-byte binary keepalive (`00 00 00 00 00 00 0a 00 14 00`) every 2 s.
Every push is a binary frame: a 10-byte header (bytes 2-5 = JSON length,
little-endian; bytes 6-9 = `01 00 02 00`) followed by
`{"module", "type", "info", "level"}`. On connect the laser pushes its
current `MODE_CHANGE` at once.

| module | types | meaning |
|---|---|---|
| `STATUS_CONTROLLER` | `MODE_CHANGE` (`info.mode`, `info.subMode`, `info.taskId`) | status change |
| `STATUS_CONTROLLER` | `WORK_PREPARED`, `WORK_STARTED`, `WORK_PAUSED`, `WORK_STOPED`, `WORK_FINISHED`, `CLEAN_START`, `IDLE` | job steps; Studio reads `WORK_STOPED` and then `WORK_FINISHED` as a cancelled job |
| `GAP` | `OPEN`, `CLOSE` | lid opened, lid closed |
| `DRAWER` | `OPEN`, `CLOSE` | baseplate taken out, baseplate in place |
| `BUTTON` | `SHOERT_PRESS` (sic) | button |
| `FIRE_RECOGNITION` | `FIND_EXCEPTION` (`level`: `fatal` = large flame) | flame alarm |
| `BOARDS` | `CONNNECT` (sic), `DISCONNECT` (`info`: `ext_firebox_esp32`) | seen about every 8 minutes |
| any | `<module>.<type>.<info>` in Studio's error table | an error (Studio codes `Qx..`) |

**Status.** `/device/runningStatus` `curMode` as Studio maps it:
`P_SLEEP` Sleeping, `P_IDLE` Idle, `Work.workReady` Ready,
`Work.working` Processing, `Work.workPause` Paused, `P_WORK_DONE` Finished,
`P_MEASURE` Measuring (`P_UPGRADE` also seen). `curAlarmInfo.alarm` lists the
active alarms (`{module, type, info, level}`); `cpuTemp` is the CPU
temperature. `/processing/progress` is `{time, total, value}`.

**Settings** are `POST /config/get` and `/config/set` with
`{"alias": "config", "type": "user", "kv": ...}` (a list of keys to read, an
object to write). A settings change, made by Studio or anyone else, is not
pushed; it shows only when the settings are read again. Studio's
Device settings for firmware 25 and later:

| Studio label | key | values |
|---|---|---|
| Buzzer | `beepEnable` | bool |
| Flame alarm (Low / High) | `flameAlarmLevel1` (written with `flameLevelHLSelect: 1`) | bool, true = High |
| Fill light brightness | `fillLightBrightness` | 0-255, shown as %. A fill light turns on at this level, and changing it in Studio also sets the lights that are on. Studio has one brightness for the right and left lights |
| Exhaust fan | `purifierEnable` | bool; Studio also writes `purifierTimeout: 5` when turned on |
| Exhaust time after processing | `purifierTimeout` | 1-60 s |
| Lowest output power | `motionPowerCut` | `M37S<1-10>` |
| Baseplate detection, Background brightness increase | none | stored in Studio only; Background brightness increase only changes the exposure Studio sets before each photo (overview 100, or 1000 with it on; close camera 150, or 500) |

**Laser head.** `POST /peripheral/laser_head` `{action: "go_to", x, y, f,
waitTime}` moves the head; Studio sends `f: 9600` and `waitTime: 30000`, and
the reply comes when the head has arrived. x and y are mm from home (0, 0) at
the top left; x grows to the right and y toward the front (tested: (100, 50)
put the close camera over the mat 100 mm right of and 50 mm below home).
`{action: "get_coord", waitTime: 0}` reads `{x, y, z, a, u}`. A plain GET is
refused.

**Bed positions** (mm in the laser's coordinates, which Studio's canvas and
the overview camera's straightened picture share; measured on a P2 with a
cutting mat and the red dots):

| What | X | Y | Width | Height |
|---|---|---|---|---|
| Actual work bed | -20.5 | -40.5 | 684 | 376 |
| Process on slats, Honeycomb panel | 0 | 0 | 600 | 305 |
| Slats removed | 50 | 0 | 500 | 250 |
| Head travel (the P2 stops there; Studio's limits are 620 x 308) | 0 | 0 | 610 | 305 |
| Close camera picture | head + 55 | head - 30 | 140 | 100 |
| IR measuring spot (`laserMeasureOffset`) | head + 64.3 | head + 0.9 | | |
| Slat 0 reference (348 from the left wall) | 327.5 | | | |

Slats are 13.2 mm apart, numbered from the 0 reference outward: 1-24 to
the left and 1-23 to the right, each slat 1 half a pitch from the 0
reference. The overview picture showed a mat's centre line at X 327.4,
the close camera's picture started at the head plus (54.9, -31.5), and
the close red dot (`ir_led` index 1, on the head) landed at the head plus
(64.8, 0.7), about 0.9 mm across, in the close camera's picture. The quick red dot (index 2) is fixed in the machine, at
(343.2, 81.9). The overview calibration's plane is `thick0` (3 mm) above
the slats; Studio's distance with the honeycomb panel or the slats removed
is measured down from 25 mm above the slats.

**Head and sleep** (seen on a P2 with firmware 40.21.025): the P2 sleeps
600 s after it wakes; head moves and measurements do not restart that
time. About 60 s before it sleeps it turns off the close red dot and
moves the head home, and it homes again when it wakes. It moves the head
while it sleeps (`go_to` answers and `get_coord` reports the new
position).

**Peripherals** (checked on a P2 with firmware 40.21.025):

- `/peripheral/gap` `state` `off` = lid closed (Studio's `isCover`).
- `/peripheral/drawer` `state` `off` = baseplate in place (Studio's
  `drawerStatus`). The P2 does not detect a baseplate in the riser.
- `/peripheral/digital_lock` reads `{state, limit_state, curOpen, curClose}`
  and takes `{action: on|off}` (`on` locks); any other action is refused
  with `action failed, not on|off`. A lock change is not pushed. Studio
  never locks the lid itself (its calls are commented out).
- `/peripheral/fill_light` reads `[{idx, value}]` (0-255): 1 = on the laser
  head (the close-view camera's light), 2 = right, 3 = left. Studio writes
  `{action: set_bri, idx: 0, value}` (0 = all three). A value of 3 (1 %) is
  too dim to see.
- `/peripheral/ir_led` reads `{ir1, ir2}` and takes `{action: on|off,
  index: 1|2}`: 1 = the close-view infrared laser, a red dot under the laser
  head (xTool's Aimed Measure); 2 = the distant-view infrared laser, from
  the back right corner to the middle of the bed (xTool's Quick Measure). Pause is `GET /processing/pause` and cancel
`GET /processing/stop`; Studio has no resume request.

**Sleep.** After the sleep timeout (600 s) the P2 pushes `P_SLEEP` and turns
the fill lights off. A camera photo (`:8329/camera/snap`) wakes it at once
(`P_IDLE`); the status and settings reads above and a push connection do
not.

**Cameras.** `GET :8329/camera/snap?stream=0` is the overview camera and
`stream=1` the close camera; both give 4656 x 3496 JPEGs. Exposure is
`POST :8329/camera/exposure?stream=<n>` `{value}` (Studio sets 80 and
100 before its photos). A higher value is brighter; 1 to 2000 are
accepted and 0 is refused (`code` 1). A photo taken 0.3 s after the
change still has the old exposure; one taken 2 s after has the new one.
The exposure cannot be read back: `GET` always answers
`{mode: "auto", value: 0}`, also right after a value was set and after
a photo. After power on the overview photo looks the same as at 100.
Each camera
has a calibration grid, downloaded as Studio does with
`GET :8080/file?action=download&filename=<name>`:
`global_calib.json` (overview, 62 x 32 points, straightened to
2440 x 1220 at Studio's `globalScale` 4 pixels per mm, so 610 x 305 mm)
and `local_calib.json` (close camera, 15 x 11 points, 2800 x 2000 at
`localScale` 20, so 140 x 100 mm). `global_ir.txt` holds the Quick
measure light's curve; `local_ir.txt` reads `{"result":"failed"}`.

**The overview grid is only partly measured.** On the P2 tested
(calibrated 2023-12-27) the outer points of `global_calib.json` lie on
straight, evenly spaced lines: columns 0-5 and 55-61 (36.4 and 39.0
pixels per 10 mm) and rows 29-31. A wide-angle lens compresses the
picture toward its edges, so these points are continued, not measured.
A ruled mat, placed with the close camera, showed the real spacing at
X 570-630 as 34, 32, 31, 29, 28, 26 pixels: mapped through the grid, the
picture was 5 mm off at X 600, 7.6 mm at X 610 and 5.4 mm at X -5.
The measured part (columns 6-54, rows 0-28: X 60-540, Y 0-280) shows by
how much each column and row of points bends. With a lens fitted to that
part and used outside it, the same mat read within about 1 mm at the edges (2 mm in the
back right corner at X 630), and in the measured part within 0.2 mm
(median) of a uniform shift and scale of up to 2 mm that belongs to the
P2's own calibration. At slat level the overview camera sees from about
X -6 to X 640 (bed walls: X -20.5 and 663.5); the head stops at X 610
and Y 305.

**Replies that do not work on the P2:**

| request | reply |
|---|---|
| `/getBeepEnable`, `/setBeepEnable` | `invalid request` (the Buzzer is `beepEnable`) |
| `/getfiltercheck` | `{"result": "not support"}` |
| `/gethardwaretype` | `Not Implement` |
| `/peripheral/button?action=get` | `{"code": 1, "msg": "action failed, not short\|long"}` (buttons are pushed) |
| `/peripheral/airassist`, `/peripheral/uv_fire_sensor`, `/peripheral/cpu_fan` | `invalid request` |
| `/config/get {"keys": [...]}` | refused: `key 'kv' not found` |
| `/system` | `{"result": "failed"}` (Studio reads `/system?action=version_v2`) |
| `/setsleeptimeout`, `/setsleeptimeoutopengap`, `/setFilllightAutoClosetimout`, `/setIrlightAutoClosetimout` | `invalid request` as JSON, form or query (the `/get…` forms read 600, 180, 180, 120 s); Studio does not set them |
| `/reboot` (GET or POST) | `invalid request`; Studio has no reboot for the P2 |

Other P2 readings: `/peripheral/gyro` reads 0 rotation while the laser
stands still (it also has `acc_*`, `pitch`, `roll`, `yaw`); the tool type
and working mode are never reported; the meaning of the
`/peripheral/water_line` reading is not known. Studio offers no filter
check, purifier check, purifier speed, cooling fan switch or time sync on
the P2; its exhaust fan is `purifierEnable` with `purifierTimeout`.

## M2 protocol

xTool M2 (model_id `JS002`, added in Studio v1.7.23) is a
**WS-V2-family device with a new URL surface**. The transport is
identical to the rest of the [WS-V2 protocol](#ws-v2-protocol-tls-websocket-rpc--push)
family — TLS WebSocket on port 28900 with the same multi-channel
framework (`function=instruction` / `function=file_stream` /
`function=media_stream`) and the same request/response frame shape
(`{type, method, url, params, data, transactionId}`). Studio's
`xcs-extension` manifest is explicit:

```json
{"name":"M2","deviceCode":"JS002","machineType":"LASER",
 "protocolConfig":{"versionConfigs":[{"protocolVersion":"V2",
 "connectConfigs":{"USB":{"channelType":"socket","machineVersion":"V2"},
                   "WIFI":{"channelType":"socket","machineVersion":"V2"}}}]}}
```

What differs is the URL set carried inside the V2 instruction
frames — M2 introduces the new `/v1/platform/*` and `/v1/project/*`
namespaces that replace the F-family's `/v1/device/machine_information`
+ `/v1/device/runtime-infos` + `/v1/peripheral/param` umbrellas
with per-peripheral / per-tool routes. The on-device firmware
also binds a local HTTP server on port 8080 (for cross-service
IPC and a diagnostics surface) — that is **not** what Studio uses
over the network. See the [debug-service surface](#debug-service-surface-low-level--diagnostics)
table for the routes that ARE plain HTTP on the device.

The device runs an Allwinner Tina Linux build on an MR536 SoC and
ships **four controllers** in a single OTA bundle (the cloud
`xTool-m2-firmware` package decomposes on-device into `MR536` main
+ dedicated `InkjetController` / `LaserController` /
`MotionController` blobs). M2 is a multi-tool: laser head + inkjet
head, switchable via the debug-service `work-head/select` endpoint.

### Ports

| Port | Purpose |
|---|---|
| **28900** | **Primary control transport — TLS WSS multi-channel framework, same as the existing WS-V2 family.** Carries the instruction / file_stream / media_stream channels. All `/v1/platform/*` + `/v1/project/*` request frames + push events ride this socket. |
| 8089 | Live camera stream only — `ws://<ip>:8089/v1/wsplayer?stream=<cameraId>`, h264-raw or mpeg2-ts. Separate from the V2 multi-channel framework. |
| 8080 | Local HTTP server bound by the firmware's `app-controller` / `host-service` / `debug-service` for internal IPC and a diagnostics surface. Studio does **not** use HTTP/8080 over the network in the normal control flow; see [debug-service surface](#debug-service-surface-low-level--diagnostics) below for the routes that ARE plain HTTP. |
| 20000 + multicast 224.0.1.77 | V1 plain-JSON UDP discovery (same `{ip, port, requestId}` envelope — see [Discovery V1](#discovery-v1-legacy-plain-udp-port-20000)). M2 firmware supports it for back-compat. |
| 5353 / 5354 / 25353 / 25354 (multicast 224.0.0.251 / 224.0.0.252 / 239.0.1.251 / 239.0.1.252) + 25454 unicast | V2 encrypted multicast discovery (same `deviceFind` envelope + AES-256-CBC primaryKey/commonKey scheme — see [Discovery V2](#discovery-v2-encrypted-multicast)). Firmware ships `aes256cbc_encrypt`/`decrypt` symbols + the `makeblockmakeblockmakeblock-2025` primaryKey, and the discovery-service example tool binds all four V2 multicast groups. Both flows work; Studio runs them in parallel and dedupes by IP. |

### Transport — same framework as WS-V2 family

M2 uses identical request-frame shape to the existing WS-V2
family (see [Frame parsing](#frame-parsing) under the WS-V2
protocol section):

```json
{
  "type":          "request",
  "method":        "GET" | "POST" | "PUT" | "NOTIFY" | ...,
  "url":           "/v1/platform/device/state",
  "params":        { "...": "..." },
  "data":          { "...": "..." },
  "transactionId": <uint>
}
```

The **`url` field is the routing key** carried inside the frame. The 
**`method` field is the frame's directive** (the directive happens to 
look like an HTTP verb because Studio's apis array was originally an 
axios config, but the transport is always the same WSS multi-channel 
WebSocket).

**Push events** arrive on the instruction channel as
`{type:"request", method:"NOTIFY", url:"/v1/platform/...", data:{...}}`
— the URL identifies the event class. Studio's bundle collects
these into a fixed URL → event-name map (the `m5` constant) and
dispatches them to handler classes via `deviceMessageService.handleMessage`.

Camera live video is the one exception: it rides its own dedicated
WebSocket on port 8089 (`ws://<ip>:8089/v1/wsplayer?stream=<id>`,
h264-raw or mpeg2-ts).

### On-device service architecture

The HTTP server is composed by three eCAL-backed C++ services
(verified against strings in the rootfs `app` partition) that all
bind the same port and route by URL prefix:

- **`app-controller`** — handles `/v1/platform/device/*` (Studio's
  high-level UI surface) plus the push-event channels for
  accessory state, go-home, move, measure, alarm, vibration, and
  key/event reports.
- **`host-service`** — owns the `/v1/project/*` business logic
  (peripheral control, laser-head, inkjet, measure, process,
  calibration, accessories).
- **`debug-service`** — separate HTTP server with a low-level
  control + diagnostics surface that Studio does not normally
  use; see the table below.

Internal IPC between services uses **eCAL** (Continental's
open-source pub/sub framework) with protobuf payloads — that's
why the routes don't appear in any single binary's string table
but spread across `app-controller`, `host-service`, and
`debug-service`.

#### debug-service surface (low-level / diagnostics)

These routes are exposed by `debug-service` only. They mirror or
shortcut the platform / project surfaces above and exist mainly
for engineering / diagnostics — Studio does not call them in the
normal control flow. Useful as an escape hatch when the platform
routes misbehave or when reverse-engineering specific behaviour.

| Path | Purpose |
|---|---|
| `/v1/api/gcode` | Send raw G-code to the controller |
| `/v1/api/mcode` | Send raw M-code to the controller |
| `/v1/api/state` | Raw firmware-side state dump |
| `/v1/camera/capture` | Direct camera capture (bypasses `/v1/platform/camera/snap`) |
| `/v1/camera/{status,restart,restart-count,unlimited-retry}` | Camera-service lifecycle controls |
| `/v1/camera/flame-status` | Raw flame-detection state from camera-service |
| `/v1/device/{air-pump,buzzer,fill-light,lid,bottom-plate,smoke-fan,ntc,vcc24v,button,height-adjust,dev_ctrl,usb-devices}` | Direct per-peripheral access — same hardware the `/v1/project/peripheral/*` and `/v1/project/laser-head/*` routes expose, without the higher-level state machine |
| `/v1/device/work-head/{connect,exist,info,power,select,valid}` | Tool-head probe + power / select (used internally when switching between laser and inkjet) |
| `/v1/project/process/{start,pause,resume,cancel,parameter}` | Job control duplicates of the `/v1/project/device/control` actions |
| `/v1/project/config/{get,set}` | Raw config-blob access |
| `/v1/project/{ble-control,ble-status,get-ble-name}` | Dongle BLE controls |
| `/v1/project/inkjet/{log,sn,upgrade,uncap-pos,usb-read,usb-write}` | Inkjet diagnostics + USB read/write to the ink-head MCU |
| `/v1/project/{curve,debug_test,delete_all_shaper_data,get_cur_coordinate,get_measure_result,get_running_status,get-tdm-error,get_vibration_result,measure,move,pack-logs,vibration}` | Manual measurement / move / debug helpers |
| `/v1/project/{alarm,alarm/records}` | Alarm history (alarm push lives on `/v1/platform/device/alarm`) |
| `/v1/project/wifi/detail` | Detailed Wi-Fi connection info (subset on `/v1/platform/wifi/connected-info`) |

### Instruction-channel routing reference (Studio bundle)

Per-route directive (`method`), params, request body and response
shape verified against Studio's M2 (JS002) bundle apis array.
Studio's ``transformRequest`` / ``transformResult`` accessors are
shown verbatim where they exist.

> **Reminder:** these are NOT HTTP requests. Each row describes
> a frame Studio sends on the V2 instruction channel (the TLS
> WebSocket on port 28900). The **Frame method** column is the
> directive carried in the frame's ``method`` field — `GET`,
> `POST`, `PUT` etc. tell the device what to do, the URL is the
> routing key inside ``url``, params / body land in ``params``
> / ``data``. The response is the payload of the matching
> ``transactionId`` reply frame.
>
> **Frame method `(push event)`** marks URLs that the device
> emits unsolicited (`method:"NOTIFY"` frames keyed by URL).
> Studio collects them into a fixed URL → event-name map (see
> [Push events](#push-events-url-keyed-event-channel) at the end
> of this section).

#### Device info / config

| Endpoint | Frame method | Params | Request body | Response |
|---|---|---|---|---|
| `/v1/platform/device/machine-info` | GET | — | — | `{firmware:{version,…}, sn, …}` — Studio's ``deviceInfo`` adds `version=firmware.version`, `snCode=sn` and an `accessoriesFirmware:[{contentId:"xTool-m2-firmware", contentVersion:version}]` block on top |
| `/v1/platform/device/machine-info/name` | PUT | — | new device name string | OK |
| `/v1/platform/device/capabilities` | GET | — | — | feature-flags blob (identity passthrough) |
| `/v1/platform/device/config` | GET | `data:{kv:[<keys>]}` (firmware 40.141.012 answers `in_data is not array` without; Studio's `getConfigs` asks 26 keys) | — | Flat dict; the JS002 bundle `Urt` array enumerates the full key set: `fillLightBrightness, smokeFanTimeout, beepEnable, autoDectect` (typo — the gap/cover-check toggle), `laserCleanTipEnable, airPumpSpeedEngrave, airPumpSpeedCutting, flameSensitivity` (enum `1=LOW / 2=HIGH`), `laserEngravingCutoff{3,10,20,40}W, laserCuttingCutoff{3,10,20,40}W, automationId, slantEnable, smokeFanEngraveSpeed, smokeFanBitmapSpeed, smokeFanCuttingSpeed, smokeFanCleanTime, backPlaneCleanTime, fillLightCleanTime, cameraCleanTime` |
| `/v1/platform/device/config` | PUT | — | per-key body, e.g. `{smokeFanTimeout:<n>}` | OK |
| `/v1/platform/device/alarm` | GET / (push event) | — | — | alarm list; also fires as `ALARM_INFO` push |

#### Status / processing

| Endpoint | Frame method | Params | Request body | Response |
|---|---|---|---|---|
| `/v1/platform/device/state` | (push event) | — | — | `DEVICE_STATE` push event — `{curMode:{mode,desc,subMode,taskId}}`. M2 reuses the WS-V2 `P_*` mode enum (`P_IDLE`, `P_PROCESSING`, `P_FRAMING`, `P_PAUSE`, `P_FINISH`, …) |
| `/v1/platform/device/process` | (push event) | — | — | `PROCESS_EVENT` — `{content:{action, taskId}}`, `action` ∈ `start` / `ready` / `pause` / `resume` / `cancel` / `finish` (Studio's enum). Firmware 40.141.012 sends it as a `NOTIFY-RECORD` frame whose `data` is a list of `{name, content}`. Status transitions still come from `DEVICE_STATE`. The laser reports no elapsed time while a job runs (Studio counts it itself); the statistics' `singleTime` is the finished job's time once it is updated |
| `/v1/platform/device/state/sync` | POST | optional `{name:"far"}` | — | full state snapshot — `{curMode:{mode,desc,subMode,taskId}}`. Does **not** include `cpuTemp` (M2 firmware has no CPU-temp source) |
| `/v1/project/process/statistics` | GET | — | — | Lifetime counters — `{standbyTime, totalTime, singleTime, count}`. `standbyTime` / `totalTime` are seconds (may arrive string-encoded to avoid 32-bit overflow — parse with `int(x)` tolerating both). `singleTime` = last job duration in seconds. `count` = completed-job counter. Studio's `workingInfo` route displays these on the device home screen |
| `/v1/project/running/status` | GET | — | — | running-state blob (used by ``getRunningStatus``) |
| `/v1/project/device/control` | POST | `?action=START\|PAUSE\|RESUME\|CANCEL` | — | OK. Studio's ``startProcess`` / ``pausePrint`` / ``resumePrint`` / ``cancelPrint`` all POST here |
| `/v1/processing/state` | PUT | `?action=stop` | — | OK. **Framing stop only** (``stopWalkBorder``) — do not use to cancel a real job |
| `/v1/processing/upload/config` | PUT | `{filetype:"xf",autoStart:0,taskId}` (form/multipart paired with the gcode upload) | gcode blob | OK |
| `/v1/processing/frame/replace` | PUT | — | `{loopPrint:1}` | OK |

#### Camera

| Endpoint | Frame method | Params | Request body | Response |
|---|---|---|---|---|
| `/v1/platform/camera/snap` | POST | `?name=far\|near\|side` | — | JPEG body. Channels: `far` = global / overview, `near` = local / close camera, `side` = side view |
| `/v1/platform/camera/list` | GET | — | — | list of available cameras |
| `/v1/platform/camera/live` | POST | — | live-stream control | OK — paired with the WS player on port 8089 |
| `/v1/platform/camera/calibration/params` | GET / POST | — | calibration params | — |
| `/v1/camera/fire-record` | GET | — | — | flame-record JPEG (`responseType:blob`) |
| `/v1/camera/fire-record` | POST | — | — | reset / clear the flame record |
| `ws://<ip>:8089/v1/wsplayer?stream=<cameraId>` | WS | — | — | live h264-raw or mpeg2-ts video (`config.version=V2` → h264-raw, otherwise mpeg2-ts) |

#### Peripherals

| Endpoint | Frame method | Params | Request body | Response |
|---|---|---|---|---|
| `/v1/project/peripheral/lid` | GET / (push event) | — | — | `{state:"on"\|"off"}`. Also fires as `LID_STATE` push |
| `/v1/project/peripheral/pallet` | GET | — | — | `{state:…}` — Studio's ``transformResult`` returns `e.state` |
| `/v1/project/peripheral/fill-light` | GET | `?name=far\|near\|left\|right` | — | brightness blob (four-channel light) |
| `/v1/project/peripheral/fill-light` | PUT | `?name=far\|near\|left\|right` | `{brightness:<n>}` | OK |
| `/v1/project/peripheral/airPump-control` | POST | — | `{speed: 0-1000}`; Studio's turnOnAirPump sends 1000, turnOffAirPump 0 | OK — Studio's ``setAirPumpSpeed`` |
| `/v1/project/peripheral/smokeFan-control` | POST | — | `{speed: 1000}` on, `{speed: 0}` off | OK — Studio's ``setSmokeFanSpeed`` (its turnOnExhaustFan / turnOffExhaustFan); no state is read back |
| `/v1/platform/wifi/info` | (push event) | — | — | REPORT every few seconds (seen on an M2 on firmware 40.141.012): `{rssiDbm, ssid, channel, freq, …}`. Studio does not read it |

#### Laser head / motion

| Endpoint | Frame method | Params | Request body | Response |
|---|---|---|---|---|
| `/v1/project/laser-head/info` | GET / (push event) | — | — | `{type, power, …}`. Also fires as `HEAD_CHANGE` push when the user swaps tool heads |
| `/v1/project/laser-head/get-temp` | GET | — | — | laser-head temperature blob |
| `/v1/project/laser-head/fan-control` | POST | — | speed body | OK |
| `/v1/project/laser-head/cleaning` | POST | — | `{setZero:false\|true}` | OK |
| `/v1/project/laser-head/touch-cleaning` | POST | — | `{setZero:false\|true}` | OK |
| `/v1/project/laser-head/weak-laser` | POST | — | enable / power body | OK |
| `/v1/project/ntc/temperature` | GET | — | — | `{topTemp,fanTemp}` (Studio's ``getNtcTemperature`` slices these two only) |
| `/v1/project/device/coordinate` | GET | — | — | `{x,y,z}` — laser-head position |
| `/v1/project/device/control` | POST | `?action=START\|PAUSE\|RESUME\|CANCEL` | — | (see Status section) |
| `/v1/project/control/home` | POST | `?axis=ALL\|Z` | — | OK. Studio's ``resetLaserHead`` / ``resetLaserHeadZAxis`` |
| `/v1/project/control/absolute-move` | POST | — | `{coor:{x,y,z}, speed:18000}` | OK |
| `/v1/project/control/relative-move` | POST | — | `{dx,dy,dz, speed}` | OK |
| `/v1/project/control/automation` | POST | — | automation start body | OK |
| `/v1/project/control/laser-measure` | POST | — | laser-measure control | OK |
| `/v1/project/device/go-home/start` | (push event) | — | — | `RESET_START` push — homing began |
| `/v1/project/device/go-home/result` | (push event) | — | — | `RESET_FINISH` push — homing done |
| `/v1/project/device/move/finish` | (push event) | — | — | `GOTO_FINISH` push — absolute-move completed |
| `/v1/project/device/measure` | (push event) | — | — | `MEASURE_DONE` push — measurement finished |
| `/v1/project/device/reset` | POST | — | reset target | OK |

#### Measurement / calibration

| Endpoint | Frame method | Params | Request body | Response |
|---|---|---|---|---|
| `/v1/project/measure/control` | POST | — | `{enable:true\|false}` | OK |
| `/v1/project/measure/execute` | POST | — | execute body | OK |
| `/v1/project/calibration/control` | POST | — | `{enable:true\|false}` | OK |
| `/v1/project/calibration/gyro` | POST / (push event) | — | start/stop body | OK; also fires as a push |
| `/v1/project/calibration/vibration` | POST / (push event) | — | start body | OK |
| `/v1/project/vibration/result` | GET / (push event) | — | — | calibration result. Also fires as `VIBRATION_RESULT` push |

#### Inkjet

| Endpoint | Frame method | Params | Request body | Response |
|---|---|---|---|---|
| `/v1/project/inkjet/info` | GET | — | — | inkjet head identity blob |
| `/v1/project/inkjet/cap` | POST | — | cap-on body | OK |
| `/v1/project/inkjet/cap-status` | GET | — | — | `{capped:bool}` |
| `/v1/project/inkjet/clean` | POST | — | clean cycle body | OK |
| `/v1/project/inkjet/params` | GET / PUT | — | nozzle params | params blob |
| `/v1/project/inkjet/offset` | GET / PUT | — | offset body | offset blob |
| `/v1/project/inkjet/ink-volume` | GET | — | — | ink-level percentages per cartridge |
| `/v1/project/inkjet/ink-status` | GET | — | — | per-channel ink status |
| `/v1/project/inkjet/uncap` | POST | — | uncap body | OK |
| (debug-service only) `/v1/project/inkjet/{log,sn,upgrade,uncap-pos,usb-read,usb-write}` | GET / POST | — | debug-channel routes | — |

#### Accessories

| Endpoint | Frame method | Params | Request body | Response |
|---|---|---|---|---|
| `/v1/platform/accessories/list` | GET | — | — | `{<dev_id>:{status,version:{app_version,boot_version},bootloader_status},…}` — Studio's `getAccessoriesListViaV2Platform` walks the dict |
| `/v1/platform/accessories/control` | POST | `?id=<dev_id>` | M-code passthrough body | F0F7-framed accessory reply (same as WS-V2 `/v1/parts/control`) |
| `/v1/platform/accessories/upgrade` | POST | — | firmware blob | OK — Studio's `startAccessoryFirmwareUpgrade` |
| `/v1/project/accessory/list` | GET | — | — | paired accessory list |
| `/v1/project/accessory/status` | (push event) | — | — | `ACCESSORY_STATUS` push |
| `/v1/project/accessory/message` | (push event) | — | — | accessory M-code push |
| `/v1/project/accessory/message_update` | (push event) | — | — | accessory state-update push |
| `/v1/project/accessory/link_status` | GET / (push event) | — | — | `{linked:bool}` per accessory |
| `/v1/project/accessory/upgrade-progress` | GET / (push event) | — | — | `{curr_progress,total_progress}` |

#### Wi-Fi / system

| Endpoint | Frame method | Params | Request body | Response |
|---|---|---|---|---|
| `/v1/platform/wifi/ap-list` | GET | — | — | available SSIDs |
| `/v1/platform/wifi/credentials` | PUT | — | `{ssid,passwd}` (Studio's `configWifi`) | OK |
| `/v1/platform/wifi/connect-result` | (push event) | — | — | `WIFI_CONNECT_RESULT` push |
| `/v1/platform/wifi/connected-info` | GET | — | — | current connection info |
| `/v1/platform/log` | POST | — | timeout 90 s | log archive |
| `/v1/log/tar` | PUT | — | — | log packaging trigger |
| `/v1/platform/device/upgrade` | POST | — | `{filename:"package.zip", fileCheckType:1}` (timeout 120 s) | OK — Studio's `notifyFirmwareUpgrade` |
| `/v1/platform/device/upgrade/progress` | GET | — | — | upgrade progress |
| `/v1/platform/device/upgrade/result` | GET / (push event) | — | — | final upgrade result |
| `/v1/filetransfer/upload` / `/download` / `/finish` | PUT | per-Studio params (e.g. `{filetype:2,filename:"package.zip"}` for firmware) | binary blob | code/status |
| `/v1/oss/public/token/<…>` | GET | — | — | cloud OSS token (S3-compatible upload credentials) |

#### Push events (URL-keyed event channel)

Studio collects all M2 push events into a fixed URL→eventType map
(``m5`` constant in the bundle). Consumers route by URL and decode
the per-event payload:

```
DEVICE_STATE         → /v1/platform/device/state
MEASURE_DONE         → /v1/project/device/measure
PROCESS_EVENT        → /v1/platform/device/process
HEAD_CHANGE          → /v1/project/laser-head/info
LID_STATE            → /v1/project/peripheral/lid
GOTO_FINISH          → /v1/project/device/move/finish
RESET_START          → /v1/project/device/go-home/start
RESET_FINISH         → /v1/project/device/go-home/result
ALARM_INFO           → /v1/platform/device/alarm
VIBRATION_RESULT     → /v1/project/vibration/result
KEY_EVENT_REPORT     → /v1/project/event/key
AUTOMATION_ID_REPORT → /v1/project/automation/id
WIFI_CONNECT_RESULT  → /v1/platform/wifi/connect-result
```

These pushes ride the **WS-V2 instruction channel** (port 28900),
not HTTP. The device emits them as
``{type:"request", method:"NOTIFY", url:"<map-entry>", data:{...}}``
frames; the client demuxes by `url` and dispatches to the
matching event handler — same drain pattern as existing WS-V2
push events (`/accessory/status`, `/device/info`, …).

### Discovery

M2 firmware speaks **both** discovery flavours. The on-device
`discovery-service` binary contains:

- AES-256-CBC encrypt + decrypt helpers and the
  `makeblockmakeblockmakeblock-2025` primaryKey constant —
  required for the V2 encrypted-multicast handshake.
- A `discovery_multicast_example` helper tool that binds all
  four V2 multicast groups (`224.0.0.251`, `224.0.0.252`,
  `239.0.1.251`, `239.0.1.252`) AND the legacy V1 multicast
  (`224.0.1.77`).
- The plain-JSON `deviceFind` envelope handler on UDP/20000.

So both probes work in parallel. Studio runs both `LegacyMulticastServer`
(V1) and `MulticastServer` (V2 encrypted) and dedupes the
"discover" events by IP. Reply identifies the device by name
string `JS002` (firmware-reported deviceCode) or `M2` (Studio's
friendly name, depending on version).

A client that runs only the V1 plain probe will still find the
device — the V1 reply carries enough identity to start a V2
WebSocket connection on port 28900. The V2 encrypted probe is
the more efficient path (single multicast, no UDP back-off) and
is what Studio prefers in practice.

### Job control

Studio's primary path uses `PUT /v1/processing/state?action=…`
with `start` / `pause` / `resume` / `stop`. The `debug-service`
mirror at `/v1/project/process/{start,pause,resume,cancel}` also
works and Studio falls back to it on older firmware.

### Firmware-update package shape

The cloud `xTool-m2-firmware` payload contains:

```json
{
  "device_code": "mr536-xtool-js002",
  "module_list": {
    "MR536":            { "version": "V0.5.2",  "file_name": "JS002.MR536-...swu" },
    "InkjetController": { "version": "V1.2.25", "file_name": "JS002.InkjetController-...bin" },
    "LaserController":  { "version": "V0.5.2",  "file_name": "JS002.LaserController-...fw" },
    "MotionController": { "version": "V0.4.3",  "file_name": "JS002.MotionController-...fw" }
  },
  "package_version": "V0.5.2"
}
```

The MR536 `.swu` is a SWUpdate (Yocto/Tina) bundle containing a
squashfs rootfs + EXT4 `app` partition + recovery + kernel + resource
images. Inkjet / Laser / Motion `.bin` and `.fw` files flash to
their respective sub-controllers via the on-device upgrade service.
Cloud-side the whole thing ships as a single content_id — the
on-device upgrade service does the per-controller dispatch.


---

## O1 Omni protocol (DT002)

xTool O1 Omni Printer (Studio ``deviceCode`` `DT002`, `machineType`
`PRINT`, extension `xcs-ext-dt002`) is a UV / DTG printer. Studio's
`ext.json` lists it as **V2-only** with `channelType:"socket"` for
both USB and WIFI, so the USB link is a network adapter and the same
port-28900 framework applies on either path. Transport, framing,
parity handshake and heartbeat are identical to the
[WS-V2 protocol](#ws-v2-protocol-tls-websocket-rpc--push); the URL set
is printer-specific and lives under `/v1/platform/*` and
`/v1/project/*` like the [M2](#m2-protocol).

Everything in this section is verified against a live O1 (UV & DT
edition, firmware `40.101.013.01.ht1`, marketing version V0.6.8) and
Studio's DT002 bundle v0.6.8. Identifiers in the samples are redacted.

### Discovery

V2 encrypted discovery answers with `deviceCode:"DT002"`,
`deviceName:"xTool Omni Printer O1"`, `protocolVersion:"V2"`,
`platformVersion:"2.0"`, `firmwareVersion:"40.101.013.01.ht1"` and a
`wifiSignal` field. `DT002` / `Omni Printer O1` identify the device.

Firmware `40.101.015.01.ht9` enforces pairing: a client without a
token gets `406 need button confirm` on `/v1/user/parity` until the
button on the printer is pressed.

### Read routes

All are frames on the instruction channel (`method:"GET"`).

| Route | Reply `data` |
|---|---|
| `/v1/platform/device/machine-info` | `{deviceCode, deviceId, deviceName, sn, sku, uuid, firmware:{version, buildTime, modules:[{name, appVersion, bootVersion, hardVersion}]}}` — modules `MR536`, `MotionController`, `PrinterController`, `ScanController` |
| `/v1/platform/wifi/connected-info` | `{ip, mac_addr, rssi_dbm, ssid}` |
| `/v1/project/device/peripheral-status` | `{doors:[{type:1\|2, status:bool}], lid:bool, filter:bool, pallet:int}` — type 1 = front, 2 = rear; `status` / `lid` **true = open** (Studio's head-cooling flow requires all three `=== true` before it starts) |
| `/v1/project/device/ink-tank` | `{inkRoad1:[…], inkRoad2:[…], whiteStireStatus:{active, remainSec}}` — one entry per slot: `{tank_id, exist, serial, full_ml, remain_ml, level, level_value, calib_status, calib_value}`; empty slot = `exist:false, full_ml:-1, remain_ml:-1, serial:""` |
| `/v1/project/device/maintenance-tank` | `{moisturizing:[{index, exist, serial, full_ml, remain_ml, level, …}], waste:{exist, level, level_value, calib_status, calib_value}}` |
| `/v1/project/device/temp-humity` | `{temp, humity}` (sic) — °C and %RH |
| `/v1/project/device/printer-head-param` | `{power_error, printer_head_param:[{ink_road, ink_type, temp, work_state, exit_state}]}` |
| `/v1/project/device/fill-light` | `{on, brightness:0-1000, autoOffSec, remainSec, suppressed}` (bundle v0.6.8+) |
| `/v1/project/task/list` | `{print_tasks:[…], history_tasks:[…], totalPrintTaskCount, totalHistoryTaskCount}` — task `{id, name, status, type, processingMode, currentPrintPass, totalPrintPass, processingTime, estimateTime, createdAt, updatedAt, …}`; `status` ∈ `PRINTING` / `FINISHED` / `CANCELED` / …, `processingMode` ∈ `UV_PRINT` / `DTG_PRINT` / … |
| `/v1/project/device/config/all` | **`data` is a JSON string** of ~150 keys: lifetime counters (`processCount`, `processTotalTime`, `standbyTime`, `uvLampRunTime`, `opticalPathRunTime`, `printHead1WorkTime`, `printHead2WorkTime`, `airPurifierRunTime`), clean counters per head, thresholds (`printHeadOverheatThreshold`, `mantainTempThreshold`, `mantainHumidityThreshold`), `timeoutToSleep`, `beepEnable`, … |
| `/v1/project/task/cache-info` | `{leftBytes}` |
| `/v1/project/accessories/info` | `{Laminator:{…}, RollMaterialStand:{…}, RotatingParts:{…}}` |
| `/v1/project/device/coordinate` | `{x, y, z, u, v, w, a, j, k, n}` |

Answers `404 API not found` on this firmware:
`/v1/project/process/statistics`, GET `/v1/platform/device/alarm`, and
the legacy `/v1/peripheral/maintenanceTank`. `/v1/platform/device/config`
GET needs a `kv` array (`code -1 "in_data is not array"` otherwise). No
state-snapshot route exists; the firmware pushes the state right after
the parity handshake.

**Cartridge colour.** Studio derives the colour from `serial[6:8]`:
first letter = ink type (`U` UV, `D` DTG), second = colour (`C` cyan,
`M` magenta, `Y` yellow, `K` black, `W` / `S` white, `V` varnish, `F`
moisturizing fluid). The UV & DT edition reports UV C/M/Y/K/V/W on
ink road 1 (125 ml each) and DTG C/M/Y/K/W on road 2 (white 290 ml)
plus one empty slot. Remaining percentage = `remain_ml / full_ml`
(Studio's helper, clamped 0-100). `level` 1 = insufficient; on the
waste tank `level` 2 = full.

### Push events

Three envelopes, all `type:"request"` on the instruction channel:

```json
{"method": "REPORT", "data": {"/v1/platform/device/state": {"mode": "WorkPlay"}}}
{"method": "NOTIFY", "data": [{"name": "/v1/project/task/printing-task-update",
  "info": {"id": "<task>", "currentPrintPass": 31, "processingTime": 50},
  "level": "NOTICE", "timestamp": 0}]}
{"method": "NOTIFY-RECORD", "data": [{"name": "/v1/platform/device/process",
  "content": {"action": "pause", "taskId": "<task>"}, "timestamp": 0}]}
```

| URL | Envelope | Payload |
|---|---|---|
| `/v1/platform/device/state` | REPORT | `{mode}` — `Initial`, `Idle`, `Clean`, `Scan`, `Motion`, `Calibration`, `Measure`, `WorkReady`, `WorkPlay`, `WorkPause`, `WorkDrying`, `WorkRollPause`, `Sleep`, `Upgrade`, `Network`, `Error`, `LowPower`, `KnifeCut`, `WorkBaking`, `Cutting` |
| `/v1/platform/device/alarm` | REPORT | full active list on every change, `[]` when cleared: `[{info:{code, message}, level:"NOTICE"\|"WARNING"\|"ERROR"\|"FATAL", timestamp}]` — e.g. 5028 waste tank removed, 5139 DTG cartridge missing (`message:"DTG Black"`), 5030 front door not open |
| `/v1/project/peripheral/front_door`, `/rear_door`, `/lid` | REPORT | `{state:bool}` (true = open) |
| `/v1/project/peripheral/waste_tank_status` | REPORT | `{exist, level}` |
| `/v1/project/peripheral/ink_tank_status` | REPORT | `{route:0\|1, tank_id:0-5, exist, full_ml, remain_ml, level}` — **0-based** road and slot |
| `/v1/project/peripheral/moisture_tank_status` | REPORT | `{index:0\|1, exist, full_ml, remain_ml, level}` |
| `/v1/project/peripheral/temp_humity` | REPORT | `{temp, humity}` |
| `/v1/project/device/info` | REPORT | periodic snapshot: `{ink_tanks:{inkRoad1, inkRoad2}, moisturizing, waste, printer_head_param, temp, humity, airPurifierRunTime}`; cartridge entries here also carry a display `name` ("UV Cyan", "DTG White") |
| `/v1/project/peripheral/air_purifier_run_time` | REPORT | `{airPurifierRunTime}` |
| `/v1/platform/net/link` | REPORT | `{isConnected, timestamp}` |
| `/v1/project/task/printing-task-update` | NOTIFY | ~1 Hz while printing: `{id, currentPrintPass, processingTime}`; at the end `{id, status:"FINISHED"}` |
| `/v1/project/task/task-list-update` | NOTIFY | `{}` — queue changed |
| `/v1/project/clean/start`, `/clean/result` | NOTIFY | `{head, type, estimate_time}` / `{code}` |
| `/v1/platform/device/process` | NOTIFY-RECORD | `{content:{action, taskId}}` — `start`, `pause`, `resume`, `finish`, `cancel`, … |

**Automatic head clean.** Mid-print the firmware pauses on its own
every `uvPrintFlashCleanTime` seconds (300 s here) for a ~4 s flash
clean: `process pause` → `state WorkPause` → `state Clean` +
`clean/start` (~30 ms later) → `clean/result` → `state WorkPause` →
`state WorkPlay` + `process resume`. A client that wants to tell user
pauses from these maintenance pauses can treat a `process pause` as
automatic when `clean/start` follows within ~2 s.

### Write surface

As Studio's DT002 extension v0.7.5 sends them. Confirmed on firmware
`40.101.015.01.ht9`: the fill light on / off, `airPurifierSpeed`, and
reading them back from `GET /v1/project/device/fill-light` and
`/v1/project/device/config/all`. The job controls, wake-up,
`beepEnable` and `fillLightAutoOffTime` are not yet confirmed against
a printer.

| Request | Body / params | Studio |
|---|---|---|
| POST `/v1/project/device/control?action=<PAUSE\|RESUME\|START>` | — | `processingControl`: pause, continue a paused job, start a job that waits on the printer (`WorkReady`) |
| POST `/v1/project/task/cancel` | `{id}` — the task's `id` from `/v1/project/task/list` | `cancelTask`; Studio's way to stop the running job |
| POST `/v1/project/device/fill-light` | `{action:"on"\|"off"}` | `setLightState`. The light has no brightness setting in Studio; the O1 pushes no change |
| GET `/v1/project/sleep-wakeup` | — | `deviceWakeup`, sent on every connect |
| PUT `/v1/platform/device/config` | flat `{key: value}`, booleans as booleans | `setConfigs`. Studio's device panel writes `beepEnable` (bool), `airPurifierSpeed` (500 on, 0 off), `fillLightAutoOffTime` (seconds; 0 = always on, Studio offers 1-600 min) and `offlinePrintEnable` (bool). `/v1/project/device/config/all` reads them back |

When Studio offers what, by the `mode` of `/v1/platform/device/state`:

| Action | Modes |
|---|---|
| Pause | `WorkPlay` |
| Continue (`RESUME`) | `WorkPause`, `WorkRollPause` — not while the firmware pauses for its own head clean (`pause` record, then `/v1/project/clean/start` within ~2 s, `Clean`, back to `WorkPause` and `WorkPlay`); a job still paused ~2 s after `/v1/project/clean/result` can be continued |
| Start | `WorkReady` |
| Cancel | `WorkReady`, `WorkPlay`, `WorkPause`, `WorkRollPause`, `WorkBaking`, and during that head clean; needs the task `id` |
| Fill light | every mode but `Scan`, `Measure` and `Calibration` |
| `fillLightAutoOffTime` | not while processing: `WorkPlay`, `WorkReady`, `WorkPause`, `WorkDrying`, `WorkBaking`, or `Cutting` with tasks queued. `beepEnable` and `airPurifierSpeed` stay open |

Before Start and Continue (both Studio's `continueProcess`), Studio reads
the state fresh and refuses when:

1. the lid is open (`lid:true` in `/v1/project/device/peripheral-status`);
2. a moisturizing fluid of `/v1/project/device/maintenance-tank` has
   `exist:false` or `level:1` (insufficient) — index 0 always, index 1
   too on the SKUs with a second ink road (`sku` 1, 2, 3 of
   `machine-info`; 0 is single UV);
3. the waste tank has `exist:false` or `level:2` (full);
4. `whiteStireStatus.active` of `/v1/project/device/ink-tank` is true —
   the white ink is stirred, `remainSec` seconds left.

Studio also checks the ink cartridges against its slot table per SKU and
job, and roll or DTF accessories; the printer checks those too.

The bundle also exposes maintenance routes (`/v1/project/maintain/*`,
pumps, print-head cooling, `/v1/project/debug/mcode`) that should not be
automated.


## X1 protocol (JS001)

xTool X1 (Studio `deviceCode` `JS001`, extension `xcs-ext-js001`) is a
55 W CO2 gantry with a flying galvo head, swappable laser modules (a
20 W diode galvo, a fiber / MOPA / UV "backpack", an inkjet module),
three cameras and an optional conveyor feeder. Studio's `ext.json` lists
it as **V2-only** (`protocolVersion:"V2"`, `channelType:"socket"`,
`machineVersion:"V2"` on USB and Wi-Fi). Transport, framing, parity and
heartbeat are the [WS-V2 protocol](#ws-v2-protocol-tls-websocket-rpc--push);
the URLs are the `/v1/platform/*` + `/v1/project/*` set of the
[M2](#m2-protocol), with the X1's own hardware routes.

Everything here was checked on an X1 on firmware `40.140.003.01.ht18`
(build 2026-10-29) against Studio 1.10.15's X1 extension 0.2.14.
Identifiers in the samples are redacted.

### Discovery and pairing

V2 encrypted discovery answers with `deviceCode:"JS001"`,
`deviceName:"xTool_X1_<last 6 MAC digits>"`, `platformVersion:"2.0"`,
`netType`, `wifiSignal` and `firmwareVersion`. The X1 does not answer
the V1 probe on UDP 20000.

The X1 enforces pairing. `/v1/user/parity` without a known token answers
`406 need button confirm` with `{authState:"WAITING_BUTTON_CONFIRM"}`;
the laser then waits **15 s** for its button: `/v1/user/auth-status`
answers `410 button confirm timeout` (`authState:"DENIED"`) exactly 15 s
after the parity, and `{authState:"TOKEN_AUTHORIZED", token,
sessionToken}` once the button is pressed. While it waits, the state
push reports `mode:"SecureConfirm"`; the press itself arrives as the
notice `/v1/project/event/key` with `info:{key_type:4}`, and the mode
returns to `Idle`. Studio counts `SecureConfirm` as not busy, with
`Idle`, `CANCEL_PROCESS` and `FINISH_PROCESS` (`isDeviceBusy`).

### Read routes

All are frames on the instruction channel.

| Route | Reply `data` |
|---|---|
| GET `/v1/platform/device/machine-info` | `{deviceCode, deviceId, deviceName, sn, sku, uuid, firmware:{version, buildTime, modules:[{name, appVersion, bootVersion, hardVersion}]}}` — modules `MotionController`, `VAxisController`, `XYUAxisController`, `ZAxisController`, `FeederController`, `MR536Controller`; no MAC address |
| POST `/v1/platform/device/state/sync` | `{}` — the state follows as a `/v1/platform/device/state` push |
| GET `/v1/platform/device/config` | needs `data:{kv:[keys]}` (`code -1 "in_data is not array"` without); answers `{key: value}` for the keys asked |
| GET `/v1/project/process/statistics` | `{count, singleTime, standbyTime, totalTime}` — seconds; Studio's `workingInfo` |
| GET `/v1/project/peripheral/lid-status` | `{lidStatus}` — **true = open** (Studio's `getCoverStatus` returns `!lidStatus` as "closed") |
| GET `/v1/project/peripheral/usbkey` | `{usbKey}` — the safety key is in |
| GET `/v1/project/device/coordinate` | `{x, y, u, v, a, b}` in mm |
| GET `/v1/project/peripheral/fill-light` | `{count, fillLights:[{name, brightness}]}` — `near`, `left`, `right`, sometimes also `top` (Studio never sets `top`) |
| GET `/v1/project/feeder/info` | `{exist, block, home, press, sn, version}` — `exist` bool |
| GET `/v1/project/peripheral/feeder-status` | `{exist:"exist", frontStatus, backStatus}` — `block` / `unblock`; blocked = material at the sensor (Studio warns "no material" when the rear one clears during a job) |
| GET `/v1/project/peripheral/feeder-lift-detect` | `{enable}` |
| GET `/v1/project/peripheral/galvo-exist` | `{exist}` — Studio's `hasBlueLaser`: the 20 W diode galvo is fitted |
| GET `/v1/project/peripheral/galvo-cover` | `{type}` — e.g. `big` |
| GET `/v1/project/peripheral/laserbag-info` | `{exist, type, sn, faultStatus:{communicationError}}` — `type` `RED_30W` (Studio badge B2, 30 W fiber), `RED_60W` (B3, 60 W MOPA), `UV` (B1, 5 W UV), `UV_RED_60W` (B4, both); `UNKNOWN` without a backpack |
| GET `/v1/project/printhead/printhead-status` | `{printhead_exist, printhead_connected}` — strings `"true"` / `"false"` |
| GET `/v1/project/peripheral/uv-heated-status` | `{status}` — `unknown` without the UV module |
| GET `/v1/platform/wifi/connected-info` | `{ip, mac_addr, rssi_dbm, ssid}` |
| GET `/v1/project/alarm/records` | `{"alarms-list": […], "alarms-record": […]}` — active alarms, then history (Studio's `getAlarmRecords`); `{}` without any |
| GET `/v1/project/device/power-on-duration` | `{days, hours, minutes, seconds, uptime_ms, uptime_seconds}` |
| GET `/v1/project/automation/status` | `{automationId, running}` |
| GET `/v1/project/process/object-mode` | `{mode}` — e.g. `plane` |
| GET `/v1/platform/camera/list` | `[{id, name, format, width, height, fps, version}]` — `far` (nv12 3840 × 2160), `near` (jpeg 4208 × 3120, its sensor on its side: upright a quarter turn counter-clockwise), `side` (nv12 1600 × 1200), `ldm` (jpeg 640 × 32, the laser distance meter) |

`404 API not found` on this firmware: `/v1/project/laser-head/info`,
`/v1/project/peripheral/lid`, `/v1/project/peripheral/pallet`,
`/v1/project/device/motion-status`, GET `/v1/platform/device/alarm`.
GET `/v1/project/camera/param` needs a `name` (`400 invalid name
parameter`). The fitted CO2 source shows only in the task ID suffix,
e.g. `…_LASER_PLANE_CO2_55W_VECTOR_ENGRAVING_VECTOR_CUTTING`.

**Settings.** Studio reads these config keys: `smokeFanTimeout`,
`smokeFanSpeed`, `beepEnable`, `distCircleU`, `feederRadius`,
`automationId`, `dirtyCheckEnable`, `dirtyCheckTime`,
`dirtyUncleanTotalTime`, `dirtyLowFrequencyCheckEnable`,
`dirtyLowFrequencyCheckTime`, `dirtyLowFrequencyUncleanTotalTime`,
`mdMode`, `automationEnable`, `laserDotCo2OffsetX`, `laserDotCo2OffsetY`,
`laserBlueFramePower`, `flameSensitivity`, `hostCustomData` (a JSON
string of Studio's own settings), `laserDotSelfCheckTime`,
`focusDetectControlEnable`, `feederYScan`, `curGalvoLensType` and the
`vibrationCalib*` set. There is no `gapCheck`. Its settings page offers:
exhaust time after processing `smokeFanTimeout` 1-600 s; exhaust fan
speed `smokeFanSpeed` 750 / 900 / 1000 (75 / 90 / 100 %); buzzer
`beepEnable` (bool); flame alarm `flameSensitivity` 1 (low) or 3 (high);
"Smart trial run check" `focusDetectControlEnable` (bool, default on; Studio: for the 20 W diode, 30 W fiber and 60 W MOPA modules, the X1 checks for anomalies before a job and reports `/v1/project/event/focus-detect-enable` / `focus-detect-result`). Feed lead `feederRadius` 28.23-28.3613 mm, written with four decimals.

### Writes

| Request | Body | |
|---|---|---|
| PUT `/v1/platform/device/config` | flat `{key: value}`, booleans as booleans | Studio's `setConfigs`; answers `{}` |
| PUT `/v1/project/peripheral/fill-light?name=<near\|left\|right>` | `{brightness}` | Studio's `setFillLight`. `left` / `right` 0-100; `near` in tenths of a percent, Studio offers 100-500 (10-50 %) and lights it at 200 for close photos |
| POST `/v1/project/device/control?action=<START\|PAUSE\|RESUME\|CANCEL>` | — | Studio's `startProcess`, `pausePrint`, `resumePrint`, `cancelPrint` |
| POST `/v1/project/control/home?axis=ALL` | — | Studio's `resetLaserHead`; it only homes all axes at once |
| POST `/v1/project/peripheral/feeder-home` | — | Studio's "Release material" (`feederRelease`); notices `/v1/project/device/feeder` `info:{code, goHome:"running"}` then `"finish"` (about 4 s); Studio waits 60 s for the finish |
| POST `/v1/project/peripheral/feeder-press` | `{distance, speed:4}` | Studio's clamp for a thickness (`feederPress`): `distance = -(29 + hardness - thickness)`, hardness 2 rigid / 0 flexible, thickness 0-68.9; notices `feedPress` `start`, `running`, `finish` (about 6 s for 10 mm). Studio guards both: connected, not initial / sleeping / leveling / busy / moving, feeder connected (Studio counts SecureConfirm as not busy) |
| POST `/v1/platform/camera/snap?name=<far\|near>` | — | `{filename}`, then the file over `file_stream` as on the M2. Studio's `captureImage` uses `far` and `near` only; `side` returns a black picture, `ldm` answers `code -1 "snap failed"` |

### Pushes

Studio routes a push by its shape, not by its method: an object maps
paths to their state (`REPORT`) or to an event (an event path with
`content` or the payload as `info`); a list holds notices `{name,
level, info, content, timestamp}` (`NOTIFY`).

| Path | Shape | Payload |
|---|---|---|
| `/v1/platform/device/state` | REPORT | `{mode, moveState, gohomeState, taskId, processInfo, sliceId, automationId, hostCustomData}` — `mode` ∈ `Initial`, `Idle`, `Busy`, `Measure`, `Autowork`, `WorkReady`, `WorkPlay`, `WorkPause`, `Sleep`, `Upgrade`, `Error`, `Leveling`, `Calibration`, `Network`, `SecureConfirm` |
| `/v1/project/peripheral/lid` | REPORT | `{state, automationId}` — true = open |
| `/v1/project/peripheral/usbkey` | REPORT | `{state}` |
| `/v1/project/peripheral/fill-light` | REPORT | `{count, fillLights:[{name, brightness}]}` — only the light that changed |
| `/v1/project/device/feeder-sensor` | REPORT or notice | `{frontSensor, backSensor}` — `block` / `unblock`, either may be missing |
| `/v1/platform/device/machine-info`, `/v1/platform/wifi/info`, `/v1/platform/ble/info` | REPORT | the identity blob, Wi-Fi details, `{name}` |
| `/v1/platform/device/process` | notice | `content:{action, taskId}` — `action` ∈ `ready`, `start`, `pausing`, `pause`, `resume`, `cancel`, `finish` |
| `/v1/platform/device/alarm` | notice | `info:[{info:{code, message}, level}]` |
| `/v1/project/event/key` | notice | `info:{key_type}` — 4: the laser's button |

### Firmware update

As Studio's X1 extension installs the main package (its
`uploadMainFirmware`; there is no `upgrade-mode` handshake):

1. Upload the package (the cloud's `contents[0]`, checked against its
   `md5`) as `package.zip`, file type 2, the way Studio's FileUploader
   sends any file: the X1 pulls it.
   - Open the `file_stream` socket first
     (`function=file_stream`, same session id).
   - `PUT /v1/filetransfer/upload` on the instruction socket:
     `{filetype, filename, filesize, digesttype: 1 (MD5), digestdata:
     <md5 hex>, channel: 1-255 (never 0), packetsize: 1048576}`; the
     reply's `packetsize` caps the packets.
   - The X1 sends FILE_REQUEST packets (protocol type 33, payload
     `[1, channel, offset (5 bytes BE), window size (3 bytes BE)]`); the
     client answers with FILE_DATA packets (protocol type 33, CRC off:
     `[0x81, channel, offset (5 bytes BE), data]`) of at most the packet
     size.
   - The X1 ends it with `{url: "/v1/filetransfer/finish", method: "PUT",
     data: {channel, code, message}}` on the instruction socket; `code` 0
     is success, else Studio's -1 channel occupied, -2 receive timeout,
     -3 no space, -4 file type not supported, -5 digest type not
     supported, -6 file in use, -7 file not found, -8 MD5 check failed,
     -9 aborted (the client sends -9 to abort).
   - Studio pings the file socket every 5 s with a type-33 payload `0x02`
     (answer `0x82`), and gives up after 120 s without progress or 30 min.
2. `POST /v1/platform/device/upgrade` `{filename: "package.zip",
   fileCheckType: 1, checksum: <md5>}` starts the update.
3. The X1 restarts to install it. Studio waits up to 10 min for the
   disconnect, reconnects every 3 s, then waits up to 5 min for
   `mode: "Idle"`, and compares the versions in machine-info with the
   cloud's (also the sub-versions of MotionController, VAxisController,
   XYUAxisController and ZAxisController). `/v1/project/device/upgrade-progress`
   `{progress}` and the notice `/v1/project/device/upgrade` are only
   logged.

Seen on an X1 updating from `40.140.003.01.ht18` to `40.140.003.21`
(`xtool_JS001-V0.3.21-….PP.zip`, 353 MB, over 2.4 GHz Wi-Fi):

- The X1 asked for windows of 128 KB at first, later up to 2.7 MB, and
  pulled the package in about 4 min (1-1.5 MB/s). Between some requests
  it paused for up to 16 s while it wrote; requests on the instruction
  socket answered late then. A client that closes the connection on a
  slow answer (a poll timing out) ends the upload: the file socket
  belongs to the same session.
- `upgrade` answered `{}` at once, and the mode went to `Upgrade`. About
  2 min later the X1 stopped answering (heartbeat timeout) and
  restarted; `GET /v1/user/parity` then answered `code -1`, `device not
  initialized` for about 25 s while it booted. The pairing token was
  still valid afterwards (no new button press), and `Idle` came about
  12 s after the handshake: 6 min in all, download included.
- machine-info then reports `40.140.003.01.ht21`; the cloud names the
  same release `40.140.003.21`.

The printhead (inkjet module)
has its own package and path (`POST /v1/project/printhead/upgrade`).
Accessories (Studio's `updateFirmwareForV2Platform` and
`startAccessoryFirmwareUpgrade`): upload the package with the same
FileUploader, file type 2, its MD5 (hex, no extension) as the file name;
then `POST /v1/platform/accessories/upgrade?id=<dev_id>` `{filename:
<md5>}`. Progress arrives as the REPORT
`/v1/project/accessory/upgrade-progress` `{progress}` (0-1, 1 = done);
Studio also reads `/v1/platform/accessories/list` every 3 s and counts
the update done once the accessory showed `bootloader_status` and then
`status` with a `version.app_version`; it gives up after 10 min.

### Accessories

The X1 lists its accessories itself, Bluetooth (through its dongle) and
wired alike, and passes M-codes to them by accessory id: Studio's
platform 2.0 accessory path, the counterpart of `/v1/parts/control`.

| Request | Body | Reply `data` |
|---|---|---|
| GET `/v1/platform/accessories/list` | — | `[{dev_id, status, name, common_status, bootloader_status, version:{app_version, boot_version, hard_version}}]` — one entry per accessory type the X1 knows; `status` true = connected; `common_status` the accessory's last report |
| POST `/v1/platform/accessories/control?id=<dev_id>` | `{command:"<M-code>"}` | `{result:"<M-code reply>
"}`, `""` when the accessory has no answer |
| POST `/v1/platform/accessories/upgrade` | | accessory firmware (Studio's `startAccessoryFirmwareUpgrade`) |

**AP2 level.** Studio's "Purifier level" sets it with `M9039 <code>` to
id 69: `A0` off, `A1`-`A4` levels 1-4, `C-1` Auto; the AP2 answers with
its report at once (`A1`, …, or `C0` for Auto while idle). Studio's job
start sends `M9039 C<level>` (5 its Auto) and `M9039 C0` at the end.
Checked on an AP2 on an X1: 1, Off and Auto set this way.

`dev_id` is Studio's accessory type: 69 SafetyPro AP2 (Studio's
`BigPurifier`, firmware `40.212.x.4528`), 70 IF2, 71 the Bluetooth
dongle, 76 AP2 Max, 78 IF2 2.0, 82 Fire Safety Set 2
(`SafetyFireBoxPro`, firmware `40.223.x.5222`). The list of the X1
checked has 71, 82 and 69 connected and 70, 76 and 78 not.
`M9098` to id 71 lists the Bluetooth ones (`0,<MAC>,45736000,1;` for
the AP2, type `0x45`); the wired Fire Safety Set 2 is not in it.

A paired accessory the X1 no longer reaches shows `0` there (and
`status: false` in the list). Studio's accessory window connects it
again, all through id 71:

- `M9091 E1 D180`: Bluetooth scan on for 180 s (`M9091 OK`);
  `M9091 E0` turns it off.
- `M9092 T5000`: what the scan found, `none` or `<n>,<MAC>,<type>;`
  per accessory.
- `M9093 A<MAC> B1`: connect (`M9093 OK`); `M9093 error mac` when the
  MAC is not in the found list.
- `M9098` then shows it with `1`, and the accessory list `status: true`
  a moment later.

Seen on an X1: an AP2 that had lost its own pairing (still in `M9098`,
with `0`) did not show up in the found list after a power cycle, only
in its pairing mode (power button held for 5 s until its Bluetooth
light blinks); `M9093` connected it within 2 s.

| Accessory | Read | Reply |
|---|---|---|
| SafetyPro AP2 (69) | `M9033` | `M9033 V40.212.007.4528.01 B03 C0 D0 H98 I99 J100 K100 L100 S0 E:"<sn>"` — Studio: version = the first two words, gear = the third, filters `H`-`L` in %, `S`, serial `E:`. Gear (Studio's "Purifier level"): `A` manual — `A0` off, `A1`-`A4` levels 1-4; `C` Auto, following the laser — `C0` idle, `C<n>` while a job runs it at level n |
| Fire Safety Set 2 (82) | `M9033` | `M9033 A40.223.004.5222.01.B02 J0 S0 G3 T410 W1190 E:"<sn>"` — see below |

**Fire Safety Set 2 `M9033`.** As Studio's `getSafetyFireBoxProInfo`
reads it: `A<version>`; `J` 1 while it sprays (Studio sends its
extinguish notice on the rising edge); `G` the gas cylinder, -1 without
one, 0-3 the gas level Studio shows with one; `T` the gas remaining
(raw); `S` error bits: 4 no gas cylinder (Studio then shows no cylinder,
whatever `G` says), 8 gas insufficient, 16 extinguisher drive abnormal,
32 the cylinder needs calibrating; `W` the weight; `E:` the serial.
Calibration is `M9252 S0`. Its F0F7 prefix is `[82, 115, 111, 1, 0]`,
through `/v1/parts/control` and the legacy `/passthrough` alike.

Pushes: `/v1/project/accessory/message` (REPORT) `{dev_id, message}` —
an accessory's own report: the Fire Safety Set 2's `M9033` about every
2 s; the AP2's `M9033` and `M9039 <gear> D… H… I… J… K… L… S…` in turn
every few seconds, and at once when its gear is changed on it;
`/v1/project/accessory/status` `{accessoryName, status, dev_id}` on
connect and disconnect.

**Fire.** The alarm notice with `info.code` 1001 is Studio's fire alarm
(`nd.FIRE`); `/v1/project/event/firebox-spray` (`info:{status,
remaining_gas, dev_id, manual}`, `status` `spray_finish` at the end)
reports the Fire Safety Set 2 spraying.

### Live video

As Studio's live monitor gets it: `POST /v1/platform/camera/live` with
params `{name:"far"|"near", action:"start"}` (answers `{}`), then the
video arrives on the `media_stream` socket
(`wss://<ip>:28900/websocket?id=<session id>&function=media_stream`,
no parity of its own), and `action:"stop"` ends it. Studio's monitor
would read `ws://<ip>:8089/v1/wsplayer?stream=<camera>`; on the X1
checked, port 8089 stays closed, also while live.

Each message is one frame of the usual envelope with protocol type 34
(MEDIA_STREAM, `0xa2`: the payload CRC is off). The payload is one byte
(0 with the far camera's pictures and with the stream's SPS / PPS, 1
with the near camera's) and then H.264 in Annex B, one access unit per
frame, without timestamps: SPS and PPS first, in a frame of their own,
then an IDR frame every second or so, P frames between. The SPS and PPS
come only that once: the later IDR frames carry none, so a client that
starts reading at one of them needs the SPS and PPS from the start of
the video. Seen: far 1920 × 1080 at about 20 frames a second (about
1 MB/s), near 1920 × 1080 at about 10.

One camera at a time: the X1 takes one media socket per client
session, and a second one closes the first.

The media socket needs the heartbeat as well (`/v1/user/ping` every
3 s, as on the instruction socket; Studio sends it on all three): the
X1 closes a media socket that sends nothing about a minute after it
opened, and the video ends with it.

Studio's X1 extension also handles `/v1/project/peripheral/air-nozzle`,
`/v1/project/device/feeder`, the print-head and backplate reports, the
move / go-home / measure / leveling / calibration notices and
`/v1/project/event/firebox-spray`.


---

## UCP protocol (C1, DQ003)

The xTool C1 (Studio `deviceCode` `DQ003`, `machineType` `CUTTER`,
extension `xcs-ext-dq003`) speaks neither V1 nor V2. Studio's
`ext.json` lists protocol `UCP` with channel `connect-rpc` on port
23333, `secure: true` and a token exchange. It is
[Connect-RPC](https://connectrpc.com/docs/protocol) with JSON bodies
over HTTPS: `POST /ucp.v1.<Service>/<Method>`,
headers `Content-Type: application/json` and
`Connect-Protocol-Version: 1`. Server streams use
`application/connect+json` and the 5-byte Connect envelope (flags,
length) around each JSON message; flag `0x02` ends the stream.
The original capability and event observations were captured on a C1 with firmware V0.11.2
(`/sys/version@1`: `auto-process:V0.11.2+kernel:V01.00.36+schemas:V0.11.1`).

Studio accepts device certificates without validation: its Electron session
allows certificates, and its separate discovery worker disables verification
per HTTPS request. The worker describes the device certificate as self-signed.
An inspected C1 instead presented a publicly trusted Let's Encrypt certificate
with SANs `<serial-lowercase>.xtooldevice.com` and
`*.<serial-lowercase>.xtooldevice.com`; certificate policy and validity must not
be inferred from one unit. A verifying client can connect to the LAN IP while
validating the normal CA chain and that exact serial-specific hostname. An IP
hostname mismatch is not evidence of a self-signed certificate. A client that
accepts an untrusted or expired certificate still uses HTTPS but does not
authenticate the peer. Bind a previously stored token to its previously trusted
serial, never a replacement learned anonymously; reported serial matching is
not a substitute for TLS authentication. Do not follow redirects carrying
pairing or session credentials.

The C1 advertises `_ucp._tcp.local.`; its host and WLAN service instances can
resolve to the same IP. Deduplicate addresses and confirm them with anonymous
`ListDevices`. The C1 answers no UDP discovery (V1 or V2) and has no other port open
but 2222 (SSH).

### Identity and pairing

- `DeviceService/ListDevices` `{limit, offset}` needs no token:
  `{devices: [{id, name, capability: {device: {id, deviceCode, sn,
  deviceName}}}]}`. `id` is the device id the other calls take.
- `PairingService/Pair` `{token, client_info}` (Studio sends
  `client_info: "xToolStudio"` and its stored token, if any) answers
  `authState`:
  - `AUTH_STATE_TOKEN_AUTHORIZED` with a permanent `token` and a
    `sessionToken`: with a stored token this needs no button.
  - `AUTH_STATE_WAITING_BUTTON_CONFIRM`: the C1 waits for its button.
    The server stream `PairingService/WatchPairing` (body `{}`, header
    `x-pair-client`) then sends `WAITING_BUTTON_CONFIRM` and ends with
    `AUTH_STATE_TOKEN_AUTHORIZED` (the tokens), `AUTH_STATE_TIMEOUT`
    (15 s after the request) or `AUTH_STATE_DENIED`.
- Every other call carries `Authorization: Bearer <sessionToken>`;
  without it the C1 answers HTTP 401 `{code: "unauthenticated",
  message: "missing authorization header"}`. Studio notes that the
  session expires (403 `permission_denied`, "7-day limit?") and pairs
  again silently with the permanent token.

### Readings: capabilities

`DeviceService/GetDeviceCapability` lists 55 capabilities, each with its
operations. They are called with `OrchestratorService/InvokeSync`
`{deviceId, capabilityId, operation, params: {}, sync: true}`, which
answers `{jobId, state: "SUCCEEDED", result}`. The ones read here, as
Studio's C1 extension reads them:

| Capability | Operation | Result |
|---|---|---|
| `/sys/device/status/main@1` | `Get` | `mode`, `sub_mode`, `material_loaded`, `progress` (0-1), `process_type` (`print`, …), `job_id`, `pause_reason`, `error_*` |
| `/sys/device/summary/main@1` | `Get` | `firmware.package_version`, `identity`, `ink_status.remaining.{c,m,y,k}.{ml,pct}`, `network.ip`, `work_heads.slot_{a,b}.type`, `working_statistics` (`job_count`, `working_time_seconds`, `standby_time_seconds`, `last_work_duration_seconds`), `machine_state`, `configs`, `calibration` |
| `/dev/sensor/lid/main@1` | `GetState` | `{closed, timestamp}` |
| `/core/device/toolhead@1` | `GetStatus` | `slots: [{slot_id: "A", category: "inkjet", type: 1, type_name: "inkjet", installed}, {slot_id: "B", category: "blade", type: 21, type_name: "fine_cut_knife", installed}]` |
| `/dev/sensor/mat_presence/main@1` | `GetStatus` | `mat_present`, `material_on_mat`, `sensor_ok`, and left/right/back sensor flags |
| `/dev/printing/head/slot_1@1` | `GetStatus` | `installed`, `has_cartridge_signal`, `estimate_remaining_{c,m,y,k}_pct` and corresponding `_ml` estimates |
| `/dev/printing/head/slot_1@1` | `GetInkjetType` | Observed `{inkjet_type: 1, type_name: "pigment"}` |
| `/dev/net/wlan/main@1` | `GetStatus` | `ssid`, `bssid`, `channel`, `frequency_mhz`, `signal` (dBm), `ip_address` |
| `/sys/preferences/main@1` | `Get` | every setting by its key (below) |
| `/sys/preferences/main@1` | `Set` | params `{<key>: <value>}`; answers `{success: true}` |

The explicit status `material_loaded` is separate from raw mat-sensor flags;
its omission from a partial status update does not report an unloaded state.
Studio's feed-sensor reader derives mat presence as `left && right` and
material-on-mat as `back`. These are feed detection signals, not a scan state
or a QR-code recognition result. A real loaded mat with material on it returned
`material_loaded: true`, `mat_present: true` and `material_on_mat: false`.
These sensor and cartridge status getters take empty parameters; do not
substitute calibration or motion operations for status reads.

Studio reads ink status from the summary first. For ink types `0` / `1`
(including their string forms), available summary levels do not require a
head-status read. Missing levels or other types use head status with summary
fallback. Its normalized arrays use black/magenta/cyan/yellow order. The
observed head percentages matched the summary's estimates. For an address,
Studio prefers summary `network.ip` before querying the WLAN interface.
Status can include extra fields missing from the advertised output schema.
Printhead replies also contain activation and lot/serial identifiers: retain
only necessary fields, not whole replies, in logs or shared captures.

Firmware fields describe different layers: on the same C1, `GetDevice`
reported `firmwareVersion: "1.0.0"` while summary's
`firmware.package_version` was `V0.11.2`. Compare package versions with package
versions, not with the generic device-service version.

`mode` as Studio shows it: `idle` and `sleep` idle, `job_ready` ready
to start, `working` processing, `running` processing when `sub_mode` is
`processing` and preparing otherwise, `paused` paused. `sub_mode` also
tells the material: `unloaded`, `loaded`, … Studio reads the job's
progress from `/core/fabrication/cutting@1 GetProgress` and
`/core/fabrication/inkjet_processor@1 GetProgress` too.

Placed material starts the automatic feed: mode `running` / `feeding`
while the C1 draws it in and scans it, then `idle` / `loaded` (mode
change reasons `feed_start`, `feed_done`; a press of the button during
the feed: `feed_cancel`, mode `paused`, and the next press feeds it out,
`feed_out_start`). No job is created for it. Opening the lid wakes the
C1 from `sleep` (`lid_open`), closing it sends it back (`lid_close`),
and it falls asleep on its own after `sleep_timeout` (1200 s), also
while a client follows its events. A client connecting woke it
(`wss_connect`); reading capabilities does not.

In mode `error`, Studio shows the error by `error_code`, with
`error_type`, `error_info`, `error_severity` and `error_recoverable`.
`/sys/error_history/main@1 Get` lists the past errors: `{events:
[{errorCode, errorType, errorInfo, occurred_at, sequence}]}`, for
example `ERROR_CODE_DEVICE_HOME_FAULT` (`errorType: limit`, `errorInfo:
W`) or `ERROR_CODE_DEVICE_MOTION_FAULT` (`over_pos_err`, `X`).

### Settings

`/sys/preferences/main@1 Get` answers about 70 settings, most of them
calibration. Studio's C1 extension shows these (it falls back to
`/sys/config/main@1`, which answers the same on V0.11.2):

| Key | Studio | Values |
|---|---|---|
| `cis_dpi` | Device settings: scan precision | `300`, `600` |
| `auto_feed` | Device settings: automatic feed of placed material | bool |
| `adsorption_mat_auto_control` | Device settings, only with the electrostatic mat | bool |
| `ink_pre_print_enabled` | Ink maintenance: print head care before printing | bool |
| `ink_post_print_enabled` | Ink maintenance: … after printing | bool |
| `ink_scheduled_enabled` | Ink maintenance: … on a schedule (`ink_scheduled_interval_days`) | bool |

Each `Set` is announced as the event `sys.device.preferences@1.Changed`
with `payload.changes` (`{cis_dpi: 600}`).

### Jobs: `JobServiceV2`

| Method | Request | Answer |
|---|---|---|
| `ListJobs` | `{limit, offset, status, deviceId}` | `{jobs, total}`, newest first |
| `GetJob` | `{jobId}` | the job |
| `PauseJob` / `ResumeJob` / `CancelJob` | `{jobId}` | the job |
| `WatchJob` | `{jobId}` | a server stream of the job's events |

A job: `jobId`, `status` (`JOB_QUEUED`, `JOB_RUNNING`, `JOB_PAUSED`,
`JOB_SUCCEEDED`, `JOB_FAILED`, `JOB_CANCELED`), `progress` (0-1),
`createdAt`, `startedAt`, `finishedAt`, `plan` (the steps: `intent`
such as `print` or `fine_cut`, the trait and the artifact),
`workflowState` (`currentStep`, `totalSteps`, each step's `status`,
`progress` and `elapsedSec`), `metadata.deviceId` (the serial number)
and `metadata.origin` (`JOB_ORIGIN_UPPER_COMPUTER` for Studio's). The
list keeps Studio's calibrations as jobs too. With the device id of
`ListDevices` as `deviceId`, `ListJobs` answers `{}`. A job in another
state than the action needs answers HTTP 400 `{code:
"failed_precondition", message: "[api] JOB_INVALID_STATE_TRANSITION:
map[attempted_action:pause current_state:JOB_SUCCEEDED job_id:…]"}`.
Studio pauses, resumes and cancels a job it did not start by its id
from this list.

Current running or paused records should be queried before historical records
when selecting a job; a newer queued/history record alone is not proof of the
currently executing job. Status filters for `JOB_RUNNING` and `JOB_PAUSED`
were exercised against the device. A later operator-run print-and-cut capture
retained real `JOB_QUEUED → JOB_RUNNING → JOB_SUCCEEDED` GetJob replies, while
GetDevice remained idle. Those records establish actual execution, not the
device-mode/event responses or pause/resume behavior during that job. Live
job controls and paused-state observations still need hardware validation.

### Events

`EventService/SubscribeEvents` (server stream, filters such as
`deviceIds`, `topics`, `replayLastN`) sends one event per message, with
`topic` and, for device traits, `trait.payload`:

| Topic | Payload |
|---|---|
| `device.status@1.snapshot` | the status as `Get` reads it |
| `device.status@1.mode_changed` | `current_mode`, `current_sub_mode`, `previous_mode`, `previous_sub_mode`, `reason` |
| `sensor.lid@1.LidOpened` / `LidClosed` | `{closed, instance}` |
| `input.button@1.Pressed` | `{type: "short"}` |
| `input.button@1.DoubleClicked` | `{}` |
| `input.button@1.LongPressed` | `{}`, the button held for 3 s (no `Pressed` before it) |
| `sensor.mat_presence@1.MaterialPlaced` / `MaterialRemoved` / `MatEdgeDetected` | `{y}` |
| `scanner.cis@1.scan.started` / `scan.completed` / `scan.failed` | the scan of fed material |
| `motion.axis@1.PositionUpdated` / `HomeStart` / `HomeComplete` / … | the axes |
| `sys.device.preferences@1.Changed` | `{changes: {<key>: <value>}}` |
| `capability.operation.completed` | every capability call, with its input and output (base64 JSON) |
| `system.session@1.Heartbeat` | every few seconds |

While the C1 waited for the button, its mode was `idle` /
`net_connect_waiting`; the press sent `input.button@1.Pressed` and a
mode change to `idle` / `unloaded` (`reason: net_connect_key`).
`GetDeviceCapability` also names the button's `LongPressed5s` and
`Released`; Studio tells the user to hold the button to cancel a
measurement and feed the mat out. Held for 3 s while idle without a
mat, the C1 does nothing visible but sends `LongPressed`.

---

## Bluetooth dongle (peripheral M-code reference)

The optional xTool Bluetooth dongle exposes its own M-code family. Used by the S1 (and probably future models) to scan + pair external accessories like xTouch, foot pedal, remote scanner.

| Code | Effect |
|---|---|
| `M9091 E1 D180` | Start BLE scan (E=enable, D=duration s) |
| `M9091 E0` | Stop scan |
| `M9092 T<ms>` | List nearby parts (T = scan-window ms) |
| `M9093 A<MAC> B<1>` | Connect to MAC |
| `M9094 A<MAC>` | Saved devices list |
| `M9095` | Get currently connected list |
| `M9096 A<MAC>` | Pair / forget specific MAC |
| `M9097 A<MAC>` | Probe specific MAC |
| `M9098` | Connected devices snapshot |

These codes are sent via the dongle's own `startCmd` prefix; XCS treats
the dongle as a sub-protocol behind the host MCU.

---

## Firmware update protocol (cloud)

Update checks hit the public xTool cloud API. **No device authentication is
required** — only the device's serial number is sent.

### Multi-package check (S1)

```
POST https://api.xtool.com/efficacy/v1/packages/version/latest
Content-Type: application/json
```

```json
{
  "domain": "atomm",
  "region": "en",
  "contentId": "xTool-d2-firmware",
  "deviceId": "<serial>",
  "packages": [
    {"contentId": "xTool-d2-0x20", "contentVersion": "<dot-version>"},
    {"contentId": "xTool-d2-0x21", "contentVersion": "<dot-version>"},
    {"contentId": "xTool-d2-0x22", "contentVersion": "<dot-version>"}
  ]
}
```

The `contentVersion` must be parsed from the device's version string into
dot-separated digits with leading zeros stripped, keeping the first three
groups + the last group:

`V40.32.015.2025.01` → `40.32.15.1`

Response (only the boards with available updates):

```json
[
  {
    "id": "xTool-d2-0x20",
    "version": "40.32.015.10",
    "advice": 0|1,
    "title": {"en": "...", "zh": "..."},
    "description": {"en": "...", "zh": "..."},
    "contents": [{"name": "...", "url": "https://...", "md5": "...", "fileSize": 434892}]
  },
  ...
]
```

S1 board IDs and their `burnType` values for the `/burn` endpoint:

| Board ID | Description | `burnType` |
|---|---|---|
| `xTool-d2-0x20` | Main MCU (GD32) | `1` |
| `xTool-d2-0x21` | Laser controller | `2` |
| `xTool-d2-0x22` | ESP32-S3 (Wi-Fi/comm) | `3` |

### Single-package check (REST models + D-series)

```
POST https://api.xtool.com/efficacy/v1/package/version/latest
```

```json
{
  "domain": "atomm",
  "region": "en",
  "contentId": "<model_content_id>",
  "deviceId": "<serial>",
  "contentVersion": "<dot-version>"
}
```

Response: a single object with the same shape as one entry of the
multi-package response (or an empty body if no update).

### Cloud content IDs and machine_type per model

| Family / Model | `contentId` | Endpoint |
|---|---|---|
| S1 main MCU + boards | `xTool-d2-firmware`, sub-packages `xTool-d2-0x20` / `xTool-d2-0x21` / `xTool-d2-0x22` | multi |
| D1 | `xTool-d1-firmware` | single |
| D1 Pro | `xTool-d1pro-firmware` | single |
| D1 Pro 2.0 | `xTool-d1pro-firmware-2.0` | single (no firmware uploaded yet) |
| F1 (V1 + WS-V2 firmware lines share the same image) | `xTool-f1-firmware` | single |
| F1 Ultra | `xTool-f1-ultra-firmware-1.5` | single (machine_type `MXF`) |
| F1 Ultra V2 (GS003) | `xTool-f1-ultra-class1-firmware-1.5` | single (machine_type `MXF`) |
| F1 Lite (GS005) | `xTool-f1-lite-firmware` | single (machine_type `MXF`) |
| F2 (GS006) | `xTool-f2-firmware` | single (machine_type `MXF`) |
| F2 Ultra (GS004-CLASS-4) | `xTool-f2-ultra-firmware` | single (machine_type `MXF`) |
| F2 Ultra Single (GS007-CLASS-4) | `xTool-f2-ultra-single-firmware` | single (machine_type `MXF`) |
| F2 Ultra UV (GS009-CLASS-4) | `xTool-f2-ultra-uv-firmware` | single (machine_type `MXF`) |
| M1 | `xTool-m1-firmware` | single (no firmware currently published) |
| M1 Ultra | `xTool-m1-ultra-firmware` | single (machine_type `MLM`) |
| P1 | `xTool-p1-firmware` | single (cloud rejects — kept for ID mapping) |
| P2 | `xTool-p2-firmware` | single (machine_type `MXP`) |
| P2S | `xTool-p2s-firmware` | single (machine_type `MXP`) |
| P3 | `xTool-p3-firmware` | single (machine_type `MXP`). Studio asks for it as one of several packages (`POST /efficacy/v1/packages/version/latest`, top-level `contentId` `xTool-p3-ext`); both queries answer 40.23.012 |
| MetalFab (HJ003) | `xTool-hj003-firmware` | single (machine_type `MHJ`) |
| Apparel Printer (DT001) | `xTool-apparelprinter-firmware-1.5` | single (machine_type `MDT`) |
| Apparel Printer Plus (DT003) | `xTool-apparel-printer-plus-firmware` | single (machine_type `MDT`; ID from the DT003 bundle, not yet confirmed against the cloud) |
| O1 Omni (DT002) | `xTool-dt002-firmware` | single (machine_type `DT002`; ID from the DT002 bundle, check not yet confirmed against the cloud) |

Accessories (2026-11-26): the single-package query answers
`xTool-bigPurifier-firmware` (SafetyPro AP2, 40.212.007),
`xTool-backpackPurifier-firmware`, `xTool-dongle-firmware`,
`xTool-ductFan2.0-firmware`, `xTool-feeder-firmware` and
`xTool-SafetyFireBoxPro-firmware`. For `xTool-airpump1.0-firmware`,
`xTool-airpump2.0-firmware`, `xTool-uvSensor-firmware` and
`xTool-multiFunctionalBase-firmware`, which Studio uses too, it answers
code 10000 `未知系统错误|资源id不对` ("wrong resource id"): no package is
published under them, and Studio's packages query answers an empty list.
| Bluetooth dongle (peripheral) | `xTool-dongle-firmware` | single |

`xcs-ext-*` IDs that appear in some older XCS resources are XCS
**plugin** packages, not device firmware — the API rejects them with
`资源id不对 / resource id wrong`.

The cloud API has two distinct namespaces selected via the request's
``domain`` field:

| `domain` | ID prefix | Status |
|---|---|---|
| `xcs` | `xcs-*-firmware` | legacy, used by the XCS Android app |
| `atomm` | `xTool-*-firmware` | current, used by the xTool Studio Windows app |

Pick the ``atomm`` namespace + `xTool-*` IDs for current firmware
bundles — only that combination carries the latest builds (e.g.
F1 Ultra `…-firmware-1.5`, D1 Pro 2.0 `…-d1pro-firmware-2.0`). Mixing
prefixes returns ``code 10000 / 资源id不对``.

### Flash flow

Each family has its own wire-level flash sequence. Every step requires
that the response body is validated — HTTP 200 alone is **not**
sufficient on any of these endpoints.

1. **S1** — two-step flash, repeated per board (`xTool-d2-0x20` /
   `0x21` / `0x22`):
   - Download the `.bin` from `contents[].url`.
   - Send `M22 S3` over WS (enter upgrade mode).
   - `POST /upload?filename=<path>&md5=<md5>` — multipart with the
     firmware blob in field `file`. The path matches the XCS / xTool
     Studio `params.filename`:
     - `xTool-d2-0x20` → `update/motion_firmware/mcu_firmware.bin`
     - `xTool-d2-0x21` → `update/laser_firmware/mcu_firmware.bin`
     - `xTool-d2-0x22` → `update/network_firmware/mcu_firmware.bin`
       (older XCS Android used `wifi_firmware`; xTool Studio renamed it).
   - Wait ~3 s.
   - `GET /burn?code=<1|2|3>` — triggers the actual flash from the
     uploaded file. `code` is the burn type (1=main, 2=laser, 3=WiFi).
   - Wait ~3 s, then poll `GET /system?action=get_upgrade_progress`
     until `curr_progress >= total_progress`.
   - Both `/upload` and `/burn` return JSON `{"result":"ok"}` on
     success — anything else means failure.
   - Device reboots on completion.

2. **D-series** (`/upgrade`):
   - Download the `.bin`.
   - `POST /upgrade` multipart with field `firmwareData` carrying the
     raw firmware bytes (xTool Studio Windows). Older XCS Android used
     field `file` with an `application/macbinary` blob type — both
     formats appear to be accepted by D-series firmware, but xTool
     Studio is the current reference.
   - Response body must equal `"OK"` (case-insensitive) or
     `{"result":"OK"}` JSON. An empty 200 body is also accepted.
   - No M22 S3 prelude — the D-series bootloader is entered internally.

3. **REST family — default two-step** (F1, F1 Ultra, F1 Lite, F2,
   F2 Ultra, F2 Ultra Single, F2 Ultra UV, M1 Ultra, MetalFab, P1, P2,
   P2S, P3, Apparel Printer):
   - `GET /upgrade_version?force_upgrade=1[&machine_type=<…>]` on
     port 8087. Response: `{"result":"ok"}`. `machine_type` per
     model: `MXP` for P2/P2S/P3, `MLM` for M1 Ultra, `MXF` for the F1
     family, `MHJ` for MetalFab, `MDT` for Apparel Printer.
   - `POST /package?action=burn` on port 8087 — **raw blob** in the
     request body (no multipart wrapping; matches XCS / xTool Studio).
     `Content-Type: application/octet-stream`. Response:
     `{"result":"ok"}`.

4. **REST family — M1 four-step** (M1 only):
   - The M1 firmware archive returns **two** `contents[]` entries: a
     `.script` payload (small) and a `.bin` blob (the main image).
     Send `.script` first.
   - `POST /upgrade_version` on port 8087 (no `force_upgrade` param).
     Response: `{"result":"ok"}`.
   - `POST /script` on port 8087 — raw `.script` body. Response:
     `{"result":"ok"}`.
   - `POST /package` on port 8087 — raw `.bin` body. Response:
     `{"result":"ok"}`.
   - `POST /burn?reboot=true` on port 8087, empty body. Response:
     `{"result":"ok"}`.

Flashing the wrong image is destructive — bricks the device.
Implementations should require user confirmation and verify the
device's reported `machineType` before invoking any of the flash
sequences above.

---

## Firmware / hardware architecture per family

Each model's firmware archive (`.ht3` / `.ht5` / `.ht8` ZIP for the
Linux-based families, raw `.bin` for ESP32-based D-series) reveals the
hardware split:

| Family | SoC | Sub-MCUs | Notes |
|---|---|---|---|
| S1 | GD32 main | STM32 laser (0x21) + ESP32 WiFi (0x22) | three independent firmware binaries flashed via S1's `/burn` endpoint with `burn_type` 1/2/3 |
| D1 / D1 Pro | ESP32 (single SoC) | — | monolithic ~1 MB firmware blob, OTA via `/upgrade` |
| M1 | Allwinner H3 + Buildroot Linux | GD32 + STM32 motion | tarball with `laserservice` daemon + MCU `.bin`s |
| M1 Ultra | Allwinner R528 (ARM) + Linux | GD450 motion + GD330 Z-axis | adds dedicated Z-axis MCU |
| F1 | Allwinner H3 + Linux | GD450 motion + GD330 purifier | built-in air-purifier firmware |
| F1 Ultra | Allwinner H3 + Linux | display MCU + GD470 motion + GD330 purifier | adds 1 MB display firmware (touchscreen) |
| WS-V2 firmware line | same hardware as the V1 sibling — see [WS-V2 firmware activation thresholds](#ws-v2-firmware-activation-thresholds) for per-model min versions | same | full request/response API on TLS WebSocket port 28900 (replaces port-8080 REST on V2 firmware) |
| P2 | Allwinner H3 + Linux | GD450 motion + GD330 UI + GD330 WCB | UI + cover board MCUs |
| P2S | same as P2 | same | newer revision |
| Bluetooth dongle | dedicated MCU | — | exposes `M9091`–`M9098` for pairing, scan, connect |

