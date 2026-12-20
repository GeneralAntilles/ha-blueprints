# Air Mixing: limit by moisture and results, not by minutes

Date: 2026-12-07, built and LIVE 2026-12-15 (~22:40 CST). Status: live (`climate/air_mixing.jinja`,
`climate/air-mixing.yaml`); implementation reviewed by Codex + Grok, all findings fixed (see below); K = 0.13 provisional, recheck every 2 weeks with
`climate/air-mixing-calibrate.py` and `climate/air-mixing-replay.py`. Plan
reviewed by Codex (gpt-6.2-astra) and Grok (4.7). Files:
`climate/air_mixing.jinja`, `climate/air-mixing.yaml`, `logic-view/README.md`.

## Why

Today a run stops at 30 min, and there's a budget: no more than 3 starts in
8 h and 90 min in 24 h, plus 60 min of rest between runs. Those limits were
there to cover outdoor moisture, intake-filter wear and blower power.
Decided 2026-12-07 (locked):

- Filter wear doesn't matter, and the blower's power is cheap next to what
  mixing does for the air.
- Moisture is the only real cost, and a clock can't see it. When outdoor air
  is drier than indoor air, incoming air has a drying effect and there's
  nothing to ration. When outdoor air is wetter, what matters is how close
  the house is to too humid, not how many minutes have run.
- Noise is not a limit: the blower is in the attic and the vents are quiet,
  so a run that lasts most of the night is fine. No quiet hours.

So the clock limits go, and two measured checks take their place: a moisture
check and a "is it working" check.

## What the old limits did, and what replaces each

| Old limit | Replacement |
|---|---|
| 90 min / 24 h and 30 min, as a moisture stand-in | Per-stretch 1.0 °F rise cap, 56 °F ceiling, 2.0 °F/24 h wet-air ration (check 1) |
| 30 min bounding a dry-to-wet weather change mid-run | The wet-stretch anchor resets when the case flips (check 1) |
| 30 min ending a trial | Kept: a trial still ends at 30 min (trials ignore CO2) |
| 3 starts / 8 h stopping a stuck-high CO2 sensor | Every room above its clear level must keep falling; 3 h hold (check 2) |
| 60 min rest | 10 min minimum rest; after a moisture stop, a measured-recovery rule |
| Restart sets `x` and the 45-min wet-coil wait | Unchanged, and the record split keeps that write under 255 chars |

## What stays

- The CO2 demand sensor (Bedroom ≥ 1100 or another room ≥ 1300, held 15 min)
  and the clear levels (Bedroom ≤ 900, others ≤ 1000).
- Every equipment guard, in every case including intake closed: no heat or
  cool call, 45 min after the compressor stops (wet coil), 45 min after an HA
  restart, hands off a fan set by hand, and the ownership, stopping, retry
  and 10-min give-up logic.
- Shadow mode and the Trial button.

## What goes

- `MAX_MIN_24H`, `MAX_STARTS_8H`, the `budget` gate, `allow_min`, the `"m"`
  field, the "budget is used" notification branch (`d.budget_out`), and
  `starts_8h`/`min_24h` in `live()`'s summary. All in the same edit, or the
  trace sensor and the demand branch error.
- The 30-min `maxrun` end for ordinary runs. A run lasts until CO2 clears or
  a guard or check ends it.
- The 60-min rest becomes a 10-min minimum (`REST_MIN`).

## New check 1: moisture

Dew point stands in for humidity ratio: at the same pressure a higher dew
point is more water, so it orders wetter/drier correctly. The caps stay in
°F dew point because the ceiling is 56 °F.

**Dew-point freshness.** Hold the last numeric indoor and outdoor dew points
for 3 minutes, so one unknown poll doesn't change the case. After that,
unknown means case 3, and case 3 with an unknown dew point never starts and
ends a running stretch as `humid`.

Three cases, decided at the start and every minute:

