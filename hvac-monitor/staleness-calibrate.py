#!/usr/bin/env python3
"""Calibrate the sensor staleness watchdog: one "Stale <tier>" label per sensor.

For every enabled, non-diagnostic numeric sensor from a physical integration
(derived helpers like template/statistics/group are skipped - their sources
are checked instead), this pulls N days of recorder history, takes the
longest gap between real value changes, and picks the smallest tier that is
at least MARGIN x that gap (the max, not a percentile: a solar sensor sits at
0 all night, and those few long gaps are exactly what must not false-alarm):
30m, 2h, 6h, 24h or 72h.

A sensor gets NO label, and so is not watched, when silence cannot be told
from normal behaviour:
  - fewer than 20 real changes in the window (Z-Wave "Basic" values, parked
    or dead devices: nothing to calibrate from, and a fixed default tier just
    alarms that long after every restart);
  - its longest gap x MARGIN does not fit the 72h tier (a plug that only
    reports power while in use);
  - battery levels (they move every few days at best; battery-warning.yaml
    and the Health tab's unavailable list cover them).
Devices labelled "Awaiting setup" are skipped as well.

sensor.stale_sensors (template) then flags a labelled sensor whose
last_reported is older than its tier. Push integrations (Z-Wave, HomeKit,
Bluetooth) only write state when the value changes, so for them last_reported
is the last change and the tier has to cover the longest flat stretch - hence
30 days of history and the margin. Gaps are measured between real changes:
unavailable/unknown rows and the same value re-written after a restart do not
split a gap, but an outage of more than 10 minutes is left out rather than
counted as a flat stretch. Limits: a restart resets last_reported (a quiet sensor is
re-flagged one tier later), and integrations that keep re-writing a cached
value hide silence - the Health tab's unavailable list covers those.

Changing an entity's label makes HA re-write its state, which resets
last_reported like a restart does: a sensor that is already silent drops off
the list after --apply and comes back one tier later.

Dry run by default (prints the plan); --apply creates the labels if needed
and rewrites only the managed "Stale ..." labels on each entity, keeping any
other labels. Re-run monthly or after adding devices.

    python3 hvac-monitor/staleness-calibrate.py            # dry run, 30 days
    python3 hvac-monitor/staleness-calibrate.py --apply
"""
from __future__ import annotations

import argparse
import asyncio
import collections
import datetime as dt
import json
import urllib.request
from pathlib import Path

import websockets

TIERS: list[tuple[str, str, int]] = [  # label name, label id, seconds
    ("Stale 30m", "stale_30m", 1800),
    ("Stale 2h", "stale_2h", 7200),
    ("Stale 6h", "stale_6h", 21600),
    ("Stale 24h", "stale_24h", 86400),
    ("Stale 72h", "stale_72h", 259200),
]
MANAGED = {lid for _, lid, _ in TIERS}
DERIVED_PLATFORMS = {
    "template", "group", "statistics", "min_max", "derivative", "integration",
    "utility_meter", "filter", "threshold", "trend", "history_stats", "sun",
    "time_date", "uptime", "battery_notes", "powercalc", "energy", "compensation",
    "command_line", "season", "workday", "moon", "scrape",
    # personal devices / vehicles / consumables: legitimately silent for days
    "mobile_app", "ipp", "teslemetry", "ibeacon",
}
MIN_CHANGES = 20
MARGIN = 2.0
OUTAGE = 600  # seconds unavailable before it counts as an outage, not a restart blip
BATCH = 25


def load_env() -> dict[str, str]:
    env: dict[str, str] = {}
    for line in (Path(__file__).resolve().parent.parent / ".env").read_text().splitlines():
        if "=" in line and not line.lstrip().startswith("#"):
            k, v = line.split("=", 1)
            env[k.strip()] = v.strip().strip('"').strip("'")
    return env


