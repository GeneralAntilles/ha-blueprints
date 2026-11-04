# Sleep Mode Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Per-bedroom sleep flags, a derived `binary_sensor.house_asleep`, and room/house sleep and wake effects that wait for every occupied bedroom.

**Architecture:** Helpers hold the state (`input_boolean`s, plus one template binary sensor). Scripts flip flags. Automations on the flags carry the room effects (Tier 1), and one automation on `house_asleep` carries the mode and the house effects (Tiers 2/3). Live config is pushed to HA over its REST/websocket APIs. Reference copies live in the repo under `sleep/`.

**Tech Stack:** Home Assistant 2026.x UI config (automations/scripts via `/api/config/...`), template helper (config flow), `input_boolean` (websocket `input_boolean/create`), Python 3 run as `uv run --with pyyaml --with websockets`.

**Spec:** `docs/superpowers/specs/2026-11-03-sleep-mode-design.md`

## Global Constraints

- `/Volumes/config` is **not mounted**. Everything is deployed via the API. Never `POST /api/states` to fake a helper.
- Reference YAML goes in `sleep/`, **never the repo root** (`sync.sh` copies root `*.yaml` into `blueprints/automation/`).
- Before overwriting any live script/automation, re-fetch its current config and save it to `sleep/backup/<YYYYMMDD-HHMM>/<id>.json` (the rollback). Scratchpad copies from 11-02 are stale.
- Never fire Good Night, the house automation, the room automations or `house_asleep` transitions on the live house during testing: they lock doors and turn off lights/TVs on people who are home. Logic is tested by rendering templates via `/api/template`. The end-to-end check is real bedtime plus reading traces.
- Every device action gets `continue_on_error: true`. Independent actions go in `parallel:` blocks (existing script style).
- State triggers on flags and `house_asleep` use explicit `from: "off"`/`to: "on"` (and the reverse) so restarts (`unavailable → on`) never fire them.
- Tiers 2/3 run only when `house_mode` ∈ {normal, sleep}. The away and party automations stay untouched.
- Git: no commits until Task 0 is done. Never `git add -A`. Only `git add` the paths a task names.
- CLAUDE.md phases: stop after each phase, report to the user, and get confirmation before the next.

**Names (fixed):**

| Entity | Kind |
|---|---|
| `input_boolean.master_bedroom_asleep` | helper |
| `input_boolean.guest_bedroom_asleep` | helper |
| `input_boolean.guest_staying` | helper |
| `input_boolean.house_sleep_override` | helper |
| `binary_sensor.house_asleep` | template helper, name "House Asleep" |
| `automation.mode_master_bedroom_sleep_wake` | id `mode_master_bedroom_sleep_wake` |
| `automation.mode_guest_bedroom_sleep_wake` | id `mode_guest_bedroom_sleep_wake` |
| `automation.mode_house_sleep_wake` | id `mode_house_sleep_wake` |
| `automation.mode_house_sleep_reconcile` | id `mode_house_sleep_reconcile` |
| `automation.mode_house_sleep_waiting_prompt` | id `mode_house_sleep_waiting_prompt` |

## Review Focus

1. **HA restart mid-night.** `house_asleep` goes unavailable then back to on. Expect no Tier 2 re-run (no lights off, no relock, no push). Pinned by the `from:`/`to:` triggers (Task 3) and the restart checklist item (Task 6).
2. **Override with the guest awake.** The guest room's lights, white noise and screen must be untouched while common areas sleep. Pinned by the light-list test in Task 3.
3. **Residents away, guest asleep.** Mode is `away`, so Tier 2 must skip. Pinned by the mode-condition render test in Task 3.
4. **Remote double-press / flag already on.** Running sleep twice must not re-trigger effects (flag already on means no state change). Covered by the triggers. Checked in Task 1 Step 6.
5. **Kitchen display unavailable.** Tier 2/3 must finish the rest. Covered by `continue_on_error`. Verify in the trace (Task 6).

---

## Phase 0

### Task 0: Repair the git index (user OK required)

