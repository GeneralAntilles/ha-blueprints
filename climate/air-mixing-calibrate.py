#!/usr/bin/env python3
"""Air mixing calibration: how fast the blower moves indoor dew point and CO2.

Read-only against HA history. For the plan in
docs/superpowers/specs/2026-12-07-air-mixing-moisture-not-minutes.md.

Air mixing has only run for real once (a 30-min trial, 2026-11-20); the rest
is shadow mode. So "blower on" here also counts furnace heat calls: the blower
runs with the 6" intake open and the coil stays dry, which is the same air
path as a mixing run. Any window open (binary_sensor.windows) is left out:
open windows move CO2 and dew point by themselves. Heat calls count for CO2 only: while the furnace warms
the house the humidity sensors lag and the computed dew point jumps ~4 °F/h,
so the moisture fit uses real mixing runs alone. Cooling stretches (and 45 min after) are left out: a wet
coil moves dew point by itself. The zone dampers do differ: a heat call opens
only the calling zone's damper (the leaky one lets some air through the other).

1. Moisture: over 30-min windows, the indoor dew-point rate (°F/h) against
   outdoor minus indoor dew point, fitted separately with the blower on and
   off. K = slope(on) - slope(off) is the extra pull toward outdoor air the
   blower adds (both signs of the gap count; drying is the same physics).
   Also the spread of 30-min dew-point changes with the blower off (wander).
2. CO2: over 20-min windows, each room's fall rate (ppm/h) with the blower on
   while the room is above its clear level, and the share of those windows
   under 100 ppm/h (what would trip the "not working" check).
3. Replay: the old rules (30-min cap, 90-min/24 h and 3-starts/8 h budget,
   60-min rest) against the new ones, on the real CO2 and dew points, with
   CO2 during a simulated run pulled down by the fitted blower decay. A model,
   not the jinja: the jinja replay comes with the build.

    python3 climate/air-mixing-calibrate.py               # last 30 days
    python3 climate/air-mixing-calibrate.py --days 20 --cache /tmp/x

Reads HA_TOKEN and HA_IP from ../.env (same as damper-leak.py).
"""
from __future__ import annotations

import argparse
import bisect
import hashlib
import datetime as dt
import json
import statistics as st
import urllib.request
from pathlib import Path

UP, DOWN = "climate.studio_upstairs_thermostat", "climate.downstairs"
HEAT, COMP = "binary_sensor.hvac_heat_call", "binary_sensor.hvac_compressor_running"
IDP, ODP = "sensor.indoor_dew_point", "sensor.outdoor_dewpoint"
INTAKE = "input_boolean.fresh_air_intake_open"
WINDOWS = "binary_sensor.windows"  # group: on = any window open (not all windows have sensors yet)
ROOMS = {  # key: (entity, clear level, demand level)
    "b": ("sensor.bedroom_co2_carbon_dioxide", 900, 1100),
    "l": ("sensor.airgradient_living_room_carbon_dioxide", 1000, 1300),
    "g": ("sensor.guest_bedroom_air_quality_monitor_carbon_dioxide", 1000, 1300),
    "o": ("sensor.office_air_quality_monitor_carbon_dioxide", 1000, 1300),
    # Not the downstairs ecobee: its "CO2" is eCO2 from VOC (dropped 2026-12-07).
}
NAMES = {"b": "Bedroom", "l": "Living Room", "g": "Guest Bedroom", "o": "Office"}
OUTDOOR_CO2 = 420
STEP = 60  # seconds; the automation checks every minute
WET_MIN = 45
Series = list[tuple[float, float]]  # (ts, value)


def load_env() -> dict[str, str]:
    env: dict[str, str] = {}
    for line in (Path(__file__).resolve().parent.parent / ".env").read_text().splitlines():
        if "=" in line and not line.lstrip().startswith("#"):
            k, v = line.split("=", 1)
            env[k.strip()] = v.strip().strip('"').strip("'")
    return env


