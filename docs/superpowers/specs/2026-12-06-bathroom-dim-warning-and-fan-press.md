# Bathroom Controller: dim before off, and a fan press keeps the lights on longer

Date: 2026-12-06. Status: live on both baths since 2026-12-07 (settings below; downstairs ZEN76 p10 set to 1 the same day).

## Why

PIR motion sensors don't see someone sitting still, so the lights go out on
people who are still in the room, and come back on when they move.

Fan presses are rare, so a press can safely mean "someone is staying".

## What changes

1. **Dim before off** (`light_dim_seconds`, `light_dim_pct`). When the light
   timeout runs out, light-domain lights dim to a percentage of their current
   brightness. They turn off after `light_dim_seconds` more. Motion during the
   dim brings them back: the scene is re-applied, or night brightness, or the
   brightness from before the dim. That turns
   most of those moments into a dim light instead of darkness.
2. **A fan press keeps the lights on longer** (`light_timeout_fan`,
   `fan_press_events`, `fan_press_event_types`). While a fan someone pressed is
   on, the light timeout is at least `light_timeout_fan`, day and night.
   "Someone pressed it" means three things. The fan is on. This automation
   didn't start it (fan tracking helper off). If press events are
   configured, one of them carries a matching type, stamped within 10 s of the
   fan turning on. Without press events, any fan this automation didn't start
   counts. The event check keeps other automations that turn the same fan on
   (the kitchen exhaust) from stretching the lights. It also ignores the old
   timestamps that come back after a restart. The longer timeout ends with the
   fan. When the fan turns off, the next check uses the normal timeout again.
   Lights already waiting for that check still get the dim warning, or are
   turned off by the 15-minute watchdog.

The fan-press default is 15 minutes. A too-long setting costs very little,
because presses are rare.

## Mechanics

- **Dim latch.** A new `light_dim_helper` (`input_datetime` with date and time) holds the dimmed lights' turn-off
  time. It's read through its `timestamp` attribute, which avoids timezone parsing. "Armed" means it holds a real
  deadline. Clearing sets it to the 2000-01-01 sentinel, so it stays armed past the deadline second until
  something handles it. The dim step arms it before dimming. Restore, light-off and the off itself clear it. A
  time trigger on the helper (`light_dim_due`) fires at the deadline. If someone is evidently still there, the
  lights come back. That means motion, a shower hold, or a fan press whose longer timeout hasn't run out. Otherwise
  they turn off. A deadline run queued behind a restore finds the latch cleared and does nothing. The watchdog
  handles a deadline missed across a restart. A value only counts as armed if this automation could have
  written it: no more than one dim time ahead and no more than 20 minutes overdue. A new helper's default
  (midnight today) or a value set by hand is ignored.
- **One shared restore step** runs before the branch choice, for motion, the deadline and the watchdog's
  missed-deadline case alike. It clears the latch, then re-applies the scene or night brightness, or undoes the
  dim by brightness. The motion branch itself only handles a fresh turn-on from all-off.
- **Nothing to dim means no warning is armed.** The dim arms only when a dimmable light is on. A room with
  only switches on turns off directly. Round 1 found that inferring "dimmed" from motion timing broke on
  mid-wait changes. Round 2 found that "deadline still ahead" lost track of the dim at the deadline itself.
- **Clear triggers.** `motion_clear` (the day/night timeout, template) and `motion_clear_fan` (`light_timeout_fan`)
  both run one check, `lights_idle_due`: owned lights are on, there's no motion, the latch isn't set, and the
  idle time has reached the live effective timeout. If it passes, they dim, or turn off when no dim is
  configured. The trigger that doesn't apply is a no-op. The latch also stops a second dim.
- **Every idle light-off goes through that same check:** motion clear, both shower-release paths, and the
  watchdog. With a dim configured, nothing turns owned lights off without the warning first.
- **Live readings.** A `variables` step at the top of the actions re-reads these when a queued run executes:
  motion, idle time, light state, the latch, the shower hold, the fan press, night and the effective timeout.
  Ownership clean-up requires every light to report exactly `off`; `unavailable` doesn't count. Top-level variables were already rendered when the trigger fired, so they can
  be stale by then.
- **Fan press.** The latest matching press must be stamped no earlier than 10 s before the fan's last on. A re-tap
  while the fan is on keeps the longer timeout. A later event of another type (a hold) ends it early, and the dim
  still warns.
- **Restore.** A scene, night brightness, or the inverse of the dim. Without a scene, a fresh automatic turn-on
  asks for 100 %, because a bulb would otherwise remember the dim level.
- **Defaults are off.** Without a helper the dim is off, and a configuration notice says why.

## Instance settings (live 2026-12-07)

Both baths: new helper `input_datetime.<bath>_light_dim_deadline` (date+time), `light_dim_seconds: 90`, `light_dim_pct: 30`,
`light_timeout_fan: 420` (was 900 until 2026-12-15, which felt too long), `fan_press_event_types: KeyPressed`.
Upstairs press events: `event.upstairs_bathroom_fan_scene_001`. Downstairs:
`event.downstairs_bathroom_fan_scene_001`. It never fired before 2026-12-07,
because Scene Control (p10) was off on that ZEN76; it's on now.

## Review

Codex and Grok reviewed in four rounds. Rounds 1–3 were STOP, and each fix is described under Mechanics. In
round 4, Grok said GO-WITH-CONDITIONS and Codex said STOP. Three of Codex's round-4 findings were fixed: lights
that haven't loaded yet no longer read as "off", the dim is armed only after the dim command is sent, and on/off-only
lights aren't treated as dimmable.

## Known limitations (accepted)

- **HA down for more than 20 minutes during a dim.** The deadline falls out of the armed window. The lights stay at
  the dim level until the next idle period, which dims them further and then turns them off. They are never stuck
  on.
- **A single failed light command during a dim or a restore** is not retried. It plays out the same way as above.
- **A value typed into the helper by hand,** within one dim time of now, acts as a deadline. Don't hand-edit the
  helper.
- **A new helper must be set to `2000-01-01 00:00:00` when it's created.** Its default is midnight today, which
  looks like a missed deadline until 00:20. That's Grok's round-4 condition.
- **Holding the fan paddle after pressing it** replaces the press event, and the longer timeout ends early. The dim
  still warns.
- **Undoing the dim without a scene** divides the brightness by the dim level, so it's approximate. The dim level
  can't go below 10 %.

## Hand-started fan timer (2026-12-22)

`fan_manual_timeout` is 15 min upstairs (was 30) and 8 min downstairs (was 15,
a much smaller room). Shower runs (humidity-driven, 20 min minimum) are
unchanged.