- [ ] **Step 1:** Show the user `git -C ha-blueprints status --short | head` and `git ls-files | wc -l` (currently 0, with 109 staged deletions). Ask them to OK `git reset`, which refills the index from HEAD and leaves the working tree alone.
- [ ] **Step 2 (only after OK):** Run `git reset`. Expected: `git ls-files | wc -l` ≥ 109 and no `D ` lines in `git status --short`.
- [ ] **Step 3:** `git add docs/superpowers/specs/2026-11-03-sleep-mode-design.md docs/superpowers/plans/2026-11-04-sleep-mode.md && git commit -m "Sleep mode: design + plan"`.

If the user declines, skip every commit step below and keep files on disk.

## Phase 1: master bedroom (ships tonight)

### Task 1: Deploy tool, master flag, master room automation, scripts, master LEDs

**Files:**
- Create: `sleep/deploy.py`, `sleep/README.md`
- Create: `sleep/automations.yaml` (reference copies, a list like `maintenance/*.yaml`)
- Create: `sleep/scripts.yaml` (map of `object_id: config`)

**Interfaces:**
- Produces: `sleep/deploy.py` with the following subcommands (shared by later tasks):

  | Subcommand | What it does |
  |---|---|
  | `helpers` | Idempotently creates the four input_booleans via websocket `input_boolean/create` (`name`, `icon`). Verify the command name against live HA first with `input_boolean/list`. |
  | `push automations <id>...` | Back up, then `POST /api/config/automation/config/<id>` from `sleep/automations.yaml`. |
  | `push scripts <object_id>...` | Same, via `/api/config/script/config/<object_id>`. |
  | `patch-automation <id> <json-path>=<json>` | Back up, edit one key of a live automation config (used for blueprint-instance inputs), POST back. |
  | `render <file.jinja> <vars.json>` | `POST /api/template`. |

  Reads `HA_URL`/`HA_TOKEN` from `.env`. Run as `uv run --with pyyaml --with websockets sleep/deploy.py …`. After pushing, call `automation.reload` / `script.reload`.
- Produces: entity `input_boolean.master_bedroom_asleep` (`mdi:bed`).

- [ ] **Step 1:** Write `deploy.py`. Run `deploy.py helpers --dry-run`. It should print the 4 helpers it would create, and none should exist yet.
- [ ] **Step 2:** Run `deploy.py helpers`. Expected: `GET /api/states/input_boolean.master_bedroom_asleep` returns `off`. Repeat: no duplicates (`_2` entities).
- [ ] **Step 3:** Write `mode_master_bedroom_sleep_wake` in `sleep/automations.yaml`. It has two triggers on `input_boolean.master_bedroom_asleep`: `off→on` (id `sleep`) and `on→off` (id `wake`). `mode: queued`.
  - `sleep`, in parallel: `switch.master_bedroom_white_noise` on, `light.bedroom` off, `light.bedroom_dimmer` off, `switch.bug_zapper` off, `climate.set_preset_mode` `sleep` on `climate.downstairs_thermostat_ecobee`.
  - `wake`, in parallel: white noise off, bug zapper on, `ecobee.resume_program` with `entity_id: climate.downstairs_thermostat_ecobee`, `resume_all: false`.
- [ ] **Step 4:** Rewrite these in `sleep/scripts.yaml`, keeping alias/icon/mode:
  - `ryan_bedroom_sleep` = `input_boolean.turn_on` master flag.
  - `ryan_bedroom_wake_up` = in parallel: `input_boolean.turn_off` master flag, `script.ryan_bedroom_lights_time_of_day`, `input_button.press input_button.bedroom_overhead_on`.

  Neither script writes `house_mode` any more. **But** until Phase 2 ships, the sleep script keeps `input_select.select_option house_mode sleep` and the wake script keeps `normal`, each marked `# removed in Task 3`. That keeps today's mode behaviour.
- [ ] **Step 5:** Push both automations and scripts. Patch `lighting_master_bedroom_switch_led_day_night`: `use_blueprint.input.time_of_day_entity=[]` and `use_blueprint.input.night_entity=["input_boolean.master_bedroom_asleep"]`. Expected: the backup JSON exists for all four, and `GET` of each config matches the YAML.
- [ ] **Step 6 (safe live test, flag only):** Get a quick OK from the user ("I'll flip the bedroom sleep flag; white noise and bedroom lights will react"). Then turn the flag on, and on again (double press), then off. Expected:
  - `automation.mode_master_bedroom_sleep_wake` traces show exactly one `sleep` run and one `wake` run.
  - The LED instance trace shows night then day.
  - `number.master_fan_default_all_led_on_intensity` reads 0, then 30.
