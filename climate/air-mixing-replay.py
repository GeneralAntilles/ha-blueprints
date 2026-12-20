#!/usr/bin/env python3
"""Air mixing history replay: drive decide() in climate/air_mixing.jinja minute
by minute over recorded history, writing the run record the way the
climate_air_mixing automation does (start, running updates, stop, idle).

Inputs come from HA history: CO2 per room, indoor/outdoor dew point, intake
toggle, compressor and heat calls, ecobee hvac_action. History has almost no
blower time, so during a simulated run the replay pulls each room's CO2
toward outdoor at the measured blower decay and moves indoor dew point toward
outdoor at K_TRUE; both relax back to the recorded values after the run
(1-h half-life). Live mode (not shadow), no manual fan changes, no restarts.

Renders the jinja locally with HA's filters stubbed in, then renders a sample
of the same minutes through HA's /api/template (read-only) and checks the two
agree, so the local stand-in can't hide an HA difference.

    python3 climate/air-mixing-replay.py                 # last 30 days
    python3 climate/air-mixing-replay.py --days 14 --cache /tmp/x --k-true 0.2
    python3 climate/air-mixing-replay.py --old /path/to/old/air_mixing.jinja   # compare

The pre-rework rules (2026-11-19) are the first committed air_mixing.jinja:
    git show $(git log --diff-filter=A --format=%h -- climate/air_mixing.jinja):climate/air_mixing.jinja > /tmp/old.jinja

Reads HA_TOKEN and HA_IP from ../.env (same as damper-leak.py).
"""
from __future__ import annotations

import argparse
import datetime as dt
import importlib.util
import json
import math
import random
import urllib.request
from pathlib import Path

import jinja2

HERE = Path(__file__).resolve().parent
_spec = importlib.util.spec_from_file_location("cal", HERE / "air-mixing-calibrate.py")
cal = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(cal)

DECAY = {"b": 0.31, "g": 0.35, "l": 0.0, "o": 0.0}  # blower-added decay /h, calibrate 2026-12-15
OUTDOOR = 420


def is_number(v) -> bool:
    try:
        f = float(v)
    except (TypeError, ValueError):
        return False
    return not (math.isnan(f) or math.isinf(f))


def env_jinja() -> jinja2.Environment:
    e = jinja2.Environment(extensions=["jinja2.ext.loopcontrols"])
    e.filters["to_json"] = lambda v: json.dumps(v, separators=(",", ":"), ensure_ascii=False)
    e.filters["from_json"] = json.loads
    e.tests["is_number"] = is_number
    return e


