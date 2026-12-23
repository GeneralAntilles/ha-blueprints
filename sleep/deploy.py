#!/usr/bin/env python3
"""Deploy the sleep-mode helpers, scripts and automations to Home Assistant
over its API (the config share does not need to be mounted).

Run from the repo root:
    uv run --with pyyaml --with websockets sleep/deploy.py <command> ...

Commands:
    helpers [--dry-run]                 create missing input_booleans
    template-helper [--dry-run]         create/update House Asleep (+ Waiting)
    push automations <id>...            back up live config, then push from sleep/, security/, media/, holiday/ or lighting/automations.yaml
    push scripts <object_id>...         same, from sleep/, holiday/ or lighting/scripts.yaml
    delete automations|scripts <id>...  back up live config, then delete it
    labels [--dry-run]                  create missing labels, apply device labels (holiday)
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
    {"name": "House Sleep Applied", "icon": "mdi:home-lock"},
    # security/automations.yaml: a lock command that didn't hold
    {"name": "Living Room Front Door Lock Failed", "icon": "mdi:lock-alert"},
    {"name": "Kitchen Back Door Lock Failed", "icon": "mdi:lock-alert"},
    # holiday/automations.yaml: gates every Christmas schedule
    {"name": "Christmas Season", "icon": "mdi:pine-tree"},
]

# Labels (name -> icon) and the devices that carry them. Holiday = a
# decoration; Holiday Indoor = the indoor set (holiday/README.md).
LABELS: dict[str, str] = {"Holiday": "mdi:pine-tree", "Holiday Indoor": "mdi:sofa"}
DEVICE_LABELS: dict[str, list[str]] = {
    # by the device's name_by_user (or name)
    "Christmas Tree": ["holiday", "holiday_indoor"],
    "Christmas Tree Lights": ["holiday", "holiday_indoor"],  # Nanoleaf Matter string
}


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
    async def recv() -> dict[str, Any]:
        return json.loads(await asyncio.wait_for(ws.recv(), timeout=30))

    async with websockets.connect(ws_url, max_size=2**24, open_timeout=15,
                                  close_timeout=5) as ws:
        if (await recv()).get("type") != "auth_required":
            raise RuntimeError("websocket: expected auth_required")
        await ws.send(json.dumps({"type": "auth", "access_token": TOKEN}))
        if (await recv()).get("type") != "auth_ok":
            raise RuntimeError("websocket auth failed")
        for i, cmd in enumerate(commands, start=1):
            await ws.send(json.dumps({"id": i, **cmd}))
            while True:
                msg = await recv()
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


def entity_for(kind: str, ident: str) -> str | None:
    """Runtime entity for a stored automation (by its id attribute) or script."""
    if kind == "script":
        return f"script.{ident}" if rest("GET", f"/api/states/script.{ident}") else None
    for st in rest("GET", "/api/states"):
        if st["entity_id"].startswith("automation.") and st["attributes"].get("id") == ident:
            return st["entity_id"]
    return None


def write_and_verify(kind: str, ident: str, cfg: dict[str, Any] | None) -> None:
    """Write (or delete when cfg is None), read back, reload explicitly, then
    check the runtime entity exists (or is gone)."""
    if cfg is None:
        rest("DELETE", f"/api/config/{kind}/config/{ident}")
    else:
        rest("POST", f"/api/config/{kind}/config/{ident}", cfg)
        live = rest("GET", f"/api/config/{kind}/config/{ident}")
        want = {k: v for k, v in cfg.items() if k != "id"}
        got = {k: v for k, v in (live or {}).items() if k != "id"}
        if got != want:
            raise RuntimeError(f"{kind}/{ident}: read-back differs from written config")
    rest("POST", f"/api/services/{kind}/reload", {})
    ent = entity_for(kind, ident)
    if (ent is None) != (cfg is None):
        raise RuntimeError(f"{kind}/{ident}: runtime entity {'missing' if cfg else 'still present'} after reload")
    if ent and rest("GET", f"/api/states/{ent}")["state"] == "unavailable":
        raise RuntimeError(f"{kind}/{ident}: {ent} is unavailable after reload (invalid config?)")


def push(kind: str, ident: str, cfg: dict[str, Any]) -> None:
    backup(kind, ident)
    write_and_verify(kind, ident, cfg)
    print(f"  pushed {kind}/{ident} (read-back + reload ok)")


def cmd_helpers(dry: bool) -> None:
    existing = {h["id"]: h["name"] for h in ws({"type": "input_boolean/list"})[0]}
    for h in HELPERS:
        want_id = h["name"].lower().replace(" ", "_")
        if want_id in existing:
            print(f"  exists  input_boolean.{want_id}")
        elif h["name"] in existing.values():
            raise RuntimeError(f"a helper named {h['name']!r} exists with a different id")
        elif dry:
            print(f"  would create input_boolean.{want_id}")
        else:
            res = ws({"type": "input_boolean/create", **h})[0]
            if res.get("id") != want_id:
                raise RuntimeError(f"created {res.get('id')}, expected {want_id}")
            print(f"  created input_boolean.{want_id}")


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
        # Unavailable (not off) while any input is missing, so a state
        # trigger from off to on can never fire across a blip
        extra = {"additional_options": {"availability": common + "{{ ready }}"}}
        if dry:
            print(f"  would {'update' if title in by_title else 'create'} {title}")
            continue
        if title in by_title:
            flow = rest("POST", "/api/config/config_entries/options/flow",
                        {"handler": by_title[title], "show_advanced_options": False})
            res = rest("POST", f"/api/config/config_entries/options/flow/{flow['flow_id']}",
                       {"state": state, **extra})
        else:
            flow = rest("POST", "/api/config/config_entries/flow",
                        {"handler": "template", "show_advanced_options": False})
            fid = flow["flow_id"]
            rest("POST", f"/api/config/config_entries/flow/{fid}", {"next_step_id": step})
            res = rest("POST", f"/api/config/config_entries/flow/{fid}",
                       {"name": title, "state": state, **extra})
        if res.get("type") != "create_entry":
            raise RuntimeError(f"{title}: {res}")
        print(f"  {'updated' if title in by_title else 'created'} {title}")


def cmd_push(kind: str, idents: list[str]) -> None:
    if kind == "automations":
        items = {a["id"]: a for f in (HERE / "automations.yaml", ROOT / "security" / "automations.yaml",
                                       ROOT / "media" / "automations.yaml",
                                       ROOT / "holiday" / "automations.yaml",
                                       ROOT / "lighting" / "automations.yaml")
                 if f.exists() for a in yaml.safe_load(f.read_text())}
        k = "automation"
    elif kind == "scripts":
        items = {k_: v for f in (HERE / "scripts.yaml", ROOT / "holiday" / "scripts.yaml",
                                       ROOT / "lighting" / "scripts.yaml")
                 if f.exists() for k_, v in yaml.safe_load(f.read_text()).items()}
        k = "script"
    else:
        raise SystemExit("push automations|scripts <ids>")
    for ident in idents:
        push(k, ident, items[ident])


def cmd_delete(kind: str, idents: list[str]) -> None:
    k = {"automations": "automation", "scripts": "script"}.get(kind)
    if k is None:
        raise SystemExit("delete automations|scripts <ids>")
    for ident in idents:
        if rest("GET", f"/api/config/{k}/config/{ident}") is None:
            print(f"  {k}/{ident} not found, skipped")
            continue
        backup(k, ident)
        write_and_verify(k, ident, None)
        print(f"  deleted {k}/{ident} (verified gone)")


def cmd_labels(dry: bool) -> None:
    labels, devices = ws({"type": "config/label_registry/list"},
                         {"type": "config/device_registry/list"})
    have = {lb["label_id"] for lb in labels}
    for name, icon in LABELS.items():
        lid = name.lower().replace(" ", "_")
        if lid in have:
            print(f"  exists  label {lid}")
        elif dry:
            print(f"  would create label {lid}")
        else:
            res = ws({"type": "config/label_registry/create", "name": name, "icon": icon})[0]
            if res.get("label_id") != lid:
                raise RuntimeError(f"created label {res.get('label_id')}, expected {lid}")
            print(f"  created label {lid}")
    for dev_name, want in DEVICE_LABELS.items():
        matches = [d for d in devices if (d.get("name_by_user") or d.get("name")) == dev_name]
        if len(matches) != 1:
            raise RuntimeError(f"device {dev_name!r}: {len(matches)} matches")
        d = matches[0]
        cur = list(d.get("labels") or [])
        new = cur + [lb for lb in want if lb not in cur]
        if new == cur:
            print(f"  ok      {dev_name}: {cur}")
        elif dry:
            print(f"  would label {dev_name}: {cur} -> {new}")
        else:
            ws({"type": "config/device_registry/update", "device_id": d["id"], "labels": new})
            print(f"  labelled {dev_name}: {new}")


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
        write_and_verify(kind, ident, cfg)
        print(f"  {'deleted new' if cfg is None else 'restored'} {kind}/{ident} (verified)")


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
    elif c == "delete":
        cmd_delete(rest_args[0], rest_args[1:])
    elif c == "labels":
        cmd_labels("--dry-run" in rest_args)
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