- [ ] **Step 7:** `git add sleep/ && git commit -m "Sleep mode phase 1: master bedroom flag drives room + LEDs"`.

**→ Stop. Report Phase 1 to the user. Tonight's bedtime is the real test (the LED should go dark at sleep, not 10:31pm).**

## Phase 2: occupancy and `house_asleep`

### Task 2: Guest helpers, guest room automation, `house_asleep` sensor + tests

**Files:**
- Create: `sleep/house_asleep.jinja` (the template; single source)
- Create: `sleep/test-house-asleep.py`
- Modify: `sleep/automations.yaml`, `sleep/scripts.yaml`, `sleep/deploy.py` (add `template-helper`)

**Interfaces:**
- Consumes: `deploy.py helpers/push/patch-automation/render` (Task 1).
- Produces: `binary_sensor.house_asleep`, and `sensor.house_asleep_waiting`, whose state is the comma-joined friendly names of rooms that are occupied and awake, or `none`. Tasks 3 and 4 use both.

The template has one `rooms` list at the top:

```jinja
{% set rooms = [
  {'name': 'Master Bedroom', 'asleep': 'input_boolean.master_bedroom_asleep',
   'occupied': ['person.ryan', 'person.callan'] | select('is_state', 'home') | list | count > 0},
  {'name': 'Guest Bedroom', 'asleep': 'input_boolean.guest_bedroom_asleep',
   'occupied': is_state('input_boolean.guest_staying', 'on')},
] %}
```

State rule: `on` iff (any room asleep) and (no room is occupied-and-not-asleep, or `input_boolean.house_sleep_override` is on).

- [ ] **Step 1: Write the failing test** `sleep/test-house-asleep.py`. It renders `house_asleep.jinja` via `/api/template`, with `is_state`/`states` shadowed by synthetic values (same technique as `logic-view/test-window-advisor-notify.py`). Cases (`master_asleep, residents_home, guest_staying, guest_asleep, override` → `state, waiting`). The test asserts the waiting sensor's state is the list joined with `, `, or `none` when the list is empty:

  | master_asleep | residents_home | guest_staying | guest_asleep | override | state | waiting |
  |---|---|---|---|---|---|---|
  | off | home | off | off | off | off | `['Master Bedroom']` |
  | on | home | off | off | off | **on** | `[]` |
  | on | home | on | off | off | off | `['Guest Bedroom']` |
  | on | home | on | off | on | **on** | `['Guest Bedroom']` |
  | on | home | on | on | off | **on** | `[]` |
  | on | not_home | off | off | off | **on** | `[]` (an asleep room counts as occupied: tracker drop) |
  | off | not_home | on | on | off | **on** | `[]` (away + guest; Tier 2 skips by mode) |
  | off | not_home | off | off | off | off | `[]` |
  | off | home | on | on | off | off | `['Master Bedroom']` |

- [ ] **Step 2:** Run `uv run --with pyyaml sleep/test-house-asleep.py`. Expected: FAIL (the template file is missing).
- [ ] **Step 3:** Write `house_asleep.jinja` with a state template and a `waiting` attribute template.
- [ ] **Step 4:** Run the test. Expected: 9/9 PASS.
- [ ] **Step 5:** `deploy.py template-helper` creates two template helpers through `/api/config/config_entries/flow` (`handler: template`; menu steps `binary_sensor` and `sensor`). Both are built from `house_asleep.jinja`, whose top-of-file `{% set %}`s are shared:
  - "House Asleep" → `binary_sensor.house_asleep`
  - "House Asleep Waiting" → `sensor.house_asleep_waiting`, whose state is the comma-joined waiting room names, or `none`

  UI template helpers have no attribute field, which is why this is two helpers. The tool is idempotent: if the entity exists, it runs the options flow instead.

  Expected: `binary_sensor.house_asleep` = `on` if the master flag is on right now, else `off`.