def fetch(env: dict[str, str], ids: list[str], start: dt.datetime, end: dt.datetime,
          attributes: bool, cache: Path | None) -> dict[str, list[dict]]:
    """History in 5-day chunks (attribute history is slow), keyed by entity."""
    out: dict[str, list[dict]] = {i: [] for i in ids}
    t = start
    while t < end:
        u = min(end, t + dt.timedelta(days=5))
        f = cache / f"{'attr' if attributes else 'min'}-{hashlib.sha1(','.join(ids).encode()).hexdigest()[:8]}-{t:%Y%m%d%H}-{u:%Y%m%d%H}.json" if cache else None
        if f and f.exists() and u < end - dt.timedelta(hours=1):
            data = json.loads(f.read_text())
        else:
            q = (f"http://{env['HA_IP']}:8123/api/history/period/{t:%Y-%m-%dT%H:%M:%SZ}"
                 f"?end_time={u:%Y-%m-%dT%H:%M:%SZ}&filter_entity_id={','.join(ids)}"
                 + ("&significant_changes_only=0" if attributes else "&minimal_response&no_attributes"))
            req = urllib.request.Request(q, headers={"Authorization": f"Bearer {env['HA_TOKEN']}"})
            with urllib.request.urlopen(req, timeout=300) as r:
                data = json.load(r)
            if f:
                f.write_text(json.dumps(data))
        for s in data:
            if s:
                out[s[0]["entity_id"]].extend(s)
        t = u
    return out


def ts(p: dict) -> float:
    return dt.datetime.fromisoformat(p.get("last_updated") or p["last_changed"]).timestamp()


def numeric(pts: list[dict]) -> Series:
    out = []
    for p in pts:
        try:
            out.append((ts(p), float(p["state"])))
        except (ValueError, TypeError):
            out.append((ts(p), float("nan")))
    return sorted(out)


def at(s: Series, t: float, max_age: float = 900) -> float | None:
    """Last value at or before t, if numeric and no older than max_age."""
    i = bisect.bisect_right(s, (t, float("inf"))) - 1
    if i < 0 or s[i][1] != s[i][1] or t - s[i][0] > max_age:
        return None
    return s[i][1]


def intervals(pts: list[dict], is_on) -> list[tuple[float, float]]:
    runs, cur = [], None
    for p in sorted(pts, key=ts):
        on = is_on(p)
        if on and cur is None:
            cur = ts(p)
        elif not on and cur is not None:
            runs.append((cur, ts(p)))
            cur = None
    if cur is not None:
        runs.append((cur, float("inf")))
    return runs


def covered(runs: list[tuple[float, float]], a: float, b: float) -> bool:
    return any(x <= a and b <= y for x, y in runs)


def touches(runs: list[tuple[float, float]], a: float, b: float) -> bool:
    return any(x < b and a < y for x, y in runs)


def fit(xs: list[float], ys: list[float]) -> tuple[float, float, float]:
    """Least squares y = a + k x; returns (a, k, residual sd)."""
    mx, my = st.mean(xs), st.mean(ys)
    sxx = sum((x - mx) ** 2 for x in xs)
    k = sum((x - mx) * (y - my) for x, y in zip(xs, ys)) / sxx if sxx else 0.0
    a = my - k * mx
    res = [y - a - k * x for x, y in zip(xs, ys)]
    return a, k, (st.pstdev(res) if len(res) > 1 else 0.0)