class WS:
    def __init__(self, ws: websockets.WebSocketClientProtocol) -> None:
        self.ws, self.n = ws, 0

    async def call(self, msg: dict) -> object:
        self.n += 1
        await self.ws.send(json.dumps({"id": self.n, **msg}))
        while True:
            r = json.loads(await self.ws.recv())
            if r.get("id") == self.n:
                if not r.get("success", True):
                    raise RuntimeError(r.get("error"))
                return r.get("result")


def is_number(s: str | None) -> bool:
    try:
        float(s)  # type: ignore[arg-type]
        return True
    except (TypeError, ValueError):  # history rows can carry a null state
        return False


def segments(series: list[dict]) -> list[list[float]]:
    """Times of real value changes, split into runs of continuous availability.

    unavailable/unknown rows and the same value re-written after a restart or
    reload are not changes, so they do not cut a flat stretch in two. An
    outage longer than OUTAGE does end the run: time spent unavailable is not
    a flat-but-alive gap and must not stretch the tier (or one outage in the
    window would leave the sensor unwatched). The first row is the
    window-start state: a baseline for comparison, not a change.
    """
    runs: list[list[float]] = [[]]
    last: str | None = None
    down_since: float | None = None
    for i, p in enumerate(series):
        t = dt.datetime.fromisoformat(p["last_changed"]).timestamp()
        if not is_number(p["state"]):
            if down_since is None:
                down_since = t
            continue
        if down_since is not None and t - down_since > OUTAGE:
            runs.append([t])  # recovery starts a new run
            last = p["state"]
        elif p["state"] != last:
            last = p["state"]
            if i:
                runs[-1].append(t)
        down_since = None
    return runs


def change_times(env: dict[str, str], ids: list[str], start: dt.datetime,
                 end: dt.datetime) -> dict[str, list[list[float]]]:
    q = (f"http://{env['HA_IP']}:8123/api/history/period/{start:%Y-%m-%dT%H:%M:%SZ}"
         f"?end_time={end:%Y-%m-%dT%H:%M:%SZ}&filter_entity_id={','.join(ids)}"
         "&minimal_response&no_attributes")
    req = urllib.request.Request(q, headers={"Authorization": f"Bearer {env['HA_TOKEN']}"})
    with urllib.request.urlopen(req, timeout=600) as r:
        data = json.load(r)
    return {series[0]["entity_id"]: segments(series) for series in data}


def tier_for(runs: list[list[float]], margin: float = MARGIN) -> tuple[str | None, float | None]:
    """Tier label id, or None when the sensor cannot be watched (see module doc)."""
    gaps = [b - a for run in runs for a, b in zip(run, run[1:])]
    if sum(len(run) for run in runs) < MIN_CHANGES or not gaps:
        return None, None
    longest = max(gaps)
    for _, lid, sec in TIERS:
        if sec >= margin * longest:
            return lid, longest
    return None, longest


