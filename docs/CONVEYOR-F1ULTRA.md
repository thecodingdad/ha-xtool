# F1 Ultra conveyor + batch production

Wire reference and operational notes for the F1 Ultra conveyor
attachment. Verified live against firmware 40.52.018 over the WS-V2
(TLS WebSocket, port 28900) and REST (port 8080) surfaces, by
driving a real feed -> camera-detect -> upload -> burn -> feed
pipeline for extended production batches.

Request shapes were first lifted from Studio's device extension
(`resources/exts.zip/F1Ultra/index.js`, the `conveyorBeltBatch`
flow), then confirmed on hardware. The route *names* already appear
in the main [PROTOCOL.md](PROTOCOL.md) api tables - this doc is what
the tables cannot tell you: working request shapes, what the pushed
signals actually mean, and the failure modes that only show up on a
running machine.

## Batch mode

| Route | Method | Shape | Result |
|---|---|---|---|
| `/v1/processing/batch` | `GET` | - | `{"status": bool}` - is batch mode held |
| `/v1/processing/batch?action=start` | `PUT` | `{}` | enter conveyor batch mode |
| `/v1/processing/batch?action=exit` | `PUT` | `{}` | leave batch mode |

- `action` is a **URL query parameter**, not a body field.
  `enter`/`stop`/`off` are rejected (code 1).
- Batch mode is not bookkeeping: it is what makes the U-axis move
  completion push trustworthy (see below).

## Belt control

All belt I/O goes through `PUT /v1/peripheral/param?type=conveyor`
with the action in the JSON **body**:

| Body | Effect |
|---|---|
| `{"action":"lock"}` | engage the belt motor |
| `{"action":"free"}` | release it (manual jogging needs it free) |
| `{"action":"stop"}` | halt a running move |
| `{"action":"goto","u":<mm>,"speed":<mm/min>}` | feed the belt `u` mm |

- `GET` on `type=conveyor` returns `-3 error action type` - the
  peripheral is write-only.
- `u` is millimetres and signed; `{"u":50}` visibly fed ~50 mm.

## Move completion - `U_AXIS_MOVE_FINISHED`

- Pushed on the WS channel as url `/batch/status` with
  module/type `BATCH_PRODUCTION.U_AXIS_MOVE_FINISHED`, a few seconds
  **after** the `goto` reply. Drain the WS receive loop for both the
  reply and the push so a fast completion is not eaten between
  commands.
- **Under batch mode it is a real move-completion signal** -
  verified `+120 mm @ 2400 mm/min` -> FINISHED at 3.15 s (3.0 s move
  profile + ack), physically measured card travel ~118-119 mm,
  N=12 feeds.
- **Outside batch mode it fires on queue-acceptance** - immediately,
  long before the belt stops moving. Trusting it there double-feeds
  every round. Enter batch mode before relying on it.

## Feeding rules - all silent failure modes

1. `lock` before `goto` - an unlocked feed is **silently ignored**
   (no error, no move).
2. Always pass `speed` - without it the belt creeps at an internal
   crawl default (Studio sends 9600; 2400 measured ~3.0 s for
   120 mm).
3. A staged/armed job **eats conveyor commands silently** - issue
   `PUT /v1/processing/state?action=stop` before feeding after any
   job upload.
4. A halted or killed feed can leave the motor unresponsive -
   re-engage with `stop` -> `free` -> `lock` before retrying.
5. Studio sends `M108 U0` over its `/v1/cmd`-style command route to
   reset the reported U position (bundle-derived, not probed).

## Job packages for conveyor work

- `description.json` in the job package marks conveyor work:
  `{"mode":"BATCH_PROCESS","light":"red","axis":"U"}`
- Apply it with `uploadGCode({autoStart:1, mode:"BATCH_PROCESS"})`
  - on WS-V2 that is the file_stream upload followed by
  `/v1/processing/upload/config`.
- Bare `M536 U<dist>` / `G1 U<dist>` inside a normal job does NOT
  feed the belt (verified: job completes, belt never moves) -
  feeding only works through the peripheral route above.

## Job lifecycle on the machine side

- The FIRST armed job requires a physical panel Start - software
  cannot fire the laser.
- After one manual-Start burn completes, further `autoStart:1`
  uploads self-fire while the pipeline keeps running - observed
  chaining multiple jobs back-to-back with zero operator action.
- `curMode` for conveyor jobs reports bare `mode "WORK"` with the
  run state in `subMode` (`"working"` / `"done"`) - the `P_*` mode
  vocabulary (`P_WORK_DONE` etc.) does not appear mid-batch.
- `processing/progress` `value` is a job-level binary flag: it rides
  `0` through the burn, then jumps `99 -> 100` at completion. It
  **leads** `curMode`'s `done` flip by seconds - right at completion
  the machine can still report `WORK/working`. To distinguish
  "finished" from "stopped" at a race boundary (e.g. the operator
  pressed stop as the burn ended), probe `progress`; `curMode`
  alone can lie in that window.
- Progress is per-JOB, not per-item. For item-granular completion in
  a multi-item batch, upload per-item jobs - measured overhead was
  ~2-3 s per extra job once auto-start chaining was engaged.

## Auto-sleep - the 600 s trap

- The machine sleeps on a **fixed ~600 s timer from last wake** -
  WS/peripheral traffic does NOT reset it, and batch mode does NOT
  prevent it (journal: `P_SLEEP` mid-run, 600 s to the second after
  the last wake).
- Asleep, the belt will not drive and `goto`s queue or drop
  silently.
- A `goto` also *wakes* the machine (~30 s observed), but the queued
  move may not re-execute afterwards - issue the wake, confirm a
  real mode, then feed.
- Long unattended batches need a sub-600 s wake heartbeat or
  explicit `P_SLEEP` handling mid-run.

## Camera snaps for detection

- Snapshot flow on this firmware is two-stage: `GET /v1/camera/snap`
  `?name=<cam>` returns a `filename` written to device `/tmp`;
  download the bytes over the file_stream channel (`filetype=5`).
- Snap under a **held fill-lamp level** rather than ambient - the
  lamp swamps ambient variation and makes dark-object detection
  threshold-stable across frames. `fill_light` is set via
  `PUT /v1/peripheral/param?type=fill_light`,
  `{action:"set_bri","idx":0,"value":0-255}`.
- Full lamp (255) overexposes reflective stock; a moderate level
  separated dark card edges from the belt better in our runs.
- The raw camera frame is 180 deg rotated vs the operator's view.

## Geometry

- Belt is 240 mm wide; the galvo field covers only the central
  ~220 mm (~10 mm dead strip along each edge).
- Feed direction is **-machine-X** (items travel left-to-right in
  the raw camera frame).

## Studio's own batch state machine

`conveyorBeltBatch` in the F1Ultra extension bundle, for reference
when reproducing Studio behaviour:

batch `start` -> `moveBelt(goto 220)` -> wait
`U_AXIS_MOVE_FINISHED` -> camera snap -> smart-fill card detection
-> `uploadGCode` `BATCH_PROCESS` + autoStart -> repeat; aborts
after 5 consecutive no-material frames.
