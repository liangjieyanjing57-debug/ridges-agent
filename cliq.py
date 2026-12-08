"""Read CliqueAI's public validator logs on W&B (needs the WANDB_API_KEY secret) and compare
the miners' answers with our own solver on the same graphs. Read-only: nothing is sent to the subnet."""
import collections
import json
import math
import os
import subprocess
import traceback

ALPHABET = "".join(chr(c) for c in range(32, 127) if c not in (34, 39, 92))
INDEX = {ch: i for i, ch in enumerate(ALPHABET)}
HDR, CHUNK_BITS, CHUNK_DIGITS = 5, 1246, 191
KEYS = ["timestamp", "uuid", "label", "difficulty", "time_limit", "number_of_nodes", "encoded_matrix",
        "miner_uids", "miner_coldkeys", "miner_ans", "miner_rel", "miner_pr", "miner_optimality",
        "miner_omega", "miner_diversity", "miner_rewards"]


def digits_for_bits(bits):
    m = math.ceil(bits / math.log2(len(ALPHABET)))
    while m > 0 and len(ALPHABET) ** (m - 1) >= (1 << bits):
        m -= 1
    while len(ALPHABET) ** m < (1 << bits):
        m += 1
    return m


def to_int(s):
    v = 0
    for ch in s:
        v = v * len(ALPHABET) + INDEX[ch]
    return v


def decode(s):
    n = to_int(s[:HDR])
    total = n * (n - 1) // 2
    full, rem = divmod(total, CHUNK_BITS)
    chunks, pos = [], HDR
    for _ in range(full):
        chunks.append((to_int(s[pos:pos + CHUNK_DIGITS]), CHUNK_BITS)); pos += CHUNK_DIGITS
    if rem:
        m = digits_for_bits(rem); chunks.append((to_int(s[pos:pos + m]), rem)); pos += m
    edges, k = [], 0
    val, left = chunks[0]
    for i in range(n):
        for j in range(i + 1, n):
            if left == 0:
                k += 1; val, left = chunks[k]
            if (val >> (left - 1)) & 1:
                edges.append((i, j))
            left -= 1
    return n, edges


def solve(encoded, seconds):
    n, edges = decode(encoded)
    with open("/tmp/g.edges", "w") as f:
        f.write(f"{n} {len(edges)}\n"); f.writelines(f"{a} {b}\n" for a, b in edges)
    best = {}
    for seed, pd in ((1, 1), (2, 2)):
        r = subprocess.run(["./dlsmc", "/tmp/g.edges", str(seconds), str(seed), str(pd)], capture_output=True, text=True, timeout=seconds + 30)
        parts = dict(p.split("=") for p in r.stdout.split() if "=" in p)
        best[f"seed{seed}_pd{pd}"] = {"best": int(parts.get("best", 0)), "distinct": int(parts.get("distinct_best", 0)),
                                     "first_at": parts.get("first_at")}
    return n, len(edges), best


def main():
    out = {"ok": False}
    try:
        key = os.environ.get("WANDB_API_KEY", "")
        if not key:
            out["err"] = "no WANDB_API_KEY secret"
            return out
        import wandb
        api = wandb.Api(api_key=key, timeout=120)
        runs = list(api.runs("toptensor-ai/CliqueAI", order="-created_at", per_page=50))
        out["n_runs"] = len(runs)
        out["runs"] = [{"id": r.id, "name": r.name, "created": str(r.created_at), "state": r.state,
                        "last_step": getattr(r, "lastHistoryStep", None)} for r in runs[:30]]
        rows, probe = [], {}
        for r in runs[:15]:
            last = getattr(r, "lastHistoryStep", None) or 0
            try:
                got = list(r.scan_history(keys=KEYS, min_step=max(0, last - 150), page_size=100))
            except Exception as e:
                got = []; probe.setdefault("scan_err", []).append(repr(e)[:200])
            if not got and "sample_keys" not in probe:
                try:
                    h = list(r.scan_history(min_step=max(0, last - 2), page_size=5))
                    probe["sample_keys"] = {k: type(v).__name__ for k, v in (h[0] if h else {}).items()}
                    probe["sample_vals"] = {k: str(v)[:300] for k, v in (h[0] if h else {}).items() if k != "adjacency_list"}
                except Exception as e:
                    probe["sample_err"] = repr(e)[:300]
            for g in got:
                g["_run"] = r.id
            rows += got
            if len(rows) >= 800:
                break
        out["probe"], out["rows"] = probe, len(rows)
        problems = []
        for g in rows:
            ans = g.get("miner_ans") or []
            cks = g.get("miner_coldkeys") or []
            sizes = [len(a) if isinstance(a, list) else 0 for a in ans]
            best = max(sizes) if sizes else 0
            at_best = [i for i, s in enumerate(sizes) if s == best and s > 0]
            by_ck = collections.defaultdict(list)
            for i in at_best:
                by_ck[cks[i] if i < len(cks) else "?"].append(tuple(sorted(ans[i])))
            problems.append({
                "uuid": g.get("uuid"), "run": g["_run"], "ts": g.get("timestamp"), "label": g.get("label"),
                "difficulty": g.get("difficulty"), "time_limit": g.get("time_limit"), "n": g.get("number_of_nodes"),
                "miners": len(ans), "best": best, "n_at_best": len(at_best),
                "distinct_best": len({tuple(sorted(ans[i])) for i in at_best}),
                "sizes": dict(collections.Counter(sizes)),
                "ck_best": {ck[:8]: [len(v), len(set(v))] for ck, v in by_ck.items()},
                "rewards_max": max(g.get("miner_rewards") or [0]),
            })
        out["problems"] = problems
        # our solver on a sample of the newest graphs, a few per difficulty level
        picked, per = [], collections.Counter()
        for g in sorted(rows, key=lambda x: -(x.get("timestamp") or 0)):
            d = g.get("difficulty")
            if g.get("encoded_matrix") and per[d] < 6:
                per[d] += 1; picked.append(g)
        compare, keep = [], []
        for g in picked:
            limit = max(1.0, float(g.get("time_limit") or 10) - 1.5)
            n, m, ours = solve(g["encoded_matrix"], limit)
            sizes = [len(a) for a in (g.get("miner_ans") or []) if isinstance(a, list)]
            compare.append({"uuid": g.get("uuid"), "difficulty": g.get("difficulty"), "time_limit": g.get("time_limit"),
                            "n": n, "density": round(2 * m / (n * (n - 1)), 3), "their_best": max(sizes or [0]),
                            "their_median": sorted(sizes)[len(sizes) // 2] if sizes else 0, "ours": ours})
            if len(keep) < 12:
                keep.append({k: g.get(k) for k in ("uuid", "difficulty", "time_limit", "encoded_matrix", "miner_ans",
                                                    "miner_coldkeys", "miner_uids", "miner_rewards", "miner_diversity")})
        out["compare"] = compare
        json.dump(keep, open("out/cliq_graphs.json", "w"))
        out["ok"] = True
    except Exception:
        out["err"] = traceback.format_exc()[-2000:]
    return out


if __name__ == "__main__":
    os.makedirs("out", exist_ok=True)
    result = main()
    json.dump(result, open("out/cliq.json", "w"), default=str)
    print("ok", result.get("ok"), "rows", result.get("rows"), result.get("err", "")[-400:])
