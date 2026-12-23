# Hardware Notes

Device-specific quirks and their fixes, not obvious from the HA UI. One entry per device/switch type. Add to this as new quirks turn up — keep entries short.

## Inovelli VZM35-SN (fan switch, ZHA)

- **Duplicate light entity.** Firmware shares the VZM31-SN dimmer's clusters, so each switch exposes both `fan.<name>_fan` (real control, Fan Control cluster) and `light.<name>_light` (same load via On/Off + Level Control, kept for ecosystems/bindings that don't speak Fan Control). `light.turn_on` on it spins the fan.
  - **Fix:** disable the `light.<name>_light` entity (Settings → Devices → device → entity → disable, or entity registry `disabled_by: user`). Use `fan.<name>_fan` everywhere. Done for: Living Room, Guest Bedroom, Master, Office (as of 2026-09).
- **HomeKit shows 4 tiles per fan.** ZHA publishes generic presets `on/auto/smart` without the PRESET_MODE feature flag, and HomeKit's Fan accessory builds a Switch service per preset with no feature check — 1 fan + 3 preset switches in the Home app.
  - **Fix:** `homeassistant: customize: <fan_entity>: preset_modes: []` in `configuration.yaml`, then restart (or `reload_core_config` + `homeassistant.update_entity` on the fan to pick it up without a restart, then reload the HomeKit bridge entry). Only masks the attribute — `fan.set_preset_mode` still works if breeze mode is ever wanted.
  - Needed again for every new VZM35-SN added to the bridge.

## Zooz ZEN76 (in-wall fan/switch, Z-Wave)

- A dead-looking node (statistics show `commands_rx` climbing — the controller hears its reports — while `commands_tx` stays frozen, every send timing out; it flaps alive-on-own-report → dead-on-first-command) **looks like a defective unit but usually isn't.**
- Confirmed 2026-08-31 with two units from the same batch plus a controller swap: the real cause was a 500-series (Gen5) stick unable to reach that room. An 800-series controller (ZWA-2) plus an air-gap power cycle brought the same node fully alive in ~30s.
- Don't condemn the switch from statistics alone — try a controller/radio change or an air-gap power cycle first.
- Paddle taps only reach HA (the `event.*_scene_00x` entities) with **p10 Scene Control = 1**. The factory default is 0, so set it on every unit that needs taps. Both bath fans are at 1 now (downstairs node 102 only since 2026-12-07); all their other settings match.

## Zooz ZEN30 / ZEN77 in-wall dimmers (Z-Wave)

- Gamma Factor and single-tap prestage params are at **different numbers per model** — ZEN30: p38 (gamma), p23 (prestage level); ZEN77: p36 (gamma), p18 (prestage level). Set both devices' gamma to the same value (22 = gamma 2.2, vs. the linear default of 10) so identical brightness commands look identical across rooms.
- ZEN30 only: decoupling the relay (p20 = 0, meant to stop it switching an empty circuit when nothing's wired to it) caused paired lights on the same button press to flicker back on ~5s later. Mechanism unconfirmed (suspected Basic Set to the button's association group). **Leave p20 = 1** even with nothing wired to the relay.

## GE / Jasco dimmers & switches (Z-Wave)

- **Parameter 3 meaning is not consistent across the line** — don't hardcode it. It's "Operation Mode" (on-when-off vs. off) on 14294/ZW3005, 14280/ZW3107, 12719/ZW4101; inverted on the 14287 fan control; a different function on Jasco motion switches (24770/26932); and absent entirely on 55 of 141 catalogued models.
- Look up the exact model in the zwave-js device database before writing this parameter.

## HomeSeer HS-FC200+ / WD200+ / WS200+ (Z-Wave)

- Status-mode LED behavior is **param 13** (0 = normal, 1 = status) on all three models.
- **Param 5 on the FC200+ is Fan Type, not status mode** — a prior recipe got this wrong; verify against the zwave-js device database, not by analogy to the other two models.

## Aeotec ZSE40 (4-in-1 motion/humidity/lux sensor, Z-Wave)

- Wake it with the **paperclip pinhole** (not the tamper switch) before doing anything that needs it awake, like "Rebuild routes" — it sleeps on a 12h interval by default and will silently miss the request otherwise. 1 press = wake (LED flash), 2 presses = include/exclude, 10 presses = factory reset.

## Ecobee thermostats (ECB601 Premium / ECB501)

- HomeKit Controller (local, push) should stay the primary integration, but it exposes **no air-quality service at all**. The cloud `ecobee` integration (username/password, no dev API key needed since HA 2026.3) is the only route to the Premium's CO2/VOC/AQI sensors, presets, and equipment state — run both side by side rather than picking one.
- Disable the cloud integration's duplicate temp/humidity/occupancy/weather entities instead of migrating automations off HomeKit.
- Ecobee's "CO2" is eCO2 estimated from a VOC sensor with a 4-day self-calibration window — good for trends, not comparable to an NDIR sensor (e.g. AirGradient).

