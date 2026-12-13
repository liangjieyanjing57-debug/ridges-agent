"""Read-only SN28 (gm) market snapshot from the public finalized-epoch bucket
(s3.gra.io.cloud.ovh.net/gm-mainnet, public-read, no keys). Per product: traffic value, miners, discounts.
Output: stats/sn28_market.json and "SN28MKT" lines on stdout.
"""
import collections
import json
import os
import urllib.request

BASE = "https://gm-mainnet.s3.gra.io.cloud.ovh.net/v1/finalized"


def get(url, as_json=True):
    try:
        r = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
        with urllib.request.urlopen(r, timeout=40) as resp:
            b = resp.read()
        return json.loads(b) if as_json else b.decode("utf-8", "replace")
    except Exception as e:
        return {"_error": repr(e)[:200]} if as_json else None


def main():
    # find the newest finalized epoch near the current block (epoch = block // 361 style)
    head = None
    try:
        import subprocess  # noqa: F401
    except Exception:
        pass
    start = int(os.environ.get("SN28_EPOCH_GUESS", "0"))
    if not start:
        ern = get("https://registry.saygm.com/miners/5HTXLZzzSVzuhm5FShKt5X8XZhPJQsRvEgCnwxBAhMmQJrLs/earnings?limit=3")
        try:
            start = int(ern["epochs"][0]["epoch_id"]) + 1
        except Exception:
            start = 26915
        print("SN28MKT latest earnings epoch guess", start - 1, json.dumps(ern)[:300])
    try:
        print("SN28MKT earnings_epoch_full", json.dumps(ern["epochs"][0])[:1500])
    except Exception:
        pass
    for probe in (f"https://gm-mainnet.s3.gra.io.cloud.ovh.net/v1/finalized/epoch={start - 1}/epoch_summary.json",
                  f"https://gm-mainnet.s3.gra.io.cloud.ovh.net/v1/finalized/epoch={start - 2}/epoch_summary.json",
                  f"https://s3.gra.io.cloud.ovh.net/gm-mainnet/v1/finalized/epoch={start - 2}/epoch_summary.json",
                  "https://gm-mainnet.s3.gra.io.cloud.ovh.net/?prefix=v1/finalized/&max-keys=5"):
        t = get(probe, as_json=False)
        print("SN28MKT probe", probe, (t or "None")[:300])
    for url in ("https://llm.chutes.ai/v1/models", "https://api.deepinfra.com/models/list"):
        t = get(url, as_json=False)
        os.makedirs("stats", exist_ok=True)
        if t:
            open("stats/" + url.split("//")[1].split("/")[0] + "_models.json", "w").write(t)
        print("SN28MKT upstream", url, (t or "None")[:200])
    epochs = []
    for e in range(start, start - 60, -1):
        s = get(f"{BASE}/epoch={e}/epoch_summary.json")
        if isinstance(s, dict) and "_error" not in s:
            epochs.append((e, s))
            if head is None:
                head = e
        if len(epochs) >= 20:
            break
    out = {"head": head, "epochs": []}
    per_prod = collections.defaultdict(lambda: {"earn": 0, "sur": 0, "req": 0, "miners": set(), "rows": 0})
    per_miner = collections.defaultdict(lambda: {"earn": 0, "req": 0})
    sample_keys = None
    disc = {}
    for e, s in epochs:
        txt = get(f"{BASE}/epoch={e}/aggregated.jsonl", as_json=False)
        rows = []
        if txt:
            for line in txt.splitlines():
                line = line.strip()
                if line:
                    try:
                        rows.append(json.loads(line))
                    except Exception:
                        pass
        if rows and sample_keys is None:
            sample_keys = rows[0]
        for r in rows:
            pr = r.get("product") or {}
            prov = pr.get("provider") or r.get("provider")
            model = pr.get("model") or r.get("model")
            tot = r.get("totals") or {}
            kk = f"{prov}/{model}"
            dd = disc.setdefault(kk, [])
            dd.append((int(r.get("miner_discount_bp") or 0), int(r.get("earnings_ndollars") or 0), int(tot.get("input_tokens") or 0),
                       int(tot.get("output_tokens") or 0), int(tot.get("cache_read_tokens") or 0)))
            k = f"{prov}/{model}"
            earn = int(r.get("earnings_ndollars") or 0)
            sur = int(r.get("surcharge_ndollars") or 0)
            req = int(r.get("successful_requests") or 0)
            mid = r.get("miner_id") or r.get("miner_hotkey")
            p = per_prod[k]
            p["earn"] += earn; p["sur"] += sur; p["req"] += req; p["miners"].add(mid); p["rows"] += 1
            per_miner[mid]["earn"] += earn; per_miner[mid]["req"] += req
        out["epochs"].append({"epoch": e, "summary": s, "rows": len(rows)})
    n = max(len(epochs), 1)
    prods = sorted(((k, v) for k, v in per_prod.items()), key=lambda kv: -kv[1]["earn"])
    out["per_product"] = [{"product": k, "earn_usd_per_epoch": round(v["earn"] / 1e9 / n, 3),
                           "sur_usd_per_epoch": round(v["sur"] / 1e9 / n, 3), "req_per_epoch": round(v["req"] / n, 1),
                           "miners": len(v["miners"])} for k, v in prods]
    out["per_miner"] = sorted(({"miner": m, "earn_usd_per_epoch": round(v["earn"] / 1e9 / n, 3),
                                "req_per_epoch": round(v["req"] / n, 1)} for m, v in per_miner.items()),
                              key=lambda r: -r["earn_usd_per_epoch"])
    out["sample_row"] = sample_keys
    dsum = []
    for k, lst in disc.items():
        e = sum(x[1] for x in lst)
        if not e:
            continue
        # earnings-weighted discount quantiles
        lst2 = sorted(lst, key=lambda x: x[0])
        acc = 0; q = {}
        for bp, earn, *_ in lst2:
            acc += earn
            for qq in (0.1, 0.5, 0.9):
                if qq not in q and acc >= qq * e:
                    q[qq] = bp
        dsum.append({"product": k, "earn_usd_per_epoch": round(e / 1e9 / n, 3), "rows": len(lst),
                     "disc_p10": q.get(0.1), "disc_p50": q.get(0.5), "disc_p90": q.get(0.9),
                     "in_tok": sum(x[2] for x in lst) // n, "out_tok": sum(x[3] for x in lst) // n, "cache_tok": sum(x[4] for x in lst) // n})
    dsum.sort(key=lambda r: -r["earn_usd_per_epoch"])
    out["discounts"] = dsum
    for r in dsum[:40]:
        print("SN28MKT disc", json.dumps(r))
    os.makedirs("stats", exist_ok=True)
    with open("stats/sn28_market.json", "w") as fh:
        json.dump(out, fh, default=str)
    print("SN28MKT head", head, "epochs", len(epochs))
    print("SN28MKT sample_row", json.dumps(sample_keys, default=str)[:1500])
    if epochs:
        print("SN28MKT summary", json.dumps(epochs[0][1], default=str)[:1500])
    for p in out["per_product"][:40]:
        print("SN28MKT prod", json.dumps(p))
    print("SN28MKT miners", len(out["per_miner"]), json.dumps(out["per_miner"][:15]))


if __name__ == "__main__":
    main()
