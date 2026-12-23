# Holiday lights

Christmas decorations on a schedule that knows about sleep, Away and
Christmas Eve/Day. Replaces the old `[SEASONAL]` automations (sunset on,
sunrise off, Hall B1 tree toggle).

## Which lights

Membership is by **label**, never a list in an automation:

| Label | Means |
|---|---|
| Holiday (`holiday`) | On the device: every light/switch on it is a decoration |
| Holiday Indoor (`holiday_indoor`) | Also on the device: indoor set (the tree). Holiday without it = outdoor |

Holiday devices have **no area** on purpose. Room tiles, floor/house "all
off" buttons and the sleep/Away area sweeps (`script.room_light_toggle`)
only see area lights, so they never touch decorations; the room-light audit
already skips Holiday devices. To add a decoration: label its device
Holiday (plus Holiday Indoor if it's inside), leave its area empty.

Unreachable decorations (packed away, dead node) are skipped.

## Schedule (`automations.yaml`, `holiday_christmas_lights`)

Everything is gated by **`input_boolean.christmas_season`**: flip it on when
the decorations go up (lights catch up to the clock straight away) and off
when they come down (everything off).

| When | Outdoor | Indoor |
|---|---|---|
| Sunset −20 min | on | on only if nobody ran a wake-up today (backup) |
| 01:00 | off, except Dec 24 and 25 | off only while Away |
| House sleep tier applies (incl. repeat presses) | — | off |
| House wakes (wake-up routines lift the sleep tier) | — | on |
| Season on, HA start (+2 min), back from Away | match the clock (on or off) | on, unless asleep or Away |

So Dec 24–25 outdoor stays on from sunset on the 23rd until 01:00 on the 26th,
and the tree is on from wake-up to bedtime every day.

The indoor-off at bedtime lives in the house tier's Sleep sequence
(`sleep/automations.yaml`, gated on Christmas Season), so every bedtime path
catches it: Good Night (Apple Home), the bedroom Minimote B2 hold, Hall B2
hold, the "Sleep house anyway" push, and repeat presses (a tree someone
turned back on goes dark again). With a guest still up and no override, the
house isn't asleep and the tree stays on.

Otherwise edge-triggered: a manual on/off between triggers is left alone.
The tree comes on when the house wakes. If nobody runs a wake-up routine
(sleep tier left over from last night), sunset −20 min turns it on as a
backup; a bedtime earlier that same afternoon still keeps it dark.

## Scripts (`scripts.yaml`)

- `script.christmas_lights_set` (scope `all|outdoor|indoor`, action `on|off`)
- `script.christmas_lights_on` / `_off`: all decorations, kept for the Home
  app, dashboards and voice.

## Deploy

```bash
d() { uv run --with pyyaml --with websockets sleep/deploy.py "$@"; }
d helpers                         # creates input_boolean.christmas_season
d labels                          # Holiday Indoor label + tree device
d push scripts christmas_lights_set christmas_lights_on christmas_lights_off
d push automations holiday_christmas_lights mode_house_sleep_wake
# once: retire the pre-2026 [SEASONAL] automations
d delete automations 1700954927085 1765592720262 1765592808713
d restore sleep/backup/<stamp>    # roll back
```

## Each year

1. Plug in decorations. A Z-Wave plug that spent the year in the box may
   hold a node ID the controller has since freed and handed to another device.
   If you exclude it, the controller removes *that* device instead (2026-12-03:
   the downstairs ZEN05's stale node 96 took out the Chest Freezer ZEN15).
   So for a stored plug that doesn't come back alive by itself, **factory-reset
   it on the device** (see the Zooz/Leviton manual) and re-include it. Don't run
   HA exclusion on it. Then label the device Holiday (+ Holiday Indoor).
2. Turn on Christmas Season. Turn it off when they come down.