1. **Intake closed.** `input_boolean.fresh_air_intake_open` is explicitly
   `off` (unknown/unavailable count as open). The blower recirculates; the
   moisture check never blocks. "Off" means the damper is shut tight
   (confirmed 2026-12-07).
2. **Outdoor air clearly drier.** Both dew points known and outdoor ≤
   indoor − 0.5 °F. The 0.5 °F sensor margin is on the dry side, so a reading
   that might be wetter is never the unlimited case. Never blocked, however
   long it runs, including when indoor is already above 56 °F.
3. **Wetter, within 0.5 °F, or unknown.** Metered:
   - **Start preview.** Predict the next hour's rise as
     `K × max(0, outdoor − indoor + 0.5)`, the +0.5 so the near-equal band is
     charged as if wetter. Start only if both dew points are known, indoor +
     that rise is below 56 °F, and the 24-h ration has room. The hour is a
     prediction horizon, not a run length.
   - **During a wet stretch.** When a run enters case 3 (at the start or the
     minute the case flips from 1 or 2), set anchor `da` to the current
     indoor dew point. If indoor dew point falls, move `da` down with it.
     End with `humid` when indoor dew point ≥ 56 °F, when it is 1.0 °F above
     `da`, or when this stretch's rise plus the 24-h ration total reaches
     2.0 °F. Flipping back to case 1 or 2 closes the stretch but doesn't end
     the run.
   - **24-h ration.** When a wet stretch closes (case flip or run end), its
     rise is the highest indoor dew point seen minus the lowest `da`. If ≥
     0.2 °F, append `[end_ts, rise_x10]` to `input_text.air_mixing_wet`
     (below). The total is the sum of entries whose `end_ts` is inside the
     last 24 h, aged by stretch end, never by run start. Later dry air does
     not refund it. Cases 1 and 2 don't add to it and aren't blocked by it.
   - **After a `humid` stop.** A new case-3 start needs the start preview to
     pass again (so indoor dew point has to come down, or outdoor air dry
     out), not just the 10-min rest.

`K` (°F of indoor dew-point rise per °F of outdoor-minus-indoor per hour of
blower) starts at a provisional 0.25. It only gates starts; the measured caps
end runs whatever `K` is.

People, cooking and showers move the same dew point. During a wet stretch
that water counts too. It can only end a run early, never lengthen one.

## New check 2: is it working

The demand sensor doesn't name the room, and a run keeps going until Bedroom
≤ 900 and every other reporting room ≤ 1000. So watch every room still above
its clear level, not the room that started it. `decide()` gets the room
readings and their `last_reported` times passed in.

Room keys: `b` Bedroom Aranet4, `l` Living Room, `g` Guest Bedroom, `o`
Office, `n` downstairs ecobee.

- A room above its clear level is watched. A room at or below it leaves the
  watch set and isn't required to keep falling.
- Each watched room has a baseline (ppm and sample time). At the first fresh
  sample at least 20 min after its baseline, compute
  `3600 × (baseline − current) / elapsed_s`. Below 100 ppm/h → `not_working`.
  Otherwise the window is consumed once and the baseline moves to this
  sample. Repeated minute ticks on the same sample don't count as new windows.
- A room that rises above its clear level mid-run joins with a fresh baseline.
- `cleared` outranks `not_working`: a run that has cleared ends `cleared` and
  sets no hold.
- A watched room with no new sample for 6 min (longer than one missed 5-min
  Aranet4 advertisement) → `no_sensor`, naming the room. An unavailable room
  that isn't watched (or the Bedroom when another room drove demand) doesn't
  end the run, matching the demand sensor's skip-unavailable rule.
- `not_working` and `no_sensor` set `nw` = now + 3 h (whole house) **in the
  same write that first sets `x`**, so the hold survives the stopping retries.
  The notification names the room, the observed ppm/h and the interval.
- After a hold expires, a start also needs a fresh sample from a room above
  its demand level.

100 ppm/h is provisional. The ~420 ppm/h figure came from a cooling call,
not fan-only, so calibration measures real fan-only runs before it goes live.

