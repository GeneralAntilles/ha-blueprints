#!/usr/bin/env python3
"""Deploy the sleep-mode helpers, scripts and automations to Home Assistant
over its API (the config share does not need to be mounted).

Run from the repo root:
    uv run --with pyyaml --with websockets sleep/deploy.py <command> ...

Commands:
    helpers [--dry-run]                 create missing input_booleans
    template-helper [--dry-run]         create/update House Asleep (+ Waiting)
    push automations <id>...            back up live config, then push from sleep/automations.yaml
    push scripts <object_id>...         same, from sleep/scripts.yaml
    patch-automation <id> <path>=<json> back up, set one key (dotted path) in a live automation
    render <file> [vars.json]           render a template file via /api/template
    restore <backup-dir>                push every backup JSON in the dir back
"""
from __future__ import annotations

import asyncio
import datetime as dt
import json
import pathlib
import sys
import urllib.error
import urllib.request
from typing import Any

import yaml

HERE = pathlib.Path(__file__).resolve().parent
ROOT = HERE.parent

HELPERS: list[dict[str, str]] = [
    {"name": "Master Bedroom Asleep", "icon": "mdi:bed"},
    {"name": "Guest Bedroom Asleep", "icon": "mdi:bed-outline"},
    {"name": "Guest Staying", "icon": "mdi:account-multiple"},
    {"name": "House Sleep Override", "icon": "mdi:sleep"},
]


def load_env() -> dict[str, str]:
    env: dict[str, str] = {}
    for line in (ROOT / ".env").read_text().splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        env[k.strip()] = v.strip().strip('"').strip("'")
    return env


ENV = load_env()
URL = ENV["HA_URL"].rstrip("/")
TOKEN = ENV["HA_TOKEN"]
STAMP = dt.datetime.now().strftime("%Y%m%d-%H%M%S")
BACKUP = HERE / "backup" / STAMP


def rest(method: str, path: str, body: Any = None) -> Any:
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(
        URL + path, data=data, method=method,
        headers={"Authorization": "Bearer " + TOKEN, "Content-Type": "application/json"})
    try:
        raw = urllib.request.urlopen(req, timeout=60).read().decode()
    except urllib.error.HTTPError as e:
        if e.code == 404:
            return None
        raise RuntimeError(f"{method} {path}: HA {e.code}: {e.read().decode()[:800]}")
    try:
        return json.loads(raw)
    except json.JSONDecodeError:
        return raw


async def _ws(commands: list[dict[str, Any]]) -> list[Any]:
    import websockets
    ws_url = URL.replace("http", "ws", 1) + "/api/websocket"
    out: list[Any] = []
    async with websockets.connect(ws_url, max_size=2**24) as ws:
        await ws.recv()
        await ws.send(json.dumps({"type": "auth", "access_token": TOKEN}))
        if json.loads(await ws.recv()).get("type") != "auth_ok":
            raise RuntimeError("websocket auth failed")
        for i, cmd in enumerate(commands, start=1):
            await ws.send(json.dumps({"id": i, **cmd}))
            while True:
                msg = json.loads(await ws.recv())
                if msg.get("id") == i and msg.get("type") == "result":
                    break
            if not msg.get("success"):
                raise RuntimeError(f"{cmd['type']}: {msg.get('error')}")
            out.append(msg.get("result"))
    return out


def ws(*commands: dict[str, Any]) -> list[Any]:
    return asyncio.run(_ws(list(commands)))


def backup(kind: str, ident: str) -> None:
    cfg = rest("GET", f"/api/config/{kind}/config/{ident}")
    BACKUP.mkdir(parents=True, exist_ok=True)
    (BACKUP / f"{kind}-{ident}.json").write_text(
        json.dumps(cfg, indent=1) if cfg is not None else "null")
    print(f"  backup {kind}/{ident} -> {BACKUP.relative_to(ROOT)}"
          + ("" if cfg is not None else " (new)"))


def push(kind: str, ident: str, cfg: dict[str, Any]) -> None:
    backup(kind, ident)
    rest("POST", f"/api/config/{kind}/config/{ident}", cfg)
    live = rest("GET", f"/api/config/{kind}/config/{ident}")
    want = {k: v for k, v in cfg.items() if k != "id"}
    got = {k: v for k, v in (live or {}).items() if k != "id"}
    if got != want:
        raise RuntimeError(f"{kind}/{ident}: read-back differs from pushed config")
    print(f"  pushed {kind}/{ident} (read-back ok)")


