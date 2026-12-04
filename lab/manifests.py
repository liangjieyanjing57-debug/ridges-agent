#!/usr/bin/env python3
"""Summarise every pool extension's manifest and the page-facing markers its
content scripts mention (data-* attributes, element names, window globals).
Only short matched strings are kept, not the extensions' code."""
import json
import os
import re
import sys
from pathlib import Path

import yaml

API_DIR = Path(os.environ.get("BEX_API_DIR", "/app/rest-bex-challenge"))
EXT = Path("/opt/extensions")
OUT = Path(sys.argv[1] if len(sys.argv) > 1 else "/out/manifests.json")

pool = yaml.safe_load((API_DIR / "extensions.yml").read_text())["pool"]

PATTERNS = {
    "data_attr": re.compile(r"""["'`](data-[a-z0-9_-]{3,48})["'`=]"""),
    "create_el": re.compile(r"""createElement\(\s*["'`]([a-z][a-z0-9]*-[a-z0-9-]{1,40})["'`]"""),
    "set_attr": re.compile(r"""setAttribute\(\s*["'`]([a-zA-Z_:][a-zA-Z0-9_:.-]{2,48})["'`]"""),
    "win_global": re.compile(r"""window\.([A-Za-z_$][\w$]{3,40})\s*=[^=]"""),
    "id_lit": re.compile(r"""\.id\s*=\s*["'`]([A-Za-z][\w-]{3,48})["'`]"""),
    "post_type": re.compile(r"""postMessage\(\s*\{[^}]{0,80}?type\s*:\s*["'`]([\w:./-]{3,48})["'`]"""),
    "dispatch": re.compile(r"""new\s+(?:Custom)?Event\(\s*["'`]([\w:./-]{3,48})["'`]"""),
}


def scan(files):
    found = {k: set() for k in PATTERNS}
    for f in files:
        try:
            text = f.read_text(encoding="utf-8", errors="ignore")
        except OSError:
            continue
        for k, rx in PATTERNS.items():
            for m in rx.findall(text):
                if len(found[k]) < 60:
                    found[k].add(m)
    return {k: sorted(v) for k, v in found.items() if v}


out = {}
for e in pool:
    d = EXT / e["id"]
    rec = {"name": e["name"], "group": e["group"], "id": e["id"]}
    mf = d / "manifest.json"
    if not mf.is_file():
        rec["missing"] = True
        out[e["name"]] = rec
        continue
    m = json.loads(mf.read_text(encoding="utf-8-sig"))
    rec["mv"] = m.get("manifest_version")
    rec["version"] = m.get("version")
    rec["permissions"] = m.get("permissions")
    rec["host_permissions"] = m.get("host_permissions")
    rec["optional"] = m.get("optional_permissions")
    rec["cs"] = [
        {k: c.get(k) for k in ("matches", "exclude_matches", "run_at", "all_frames", "world", "match_about_blank", "js", "css")}
        for c in (m.get("content_scripts") or [])
    ]
    rec["war"] = m.get("web_accessible_resources")
    rec["externally_connectable"] = m.get("externally_connectable")
    dnr = m.get("declarative_net_request") or {}
    rr = []
    for r in dnr.get("rule_resources") or []:
        p = d / r.get("path", "")
        n = None
        try:
            n = len(json.loads(p.read_text(encoding="utf-8"))) if p.is_file() else None
        except Exception:  # noqa: BLE001
            n = "unreadable"
        rr.append({"id": r.get("id"), "enabled": r.get("enabled"), "rules": n})
    rec["dnr"] = rr
    rec["tts_engine"] = bool(m.get("tts_engine"))
    rec["overrides"] = m.get("chrome_url_overrides")
    rec["background"] = m.get("background")
    files = []
    for c in m.get("content_scripts") or []:
        for js in c.get("js") or []:
            files.append(d / js)
    rec["cs_bytes"] = sum(f.stat().st_size for f in files if f.is_file())
    rec["markers"] = scan(files)
    out[e["name"]] = rec

OUT.parent.mkdir(parents=True, exist_ok=True)
OUT.write_text(json.dumps(out, indent=1))
print("manifests:", len(out))
