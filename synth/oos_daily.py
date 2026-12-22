"""Daily out-of-sample check of the SN50 forecasts (champion = deployed "dep" vs challengers) with the official replay.

At ~10:40 JST the counts of day D = today(UTC) - 2 are public. This script:
 1. refreshes the implied-vol table (synth-feeds workflow) and merges it into synth/data/iv_sig.parquet,
 2. writes synth/REPLAY_JOBS.json for the 00Z and 12Z blocks of D for every pot in synth/OOS_PLAN.json and pushes,
 3. waits for the synth-replay run, collects the OURS lines and appends them to synth/OOS_SCORES.csv,
 4. prints a summary per pot and variant over all out-of-sample blocks so far.
Run from the repo root: python3 synth/oos_daily.py [--date YYYY-MM-DD] [--skip-feeds]
"""
import argparse, csv, datetime as dt, io, json, os, re, subprocess, sys, time

R = "liangjieyanjing57-debug/ridges-agent"
PLAN, SCORES, JOBS, FEEDS, IVT = ("synth/OOS_PLAN.json", "synth/OOS_SCORES.csv", "synth/REPLAY_JOBS.json",
                                  "synth/FEEDS", "synth/data/iv_sig.parquet")


def sh(cmd, check=True, capture=True):
    r = subprocess.run(cmd, shell=True, text=True, capture_output=capture)
    if check and r.returncode != 0:
        raise RuntimeError(f"{cmd}\n{r.stdout}\n{r.stderr}")
    return (r.stdout or "").strip()


def gh(path, q=None):
    return sh(f"gh api '{path}'" + (f" -q '{q}'" if q else ""))


def push(msg, files):
    """Commit `files` (written just before), rebase onto origin, push. Returns the sha of the newest commit that
    touched `files`: the commit that triggered the workflow watching them, also when nothing changed (a rerun after
    the process died) and other commits (the monitor's stats refresh) landed on top since."""
    sh("git add " + " ".join(files))
    if sh("git diff --cached --name-only"):
        sh(f"git -c user.name=Claude -c user.email=noreply@anthropic.com commit -qm '{msg}'")
    sh("git -c rebase.autoStash=true pull -q --rebase origin main")
    if sh("git rev-list --count origin/main..HEAD") != "0":
        sh("git push -q origin main")
    return sh("git log -1 --format=%H -- " + " ".join(files))


def wait_run(workflow, sha, timeout_s):
    t0 = time.time(); rid = None
    while time.time() - t0 < timeout_s:
        runs = json.loads(gh(f"repos/{R}/actions/workflows/{workflow}/runs?per_page=10"))["workflow_runs"]
        m = [r for r in runs if r["head_sha"] == sha]
        if m:
            rid = m[0]["id"]
            if m[0]["status"] == "completed":
                return rid, m[0]["conclusion"]
        time.sleep(60)
    return rid, "timeout"


def refresh_iv(D):
    start = (D - dt.timedelta(days=12)).isoformat(); end = (D + dt.timedelta(days=1)).isoformat()
    open(FEEDS, "w").write(f"START={start}\nEND={end}\n# oos_daily {D}\n")
    sha = push(f"oos daily: refresh feeds for {D}", [FEEDS])
    rid, concl = wait_run("synth-feeds.yml", sha, 90 * 60)
    print("feeds run", rid, concl, flush=True)
    if concl != "success":
        return False
    sh("git fetch -q origin feeds-data")
    import pandas as pd
    new = pd.read_parquet(io.BytesIO(subprocess.run("git show origin/feeds-data:iv_sig.parquet", shell=True,
                                                    capture_output=True).stdout))
    old = pd.read_parquet(IVT) if os.path.exists(IVT) else new.iloc[:0]
    m = pd.concat([old[~old["T"].isin(new["T"])], new]).sort_values("T").reset_index(drop=True)
    m.to_parquet(IVT, index=False)
    push(f"oos daily: implied-vol table to {m['T'].max()}", [IVT])
    print("iv table", m["T"].min(), "->", m["T"].max(), flush=True)
    return True


