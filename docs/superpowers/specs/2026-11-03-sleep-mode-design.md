# Sleep Mode: per-bedroom sleep, house-wide sleep when everyone's down

Date: 2026-11-03. Status: implemented and deployed 2026-11-04 (see sleep/README.md).

## Why

`input_select.house_mode = sleep` exists but does almost nothing. Bedroom
Sleep sets it; Bedroom Wake Up clears it; no automation acts on `sleep`
(the six blueprint instances that read `house_mode` exclude only `party`).
Night behaviour (switch LEDs, motion-light timeouts, dimmer bands) follows
the clock via `sensor.scene_by_time_of_day` / `sensor.overhead_brightness_band`.

Good Night is the only thing that really "puts the house to bed", and it
does it all at once: it turns off `light.home` (every Hue light, including
the guest room's) and the common dimmers the moment one person runs it.
That is fine for two residents sharing one bedroom; it breaks as soon as a
guest (or another resident in another bedroom) is still up.

Goal: make sleep mode do the things the clock can't know (screens, LEDs,
thermostat, common-area shutdown) and make the common-area part wait until
**every occupied bedroom** is asleep.

## Goals

- Sleep is tracked **per bedroom**, not per person. Ryan and Callan share
  the master bedroom and the same sleep script (both Minimotes' Button 2
  hold run `script.ryan_bedroom_sleep`).
- **House asleep** = every *occupied* bedroom is asleep. It drives
  `input_select.house_mode` `sleep`, so existing mode filters keep working.
- **First bedroom to wake wakes the house** (decided): common areas return to
  normal as soon as any bedroom wakes.
- Room-level effects happen immediately when that room sleeps; house-level
  effects happen when the house is asleep.
- Switch LEDs follow sleep state instead of the clock (decided).
- Ecobee goes to its `sleep` preset from HA; the Ecobee's own time schedule
  stays as the backstop for nights nobody runs a sleep script (decided).
- Scales to more bedrooms by adding helpers + one list entry, not by
  rewriting logic.

## Non-goals