- [ ] **Step 6:** Add `mode_guest_bedroom_sleep_wake`:
  - Triggers: flag `off→on` (`sleep`), flag `on→off` (`wake`), and `input_boolean.guest_staying` `on→off` (`left`).
  - `sleep`: guest white noise on, `light.guest_room` off, `switch.guest_bedroom_air_quality_monitor_display` off.
  - `wake`: white noise off, display on.
  - `left`: `input_boolean.turn_off guest_bedroom_asleep`.

  Rewrite the guest scripts:
  - `guest_bedroom_sleep` = turn on `guest_staying` and `guest_bedroom_asleep`.
  - `guest_bedroom_wake_up` = flag off + `scene.guest_room_natural_light_15`.
- [ ] **Step 7:** Push. Patch `lighting_guest_bedroom_switch_led_day_night`: `time_of_day_entity=[]`, `night_entity=["input_boolean.guest_bedroom_asleep"]`.
- [ ] **Step 8:** `git add sleep/ && git commit -m "Sleep mode phase 2: guest room + house_asleep sensor"`.

**→ Stop. Report Phase 2.**

## Phase 3: house tier

### Task 3: House sleep/wake automation, Good Night, reconcile, office LEDs

**Files:** Modify `sleep/automations.yaml`, `sleep/scripts.yaml`. Create `sleep/test-house-tier.py`.

**Interfaces:**
- Consumes: `binary_sensor.house_asleep`, `sensor.house_asleep_waiting` (Task 2).
- Produces: `automation.mode_house_sleep_wake`. Its variable `lights_off` is the light list used for Tier 2.

`mode_house_sleep_wake`:
- Triggers on `binary_sensor.house_asleep` `off→on` (`sleep`) and `on→off` (`wake`).
- Condition: `house_mode` in `[normal, sleep]`.
- `mode: queued`.

