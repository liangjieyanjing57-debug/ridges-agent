"""Read-only: Swarm (SN124) champion history from the public GitHub releases of swarm-subnet/swarm-champions."""
import json
import os
import urllib.request

URL = "https://api.github.com/repos/swarm-subnet/swarm-champions/releases?per_page=100"


def main():
    try:
        r = urllib.request.Request(URL, headers={"User-Agent": "Mozilla/5.0", "Accept": "application/vnd.github+json"})
        with urllib.request.urlopen(r, timeout=40) as resp:
            rel = json.load(resp)
    except Exception as e:
        print("SWARM error", repr(e)[:200])
        return
    os.makedirs("stats", exist_ok=True)
    with open("stats/swarm_releases.json", "w") as fh:
        json.dump(rel, fh)
    for x in rel[:80]:
        body = (x.get("body") or "").replace("\n", " | ")
        print("SWARM", json.dumps({"tag": x.get("tag_name"), "name": x.get("name"), "at": x.get("published_at"), "body": body[:600]}))


if __name__ == "__main__":
    main()