def cmd_helpers(dry: bool) -> None:
    existing = {h["name"] for h in ws({"type": "input_boolean/list"})[0]}
    for h in HELPERS:
        if h["name"] in existing:
            print(f"  exists  {h['name']}")
        elif dry:
            print(f"  would create {h['name']}")
        else:
            res = ws({"type": "input_boolean/create", **h})[0]
            print(f"  created {h['name']} ({res.get('id')})")


TEMPLATE_HELPERS: list[tuple[str, str, str]] = [
    # (title, menu step, final expression appended to house_asleep.jinja)
    ("House Asleep", "binary_sensor", "{{ asleep }}"),
    ("House Asleep Waiting", "sensor", "{{ waiting_text }}"),
]


def cmd_template_helper(dry: bool) -> None:
    common = (HERE / "house_asleep.jinja").read_text()
    entries = rest("GET", "/api/config/config_entries/entry?domain=template") or []
    by_title = {e["title"]: e["entry_id"] for e in entries}
    for title, step, tail in TEMPLATE_HELPERS:
        state = common + tail
        if dry:
            print(f"  would {'update' if title in by_title else 'create'} {title}")
            continue
        if title in by_title:
            flow = rest("POST", "/api/config/config_entries/options/flow",
                        {"handler": by_title[title], "show_advanced_options": False})
            res = rest("POST", f"/api/config/config_entries/options/flow/{flow['flow_id']}",
                       {"state": state})
        else:
            flow = rest("POST", "/api/config/config_entries/flow",
                        {"handler": "template", "show_advanced_options": False})
            fid = flow["flow_id"]
            rest("POST", f"/api/config/config_entries/flow/{fid}", {"next_step_id": step})
            res = rest("POST", f"/api/config/config_entries/flow/{fid}",
                       {"name": title, "state": state})
        if res.get("type") != "create_entry":
            raise RuntimeError(f"{title}: {res}")
        print(f"  {'updated' if title in by_title else 'created'} {title}")


def cmd_push(kind: str, idents: list[str]) -> None:
    if kind == "automations":
        items = {a["id"]: a for a in yaml.safe_load((HERE / "automations.yaml").read_text())}
        k = "automation"
    elif kind == "scripts":
        items = yaml.safe_load((HERE / "scripts.yaml").read_text())
        k = "script"
    else:
        raise SystemExit("push automations|scripts <ids>")
    for ident in idents:
        push(k, ident, items[ident])


def cmd_patch(ident: str, assignments: list[str]) -> None:
    cfg = rest("GET", f"/api/config/automation/config/{ident}")
    if cfg is None:
        raise SystemExit(f"no automation {ident}")
    for a in assignments:
        path, val = a.split("=", 1)
        node = cfg
        keys = path.split(".")
        for key in keys[:-1]:
            node = node[key]
        node[keys[-1]] = json.loads(val)
    push("automation", ident, cfg)


def cmd_render(file: str, vars_file: str | None) -> None:
    body: dict[str, Any] = {"template": pathlib.Path(file).read_text()}
    if vars_file:
        body["variables"] = json.loads(pathlib.Path(vars_file).read_text())
    print(rest("POST", "/api/template", body))


def cmd_restore(directory: str) -> None:
    for f in sorted(pathlib.Path(directory).glob("*.json")):
        kind, ident = f.stem.split("-", 1)
        cfg = json.loads(f.read_text())
        if cfg is None:
            rest("DELETE", f"/api/config/{kind}/config/{ident}")
            print(f"  deleted new {kind}/{ident}")
        else:
            rest("POST", f"/api/config/{kind}/config/{ident}", cfg)
            print(f"  restored {kind}/{ident}")


def main(argv: list[str]) -> None:
    if not argv:
        raise SystemExit(__doc__)
    c, rest_args = argv[0], argv[1:]
    if c == "helpers":
        cmd_helpers("--dry-run" in rest_args)
    elif c == "template-helper":
        cmd_template_helper("--dry-run" in rest_args)
    elif c == "push":
        cmd_push(rest_args[0], rest_args[1:])
    elif c == "patch-automation":
        cmd_patch(rest_args[0], rest_args[1:])
    elif c == "render":
        cmd_render(rest_args[0], rest_args[1] if len(rest_args) > 1 else None)
    elif c == "restore":
        cmd_restore(rest_args[0])
    else:
        raise SystemExit(__doc__)


if __name__ == "__main__":
    main(sys.argv[1:])