Trial: unchanged in spirit. Bypasses CO2 demand and rest, keeps every
equipment and moisture guard, ends at 30 min (or on a guard). Check 2 doesn't
apply to a trial.

## Helpers (each ≤ 255 chars)

Both v1 reviews measured the combined record at 259–306 characters in the
worst case, which would make the boot write (`x` + 45-min `w`) fail and leave
the fans on. So history moves out.

`input_text.air_mixing_run`: ownership and this run only.
- active: `{"s", "o", "sh", "t", "da"?, "ws"?, "wk": {room: [ppm, ts]}, "w"?, "c"?, "x"?, "nw"?, "why"?}`
  (`ws` = this wet stretch's peak indoor dew point x10; `why` = the latched end
  reason, written with `x`).
- idle: `{"e", "w"?, "c"?, "nw"?}`.

`wk` with five rooms is the large part. Render the longest active record (5
watched rooms, all optional fields, 10-digit timestamps) with the real
serializer during the build and shorten keys until it fits with ≥ 20 chars
spare. If five rooms can't fit, store ts as seconds since `s`.

`input_text.air_mixing_wet` (new): `[[end_ts, rise_x10], ...]`, aged by
`end_ts`. 14 entries fit. If a 15th is needed while all are inside 24 h, add
the new rise onto the oldest entry (keep its `end_ts`) so the sum never
shrinks.

Run history for the Logic tab's "last runs" comes from the logbook, not a
helper.

Write order and safety:
- Start: write the active record, read it back, confirm `s` and both owners,
  then command fans `on`. A failed wet-ledger write can block a start but
  never blocks the stop path.
- Boot, `cool_end`, start and stopping retry write the same run object.
  Boot on a live run still sets `x` and `w`, preserving `da`, `wk`, `nw`,
  `why`. Idle writes carry `w`, `c`, `nw` while still in force.
- Dew points rounded to 0.1 and `rise_x10` an integer before `to_json`.

**Upgrade.** Deploy only while the record is idle (no `s`). If an old active
record turns up anyway (`s` but no `da`/`wk`): route it through normal
stopping at once, with no rise or progress read from missing fields (never
default them to 0). Old idle records keep `e/w/c`; their `"h"` is dropped,
and the wet ledger starts empty. Shadow-mode simulated holds and ledger
entries are kept separate (`sh` runs don't write `air_mixing_wet` or `nw`).

The known power-loss gap is unchanged: a restore of a pre-start record can
leave the fans on, and HomeKit has no fan timer. This split doesn't close it.

## Logged only: heat

The trace and logbook show the outdoor-minus-indoor enthalpy difference and
say "free cooling" when outdoor air is cooler and drier. Copy `enth()` from
`window_advisor.jinja` (don't move it; `build-window-advisor.py` copies that
file). Nothing is gated on it.

## Windows

In the history, CO2 demand never happened with a window open, so the
automation needs no window gate. While windows are open the window
advisor owns moisture (its stay rule keeps outdoor dew point ≤ indoor +
1 °F); a measured rise during a run with windows open still counts against
mixing, which can only end runs early. Calibration leaves window-open time
out.

## Logic tab

One ordered decision drives the command, the end reason and the first
failing row, so they can't disagree.

Idle gates: demand, call, wet coil, moisture, manual, rest, not-working hold.
The moisture row's `reason` says which case: "Intake closed", "Outdoor air
drier by N °F", "Room for N °F before 56 °F", "Wet-air ration N of 2.0 °F
used", or "Dew points unknown".

Running gates: stopping, owned, enabled, call, moisture, cleared, working.
Moisture shows the deciding quantity (indoor dew point, rise over `da`, or
the ration). Working names the room, sample age, window and ppm/h, and says
"waiting for first window" until there is one.

Also update `live()`'s summary, the start log line, the trial-blocked text,
the end-reason map (`not_working`, `no_sensor`, `trial_end`) and
`logic-view/README.md`.

## Calibration (before it goes live)

`climate/air-mixing-calibrate.py`, read-only against HA history (token read
the same way `damper-leak.py` does):

1. Find fan-on, no-call, intake-open stretches since 2026-11-19 (live and
   trial runs). For each: start/end indoor and outdoor dew points, duration,
   and CO2 fall rate per room.
2. Fit `K` from the wetter-outdoor stretches, with count and spread. Fewer
   than 5 → keep 0.25, labelled provisional. Winter won't supply many; the
   measured caps don't depend on `K`.
3. Report how far indoor dew point wanders with the blower off, to confirm
   the 0.2 °F recording floor sits above it.
4. Report fan-only CO2 fall rates per room, to confirm 100 ppm/h sits well
   below them.
5. Replay the last 30 days through a frozen copy of the old `decide()` and
   the new one, each carrying its own state. Must include: a case-2 run that
   flips to case 3 after the house dried; a stretch older than 24 h at its
   end; a wet rise followed by many dry runs; an old active record without
   `da`; intake boolean `unavailable`; one unknown dew-point poll and a
   fourth minute still unknown; Bedroom unavailable while another room
   drives demand; a stuck-high sensor.

### Results, 2026-12-07 (30 days, `air-mixing-calibrate.py`)

History can't calibrate this. Air mixing has run for real once (the
2026-11-19 trial, 17 min); everything since is shadow mode, and the intake
was open the whole time.

