#!/usr/bin/env python3
"""Copy each Hue bulb's Hue room onto its Home Assistant device area.

The Hue app is the place bulbs are organised; HA only copies the Hue room
into the device area once, when the bulb is first added. This puts every
Hue room member's device into the area its Hue room group (light.<room>)
lives in, so area-based room tiles (script.room_light_toggle) follow moves
made in the Hue app.

Dry run by default; pass --apply to write. Entity-level area overrides on a
member are cleared so the device area is the one that counts. Hue zones are
ignored (a bulb sits in many zones but one room). HA can't change areas from
an automation without a custom integration, so this runs from here; the
Home dashboard Health tab (sensor.hue_area_mismatches) shows when it's due.

After renaming Hue light entity IDs, reload the Hue integration before
running this: a Hue group's entity_id attribute keeps the old IDs until it
is rebuilt, and an old ID that now names a different bulb sends that bulb
to the wrong area (seen 2026-11-23).

    python3 maintenance/sync-hue-areas.py [--apply]
"""
from __future__ import annotations

import argparse
import asyncio
import pathlib
import sys
from typing import Any

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1] / "controller-guide" / "guide"))
from ha_api import HAClient, load_env  # noqa: E402


async def main(apply: bool) -> int:
    async with HAClient(load_env()) as ha:
        states: list[dict[str, Any]] = await ha.ws("get_states")
        entities = {e["entity_id"]: e for e in await ha.ws("config/entity_registry/list")}
        devices = {d["id"]: d for d in await ha.ws("config/device_registry/list")}

        def area_of(entity_id: str) -> str | None:
            ent = entities.get(entity_id)
            if ent is None:
                return None
            if ent.get("area_id"):
                return ent["area_id"]
            dev = devices.get(ent.get("device_id") or "")
            return dev.get("area_id") if dev else None

        changes = 0
        for s in states:
            attrs = s["attributes"]
            if not (attrs.get("is_hue_group") and attrs.get("hue_type") == "room"):
                continue
            room_area = area_of(s["entity_id"])
            if room_area is None:
                print(f"skip {s['entity_id']}: the Hue room group itself has no HA area")
                continue
            for member in sorted(attrs.get("entity_id") or []):
                ent = entities.get(member)
                if ent is None or not ent.get("device_id"):
                    continue
                current = area_of(member)
                if current == room_area:
                    continue
                changes += 1
                print(f"{member} ({attrs.get('friendly_name')} room): {current} -> {room_area}")
                if apply:
                    if ent.get("area_id"):
                        await ha.ws("config/entity_registry/update", entity_id=member, area_id=None)
                    await ha.ws("config/device_registry/update", device_id=ent["device_id"], area_id=room_area)
        print(f"{changes} change(s){'' if apply else ' (dry run; --apply to write)'}")
        return 0


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--apply", action="store_true", help="write the changes")
    sys.exit(asyncio.run(main(parser.parse_args().apply)))
