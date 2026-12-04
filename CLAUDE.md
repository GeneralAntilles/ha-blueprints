# ha-blueprints

Blueprints and packages for the live Home Assistant at homeassistant.local.

- Deploy: `./sync.sh` (yamllint, then copy into $HA_CONFIG_PATH, then reload). `./watch.sh` does it on save. Some
  folders (e.g. sleep/) have their own deploy.py. Edit the repo copy, not files under /Volumes/config, when one exists.
- Changes reach the live house. Say what will change in the house before you sync, and get a yes.
- `.env` holds the HA token. Don't read, print, or chmod it.
- Device quirks live in HARDWARE-NOTES.md. Add new ones there, short. Don't keep work logs in this file.
- Renaming an entity: grep the whole repo for the old ID before you sync.
- Bigger features: spec in docs/superpowers/specs, then an independent review (Codex) before deploy.
