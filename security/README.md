# Security

`automations.yaml`, deployed with `sleep/deploy.py push automations <id>`
(the per-door Lock Failed helpers come from `sleep/deploy.py helpers`).

| id | Does |
|---|---|
| `security_alarm_arm_from_home_away_mode` | Home Away on: lock unlocked doors, require locked within 5 s and holding 4 s, then arm away. A door that won't lock is bypassed (`force`) and reported; not armed is reported. Home Away off: disarm |
| `security_lock_failed_alert` | Any HA lock command that doesn't hold, or a jammed lock: sets `input_boolean.<lock>_failed` and pushes both phones. Cleared when the door has been locked 4 s |
| `security_lock_failed_leds` | Flags → Inovelli fan switch LEDs: master fan blinks red while any flag is on; guest bedroom fan too while Guest Staying is on |
| `security_alarm_lock_doors_when_armed` | At armed away: lock unlocked doors (skipping ones Alarmo bypassed) and push exactly what Alarmo is ignoring. On a blocked arm from another app: lock and re-arm |

Lock timing (logbook, 2026-09..11): good locks report locked 1-3 s after the
command; a bounce (bolt hitting the jamb) reports locked, then unlocked 2-3 s
later.

Known gaps:
- `force` bypasses every blocking Alarmo sensor. Today those are only the two
  door-unlocked sensors; revisit before adding others.
- The blocked-arm retry (pre-existing) waits up to 20 s and re-arms without
  checking that nobody disarmed in the meantime.
- Alarmo's own Arm Failed push only goes to Ryan's phone.