async def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--days", type=int, default=30)
    ap.add_argument("--margin", type=float, default=MARGIN)
    ap.add_argument("--apply", action="store_true")
    args = ap.parse_args()
    env = load_env()
    end = dt.datetime.now(dt.timezone.utc)
    start = end - dt.timedelta(days=args.days)

    async with websockets.connect(f"ws://{env['HA_IP']}:8123/api/websocket", max_size=None) as raw:
        await raw.recv()
        await raw.send(json.dumps({"type": "auth", "access_token": env["HA_TOKEN"]}))
        await raw.recv()
        ws = WS(raw)
        entities = await ws.call({"type": "config/entity_registry/list"})
        devices = await ws.call({"type": "config/device_registry/list"})
        labels = await ws.call({"type": "config/label_registry/list"})
        states = {s["entity_id"]: s for s in await ws.call({"type": "get_states"})}

        awaiting = {lab["label_id"] for lab in labels if lab["name"].lower() == "awaiting setup"}
        parked_devices = {d["id"] for d in devices if awaiting & set(d.get("labels", []))}
        candidates = [
            e for e in entities
            if e["entity_id"].startswith("sensor.")
            and not e.get("disabled_by")
            and e.get("entity_category") is None
            and e.get("platform") not in DERIVED_PLATFORMS
            and e.get("device_id") not in parked_devices
            and e["entity_id"] in states
            and is_number(states[e["entity_id"]]["state"])
            and states[e["entity_id"]]["attributes"].get("device_class") != "battery"
        ]
        ids = [e["entity_id"] for e in candidates]
        times: dict[str, list[list[float]]] = {}
        for i in range(0, len(ids), BATCH):
            # In a thread: 30 days of history takes minutes, and a blocked event
            # loop stops answering websocket pings, so HA drops the connection.
            times.update(await asyncio.to_thread(change_times, env, ids[i:i + BATCH], start, end))

        plan: dict[str, str] = {}
        by_tier: collections.Counter[str] = collections.Counter()
        by_platform: dict[str, collections.Counter[str]] = collections.defaultdict(collections.Counter)
        changes: list[tuple[str, str, str]] = []
        unwatched: list[tuple[str, str]] = []
        for e in candidates:
            eid = e["entity_id"]
            lid, longest = tier_for(times.get(eid, []), args.margin)
            if lid is None:  # not in plan: any managed label is cleared below
                unwatched.append((eid, "too few changes" if longest is None
                                  else f"longest gap {longest / 3600:.0f} h"))
                by_platform[e["platform"]]["stale_none"] += 1
                continue
            plan[eid] = lid
            by_tier[lid] += 1
            by_platform[e["platform"]][lid] += 1
            current = sorted(set(e.get("labels", [])) & MANAGED)
            if current != [lid]:
                changes.append((eid, ",".join(current) or "-", lid))

        print(f"{len(candidates)} sensors considered ({args.days} days of history, "
              f"margin {args.margin:g}x)")
        for name, lid, _ in TIERS:
            print(f"  {name:10} {by_tier[lid]:4}")
        print(f"  {'unwatched':10} {len(unwatched):4}")
        for eid, why in unwatched:
            print(f"    {eid:60} {why}")
        print("by integration:")
        for plat, c in sorted(by_platform.items()):
            print(f"  {plat:22} " + "  ".join(f"{lid[6:]}:{n}" for lid, n in sorted(c.items())))
        dropped_n = sum(1 for e in entities
                        if e["entity_id"] not in plan and MANAGED & set(e.get("labels", [])))
        print(f"{len(changes)} label changes, {dropped_n} out-of-scope labels to clear")
        for eid, old, new in changes:
            print(f"  {eid:60} {old:>10} -> {new}")

        if not args.apply:
            print("\ndry run - re-run with --apply to write labels")
            return
        have = {lab["label_id"] for lab in labels}
        for name, lid, _ in TIERS:
            if lid not in have:
                await ws.call({"type": "config/label_registry/create", "name": name,
                               "icon": "mdi:clock-alert-outline"})
        reg = {e["entity_id"]: e for e in candidates}
        for eid, _, lid in changes:
            keep = [x for x in reg[eid].get("labels", []) if x not in MANAGED]
            await ws.call({"type": "config/entity_registry/update", "entity_id": eid,
                           "labels": keep + [lid]})
        # Entities that were calibrated before but are no longer candidates
        # (device now "Awaiting setup", disabled, excluded platform...) lose
        # their managed label so the watchdog stops checking them.
        dropped = [e for e in entities
                   if e["entity_id"] not in plan and MANAGED & set(e.get("labels", []))]
        for e in dropped:
            await ws.call({"type": "config/entity_registry/update", "entity_id": e["entity_id"],
                           "labels": [x for x in e.get("labels", []) if x not in MANAGED]})
        print(f"applied {len(changes)} label changes, cleared {len(dropped)} out-of-scope")


if __name__ == "__main__":
    asyncio.run(main())
