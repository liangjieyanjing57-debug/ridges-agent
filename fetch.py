"""Save Harnyx public monitoring data (no auth) for offline study.

Writes out/batches.json, out/batch_<id>.json and out/rows_<id>.json
(every artifact's task rows in that batch), plus out/index.txt.
"""
import json
import os
import sys
import time
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor

BASE = "https://api.harnyx.ai"
OUT = "out"


def get(path, tries=5):
    url = BASE + path
    for attempt in range(tries):
        try:
            req = urllib.request.Request(url, headers={"Accept": "application/json",
                                                       "User-Agent": "harnyx-study/1"})
            with urllib.request.urlopen(req, timeout=60) as resp:
                return json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:
            if exc.code in (404, 400, 401, 403):
                return {"_error": exc.code, "_body": exc.read().decode("utf-8", "replace")[:500]}
            time.sleep(2 + attempt * 3)
        except Exception as exc:  # network hiccup
            time.sleep(2 + attempt * 3)
            last = exc
    return {"_error": "gave up", "_url": url}


def main():
    os.makedirs(OUT, exist_ok=True)
    wanted = [b for b in sys.argv[1:] if b]
    listing = get("/v1/monitoring/miner-task-batches?limit=20")
    json.dump(listing, open(f"{OUT}/batches.json", "w"), indent=1)
    batches = listing.get("batches", []) if isinstance(listing, dict) else []
    completed = [b["batch_id"] for b in batches if b.get("status") == "completed"]
    for b in completed[:2]:
        if b not in wanted:
            wanted.append(b)
    index = []
    for batch_id in wanted:
        detail = get(f"/v1/monitoring/miner-task-batches/{batch_id}")
        json.dump(detail, open(f"{OUT}/batch_{batch_id}.json", "w"), indent=1)
        batch = detail.get("batch", {}) if isinstance(detail, dict) else {}
        artifacts = batch.get("artifacts", [])

        def rows(a):
            return a, get(f"/v1/monitoring/miner-task-batches/{batch_id}/artifacts/{a['artifact_id']}/tasks")

        with ThreadPoolExecutor(max_workers=8) as pool:
            got = list(pool.map(rows, artifacts))
        json.dump([{"artifact": a, "rows": r} for a, r in got], open(f"{OUT}/rows_{batch_id}.json", "w"))
        index.append(f"{batch_id} status={batch.get('status')} artifacts={len(artifacts)} "
                     f"tasks={len(batch.get('tasks', []))} champion={batch.get('champion_artifact_id')}")
    open(f"{OUT}/index.txt", "w").write("\n".join(index) + "\n")
    print("\n".join(index))


if __name__ == "__main__":
    main()