- **K: no data.** One mixing window. Heat calls don't work as a stand-in for
  moisture: while the furnace warms the house the humidity sensors lag and
  computed indoor dew point jumps ~4 °F/h whatever the outdoor air is.
- **Moisture still matters in winter.** Outdoor air was wetter (within the
  0.5 °F band) much of the time, most of all with the windows shut, and
  indoor dew point was often ≥ 55 °F. Case 3 isn't a summer-only path.
- **Wander:** indoor dew point with the blower off moves sd 0.18 °F per
  10 min (p95 0.40). The 0.2 °F ledger floor is about one sd: fine as a
  floor, but the 1.0 °F stretch cap is only ~2.5 p95-wanders, so expect some
  `humid` ends from noise.
- **Open windows (`binary_sensor.windows`, any open or unknown)** move CO2
  and dew point by themselves, so the script leaves window-open time out of
  the fits. That halved the Bedroom number below, and the 2026-11-19 trial
  had a window open, so it doesn't count either.
- **CO2 decay, Bedroom, windows shut:** 0.37/h with the blower on during
  heat calls (n=14, one zone damper open) against 0.03/h off. At 1100 ppm
  that's ~250 ppm/h, still above the 100 ppm/h "not working" line. Both
  fans on (both dampers) should do better; the live runs will say.
- **Downstairs ecobee CO2 is eCO2**, calculated from VOC. It reads
  ~300 ppm over the Living Room AirGradient. It's the only room besides the
  Bedroom that reaches its demand level, it alone kept many runs "not
  cleared", and it rose during the trial. With no time cap it
  is the stuck-high sensor. **Proposed: drop it from demand and clear**
  (the kitchen has no real CO2 sensor; the Living Room AirGradient is
  nearby).
- **Replay (model, ecobee removed, decay as above, K = 0.25 placeholder):**
  the new rules make fewer, longer runs, and the start preview (indoor +
  K × gap ≥ 56 °F) blocks most of the demand. With demand almost always on wet-outdoor nights, K decides how much the
  new rules mix at all. It has to be measured before they go live.

**Running since 2026-12-07 ~11:45 CST:** air mixing switched on (old
rules, ecobee removed), plus the temporary
`automation.climate_air_mixing_calibration_trials_temporary`
(`climate/air-mixing-calibration-trials.yaml`): a Trial 60 min after each
run ends, windows shut ≥ 30 min, only when no start guard but
demand/rest/budget fails; stops by itself 2026-12-15 12:00. Deleted
2026-12-15 with the go-live (repo file removed too).