- Changing Hue scenes by mode. Natural Light already handles time of day.
- Roborock (decided: doesn't matter).
- Per-person sleep tracking, phone Focus/sleep detection, bed sensors.
  (Possible later inputs to a bedroom's flag; not now.)
- Automatically turning common lights **on** at wake. Wake restores
  screens/LEDs/mode only; lights come on when someone turns them on.

## Anti-goals (would make this a failure even if it "works")

- Turning off lights a guest is using because the hosts went to bed.
- Lighting a dark bedroom (LEDs, screens) because some *other* room woke
  up or HA restarted.
- A forgotten "guest staying" flag silently keeping the common areas awake
  forever with nobody noticing.
- The house stuck in `sleep` all day with dimmed screens because nobody ran
  a wake script. (Accepted for now; see Morning backstop.)

## Current state (verified live, 2026-11-02)

| Thing | Today |
|---|---|
| `input_select.house_mode` | options party, sleep, away, normal |
| `script.ryan_bedroom_sleep` | white noise on, bedroom Hue off (device action), `light.bedroom_dimmer` off, bug zapper off, mode → sleep |
| `script.ryan_bedroom_wake_up` | bedroom time-of-day lights, white noise off, `input_button.bedroom_overhead_on`, bug zapper on, mode → normal |
| `script.good_night` | runs Bedroom Sleep + locks doors + stops HomePods (`media_player.living_room_3`, `living_room_2_2`) + Apple TVs off (`living_room_tv_2`, `ryan_tv`) + `light.home` off + `script.common_light_off` + studio/stair dimmers + `switch.studio_bright_lights` |
| Good Night triggers | Apple Home scene → `input_boolean.good_night` → `automation.mode_good_night_run_script`; Hall ZEN37 button 2 hold |
| `script.guest_bedroom_sleep` / `_wake_up` | white noise + `light.guest_room`; no mode change |
| Guest remote | `automation.remote_guest_bedroom_all_buttons`, B2 = wake/sleep |
| Away | `input_boolean.home_away` → mode away / normal (separate, untouched) |
| Switch LEDs | `switch-led-day-night-controller.yaml` instances for master bedroom, guest bedroom, office; all use `time_of_day_entity: sensor.scene_by_time_of_day`. The blueprint already supports a `night_entity` (on/off) input instead of the clock. |
| Screens | `number.airgradient_living_room_display_brightness` (currently 49); IKEA ALPSTUGA `switch.office_air_quality_monitor_display`, `switch.guest_bedroom_air_quality_monitor_display`; `light.kitchen_info_display_display_backlight` (currently unavailable); `number.sync_box_brightness` |
| Ecobee | `climate.downstairs_thermostat_ecobee` (area kitchen) and `climate.upstairs_thermostat_ecobee` (area studio); presets home/sleep/away/away_indefinitely |
| Floors | master `bedroom` = main_floor (downstairs thermostat); `office`, `studio` = 2nd_floor; `guest_bedroom` has no floor assigned |
| People | `person.ryan`, `person.callan` (both residents, master bedroom) |

## Design

### State model

Per bedroom (start with two: `master`, `guest`):

- `input_boolean.<room>_asleep` — set on by that room's sleep script, off
  by its wake script. Restores across restarts (input_boolean default).
- **Occupied** —
  - master: template, on when any resident `person` is `home`.
  - guest: `input_boolean.guest_staying` (guests have no trackers). Turned
    on from the dashboard, and automatically when the guest room's sleep
    script runs (using the guest remote implies a guest).

Derived:

- `binary_sensor.house_asleep` (template) — on when at least one bedroom is
  occupied and every occupied bedroom's `_asleep` is on. The list of
  bedrooms lives in one place (a template variable / list), so adding a
  bedroom = two helpers + one entry.

`house_mode` becomes an output of `house_asleep`:

- `house_asleep` on → mode `sleep` (only if current mode is `normal`;
  never overwrite `away` or `party`).
- `house_asleep` off → mode `normal` (only if current mode is `sleep`).

The sleep/wake scripts stop writing `house_mode` directly.

### Tier 1: room sleep (immediate, per bedroom)

On `<room>_asleep` → on (in the existing room sleep script or an automation
on the flag; builder's choice, but the flag must be the single source):

- white noise on, room lights off (as today)
- that room's switch LEDs to night — by pointing the room's
  switch-led-day-night instance at `night_entity: input_boolean.<room>_asleep`
- that room's screen off (guest: `switch.guest_bedroom_air_quality_monitor_display`)
- master only: bug zapper off (as today); downstairs Ecobee → `sleep`

On `<room>_asleep` → off: reverse of the above (screen on, LEDs to day,
existing wake actions). The thermostat is handed back with
`ecobee.resume_program` (not forced to `home`) so the Ecobee schedule
continues.

### Tier 2: house sleep (when `house_asleep` turns on)

- Common lights off: `script.common_light_off` + studio/stair dimmers +
  `switch.studio_bright_lights` (today's Good Night set **minus**
  `light.home`, which would hit occupied bedrooms)
- Doors locked (existing "only unlocked" logic)
- HomePods stop, Apple TVs off (existing)
- AirGradient display brightness → night level; office ALPSTUGA off;
  kitchen info display backlight off (skip if unavailable)
- Office switch LEDs to night (office instance's `night_entity:
  binary_sensor.house_asleep`)
- Upstairs Ecobee → `sleep`

### Tier 3: house wake (when `house_asleep` turns off, i.e. first bedroom wakes)

- mode → normal
- AirGradient → day brightness, office ALPSTUGA on, kitchen backlight on
- Office LEDs to day
- Upstairs Ecobee → `ecobee.resume_program`
- No lights turned on.

### Good Night

Good Night = "sleep my bedroom now; the house follows when everyone is
down." It sets the master bedroom asleep and nothing else directly; Tier 2
does the rest when `house_asleep` comes on. With no guest, behaviour is
the same as today, minus `light.home` off. Bedroom Hue lights are still
off via Tier 1; the guest room is no longer touched.

### Waiting on someone

If the master bedroom goes to sleep while another occupied bedroom is
awake, send one push to the residents: "Common areas waiting on Guest
Bedroom" with actions **Sleep house anyway** (marks the waiting rooms
asleep) and **Guest left** (turns `guest_staying` off). This covers the
forgotten-flag anti-goal.

## Constraints

- Follow existing repo patterns: blueprints for reusable logic, scripts/
  automations in HA UI config, `continue_on_error: true` on device actions,
  `parallel` blocks as in the current scripts.
- Restart safety: house tier must not re-fire on HA start (no turning off
  common lights when HA reboots mid-evening). Triggers are state
  transitions of `house_asleep`, not `homeassistant: start`. Template
  sensors that go unavailable→on on start must not count as a transition
  (use `from: "off"` / `to: "off"` explicitly).
- Switch LED blueprint already fails safe when its source is invalid;
  `binary_sensor.house_asleep` must likewise not flap through `unavailable`.
- `light.common` membership was not audited for bedroom lights
  (`light.bed_strip`, `light.office_overhead_*` are in it); verify before
  relying on `common_light_off` for Tier 2.

## Left to the builder

- Exact AirGradient night/day brightness values (current day value: 49).
- Whether Tier 1 lives in the room scripts or in automations on the flags.
- Template vs. group for `house_asleep`.
- Which floor the guest bedroom is on, and therefore whether its sleep
  also moves the upstairs Ecobee in Tier 1.
- Updating `controller-guide/data/overlay.yaml` descriptions for the
  changed scripts.

## Calls made after the reviewer pass (designer's calls, not user decisions)

- **An asleep room counts as occupied by definition** (no latch helper).
  `house_asleep` = at least one room asleep AND no room is
  occupied-and-awake (or the override is on). A phone tracker dropping at
  3am can't flip it: the master room is asleep, so its occupancy isn't read.
  With no room asleep, `house_asleep` is off.
- **Room sleep effects live in automations on the `_asleep` flags; the
  scripts just flip flags** (plus the wake script's lights-on, which stays
  in the script). Flag-off restores only white noise / screens / LEDs /
  Ecobee, so clearing a flag programmatically (e.g. "Guest left") never
  turns lights on in an empty room.
- **Tier 2 lights:** `light.home` off (one Hue command, same coverage as
  today's Good Night, kitchen/laundry/bath included) plus the non-Hue set.
  When the override is on and the guest room is awake, it turns off the
  members of `light.home` minus `light.guest_room`'s instead.
  (`light.common` and `light.guest_room` share no members; checked 2026-11-04.)
- **Switch LED instances use `night_entity` instead of the clock** (the
  blueprint ORs the two sources, so the clock input is removed):
  master → `input_boolean.master_bedroom_asleep`, guest →
  `input_boolean.guest_bedroom_asleep`, office → `binary_sensor.house_asleep`.
- **Ecobee entities:** `climate.downstairs_thermostat_ecobee` (master,
  Tier 1) and `climate.upstairs_thermostat_ecobee` (Tier 2); `climate.downstairs`
  and `climate.studio_upstairs_thermostat` have no presets. The guest room has
  no floor assigned, so the guest tier doesn't touch a thermostat.
- **Day/night screen values:** AirGradient 49 by day, 0 at night.
- **"Sleep house anyway" uses a separate override**, e.g.
  `input_boolean.house_sleep_override`, which `house_asleep` reads as
  "treat the waiting rooms as asleep". It does **not** set
  `guest_asleep`, so the guest's lights, screen, LEDs and white noise are
  left alone. The override clears when `house_asleep` turns off.
- **Tiers 2 and 3 run only when the mode is `normal` or `sleep`.** Under
  `away` or `party` they skip. A separate reconcile automation (the Away
  automations stay untouched) watches `house_mode` leave `away`/`party`
  and sets `sleep` if `house_asleep` is on.
- **`guest_staying` turning off resets `guest_asleep` to off** (and so the
  guest room's LEDs and screen to day), so a stale flag can't carry over to
  the next guest. Only on *off*: the guest sleep script turns
  `guest_staying` on and `guest_asleep` on together, and a reset on *on*
  would race it.
- **`guest_staying` turns off manually**: from the dashboard or with the
  "Guest left" push action. The "waiting on" push at bedtime is the
  reminder for a forgotten flag. Guests often stay several nights, so the
  guest wake does not clear it.
- **The waiting push is sent once with no timeout default.** If nobody
  answers, the common areas stay on. That's the safe failure: it never
  shuts down on top of a guest.

## Changes after the Codex review (2026-11-04)

- `house_asleep` fails closed: unavailable (not off) while any helper or
  person has no state, so a blip can't read as "nobody awake".
- The house automation decides from the current state when the run
  executes. The reconcile automation was folded into it: Party ending with
  everyone asleep finishes the sleep tier; Away ending sets the mode only.
  Wake runs in any mode.
- Any bedroom waking clears the override.
- Repeat Sleep/Wake presses re-apply that room's effects.
- Second Codex pass: `input_boolean.house_sleep_applied` latch, so the
  house tier converges after unavailable blips (sleep applies once, wake
  only undoes an applied tier); push buttons act only while the prompt is
  still current; the guest "left" branch checks Guest Staying is still off.
- **Arriving home from Away clears the master bedroom's sleep flag**
  (designer's call). It replaces the earlier "mode back to sleep"
  reconcile, which left a stale flag that blocked the next bedtime.
- Operating rule, not a fix: an unflagged guest is invisible (same as
  today's Good Night). Guest Staying is the check-in.

## Morning backstop

**None, for now (decided).** Sleep ends only when a wake script runs (or
"Guest left" / `guest_staying` changes clear the guest room), as today.
The anti-goal "house stuck in sleep all day" is accepted as a known gap
for this version. Keep the wake path in one place (the room flags), so a
later backstop is one trigger that turns flags off.

Known effect: if nobody presses wake and the residents leave, arriving
home from Away counts as waking up.