def pct(xs: list[float], q: float) -> float:
    xs = sorted(xs)
    return xs[min(len(xs) - 1, int(q * len(xs)))]


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--days", type=int, default=30)
    ap.add_argument("--cache", type=Path, help="directory to cache history JSON in")
    args = ap.parse_args()
    if args.cache:
        args.cache.mkdir(parents=True, exist_ok=True)
    env = load_env()
    end = dt.datetime.now(dt.timezone.utc).replace(minute=0, second=0, microsecond=0)
    start = end - dt.timedelta(days=args.days)

    num = fetch(env, [IDP, ODP] + [r[0] for r in ROOMS.values()], start, end, False, args.cache)
    bins = fetch(env, [HEAT, COMP, INTAKE, WINDOWS], start, end, False, args.cache)
    clim = fetch(env, [UP, DOWN], start, end, True, args.cache)
    idp, odp = numeric(num[IDP]), numeric(num[ODP])
    co2 = {k: numeric(num[r[0]]) for k, r in ROOMS.items()}

    heat = intervals(bins[HEAT], lambda p: p["state"] == "on")
    comp = intervals(bins[COMP], lambda p: p["state"] == "on")
    intake = intervals(bins[INTAKE], lambda p: p["state"] == "on")
    # Open, unknown or unavailable all count as "maybe open": outdoor air in by another path.
    windows = intervals(bins[WINDOWS], lambda p: p["state"] != "off")
    cool_act = [iv for c in (UP, DOWN) for iv in intervals(clim[c], lambda p: p.get("attributes", {}).get("hvac_action") == "cooling")]
    heat_act = {c: intervals(clim[c], lambda p: p.get("attributes", {}).get("hvac_action") == "heating") for c in (UP, DOWN)}
    fan_on = {c: intervals(clim[c], lambda p: p.get("attributes", {}).get("fan_mode") == "on") for c in (UP, DOWN)}
    both_fans = [(max(a, c), min(b, d)) for a, b in fan_on[UP] for c, d in fan_on[DOWN] if max(a, c) < min(b, d)]
    # Wet coil: any cooling plus 45 min after.
    wet = [(a, b + WET_MIN * 60) for a, b in comp + cool_act]
    heating = heat + [iv for c in (UP, DOWN) for iv in heat_act[c]]
    t0, t1 = start.timestamp(), end.timestamp()

    def state(a: float, b: float, heat_counts: bool = True) -> str | None:
        """Blower state for a whole window, or None if mixed/excluded."""
        if touches(wet, a, b) or not covered(intake, a, b) or touches(windows, a, b):
            return None
        if (heat_counts and covered(heating, a, b)) or covered(both_fans, a, b):
            return "on"
        if not touches(heating, a, b) and not touches(both_fans, a, b) and not touches(fan_on[UP] + fan_on[DOWN], a, b):
            return "off"
        return None

    print(f"History {start:%Y-%m-%d} to {end:%Y-%m-%d} ({args.days} days). Intake open "
          f"{sum(min(b, t1) - max(a, t0) for a, b in intake if b > t0) / (t1 - t0):.0%} of the time.")
    print(f"Windows open (or unknown) {sum(min(b, t1) - max(a, t0) for a, b in windows if b > t0) / (t1 - t0):.0%} "
          "of the time; those stretches are left out of 1 and 2.")
    print(f"Blower-on stretches: heat calls {len([1 for a, b in heating if b > t0])}, "
          f"both fans on (mixing) {len(both_fans)}; cooling stretches {len(comp + cool_act)} (excluded with 45 min after).")

    # ---------------- 1. moisture ----------------
    W = 600
    pts: dict[str, list[tuple[float, float]]] = {"on": [], "off": []}
    t = t0
    while t + W <= t1:
        s = state(t, t + W, heat_counts=False)
        a, b = at(idp, t), at(idp, t + W)
        oa, ob, ia = at(odp, t, 3600), at(odp, t + W, 3600), a
        if s and None not in (a, b, oa, ob):
            pts[s].append(((oa + ob) / 2 - (a + b) / 2, (b - a) * 3600 / W))
        t += W
    print("\n1. Indoor dew point vs outdoor-minus-indoor gap (10-min windows, pooled; mixing runs only)")
    fits = {}
    for s in ("on", "off"):
        if len(pts[s]) >= 5:
            xs, ys = zip(*pts[s])
            fits[s] = fit(list(xs), list(ys))
            a, k, sd = fits[s]
            print(f"   blower {s:3}: n={len(xs):4}  gap {min(xs):+.1f} to {max(xs):+.1f} °F  "
                  f"rate = {a:+.3f} + {k:.3f} × gap °F/h  (residual sd {sd:.2f} °F/h)")
        else:
            print(f"   blower {s:3}: n={len(pts[s])} (too few)")
    wet_on = [x for x, _ in pts["on"] if x > 0]
    if "on" in fits and "off" in fits:
        K = fits["on"][1] - fits["off"][1]
        print(f"   K (blower's extra pull) = {K:.3f} per hour; spec placeholder 0.25. "
              f"Blower-on windows with outdoor wetter: {len(wet_on)}.")
    off_changes = [y * W / 3600 for _, y in pts["off"]]
    if off_changes:
        print(f"   Wander, blower off, 10-min change: sd {st.pstdev(off_changes):.2f} °F, "
              f"p95 |change| {pct([abs(x) for x in off_changes], 0.95):.2f} °F (recording floor 0.2 °F)")

    # ---------------- 2. CO2 ----------------
    W2 = 600
    print("\n2. CO2 fall with the blower on, room above its clear level (10-min windows)")
    lam: dict[str, dict[str, list[float]]] = {k: {"on": [], "off": []} for k in ROOMS}
    for k, (eid, clear, _) in ROOMS.items():
        rates = []
        t = t0
        while t + W2 <= t1:
            s = state(t, t + W2)
            a, b = at(co2[k], t, 600), at(co2[k], t + W2, 600)
            if s and a is not None and b is not None:
                r = (a - b) * 3600 / W2  # positive = falling
                if a > OUTDOOR_CO2 + 100:
                    lam[k][s].append(r / (((a + b) / 2) - OUTDOOR_CO2))
                if s == "on" and a > clear:
                    rates.append(r)
            t += W2 / 2
        if rates:
            low = sum(r < 100 for r in rates) / len(rates)
            print(f"   {NAMES[k]:18} n={len(rates):3}  p10 {pct(rates, .1):+5.0f}  median {st.median(rates):+5.0f}  "
                  f"p90 {pct(rates, .9):+5.0f} ppm/h   under 100 ppm/h: {low:.0%}")
        else:
            print(f"   {NAMES[k]:18} no blower-on windows above {clear} ppm")
    print("   Decay constant (fall ppm/h ÷ excess over outdoor, per hour), median on / off:")
    decay = {}
    for k in ROOMS:
        on, off = lam[k]["on"], lam[k]["off"]
        if len(on) >= 10 and len(off) >= 10:
            decay[k] = max(0.0, st.median(on) - st.median(off))
            print(f"   {NAMES[k]:18} on {st.median(on):.2f}  off {st.median(off):+.2f}  → blower adds {decay[k]:.2f}/h "
                  f"(n {len(on)}/{len(off)})")

    print("   Mixing runs (both fans on), start → end:")
    for a, b in both_fans:
        if b == float("inf") or b < t0:
            continue
        row = "   " + dt.datetime.fromtimestamp(a).strftime("%m-%d %H:%M") + f" {(b - a) / 60:.0f} min:"
        for k in ROOMS:
            x, y = at(co2[k], a, 900), at(co2[k], b, 900)
            if x is not None and y is not None:
                row += f"  {k} {x:.0f}→{y:.0f} ({(x - y) * 3600 / (b - a):+.0f}/h)"
                if x > OUTDOOR_CO2 + 100 and k not in decay and not touches(windows, a, b):
                    decay.setdefault("_trial_" + k, (x - y) * 3600 / (b - a) / ((x + y) / 2 - OUTDOOR_CO2))
        i0, i1, o0 = at(idp, a), at(idp, b), at(odp, a, 3600)
        if None not in (i0, i1, o0):
            row += f"  dew pt in {i0:.1f}→{i1:.1f}, out {o0:.1f}"
        print(row + ("  [window open: not used]" if touches(windows, a, b) else ""))
    trial = {k[7:]: v for k, v in decay.items() if k.startswith("_trial_")}
    decay = {k: v for k, v in decay.items() if not k.startswith("_trial_")}
    for k in ROOMS:
        if k not in decay:
            decay[k] = max(trial.get(k, 0.0), 0.0) or 0.6
            src = "trial" if trial.get(k, 0) > 0 else "header estimate (420 ppm/h at ~1100)"
            print(f"   {NAMES[k]:18} decay {decay[k]:.2f}/h from {src}")

    # ---------------- 3. replay ----------------
    print("\n3. Replay, old rules vs new (model; CO2 during a simulated run pulled down by the blower decay)")
    K = (fits["on"][1] - fits["off"][1]) if "on" in fits and "off" in fits else 0.25
    replay(t0, t1, idp, odp, co2, heating, wet, intake, decay, max(K, 0.0))


