"""Official announcements from the subnets we run on and the current switch candidates.

The scheduled monitor cannot reach GitHub repos outside its scope, and X/Discord refuse automated reads, so the
Actions runner collects what each subnet publishes on GitHub (the repo named in its on-chain identity):
releases and recent commits on the default branch. Writes stats/announce.json. Public data only, no keys.

Targets: SN11 and SN50 always; plus subnets that look like openings in stats/subnet_scan.json and
stats/open_watch.json (new subnet, newcomers paid, pool just opened). Excluded subnets are skipped.
"""
import json
import os
import re
import time
import urllib.request

ALWAYS = {11: ["trajectoryRL/trajectoryRL", "hanlinai/trajrl-provider", "hanlinai/trajrl"], 50: ["mode-network/synth-subnet", "synthdataco/synth-subnet"]}
EXCLUDED = {3, 5, 7, 33, 58, 114}
DAYS = 14
MAX_CANDIDATES = 20
TOKEN = os.environ.get("GITHUB_TOKEN", "")


def gh(path):
    req = urllib.request.Request("https://api.github.com/" + path, headers={"Accept": "application/vnd.github+json"})
    if TOKEN:
        req.add_header("Authorization", "Bearer " + TOKEN)
    with urllib.request.urlopen(req, timeout=30) as r:
        return json.load(r)


def repo_of(url):
    m = re.match(r"https?://github\.com/([^/\s]+)(?:/([^/\s#?]+))?", url or "")
    if not m:
        return None
    owner, name = m.group(1), (m.group(2) or "").removesuffix(".git")
    if owner in ("orgs", "users"):
        owner, name = name, ""
    if name:
        return f"{owner}/{name}"
    try:  # org-only link: take its most recently pushed public repo
        repos = gh(f"orgs/{owner}/repos?sort=pushed&per_page=1") or gh(f"users/{owner}/repos?sort=pushed&per_page=1")
        return repos[0]["full_name"] if repos else None
    except Exception:
        return None


def collect(full):
    out = {"repo": full}
    since = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(time.time() - DAYS * 86400))
    try:
        meta = gh(f"repos/{full}")
        out["pushed_at"], out["archived"] = meta.get("pushed_at"), meta.get("archived")
        if meta.get("full_name") and meta["full_name"] != full:
            out["moved_to"] = meta["full_name"]
    except Exception as e:
        out["err"] = repr(e)[:160]
        return out
    try:
        out["releases"] = [{"tag": r.get("tag_name"), "name": (r.get("name") or "")[:120], "at": r.get("published_at"),
                            "body": (r.get("body") or "")[:600]} for r in gh(f"repos/{full}/releases?per_page=5")]
    except Exception as e:
        out["releases_err"] = repr(e)[:160]
    try:
        out["commits"] = [{"at": c["commit"]["committer"]["date"], "msg": c["commit"]["message"].split("\n")[0][:160]}
                          for c in gh(f"repos/{full}/commits?since={since}&per_page=30")]
    except Exception as e:
        out["commits_err"] = repr(e)[:160]
    return out


def candidates():
    picks = {}
    try:
        rows = json.load(open("stats/subnet_scan.json"))["rows"]
    except Exception:
        rows = []
    by = {r["netuid"]: r for r in rows}
    try:
        ow = json.load(open("stats/open_watch.json"))
        for o in ow.get("opens", []) + ow.get("early_pools", []):
            picks[o["netuid"]] = o.get("repo") or ((by.get(o["netuid"]) or {}).get("id") or {}).get("github_repo")
    except Exception:
        pass
    scored = []
    for r in rows:
        n, newp = r["netuid"], r.get("new_paid_lt3d") or [0, 0]
        new_sn = (r.get("net_reg_days") or 999) <= 14
        if newp[0] >= 3 and newp[1] >= 8 or new_sn or (newp[0] >= 1 and newp[1] >= 100):
            scored.append((-(newp[1] or 0), n))
    for _, n in sorted(scored):
        picks.setdefault(n, ((by.get(n) or {}).get("id") or {}).get("github_repo"))
    return {n: u for n, u in list(picks.items()) if n not in EXCLUDED and n not in ALWAYS}, by


def main():
    os.makedirs("stats", exist_ok=True)
    cands, by = candidates()
    res = {"at_utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()), "days": DAYS, "subnets": []}
    for n, repos in ALWAYS.items():
        res["subnets"].append({"netuid": n, "role": "ours", "sources": [collect(r) for r in repos]})
    for n, url in list(cands.items())[:MAX_CANDIDATES]:
        idn = (by.get(n) or {}).get("id") or {}
        ent = {"netuid": n, "role": "candidate", "name": idn.get("subnet_name") or (by.get(n) or {}).get("name"),
               "site": idn.get("subnet_url"), "repo_url": url}
        full = repo_of(url)
        ent["sources"] = [collect(full)] if full else []
        if not full:
            ent["note"] = "no GitHub repo in on-chain identity"
        res["subnets"].append(ent)
    json.dump(res, open("stats/announce.json", "w"), ensure_ascii=False, indent=1)
    for s in res["subnets"]:
        for src in s["sources"]:
            print("ANNOUNCE", s["netuid"], src.get("repo"), "err" if src.get("err") else "",
                  len(src.get("releases") or []), "releases,", len(src.get("commits") or []), f"commits/{DAYS}d")


if __name__ == "__main__":
    main()