## Aqara U200 smart lock (Matter)

- Bonds to Apple Home / Home Key natively; it reaches HA via **Matter multi-admin sharing** from the Home app ("Turn On Pairing Mode"), not a direct HA pairing.
- `changed_by` reports the *credential type*, not the person: PIN, fingerprint, inside thumb-turn, and the keypad lock button all report **Keypad**; Home Key (phone/watch) reports **RFID**; the Apple Home app or HA reports **Remote**. No per-user identity is exposed.
- For physical operations the attribute lands 0.2–0.45s *after* the state change — give an automation a short delay before reading it.

## Aqara Cube T1 Pro ("Dice Remote", ZHA)

- Has two hardware modes; only **Action mode** sends tap/slide/flip/rotate through HA's ZHA quirk (Scene mode only sends shake + rotate). Switch modes by opening the lid and clicking LINK 5×.
- If gestures "don't show up" in HA, check the mode before suspecting the integration.

## AirGradient Open Air, PCB V4.2 (ESP8266 D1 Mini, ESPHome)

- Official firmware tops out at 3.0.8 on this board. The ESPHome config (`/Volumes/config/esphome/airgradient-open-air.yaml`) is based on MallocArray's airgradient_esphome.
- Pins: I2C SDA=GPIO4 (D2), SCL=GPIO5 (D1) for SHT3x + SGP41; PMS5003 on UART RX=GPIO13 (D7), TX=GPIO15 (D8) at 9600 baud; watchdog GPIO16 (D0); status LED GPIO2 (D4).
- An I2C scan should show 0x44 (SHT) and 0x59 (SGP41). The first flash must be over USB; hold FLASH while plugging in if it won't take.

## ESP32-S3 Bluetooth proxy (ESPHome)

- ESP32-S3 needs the ESP-IDF framework. Config: `/Volumes/config/esphome/bluetooth-repeater.yaml`. First flash over USB (hold BOOT if needed), OTA after that.

## Ecowitt weather station (webhooks)

- Posts webhooks over plain HTTP only. Turning on `ssl_certificate` in HA's `http:` broke it (Jan 2026), so HA serves plain HTTP on 8123. For HTTPS in browsers, terminate TLS in a proxy add-on and keep 8123 plain for the station.

## Dell monitors, master bedroom (GE 12719 plug, `switch.bedroom_monitors`)

- Their power LEDs flash in standby, so the GE Z-Wave plug cuts power at bedroom sleep and restores it at wake (`mode_master_bedroom_sleep_wake`).

## Govee H6004 RGBWW bulb (Matter, fw 29.0)

- **Color temperature slider runs 15–6535 K** instead of the 2700–6500 K on the box. The bulb reports the Matter "anything goes" range: physical min 0 mireds, max 65279 (0xFEFF). HA swaps the 0 for its default 6535 K and trusts the 65279, which works out to about 15 K. It also reports a current color temp of 0 mireds.
  - **Fix (display only):** `homeassistant: customize:` in configuration.yaml sets `min_color_temp_kelvin: 2700` and `max_color_temp_kelvin: 6500` on the light. That fixes the slider, HomeKit and anything else that reads the attributes. Adaptive Lighting clamps to these attributes too, so it never asks for less than 2700 K. HA's own light.turn_on still clamps to the bulb's reported 15–6535 K, so a 2000 K request reaches the bulb as 2000 K. Add an entry per bulb (one YAML anchor, `*govee_h6004_range`) (and update it when you rename the entity), then `reload_core_config` + `homeassistant.update_entity`. Real fix belongs upstream: treat 65279 like 0 in HA's Matter light. Tracked in home-assistant/core#197423 (H7025/H6076, same values). An earlier PR to clamp to 2000–6535 K went stale and closed (#152791).
- **Reported color temp starts empty** (current mireds 0, HA shows `color_temp_kelvin: None`) until HA sets one; after that it reads back (2702 K for 2700).
- **Turning on from off with a level lights at ~1%.** Same bug as the IKEA KAJPLATS: the bulb takes `moveToLevelWithOnOff` while off, answers Success, reports the level (e.g. 143) and sits at about 1%. Re-sending the same level does nothing (it thinks it's there); a different level works. Fix, same as Stairs: Adaptive Lighting "Guest Room" has intercept off (HA sends a plain on, AL sets color and level after), and the band automation writes each bulb's On Level (`number.guest_*_on_level`) so the plain on lands at the time-of-day level. Matter server log ('Invoke »' lines) shows what was really sent.
- **Guest room (Guest Floor 1–3, Guest Tall Lamp):** no Hue bridge, so the room's Hue dimmer runs through HA (`lighting/automations.yaml`) and Adaptive Lighting "Guest Room" follows the Hue Natural Light schedule via the band automation.