def collect(rid, pot_of_job=True):
    out = []
    jobs = json.loads(gh(f"repos/{R}/actions/runs/{rid}/jobs?per_page=50"))["jobs"]
    for j in jobs:
        if j["name"] == "plan" or j["status"] != "completed":
            continue
        pot = re.sub(r"replay \(([^,]+),.*", r"\1", j["name"])
        log = subprocess.run(f"gh api repos/{R}/actions/jobs/{j['id']}/logs", shell=True, capture_output=True,
                             text=True).stdout
        rep = None
        for ln in log.splitlines():
            q = re.search(r"credit vs published blocks.parquet: paired (\d+) of (\d+) published.*?max abs (\S+), median (\S+),", ln)
            if q:
                rep = dict(paired=int(q[1]), published=int(q[2]), max_abs=q[3], median=q[4])
            m = re.search(r"OURS (\S+) block (\S+): credit ([-+0-9.]+) rank (\d+) of (\d+); p90 ([-+0-9.]+) max ([-+0-9.]+)", ln)
            if m:
                out.append(dict(pot=pot, variant=m[1], block=m[2], credit=float(m[3]), rank=int(m[4]),
                                players=int(m[5]), p90=float(m[6]), max=float(m[7])))
                if rep is not None:
                    REPRO.append(dict(pot=pot, block=m[2], variant=m[1], **rep, run=rid))
                rep = None
    return out


# Replay check (user OK 2026-12-22): how well our copy of the scoring code reproduces the published credits of the other
# keys (with our key added, a median gap of 0.01-0.05 is normal). REPRO_WARN: median > 0.10 or under 90% of the
# published keys paired -> the scorer's rules may have changed and our copy may be out of date. DATA_MISSING: nothing
# paired (the block's public data was incomplete when replayed).
REPRO = []
REPRO_CSV = "synth/OOS_REPRO.csv"
RETRY = "synth/OOS_RETRY.json"
REPRO_FIELDS = ["pot", "block", "variant", "paired", "published", "max_abs", "median", "run"]


def save_repro():
    new = not os.path.exists(REPRO_CSV)
    with open(REPRO_CSV, "a", newline="") as f:
        w = csv.DictWriter(f, fieldnames=REPRO_FIELDS)
        if new:
            w.writeheader()
        for r in REPRO:
            w.writerow(r)


def repro_summary():
    if not os.path.exists(REPRO_CSV):
        print("\n=== REPLAY REPRODUCTION: no data yet"); return
    rows = [r for r in csv.DictReader(open(REPRO_CSV)) if r["variant"] == "dep"]
    print("\n=== REPLAY REPRODUCTION (champion dep rows; published credits of the other keys vs our copy of the scoring code)")
    for pot in sorted({r["pot"] for r in rows}):
        for r in sorted([r for r in rows if r["pot"] == pot], key=lambda r: r["block"])[-4:]:
            paired, pub = int(r["paired"]), int(r["published"])
            try:
                med = float(r["median"])
            except ValueError:
                med = float("nan")
            flag = ("DATA_MISSING" if paired == 0 else
                    "REPRO_WARN" if (med > 0.10 or paired < 0.9 * pub) else "ok")
            print(f"  {flag:12s} {pot:10s} {r['block']} paired {paired}/{pub} median {r['median']} max {r['max_abs']}")


