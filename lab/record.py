#!/usr/bin/env python3
"""Record what each pool extension does to the bait page.

Runs inside the production challenge image (docker exec). For every target it
does exactly what a scored round does - launch Chrome with the extension(s),
open the bait page, settle, close stray tabs, perform the fixed gestures, wait
the gesture settle - and then asks the in-page recorder for everything it saw.
Writes one JSON file per run into --out.
"""
import argparse
import json
import os
import random
import re
import sys
import time
import traceback
from pathlib import Path

ap = argparse.ArgumentParser()
ap.add_argument("--out", default="/out/rec")
ap.add_argument("--repeat", type=int, default=1, help="passes over the pool")
ap.add_argument("--baseline", type=int, default=3, help="runs with no extension")
ap.add_argument("--only", nargs="*", help="extension names (substring match)")
ap.add_argument("--combo", type=int, default=0, help="extra runs with this many random extensions")
ap.add_argument("--combo-runs", type=int, default=0)
ap.add_argument("--recorder", default="/lab/recorder.js")
ARGS = ap.parse_args()
sys.argv = sys.argv[:1]  # api.config parses argv itself

API_DIR = Path(os.environ.get("BEX_API_DIR", "/app/rest-bex-challenge"))
sys.path.insert(0, str(API_DIR))

from selenium.common.exceptions import NoSuchWindowException  # noqa: E402

from api.config import config  # noqa: E402
from api.endpoints.challenge._browser import (  # noqa: E402
    _GESTURE_SETTLE_SEC,
    BrowserSettings,
    ChromeSession,
)
from api.endpoints.challenge._pool import load_name_to_id, load_pool_groups  # noqa: E402
from api.endpoints.challenge.service import bait_page_url  # noqa: E402

DUMP_JS = """
const done = arguments[arguments.length - 1];
(async () => {
  try {
    if (typeof window.__labDump !== 'function') { done({__err: 'recorder missing'}); return; }
    done(await window.__labDump());
  } catch (e) { done({__err: String((e && e.stack) || e)}); }
})();
"""


def slug(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")[:40]


def stage(groups) -> dict:
    """Put the recorder in every group file the bait page loads; return originals."""
    det = API_DIR / "templates" / "static" / "detections"
    code = Path(ARGS.recorder).read_text(encoding="utf-8")
    saved = {}
    for g in groups:
        f = det / f"{g}.js"
        saved[f] = f.read_text(encoding="utf-8") if f.exists() else None
        f.write_text(code, encoding="utf-8")
    return saved


def restore(saved: dict) -> None:
    for f, old in saved.items():
        try:
            if old is None:
                f.unlink(missing_ok=True)
            else:
                f.write_text(old, encoding="utf-8")
        except OSError as err:
            print("restore failed", f, err)


def run_once(settings, page_url, groups, ids, tag):
    meta = {"ids": ids, "tag": tag}
    started = time.monotonic()
    with ChromeSession(settings, tag) as s:
        s.launch(sorted(ids), page_url)
        meta["loaded"] = sorted(s.loaded)
        meta["t_launch"] = round(time.monotonic() - started, 2)
        d = s.driver
        d.get(page_url)
        time.sleep(config.challenge.settle_seconds)
        # Same as ChromeSession._bring_to_front, but note each stray tab's url.
        bait = d.current_window_handle
        tabs = []
        for h in d.window_handles:
            if h == bait:
                continue
            try:
                d.switch_to.window(h)
                try:
                    tabs.append(d.current_url[:200])
                except Exception:  # noqa: BLE001
                    tabs.append("?")
                d.close()
            except NoSuchWindowException:
                tabs.append("closed-itself")
        d.switch_to.window(bait)
        d.execute_cdp_cmd("Page.bringToFront", {})
        meta["other_tabs"] = tabs
        s._assert_page_rendered()
        meta["steps"] = s.interact()
        time.sleep(_GESTURE_SETTLE_SEC)
        d.set_script_timeout(45)
        data = d.execute_async_script(DUMP_JS)
        meta["t_total"] = round(time.monotonic() - started, 2)
    return meta, data


def main() -> int:
    out = Path(ARGS.out)
    out.mkdir(parents=True, exist_ok=True)
    name_to_id = load_name_to_id()
    groups = load_pool_groups()
    names = list(name_to_id)
    if ARGS.only:
        keep = [n for n in names if any(t.lower() in n.lower() for t in ARGS.only)]
        names = keep
    settings = BrowserSettings(**config.challenge.browser.declared_dump())
    page_url = bait_page_url()
    print("page", page_url, "targets", len(names), flush=True)

    plan = [("baseline", []) for _ in range(ARGS.baseline)]
    for p in range(ARGS.repeat):
        order = names[:]
        random.shuffle(order)
        plan += [(n, [name_to_id[n]]) for n in order]
    rng = random.Random(7)
    for _ in range(ARGS.combo_runs):
        pick = rng.sample(list(name_to_id), ARGS.combo)
        plan.append(("combo:" + "|".join(sorted(pick)), [name_to_id[n] for n in pick]))

    saved = stage(groups)
    try:
        for i, (label, ids) in enumerate(plan):
            tag = f"lab{i:03d}{random.randrange(1 << 30):x}"
            rec = {"label": label, "index": i}
            try:
                meta, data = run_once(settings, page_url, groups, ids, tag)
                rec["meta"], rec["data"] = meta, data
                err = data.get("__err") if isinstance(data, dict) else None
                print(f"[{i + 1}/{len(plan)}] {label[:60]} ok t={meta.get('t_total')} tabs={len(meta.get('other_tabs', []))} {('ERR ' + err[:80]) if err else ''}", flush=True)
            except Exception as err:  # noqa: BLE001 - one target must not stop the rest
                rec["error"] = f"{type(err).__name__}: {err}"[:600]
                rec["trace"] = traceback.format_exc()[-1500:]
                print(f"[{i + 1}/{len(plan)}] {label[:60]} FAILED {rec['error'][:120]}", flush=True)
            fname = out / f"{i:03d}_{slug(label if not label.startswith('combo') else 'combo')}.json"
            fname.write_text(json.dumps(rec), encoding="utf-8")
    finally:
        restore(saved)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