**sleep**, in parallel:
- `house_mode → sleep`
- `light.turn_off` with `entity_id: "{{ lights_off }}"`
- `script.common_light_off`
- `light.turn_off` on `light.studio_dimmer`, `light.stair_dimmer`
- `switch.turn_off` on `switch.studio_bright_lights`
- Lock only the unlocked doors (copy Good Night's existing block verbatim)
- `media_player.media_stop` on `media_player.living_room_3`, `media_player.living_room_2_2`
- `media_player.turn_off` on `media_player.living_room_tv_2`, `media_player.ryan_tv`
- `number.set_value` `number.airgradient_living_room_display_brightness` to 0
- `switch.turn_off` on `switch.office_air_quality_monitor_display`
- `light.turn_off` on `light.kitchen_info_display_display_backlight`
- `climate.set_preset_mode` `sleep` on `climate.upstairs_thermostat_ecobee`

**wake**, in parallel:
- `house_mode → normal`
- AirGradient back to 49
- office display on
- kitchen backlight on
- `ecobee.resume_program` on the upstairs thermostat (`resume_all: false`)
- `input_boolean.turn_off house_sleep_override`

`lights_off` (variable):

```jinja
{% if is_state('input_boolean.house_sleep_override','on')
      and 'Guest Bedroom' in states('sensor.house_asleep_waiting') %}
  {{ state_attr('light.home','entity_id') | reject('in', state_attr('light.guest_room','entity_id')) | list }}
{% else %}['light.home']{% endif %}
```

`mode_house_sleep_reconcile`:
- Trigger: `input_select.house_mode` from `away` or `party` to `normal`.
- Condition: `house_asleep` is on.
- Action: `house_mode → sleep` (mode only, no Tier 2).

- [ ] **Step 1: Write the failing test** `sleep/test-house-tier.py`. It renders the `lights_off` variable and the trigger condition from `sleep/automations.yaml` via `/api/template` with shadowed states. Asserts:
  - Override off → `['light.home']`.
  - Override on + waiting `Guest Bedroom` → a list that contains none of `light.hue_color_lamp_2`, `light.hue_color_lamp_1_7`, `light.hall_lamp`, and has length `len(light.home) - 3`.
  - The mode condition is false for `away` and `party`, true for `normal` and `sleep`.
- [ ] **Step 2:** Run it. Expected: FAIL (automation not written).
- [ ] **Step 3:** Write both automations. Remove the `# removed in Task 3` house_mode lines from the master scripts. Rewrite `script.good_night`: same alias, icon and description updated to "Puts the master bedroom to sleep; the house follows when every occupied bedroom is asleep", sequence = `script.ryan_bedroom_sleep`.
- [ ] **Step 4:** Run the test. Expected: PASS.
- [ ] **Step 5:** Push the automations and scripts. Patch `lighting_office_switch_led_day_night`: `time_of_day_entity=[]`, `night_entity=["binary_sensor.house_asleep"]`.

  Do **not** toggle `house_asleep` live. Expected: the configs read back equal, and `automation.mode_house_sleep_wake` is `on` with no trace yet.
- [ ] **Step 6:** `git add sleep/ && git commit -m "Sleep mode phase 3: house tier, Good Night, reconcile"`.

**→ Stop. Report Phase 3. Tonight's bedtime exercises it.**

## Phase 4: waiting prompt, dashboard, docs

### Task 4: "Waiting on" push + Guest Staying tile

**Files:** Modify `sleep/automations.yaml`, `dashboards/home-dashboard.yaml`.

`mode_house_sleep_waiting_prompt`:
- Trigger: `input_boolean.master_bedroom_asleep` `off→on`.
- Actions:
  1. `delay: 5s`.
  2. Condition: `house_asleep` off and `sensor.house_asleep_waiting` not `none`.
  3. Notify `notify.mobile_app_iphone_13_pro` and `notify.mobile_app_callans_iphone`:
     - title "Common areas waiting"
     - message "Waiting on {{ states('sensor.house_asleep_waiting') }}."
     - `tag: house_sleep_waiting`
     - actions `SLEEP_HOUSE_ANYWAY` ("Sleep house anyway") and `GUEST_LEFT` ("Guest left")
  4. `wait_for_trigger`: a `mobile_app_notification_action` event for either action, or `house_asleep` → on.
  5. Branch:
     - `SLEEP_HOUSE_ANYWAY` → `input_boolean.turn_on house_sleep_override`
     - `GUEST_LEFT` → `input_boolean.turn_off guest_staying`
     - Then always send `clear_notification` with the tag.

Copy the event/action wiring from the live `automation.mode_home_away_roborock_run_skip_prompt` (re-fetch it).

- [ ] **Step 1:** Write the automation. Add a tile for `input_boolean.guest_staying` (toggle) next to the house-mode control in `home-dashboard.yaml`. Push with `dashboards/push-dashboard.py`.
- [ ] **Step 2:** Render the condition from step 2 above via `/api/template` with waiting = `Guest Bedroom` and with `none`. Expected: true / false.
- [ ] **Step 3:** Push. `git add sleep/automations.yaml dashboards/home-dashboard.yaml && git commit -m "Sleep mode: waiting prompt + Guest Staying tile"`.

### Task 5: Docs

- [ ] Update `controller-guide/data/overlay.yaml`: the long text for `script.ryan_bedroom_sleep`, `ryan_bedroom_wake_up`, `guest_bedroom_sleep` and `guest_bedroom_wake_up`. Remove "house to Sleep mode"; say "bedroom to sleep; the house follows when everyone's asleep".
- [ ] Write `sleep/README.md`: entity table, tiers, deploy/test commands, rollback (`deploy.py restore <backup-dir>`), known gaps (no morning backstop; Away return → sleep).
- [ ] Spec status → "implemented 2026-11-04". Commit the three files.

### Task 6: Real-night verification checklist (next morning)

- [ ] **`mode_master_bedroom_sleep_wake`:** one `sleep` trace at bedtime, one `wake` trace in the morning, no errors.
- [ ] **`mode_house_sleep_wake`:** a `sleep` trace right after bedtime (no guest), with every action finished. The kitchen backlight may log `continue_on_error`.
- [ ] **LED timing:** the master fan LED reached intensity 0 at bedtime, before 10:31pm (logbook context = the LED automation, not a user).
- [ ] **Ecobees:** both on `sleep` overnight, back to the schedule after wake (`preset_mode` follows the program).
- [ ] **Mode history:** `house_mode` went normal → sleep → normal.
- [ ] **Restart:** if HA restarted overnight, no second `sleep` trace.
