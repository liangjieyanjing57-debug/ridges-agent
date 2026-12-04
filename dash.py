"""Pull MVTRX (SN79) per-UID metrics from the public Grafana (VictoriaMetrics proxy) and the chain.
Output: out/dash.json (dashboard metrics) and out/chain.json (metagraph, prices)."""
import asyncio
import json
import os
import re
import time
import traceback
import urllib.parse
import urllib.request

BASE = ("https://taos.simulate.trading/api/datasources/proxy/uid/"
        "c7665619-8b04-4227-9882-a44e8dad57a6/api/v1/")
NET = os.environ.get("NETUID", "79")


def get(path, params):
    url = BASE + path + "?" + urllib.parse.urlencode(params, doseq=True)
    err = None
    for i in range(4):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "research/1"})
            with urllib.request.urlopen(req, timeout=120) as r:
                return json.load(r)
        except Exception as e:
            err = repr(e)[:300]
            time.sleep(3 * (i + 1))
    return {"error": err, "url": url}


def dashboard():
    out = {"t": time.time()}
    sel = 'miner_gauges{netuid="%s"}' % NET
    out["gauge_names"] = get("label/miner_gauge_name/values", {"match[]": sel})
    out["metric_names"] = get("label/__name__/values", {"match[]": '{netuid="%s"}' % NET})
    out["labels"] = get("labels", {"match[]": sel})
    out["sample_series"] = get("series", {"match[]": 'miner_gauges{netuid="%s",miner_gauge_name="debeta_making_share"}' % NET})
    names = out["gauge_names"].get("data") or []
    print("gauge names:", len(names), flush=True)
    out["gauges"] = {}
    for n in names:
        out["gauges"][n] = get("query", {"query": 'miner_gauges{netuid="%s",miner_gauge_name="%s"}' % (NET, n)})
    # other metric families: label sets and instant values (bounded)
    out["other"] = {}
    for m in out["metric_names"].get("data") or []:
        if m == "miner_gauges":
            continue
        cnt = get("query", {"query": 'count({__name__="%s",netuid="%s"})' % (m, NET)})
        try:
            k = int(float(cnt["data"]["result"][0]["value"][1]))
        except Exception:
            k = -1
        entry = {"count": k}
        if 0 < k <= 6000:
            entry["vals"] = get("query", {"query": '{__name__="%s",netuid="%s"}' % (m, NET)})
        out["other"][m] = entry
    # 24h history of the pay-relevant gauges, per agent (max over validators/sims)
    end = int(time.time())
    start = end - 86400
    pat = re.compile(r"making|skill|ladder|score|tether|counterparty|presence|books|notional|eligib|share|rank")
    out["range"] = {}
    for n in names:
        if not pat.search(n):
            continue
        out["range"][n] = get("query_range", {
            "query": 'max by (agent_id) (miner_gauges{netuid="%s",miner_gauge_name="%s"})' % (NET, n),
            "start": start, "end": end, "step": 900})
    return out


def plain(o):
    if hasattr(o, "tao") and not isinstance(o, (int, float, str)):
        try:
            return float(o.tao)
        except Exception:
            pass
    if hasattr(o, "__dict__"):
        return {k: v for k, v in vars(o).items() if not k.startswith("_") and k != "raw"}
    return str(o)


async def chain():
    import bittensor as bt
    out = {"t": time.time()}
    try:
        req = urllib.request.Request("https://api.coingecko.com/api/v3/simple/price?ids=bittensor&vs_currencies=usd,jpy",
                                     headers={"User-Agent": "scan/1"})
        out["coingecko"] = json.loads(urllib.request.urlopen(req, timeout=30).read())
    except Exception as e:
        out["coingecko_err"] = repr(e)
    async with bt.Client("finney") as c:
        out["block"] = await c.block()
        prices = await c.read("alpha_prices")
        out["price"] = prices.get(int(NET))
        ew = await c.read("subnet_emission_weights", netuid=int(NET))
        out["shares"] = getattr(ew, "shares", None) if ew else None
        mg = await c.read("metagraph", netuid=int(NET))
        skip = {"axons", "weights", "bonds", "identities", "neuron_certificates"}
        out["mg"] = {k: v for k, v in (mg or {}).items() if k not in skip}
        try:
            out["burn"] = plain(await c.read("burn", netuid=int(NET)))
        except Exception as e:
            out["burn_err"] = repr(e)[:300]
    return out


def main():
    os.makedirs("out", exist_ok=True)
    try:
        d = dashboard()
    except Exception:
        d = {"error": traceback.format_exc()}
    json.dump(d, open("out/dash.json", "w"))
    print("dashboard done", flush=True)
    try:
        ch = asyncio.run(chain())
    except Exception:
        ch = {"error": traceback.format_exc()}
    json.dump(ch, open("out/chain.json", "w"), default=plain)
    print("chain done", flush=True)


if __name__ == "__main__":
    main()
