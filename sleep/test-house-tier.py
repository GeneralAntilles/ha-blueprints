#!/usr/bin/env python3
"""House tier checks (2026-11-04). Renders the lights_off variable and the
mode condition of mode_house_sleep_wake from sleep/automations.yaml via
/api/template, with the override/waiting inputs passed as variables.
Nothing in the house is read-modified. Usage, from the repo root:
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
LIGHTS_OFF: str = AUTO["variables"]["lights_off"]
MODE_OK: str = next(c["value_template"] for c in AUTO["conditions"]
                    if c.get("alias") == "Only in normal or sleep mode")
GUEST = {"light.hue_color_lamp_2", "light.hue_color_lamp_1_7", "light.hall_lamp"}


def render(tpl: str, variables: dict[str, object]) -> object:
    """Render like HA's native-type variable rendering: the output text is
    parsed as a Python/JSON literal when it is one."""
    raw = rest("POST", "/api/template", {"template": tpl, "variables": variables})
    if not isinstance(raw, str):
        return raw
    try:
        return ast.literal_eval(raw.strip())
    except (ValueError, SyntaxError):
        return raw.strip()


def main() -> int:
    failures: list[str] = []
    home = rest("POST", "/api/template", {"template": "{{ state_attr('light.home','entity_id') | list | tojson }}"})
    home = home if isinstance(home, list) else json.loads(home)

    got = render(LIGHTS_OFF, {"override": False, "waiting": "none"})
    if got != ["light.home"]:
        failures.append(f"override off: {got}")
    got = render(LIGHTS_OFF, {"override": True, "waiting": "Guest Bedroom"})
    if not isinstance(got, list) or GUEST & set(got) or len(got) != len(home) - 3:
        failures.append(f"override + guest awake: {len(got) if isinstance(got, list) else got} of {len(home)}")
    got = render(LIGHTS_OFF, {"override": True, "waiting": "none"})
    if got != ["light.home"]:
        failures.append(f"override, nobody waiting: {got}")

    for mode, want in [("normal", True), ("sleep", True), ("away", False), ("party", False)]:
        got = render(MODE_OK, {"mode": mode})
        if got is not want:
            failures.append(f"mode {mode}: {got}")

    for f in failures:
        print("FAIL", f)
    print("PASS" if not failures else f"{len(failures)} failure(s)")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
