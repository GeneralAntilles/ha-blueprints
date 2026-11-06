#!/usr/bin/env python3
"""House tier checks (2026-11-04). Renders the branch conditions and the
lights_off variable of mode_house_sleep_wake from sleep/automations.yaml via
/api/template, with every input passed as a variable. Nothing in the house
is changed. Usage, from the repo root:
    uv run --with pyyaml --with websockets sleep/test-house-tier.py"""
from __future__ import annotations

import ast
import json
import pathlib
import sys

import yaml

HERE = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from deploy import rest  # noqa: E402

AUTO = next(a for a in yaml.safe_load((HERE / "automations.yaml").read_text())
            if a["id"] == "mode_house_sleep_wake")
BRANCHES = {o["alias"]: o for o in AUTO["actions"][1]["choose"]}
COND = {name: b["conditions"][0]["value_template"] for name, b in BRANCHES.items()}
LIGHTS_OFF: str = BRANCHES["Sleep"]["sequence"][0]["variables"]["lights_off"]
GUEST = {"light.guest_floor_wall", "light.guest_floor_window", "light.guest_lamp"}


def render(tpl: str, variables: dict[str, object]) -> object:
    """Parse the output as a literal, like HA's native-type rendering."""
    raw = rest("POST", "/api/template", {"template": tpl, "variables": variables})
    if not isinstance(raw, str):
        return raw
    try:
        return ast.literal_eval(raw.strip())
    except (ValueError, SyntaxError):
        return raw.strip()


def branch(asleep_now: str, trig: str, mode: str, applied: bool = False) -> str | None:
    """First branch whose condition holds, as HA's choose would pick it.
    The Back branch reads the master flag live; MATRIX cases with trig
    'back' therefore depend on it being off during the test."""
    v = {"asleep_now": asleep_now, "trig": trig, "mode": mode, "applied": applied}
    for name in BRANCHES:
        if render(COND[name], v) is True:
            return name
    return None


# (asleep_now, trig, mode) -> branch
# (asleep_now, trig, mode, applied) -> branch
MATRIX: list[tuple[tuple[str, str, str, bool], str | None]] = [
    (("on", "sleep", "normal", False), "Sleep"),
    (("on", "sleep", "normal", True), None),          # restart: unavailable -> on, tier already in effect
    (("on", "sleep", "away", False), None),           # Away owns the house
    (("on", "sleep", "party", False), None),
    (("off", "sleep", "normal", False), "Wake"),      # stale queued sleep run converges to wake (clears override only)
    (("unavailable", "sleep", "normal", False), None),
    (("on", "party_over", "normal", False), "Sleep"), # party ended, all in bed
    (("on", "party_over", "normal", True), "Sleep"),  # party over re-applies
    (("off", "back", "normal", False), None),         # master flag off: nothing to do
    (("off", "wake", "normal", True), "Wake"),
    (("off", "wake", "away", True), "Wake"),          # wake is never dropped
    (("on", "wake", "sleep", True), None),            # stale queued wake run
    (("unavailable", "wake", "sleep", True), None),
    (("on", "manual", "sleep", True), "Sleep"),       # repeat press re-applies
    (("off", "manual", "sleep", True), "Wake"),
]


def main() -> int:
    failures: list[str] = []
    for inputs, want in MATRIX:
        got = branch(*inputs)
        if got != want:
            failures.append(f"{inputs}: {got!r}, want {want!r}")

    home = rest("POST", "/api/template",
                {"template": "{{ state_attr('light.home','entity_id') | list | tojson }}"})
    home = home if isinstance(home, list) else json.loads(home)
    got = render(LIGHTS_OFF, {"override": False, "waiting": "none"})
    if got != ["light.home"]:
        failures.append(f"lights: override off: {got}")
    got = render(LIGHTS_OFF, {"override": True, "waiting": "Guest Bedroom"})
    if not isinstance(got, list) or GUEST & set(got) or len(got) != len(home) - 3:
        failures.append(f"lights: override + guest awake: {got if not isinstance(got, list) else len(got)}")
    got = render(LIGHTS_OFF, {"override": True, "waiting": "none"})
    if got != ["light.home"]:
        failures.append(f"lights: override, nobody waiting: {got}")

    for f in failures:
        print("FAIL", f)
    print(f"PASS ({len(MATRIX)} branch cases + 3 light cases)" if not failures
          else f"{len(failures)} failure(s)")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
