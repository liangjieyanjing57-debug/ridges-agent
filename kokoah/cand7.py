"""SN5 go-live check: is our miner registered, advertised on chain, and reachable from outside? Public data only (coldkey is public)."""
import asyncio, ipaddress, json, os, urllib.request

OUR_CK = "5EqJSjjCf3Pc94por5ep4sNyUCUVtuVCqkzQNLKVasSA5tgo"
os.makedirs("stats/cand3", exist_ok=True)


def f(x):
    try:
        return float(getattr(x, "tao", x) or 0)
    except Exception:
        try:
            return float(str(x))
        except Exception:
            return 0.0


def ip_port(ax):
    ip = port = None
    if isinstance(ax, dict):
        ip, port = ax.get("ip"), ax.get("port")
    else:
        ip, port = getattr(ax, "ip", None), getattr(ax, "port", None)
    try:
        if isinstance(ip, int) or (isinstance(ip, str) and ip.isdigit()):
            ip = str(ipaddress.ip_address(int(ip)))
    except Exception:
        pass
    return ip, port


def probe(ip, port):
    if not ip or not port or ip in ("0.0.0.0",):
        return "no-axon"
    try:
        with urllib.request.urlopen(f"http://{ip}:{port}/health", timeout=10) as r:
            return f"{r.status} {r.read(200).decode(errors='replace')}"
    except Exception as e:
        return f"ERR {type(e).__name__}: {str(e)[:120]}"


def dash(our_hks):
    """Per-validator 24 h aggregates from the public Hone dashboard, summed for our hotkeys."""
    import urllib.parse
    def get(u, t=60):
        with urllib.request.urlopen(urllib.request.Request(u, headers={"User-Agent": "Mozilla/5.0 (research)"}), timeout=t) as r:
            return json.loads(r.read())
    tot = {"attempts": 0, "verdicts": 0, "passes": 0, "validators_seen": 0, "lat_ms": []}
    try:
        cfg = get("https://honedashboard.com/api/config")
    except Exception as e:
        print("SN5LIVE DASH config fail", repr(e)[:120]); return tot
    for v in cfg.get("validators", []):
        q = urllib.parse.urlencode({"validator": v["hotkey"], "window_minutes": 1440})
        try:
            rows = get(f"https://honedashboard.com/api/aggregates?{q}").get("aggregates", [])
        except Exception as e:
            print("SN5LIVE DASH fail", v.get("name"), repr(e)[:80]); continue
        for r in rows:
            if r.get("hotkey") in our_hks:
                a, vd, ps = r.get("attempts_in_window") or 0, r.get("verdicts_received") or 0, r.get("passes") or 0
                tot["attempts"] += a; tot["verdicts"] += vd; tot["passes"] += ps
                if a: tot["validators_seen"] += 1
                if r.get("median_latency_ms"): tot["lat_ms"].append(r["median_latency_ms"])
                print("SN5LIVE DASH", v.get("name"), "uid", r.get("uid"), "attempts", a, "verdicts", vd, "passes", ps,
                      "acc", r.get("accuracy"), "lat_ms", r.get("median_latency_ms"), "last", r.get("last_evaluated_at"))
    acc = tot["passes"] / tot["verdicts"] if tot["verdicts"] else None
    print("SN5LIVE DASH TOTAL attempts", tot["attempts"], "verdicts", tot["verdicts"], "passes", tot["passes"], "acc", acc,
          "validators_with_attempts", tot["validators_seen"])
    return tot


async def main():
    import bittensor as bt
    async with bt.Client("finney") as c:
        prices = await c.read("alpha_prices")
        try:
            pr = await c.read("tao_usd_price"); usd = pr.get("feed_usd") or pr.get("accepted_usd")
        except Exception:
            usd = None
        m = await c.read("metagraph", netuid=5)
        g = m.get
        n = len(g("hotkeys") or [])
        block = f(g("block"))
        cols = {k: (g(k) or []) for k in ("hotkeys", "coldkeys", "axons", "active", "block_at_registration", "pruning_score", "emission", "last_update")}
        imm = f(g("immunity_period"))
        print("SN5LIVE block", block, "burn_tao", f(g("burn")) / 1e9, "immunity", imm, "n", n)
        ours = [i for i in range(n) if str(cols["coldkeys"][i]) == OUR_CK]
        out = {"block": block, "burn_tao": f(g("burn")) / 1e9, "ours": []}
        for i in ours:
            ax = cols["axons"][i] if i < len(cols["axons"]) else None
            ip, port = ip_port(ax)
            age = (block - f(cols["block_at_registration"][i])) / 7200
            masked = ".".join(str(ip).split(".")[:2]) + ".x.x" if ip else None
            row = {"uid": i, "hk": str(cols["hotkeys"][i]), "ip_masked": masked, "port": port,
                   "age_days": round(age, 3), "immune_left_h": round(max(0.0, imm - (block - f(cols["block_at_registration"][i]))) * 12 / 3600, 1),
                   "probe": probe(ip, port)}
            out["ours"].append(row)
            print("SN5LIVE OURS uid", i, "hk", row["hk"], "port", port, "age_d", row["age_days"], "immune_left_h", row["immune_left_h"], "probe", row["probe"])
            print("SN5LIVE OURS ip", masked, "axon_type", type(ax).__name__)
        if not ours:
            print("SN5LIVE OURS none registered under our coldkey")
        # control: probe a few other miners so a failure on ours can be told apart from a runner-side block
        done = 0
        for i in range(n):
            if i in ours or done >= 4:
                continue
            ip, port = ip_port(cols["axons"][i] if i < len(cols["axons"]) else None)
            if ip and port and ip != "0.0.0.0":
                print("SN5LIVE CONTROL uid", i, "port", port, "probe", probe(ip, port)[:80])
                done += 1
        # pay and pruning line: $/day per UID, rank among paid UIDs, lowest pay among non-immune UIDs
        tempo = f(g("tempo")) or 360
        px = f(prices.get(5)); per_day = 7200 / (tempo + 1)
        pay = [f(cols["emission"][i]) / 1e9 * per_day * px * (usd or 0) if i < len(cols["emission"]) else 0.0 for i in range(n)]
        age_blocks = [block - f(cols["block_at_registration"][i]) for i in range(n)]
        nonimm = sorted(pay[i] for i in range(n) if age_blocks[i] >= imm and pay[i] > 0)
        ranked = sorted(range(n), key=lambda i: -pay[i])
        for i in ours:
            print("SN5LIVE PAY uid", i, "usd_day", round(pay[i], 2), "rank", ranked.index(i) + 1, "of", n)
        print("SN5LIVE PRUNE_LINE lowest_nonimmune_usd_day", [round(x, 2) for x in nonimm[:5]], "usd", usd, "px", px)
        out["pay"] = {str(i): pay[i] for i in ours}
        out["dash"] = dash({str(cols["hotkeys"][i]) for i in ours})
        json.dump(out, open("stats/cand3/sn5_live.json", "w"))


asyncio.run(main())