def replay(t0, t1, idp, odp, co2, heating, wet, intake, decay, K) -> None:
    def demand_raw(c):
        b = c.get("b")
        others = [v for k, v in c.items() if k != "b" and v is not None]
        return (b is not None and b >= 1100) or (others and max(others) >= 1300)

    def cleared(c):
        b = c.get("b")
        others = [v for k, v in c.items() if k != "b" and v is not None]
        return (b is None or b <= 900) and all(v <= 1000 for v in others)

    def sim(policy: str) -> dict:
        offset = {k: 0.0 for k in ROOMS}  # simulated CO2 removed so far
        hist, run, last_end, dem_since = [], None, -1e18, None
        da = peak = None
        ledger: list[tuple[float, float]] = []
        holds = 0.0
        ends: dict[str, int] = {}
        mins = 0.0
        blocked_moist: dict[str, int] = {}
        t = t0
        while t < t1:
            raw = {k: at(co2[k], t, 900) for k in ROOMS}
            c = {k: (v - offset[k] if v is not None else None) for k, v in raw.items()}
            dem = demand_raw(c)
            dem_since = (dem_since or t) if dem else None
            demand = dem_since is not None and t - dem_since >= 900
            calling = any(a <= t < b for a, b in heating) or any(a <= t < b for a, b in wet)
            i, o = at(idp, t, 900), at(odp, t, 3600)
            closed = not any(a <= t < b for a, b in intake)
            case = 1 if closed else (2 if (i is not None and o is not None and o <= i - 0.5) else 3)
            day = sum(r for e, r in ledger if e > t - 86400)
            if run is None:
                ok_moist = True
                why_block = None
                if policy == "new" and case == 3:
                    pred = K * max(0.0, (o - i + 0.5)) if None not in (i, o) else None
                    why_block = ("dew pt unknown" if pred is None else "preview over 56" if i + pred >= 56
                                 else "ration used" if day >= 2.0 else None)
                    ok_moist = why_block is None
                elif policy == "old":
                    ok_moist = not (i is None or (i >= 56 and (o is None or o > i)))
                    why_block = None if ok_moist else "humid"
                if policy == "old":
                    h = [x for x in hist if x[0] > t - 86400]
                    budget_ok = sum(x[1] for x in h) / 60 <= 80 and sum(x[0] > t - 28800 for x in h) < 3
                    rest = 60
                else:
                    budget_ok = t >= holds
                    rest = 10
                if demand and not calling and t - last_end >= rest * 60 and budget_ok:
                    if ok_moist:
                        run = {"s": t, "cap": 30 if policy == "old" else None,
                               "base": {k: (v, t) for k, v in c.items() if v is not None}}
                        if policy == "old":
                            left = 90 - sum(x[1] for x in hist if x[0] > t - 86400) / 60
                            run["cap"] = min(30, left)
                        da = peak = i if case == 3 else None
                    else:
                        blocked_moist[why_block] = blocked_moist.get(why_block, 0) + 1
            else:
                why = None
                if calling:
                    why = "call"
                elif cleared(c):
                    why = "cleared"
                elif policy == "old":
                    if t - run["s"] >= run["cap"] * 60:
                        why = "maxrun"
                    elif i is None or (i >= 56 and (o is None or o > i)):
                        why = "humid"
                else:
                    if case == 3:
                        if i is None or o is None:
                            why = "humid"
                        else:
                            if da is None:
                                da = peak = i
                            da, peak = min(da, i), max(peak, i)
                            if i >= 56 or i - da >= 1.0 or day + (peak - da) >= 2.0:
                                why = "humid"
                    elif da is not None:
                        if peak - da >= 0.2:
                            ledger.append((t, peak - da))
                        da = peak = None
                    if not why:
                        for k, v in c.items():
                            clear = ROOMS[k][1]
                            if v is None or v <= clear:
                                run["base"].pop(k, None)
                                continue
                            bv, bt = run["base"].setdefault(k, (v, t))
                            if t - bt >= 1200:
                                if 3600 * (bv - v) / (t - bt) < 100:
                                    why = "not_working"
                                    holds = t + 3 * 3600
                                    break
                                run["base"][k] = (v, t)
                if why:
                    if policy == "new" and da is not None and peak - da >= 0.2:
                        ledger.append((t, peak - da))
                    da = peak = None
                    hist.append((run["s"], t - run["s"]))
                    mins += (t - run["s"]) / 60
                    ends[why] = ends.get(why, 0) + 1
                    last_end, run = t, None
            # Blower pulls simulated CO2 toward outdoor while a run is on.
            if run is not None:
                for k, v in c.items():
                    if v is not None:
                        offset[k] += decay.get(k, 0.0) * (v - OUTDOOR_CO2) * STEP / 3600
            else:
                for k in offset:  # house re-converges with the real readings after a run
                    offset[k] *= 0.5 ** (STEP / 3600)
            t += STEP
        days = (t1 - t0) / 86400
        return {"runs": len(hist), "min_per_day": mins / days, "ends": ends, "blocked_moist": blocked_moist}

    for policy in ("old", "new"):
        r = sim(policy)
        print(f"   {policy}: {r['runs']} runs, {r['min_per_day']:.0f} min/day; ends {r['ends']}; "
              f"minutes with demand but moisture-blocked: {r['blocked_moist']}")


if __name__ == "__main__":
    main()
