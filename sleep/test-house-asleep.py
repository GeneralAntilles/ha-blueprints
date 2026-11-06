#!/usr/bin/env python3
"""House Asleep truth table (2026-11-04). Renders sleep/house_asleep.jinja in
Home Assistant via /api/template with every input passed as a variable, so
nothing in the house is read or changed. Usage, from the repo root:
    uv run --with pyyaml --with websockets sleep/test-house-asleep.py"""
from __future__ import annotations

import json
import pathlib
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
from deploy import rest  # noqa: E402

COMMON = (pathlib.Path(__file__).resolve().parent / "house_asleep.jinja").read_text()
PROBE = "{{ {'state': asleep, 'waiting': waiting_text} | tojson }}"

# master_asleep, residents_home, guest_staying, guest_asleep, override -> state, waiting
CASES: list[tuple[tuple[bool, bool, bool, bool, bool], tuple[bool, str], str]] = [
    ((False, True, False, False, False), (False, "Master Bedroom"), "evening, nobody asleep"),
    ((True, True, False, False, False), (True, "none"), "master asleep, no guest"),
    ((True, True, True, False, False), (False, "Guest Bedroom"), "guest still up"),
    ((True, True, True, False, True), (True, "Guest Bedroom"), "sleep house anyway"),
    ((True, True, True, True, False), (True, "none"), "everyone asleep"),
    ((True, False, False, False, False), (True, "none"), "tracker drop at 3am"),
    ((False, False, True, True, False), (True, "none"), "residents away, guest asleep"),
    ((False, False, False, False, False), (False, "none"), "nobody home"),
    ((False, True, True, True, False), (False, "Master Bedroom"), "guest asleep first"),
]
# Not ready (a helper or person unavailable): both outputs none, whatever the rest says.
NOT_READY: list[tuple[tuple[bool, bool, bool, bool, bool], str]] = [
    ((False, False, True, True, False), "persons unavailable, guest asleep"),
    ((True, True, False, False, False), "helper unavailable, master asleep"),
]


def main() -> int:
    failed = 0
    for inputs, (want_state, want_waiting), label in CASES:
        names = ["master_asleep", "residents_home", "guest_staying", "guest_asleep", "override"]
        variables = dict(zip(names, inputs), ready=True)
        raw = rest("POST", "/api/template",
                   {"template": COMMON + PROBE, "variables": variables})
        got = raw if isinstance(raw, dict) else json.loads(raw)
        ok = got == {"state": want_state, "waiting": want_waiting}
        failed += not ok
        print(f"{'PASS' if ok else 'FAIL'}  {label}: {variables} -> {got}")
    for inputs, label in NOT_READY:
        variables = dict(zip(names, inputs), ready=False)
        raw = rest("POST", "/api/template",
                   {"template": COMMON + PROBE, "variables": variables})
        got = raw if isinstance(raw, dict) else json.loads(raw)
        ok = got == {"state": None, "waiting": None}
        failed += not ok
        print(f"{'PASS' if ok else 'FAIL'}  {label}: -> {got}")
    total = len(CASES) + len(NOT_READY)
    print(f"{total - failed}/{total} passed")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
