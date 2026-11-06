# Sleep mode

Per-bedroom sleep, with the whole house asleep once every occupied bedroom
is. Design: [`docs/superpowers/specs/2026-11-03-sleep-mode-design.md`](../docs/superpowers/specs/2026-11-03-sleep-mode-design.md).

## State

| Entity | What it is |
|---|---|
| `input_boolean.master_bedroom_asleep` | Master bedroom asleep. Set by Bedroom Sleep (remotes B2 hold, Good Night), cleared by Bedroom Wake Up (B2 press) |
| `input_boolean.guest_bedroom_asleep` | Guest bedroom asleep. Set by Guest Bedroom Sleep, cleared by Guest Bedroom Wake Up or Guest Staying → off |
| `input_boolean.guest_staying` | A guest is using the guest room. Set by Guest Bedroom Sleep or the dashboard tile; cleared by hand or the "Guest left" push button |
| `input_boolean.house_sleep_override` | "Sleep house anyway": common areas sleep while a room is still awake. Cleared when the house wakes |
| `input_boolean.house_sleep_applied` | The house sleep tier is in effect. Lets the house automation converge after restarts and sensor blips, and wake only undoes what sleep did |
| `binary_sensor.house_asleep` | On when ≥1 room is asleep and no room is occupied-and-awake (or override). Unavailable while any helper or person has no state (fail closed). Template helper built from `house_asleep.jinja` |
| `sensor.house_asleep_waiting` | Occupied rooms still awake (`Master Bedroom, Guest Bedroom`) or `none`. Same file |

The master room counts as occupied when Ryan or Callan is home, and the
guest room when Guest Staying is on. An asleep room counts as occupied, so
a phone dropping off Wi-Fi overnight can't wake the house.

## Automations (`automations.yaml`)

| id | Does |
|---|---|
| `mode_master_bedroom_sleep_wake` | Room tier: white noise, bedroom lights off, bug zapper, downstairs Ecobee sleep / resume |
| `mode_guest_bedroom_sleep_wake` | Room tier: white noise, guest lights off, guest ALPSTUGA; Guest Staying off clears the guest flag |
| `mode_house_sleep_wake` | House tier, converging on the *current* `house_asleep` state when it runs. Sleep (normal/sleep mode, or Party ending with everyone asleep): mode, all lights off, locks, media, AirGradient 0, office ALPSTUGA, kitchen display, upstairs Ecobee. Back from Away with the master still flagged asleep: arriving home counts as waking up. Wake (any mode): override cleared; if the tier was applied, mode back to normal, screens, Ecobee resume. A repeat bedtime press re-applies it |
| `security_lock_failed_alert` | Any HA lock command (bedtime, alarm, app) that isn't locked 10 s later, or a jammed lock: master fan switch LED blinks red (guest bedroom fan too while Guest Staying is on) and both phones get a push, until that door locks (double-tap config on the switch also clears the LED) |
| `mode_house_sleep_waiting_prompt` | Master asleep but someone's still up → push with Sleep house anyway / Guest left. Fixed action ids and tag, so buttons survive restarts |

The scripts (`scripts.yaml`: `ryan_bedroom_sleep`, `ryan_bedroom_wake_up`,
`guest_bedroom_sleep`, `guest_bedroom_wake_up`, `good_night`) only flip
flags, plus the wake scripts' lights-on. Clearing a flag any other way
never turns lights on.

The switch LED instances use `night_entity` instead of the clock: master →
master flag, guest → guest flag, office → `binary_sensor.house_asleep`.

## Deploy and test

```bash
d() { uv run --with pyyaml --with websockets sleep/deploy.py "$@"; }
d helpers                                  # input_booleans (idempotent)
d template-helper                          # House Asleep + Waiting (create or update)
d push automations mode_house_sleep_wake   # backs up the live config first
d push scripts good_night
d restore sleep/backup/<stamp>             # roll back one push
uv run --with pyyaml --with websockets sleep/test-house-asleep.py
uv run --with pyyaml --with websockets sleep/test-house-tier.py
```

The tests render templates in HA with synthetic inputs and change nothing.
Backups (`sleep/backup/`, gitignored) hold the live config from before each
push. A backup of `null` means the item was new, so restore deletes it.

## Known gaps

- **Guest Staying is the guest's check-in.** A guest who hasn't pressed
  their sleep button and isn't flagged on the dashboard is invisible: Good
  Night then turns off every light, as it always has. Flip Guest Staying
  when a guest arrives. The same goes for the shared master bedroom: one
  sleep flag covers both residents.
- Any bedroom waking clears Sleep House Anyway.
- Bedroom Wake Up is ignored within 1 s of bedtime: the Minimote sometimes sends a stray press right after a hold.

- No morning backstop: if nobody presses wake, the house stays in sleep
  until someone does, or until the residents leave and come back (arriving
  home from Away clears the master bedroom's sleep flag).
- The Ecobee's own schedule stays as the backstop for nights nobody runs a
  sleep script.
- The guest bedroom has no floor assigned, so it doesn't move a thermostat.
