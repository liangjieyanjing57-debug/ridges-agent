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


async def main():
    import bittensor as bt
    async with bt.Client("finney") as c:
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
        json.dump(out, open("stats/cand3/sn5_live.json", "w"))


asyncio.run(main())