def compact(o) -> str:
    return json.dumps(o, separators=(",", ":"), ensure_ascii=False)


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--days", type=int, default=30)
    ap.add_argument("--cache", type=Path)
    ap.add_argument("--k-true", type=float, default=0.13, help="dew-point pull the simulated blower applies")
    ap.add_argument("--old", type=Path, help="a pre-2026-12-15 air_mixing.jinja (e.g. from git) to replay alongside")
    ap.add_argument("--ha-sample", type=int, default=40, help="minutes to cross-check in HA (0 = skip)")
    args = ap.parse_args()
    if args.cache:
        args.cache.mkdir(parents=True, exist_ok=True)
    env = cal.load_env()
    end = dt.datetime.now(dt.timezone.utc).replace(minute=0, second=0, microsecond=0)
    start = end - dt.timedelta(days=args.days)

    rooms = {k: v[0] for k, v in cal.ROOMS.items()}
    num = cal.fetch(env, [cal.IDP, cal.ODP] + list(rooms.values()), start, end, False, args.cache)
    bins = cal.fetch(env, [cal.HEAT, cal.COMP, cal.INTAKE], start, end, False, args.cache)
    clim = cal.fetch(env, [cal.UP, cal.DOWN], start, end, True, args.cache)
    idp_s, odp_s = cal.numeric(num[cal.IDP]), cal.numeric(num[cal.ODP])
    co2 = {k: cal.numeric(num[e]) for k, e in rooms.items()}
    heat = cal.intervals(bins[cal.HEAT], lambda p: p["state"] == "on")
    comp = cal.intervals(bins[cal.COMP], lambda p: p["state"] == "on")
    intake = cal.intervals(bins[cal.INTAKE], lambda p: p["state"] == "on")
    act = {c: {a: cal.intervals(clim[c], lambda p, a=a: p.get("attributes", {}).get("hvac_action") == a)
               for a in ("cooling", "heating")} for c in (cal.UP, cal.DOWN)}

    def inside(ivs, t):
        return any(a <= t < b for a, b in ivs)

    def last_end(ivs, t):
        ends = [b for a, b in ivs if b <= t]
        return max(ends) if ends else 0

    def sample_ts(s, t):
        i = cal.bisect.bisect_right(s, (t, float("inf"))) - 1
        return s[i][0] if i >= 0 else 0

    src = (HERE / "air_mixing.jinja").read_text()
    tpl = env_jinja().from_string(src + "{{ decide(i) }}")
    old_tpl = args.old and env_jinja().from_string(args.old.read_text() + "{{ decide(i.run, i.now, False, 0, i.demand, i.bed, i.rmax, "
                                      "i.comp_state, i.comp_changed_ts, i.heat_state, i.actions, i.fan_modes, i.idp, i.odp) }}")
    samples = []

    def sim(policy: str) -> dict:
        run: dict = {}
        off = {k: 0.0 for k in rooms}
        dp_off = 0.0
        demand_since = None
        t, t1 = start.timestamp(), end.timestamp()
        stats = {"runs": 0, "minutes": 0.0, "ends": {}, "blocked": {}, "longest": 0, "max_len": 0,
                 "holds": 0, "ration_max": 0.0, "case_at_start": {1: 0, 2: 0, 3: 0}}
        cur_start = None
        while t < t1:
            # HA history only records changes: a value holds until the next one.
            raw = {k: cal.at(co2[k], t, 86400) for k in rooms}
            sim_co2 = {k: (v - off[k] if v is not None else None) for k, v in raw.items()}
            b = sim_co2["b"]
            others = [v for k, v in sim_co2.items() if k != "b" and v is not None]
            dem_raw = (b is not None and b >= 1100) or (others and max(others) >= 1300)
            demand_since = (demand_since or t) if dem_raw else None
            idp = cal.at(idp_s, t, 86400)
            odp = cal.at(odp_s, t, 86400)
            idp_sim = idp - dp_off if idp is not None else None
            live_run = run.get("s") is not None and not run.get("x")
            i = {
                "run": run, "now": int(t), "shadow": False, "trial_ts": 0,
                "demand": bool(demand_since is not None and t - demand_since >= 900),
                # Staleness can't be judged from change-only history: report "now".
                "rooms": {k: [round(v) if v is not None else "unavailable", int(t)] for k, v in sim_co2.items()},
                "comp_state": "on" if inside(comp, t) else "off",
                "comp_changed_ts": last_end(comp, t),
                "heat_state": "on" if inside(heat, t) else "off",
                "actions": [("cooling" if inside(act[c]["cooling"], t) else "heating" if inside(act[c]["heating"], t) else "idle")
                            for c in (cal.UP, cal.DOWN)],
                "fan_modes": ["on", "on"] if live_run else ["auto", "auto"],
                "idp": round(idp_sim, 1) if idp_sim is not None else "unknown",
                "odp": round(odp, 1) if odp is not None else "unknown",
                "idp_ts": sample_ts(idp_s, t),
                "odp_ts": sample_ts(odp_s, t),
                "intake": "on" if inside(intake, t) else "off",
            }
            if policy == "new":
                d = json.loads(tpl.render(i=i))
                if (len(samples) < 5000 and random.random() < 0.02) or d["start"] or d["end"]:
                    samples.append((i, d))
            else:
                i["bed"] = round(b) if b is not None else "unavailable"
                i["rmax"] = max(others) if others else "unknown"
                d = json.loads(old_tpl.render(i=i))
            if not d["active"] and d["start"]:
                if policy == "new":
                    run = d["rec_start"]
                else:
                    run = {"s": int(t), "o": ["u", "d"], "sh": 0, "t": 0, "m": int(d["allow_min"]), "h": d["hist"][-9:]}
                    for key, lim in (("w", t), ("c", t - 2700)):
                        if key in i["run"] and i["run"][key] > lim:
                            run[key] = i["run"][key]
                cur_start = t
                stats["runs"] += 1
                if policy == "new":
                    stats["case_at_start"][d["case"]] += 1
            elif not d["active"] and d["want"] and not d["start"] and d["decided"] >= 0:
                g = d["gates"][d["decided"]]
                k = g["k"] if g["k"] != "moisture" else "moisture: " + g["reason"].split(" (")[0].split(":")[0]
                stats["blocked"][k] = stats["blocked"].get(k, 0) + 1
            elif policy == "new" and d["run_changed"]:
                run = d["rec_run"]
            elif d["end"]:
                why = run.get("y") if d["why_end"] == "stopping" else d["why_end"]
                if policy == "new":
                    if "x" not in run:
                        run = d["rec_stop"]
                        stats["max_len"] = max(stats["max_len"], len(compact(run)))
                    run = dict(d["idle"], e=int(t))
                    if why == "humid":
                        why = "humid: " + next(g["reason"] for g in d["gates"] if g["k"] == "moisture").split(" (")[0].split(":")[0]
                else:
                    run = {"e": int(t), "h": (d["hist"] + [[run["s"], int(t) - run["s"]]])[-9:]}
                stats["ends"][why] = stats["ends"].get(why, 0) + 1
                stats["holds"] += why in ("not_working", "no_sensor")
                mins = (t - cur_start) / 60
                stats["minutes"] += mins
                stats["longest"] = max(stats["longest"], mins)
            stats["max_len"] = max(stats["max_len"], len(compact(run)))
            if "lg" in run:
                stats["ration_max"] = max(stats["ration_max"], run["lg"][0] / 10)
            # simulated physics for the next minute
            if run.get("s") is not None and "x" not in run:
                for k, v in sim_co2.items():
                    if v is not None:
                        off[k] += DECAY[k] * (v - OUTDOOR) / 60
                if idp_sim is not None and odp is not None and inside(intake, t):
                    dp_off -= args.k_true * (odp - idp_sim) / 60
            else:
                for k in off:
                    off[k] *= 0.5 ** (1 / 60)
                dp_off *= 0.5 ** (1 / 60)
            t += 60
        return stats

    days = args.days
    print(f"Replay {start:%Y-%m-%d} to {end:%Y-%m-%d}, K_true {args.k_true}")
    for policy in (("old", "new") if args.old else ("new",)):
        st_ = sim(policy)
        print(f" {policy}: runs {st_['runs']} ({st_['runs'] / days:.1f}/day), {st_['minutes'] / days:.0f} min/day, "
              f"longest {st_['longest']:.0f} min")
        print(f"   ends: {st_['ends']}")
        if policy == "new":
            print(f"   start case: intake closed {st_['case_at_start'][1]}, outdoor drier {st_['case_at_start'][2]}, "
                  f"metered {st_['case_at_start'][3]}")
        print(f"   demand minutes not started, by first blocking check: {st_['blocked']}")
        print(f"   3-h holds {st_['holds']}; highest wet-air ration {st_['ration_max']:.1f} °F; "
              f"longest record {st_['max_len']} chars (limit 255)")

    if args.ha_sample:
        pick = random.Random(7).sample(samples, min(args.ha_sample, len(samples)))
        body = src + "{% set out = namespace(l=[]) %}{% for i in " + compact([p[0] for p in pick]).replace("null", "none") + " %}{% set out.l = out.l + [decide(i) | from_json] %}{% endfor %}{{ out.l | to_json }}"
        req = urllib.request.Request(f"http://{env['HA_IP']}:8123/api/template", method="POST",
                                     data=json.dumps({"template": body}).encode(),
                                     headers={"Authorization": f"Bearer {env['HA_TOKEN']}", "Content-Type": "application/json"})
        with urllib.request.urlopen(req, timeout=300) as r:
            ha = json.loads(r.read().decode())
        keys = ["start", "end", "why_end", "case", "rec_start", "rec_run", "rec_stop", "idle", "run_changed", "decided", "state"]
        bad = [(p[0]["now"], k, p[1][k], h[k]) for p, h in zip(pick, ha) for k in keys if compact(p[1][k]) != compact(h[k])]
        print(f"  HA cross-check: {len(pick)} minutes, {len(bad)} differences")
        for x in bad[:8]:
            print("   ", x)


if __name__ == "__main__":
    main()