def summary():
    rows = list(csv.DictReader(open(SCORES)))
    plan = json.load(open(PLAN))
    print("\n=== OUT-OF-SAMPLE SUMMARY (all blocks so far; champion = dep) ===")
    for pot in plan["pots"]:
        pr = [r for r in rows if r["pot"] == pot]
        champ = {r["block"]: float(r["credit"]) for r in pr if r["variant"] == "dep"}
        print(f"\n[{pot}] champion dep: blocks {len(champ)} total {sum(champ.values()):+.3f}"
              + (f" | last block {max(champ)} {champ[max(champ)]:+.3f}" if champ else ""))
        planned = set(plan["pots"][pot].split()) - {"dep"}
        others = sorted({r["variant"] for r in pr} - planned - {"dep"})
        if others:
            print(f"  (not in the current plan, not shown: {', '.join(others)})")
        for v in sorted(planned):
            d = {r["block"]: float(r["credit"]) for r in pr if r["variant"] == v}
            both = sorted(set(d) & set(champ))
            if not both:
                continue
            diff = [d[b] - champ[b] for b in both]
            print(f"  {v:28s} blocks {len(both):2d} total {sum(d[b] for b in both):+.3f} vs dep {sum(diff):+.3f} "
                  f"better {sum(x > 1e-3 for x in diff)} worse {sum(x < -1e-3 for x in diff)} worst {min(diff):+.3f}")
        last = sorted({r["block"] for r in pr})[-2:]
        for b in last:
            print("  ranks", b, {r["variant"]: f"{float(r['credit']):+.3f} r{r['rank']}/{r['players']}" for r in pr if r["block"] == b})


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--date"); ap.add_argument("--skip-feeds", action="store_true"); ap.add_argument("--summary-only", action="store_true")
    a = ap.parse_args()
    if a.summary_only:
        summary(); return repro_summary()
    D = dt.date.fromisoformat(a.date) if a.date else (dt.datetime.now(dt.timezone.utc) - dt.timedelta(days=2)).date()
    print("out-of-sample date", D, flush=True)
    if not a.skip_feeds and not refresh_iv(D):
        print("WARN feeds refresh failed: 24h crypto implied vol may be missing for these blocks", flush=True)
    plan = json.load(open(PLAN))
    blocks = [f"{D}T00:00:00Z", f"{D}T12:00:00Z"]
    # exact (pot, block, variant) left out earlier because the block's public data was incomplete (DATA_MISSING)
    retry = [tuple(x) for x in json.load(open(RETRY))] if os.path.exists(RETRY) else []
    done = {(r["pot"], r["block"], r["variant"]) for r in csv.DictReader(open(SCORES))} if os.path.exists(SCORES) else set()
    jobs = []
    for pot, variants in plan["pots"].items():
        for b in blocks:
            vs = [v for v in variants.split() if (pot, b, v) not in done]
            if vs:
                jobs.append({"pot": pot, "block": b, "variants": " ".join(vs)})
    for pot, b in sorted({(p_, b_) for p_, b_, _ in retry}):
        vs = [v for p_, b_, v in retry if (p_, b_) == (pot, b) and (pot, b, v) not in done]
        if vs and not any(j["pot"] == pot and j["block"] == b for j in jobs):
            jobs.append({"pot": pot, "block": b, "variants": " ".join(vs)})
    if not jobs:
        print("nothing new to run"); summary(); return repro_summary()
    json.dump(jobs, open(JOBS, "w"), indent=0)
    sha = push(f"oos daily: replay {D}", [JOBS])
    rid, concl = wait_run("synth-replay.yml", sha, 5 * 3600)
    print("replay run", rid, concl, flush=True)
    res = collect(rid) if rid else []
    bad = {(r["pot"], r["block"], r["variant"]) for r in REPRO if int(r["paired"]) == 0}
    if bad:
        print("DATA_MISSING (not recorded; retried tomorrow):", sorted(bad), flush=True)
        res = [r for r in res if (r["pot"], r["block"], r["variant"]) not in bad]
    got = {(r["pot"], r["block"], r["variant"]) for r in res}
    json.dump(sorted(set(retry) - got | bad), open(RETRY, "w"))
    new = not os.path.exists(SCORES)
    with open(SCORES, "a", newline="") as f:
        w = csv.DictWriter(f, fieldnames=["pot", "block", "variant", "credit", "rank", "players", "p90", "max", "run"])
        if new:
            w.writeheader()
        for r in res:
            w.writerow({**r, "run": rid})
    print("collected", len(res), "results; expected", sum(len(j["variants"].split()) for j in jobs), flush=True)
    save_repro()
    push(f"oos daily: scores {D}", [SCORES, REPRO_CSV, RETRY])
    summary()
    repro_summary()


if __name__ == "__main__":
    main()
