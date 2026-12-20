"""Print the official GitHub announcements collected by announce_fetch.py (stats/announce.json in the newest
stats/latest.tgz on kokoah-paper-data). One ANNOUNCE line per subnet; releases and commits from the last 14 days."""
import io
import json
import subprocess
import tarfile

subprocess.run(["git", "fetch", "-q", "origin", "kokoah-paper-data"], check=False)
raw = subprocess.run(["git", "show", "origin/kokoah-paper-data:stats/latest.tgz"], capture_output=True, check=True).stdout
with tarfile.open(fileobj=io.BytesIO(raw), mode="r:gz") as tf:
    names = [m for m in tf.getmembers() if m.name.endswith("stats/announce.json")]
    if not names:
        print("ANNOUNCE_ERR announce.json missing from stats/latest.tgz (workflow step failed or not yet run)")
        raise SystemExit(0)
    d = json.load(tf.extractfile(names[0]))
print("ANNOUNCE_AT", d.get("at_utc"), "window_days", d.get("days"))
for s in d["subnets"]:
    for src in s.get("sources") or [{}]:
        rel = src.get("releases") or []  # newest first; the reader judges dates
        print("ANNOUNCE", json.dumps({
            "netuid": s["netuid"], "role": s["role"], "name": s.get("name"), "site": s.get("site"),
            "repo": src.get("repo"), "moved_to": src.get("moved_to"), "pushed_at": src.get("pushed_at"),
            "err": src.get("err") or src.get("releases_err") or src.get("commits_err") or s.get("note"),
            "releases": [{k: r[k] for k in ("tag", "name", "at", "body")} for r in rel[:3]],
            "commits_14d": src.get("commits") or []}, ensure_ascii=False))