**Calibration plan (original options):** real runs. Either switch on the existing,
reviewed automation (old rules) for ~1 week, which gives ~1–2 runs a night
at 30 min, or press Trial on 5+ evenings with Bedroom CO2 ≥ 900, some with
outdoor air wetter. Then rerun the script, fit K, and confirm the decay
with both fans on.

### Results, 2026-12-15 (one week of trials)

25 trial runs over three days (windows were open for much of the week),
every one with outdoor air drier (dew point 29-45 °F). K measured
0.05-0.13 /h (noisy); no wet-outdoor runs. Bedroom fell ~120-200 ppm/h, from
below its clear level. The Living Room usually rose
during runs: the blower spreads the Bedroom's air, and only the intake
removes CO2.

## Changes made while building (2026-12-15)

- **"Is it working" uses one number:** E = the largest excess over a room's
  clear level. Cleared at E <= 0; every 20 min E must fall >= 100 ppm/h.
  Checking each room would call a good run "not working" whenever a second
  room above its clear level is being raised by the mixing.
- **No second helper:** the wet-air ration is one pair `lg: [rise_x10, ts]`
  in the run record that expires 24 h after its newest addition. It can only
  over-count. Longest record in the replay: 113 chars.
- **Shadow runs keep their own ration and hold** in the record like live
  runs (simpler; conservative when switching modes).
- **Trials keep 30 min** and skip the CO2 checks; they still charge the
  ration.
- **The Bedroom no longer has to report for a run to clear:** cleared uses
  the rooms that are reporting, like the demand sensor.
- **Go-live without shadow nights** (decided 2026-12-15): the fan mechanics are
  unchanged and already live; the first humid nights get checked by hand.

Replay, 2026-11-16 to 12-16 (`air-mixing-replay.py --old`, simulated blower
decay and K 0.13): the new rules make fewer, longer runs (up to about 2 h)
for about the same blower time, and more of them end cleared; the old runs
all stopped at 30 min. The new rules block more starts near 56 °F (and on
the ration) where the old ones blocked on rest and budget. The 45-min
wet-coil wait is the biggest blocker in both and is unchanged. HA cross-check: 40 sampled minutes, 0
differences.

### Implementation review (2026-12-15), all fixed before go-live

Codex (gpt-6.2-astra) and Grok (4.7), both read-only:
- Old-format active records (9 history rows + `w`/`c`) overflowed 255
  chars on the first stop or restart write: stop and boot records now drop
  `h`/`m` (248 → 101 chars). Both reviewers.
- Restart could latch a new 3-h hold from sensors still coming up: boot has
  its own record (`rec_boot`): stopping, wet stretch closed, no CO2
  judgement, no new hold. Both reviewers.
- Outdoor dew point had no 3-min clock; a one-poll blip flipped the case
  (ending an outdoor-drier run at once if indoor >= 56 °F): both dew points
  have the clock, and under 3 min the moisture decision is held as it was.
- The CO2 window divided by clock time, not report time (false hold on a
  late report); a start after a hold could use a stale reading: the window
  runs on report times and a start needs a fresh (<= 6 min) highest reading.
- 50.3 - 50.1 < 0.2 in floating point: moisture is in integer tenths.
- A high room going unavailable "cleared" the run with no hold: rooms above
  clear are kept in `hi`; one dropping out blocks the clear and is
  `no_sensor` after 6 min.

## Rollout

1. Build, then the Codex + Grok review on the diff.
2. Deploy while the run record is idle, in shadow mode
   (`air_mixing_enabled` off), for 3–4 nights. Compare the logbook "would
   start/end" lines with the replay. Shadow mode commands no blower, so it
   checks decisions, not how the air responds.
3. Switch it on and look at the first few real runs (CO2 rate, dew point)
   against the calibration numbers.

What changes in the house once on: the blower runs whenever CO2 is high and
the moisture check allows, until CO2 clears, with no daily cap. On a cold
dry night that can be most of the night.

## Open questions

- Free cooling as a reason to start (no CO2 demand) is out of scope. The
  window advisor owns cooling.
