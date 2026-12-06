"""Daily watch of Bittensor subnets (runs on GitHub Actions, read-only, no keys).

What it records every day:
  * every subnet: miner pool in USD/day, the share that does not reach outside miners
    (burned or kept by the owner), earners, newcomer pay, registration cost
  * SN78 Sentinel: owner (uid 0) share of incentive, outside uids with incentive,
    uids that published an endpoint, and how many of those sit in Google Cloud ranges
  * SN11 TrajectoryRL: pool, earners, newcomer pay

It raises an alert (a GitHub issue, opened by the workflow) when
  * SN78 starts paying outside miners (uid 0 share below 99%, or any outside uid earns), or
  * a subnet with a pool of $1,000/day or more stops burning a large part of it
    (the unpaid share falls by 30 points or more from the previous day).

Usage: python watch/watch.py            (reads the chain)
       python watch/watch.py SNAP.json  (re-uses a saved snapshot, for testing)
Outputs: out/today.json, out/history.csv, out/summary.md, and when something changed
         out/alert_title.txt + out/alert_body.md (and alert=1 in $GITHUB_OUTPUT).
"""
import asyncio
import csv
import ipaddress
import json
import os
import statistics
import sys
import time
import traceback
import urllib.request

DAY_BLOCKS = 7200
SENTINEL = 78
TRAJ = 11
AXON_NETS = {SENTINEL, TRAJ}
KEEP = {"hotkeys", "coldkeys", "emission", "dividends", "incentives", "block_at_registration",
        "validator_permit", "owner_hotkey", "owner_coldkey", "tempo", "alpha_out_emission", "burn",
        "immunity_period", "num_uids", "max_uids", "network_registered_at"}
POOL_MIN_ALERT = 1000.0
DROP_ALERT = 0.30


def plain(o):
    if hasattr(o, "tao") and not isinstance(o, (int, float, str)):
        try:
            return float(o.tao)
        except Exception:
            pass
    if hasattr(o, "__dict__"):
        return {k: v for k, v in vars(o).items() if not k.startswith("_") and k != "raw"}
    return str(o)


def http_json(url):
    req = urllib.request.Request(url, headers={"User-Agent": "daily-watch/1"})
    return json.loads(urllib.request.urlopen(req, timeout=40).read())


async def read_chain():
    import bittensor as bt

    out = {"started": time.time()}
    try:
        out["coingecko"] = http_json("https://api.coingecko.com/api/v3/simple/price?ids=bittensor&vs_currencies=usd,jpy")
    except Exception as e:
        out["coingecko_err"] = repr(e)[:200]
    async with bt.Client("finney") as c:
        out["block"] = await c.block()
        prices = await c.read("alpha_prices")
        try:
            out["tao_usd_chain"] = plain(await c.read("tao_usd_price"))
        except Exception as e:
            out["tao_usd_err"] = repr(e)[:200]
        names = await c.read("subnet_names")
        subs = await c.read("subnets")
        sem = asyncio.Semaphore(6)

        async def one(s):
            async with sem:
                row = {"netuid": s.netuid, "name": names.get(s.netuid), "price": prices.get(s.netuid)}
                for _ in range(3):
                    try:
                        ew = await c.read("subnet_emission_weights", netuid=s.netuid)
                        row["shares"] = getattr(ew, "shares", None) if ew else None
                        break
                    except Exception as e:
                        row["shares_err"] = repr(e)[:200]
                        await asyncio.sleep(2)
                for _ in range(3):
                    try:
                        mg = await c.read("metagraph", netuid=s.netuid) or {}
                        row["mg"] = {k: v for k, v in mg.items() if k in KEEP or (k == "axons" and s.netuid in AXON_NETS)}
                        row.pop("mg_err", None)
                        break
                    except Exception as e:
                        row["mg_err"] = repr(e)[:200]
                        await asyncio.sleep(3)
                return row

        rows = await asyncio.gather(*[one(s) for s in subs if s.netuid != 0], return_exceptions=True)
        out["subnets"] = [r if isinstance(r, dict) else {"error": repr(r)[:200]} for r in rows]
    return json.loads(json.dumps(out, default=plain))


def tao_usd(snap):
    try:
        return float(snap["coingecko"]["bittensor"]["usd"])
    except Exception:
        pass
    t = snap.get("tao_usd_chain")
    if isinstance(t, dict):
        for k in ("accepted_usd", "usd", "price"):
            if isinstance(t.get(k), (int, float)):
                return float(t[k])
    return None


def axon_ip_port(a):
    if isinstance(a, dict):
        ip, port = a.get("ip"), a.get("port")
    else:
        ip, port = getattr(a, "ip", None), getattr(a, "port", None)
    try:
        if isinstance(ip, int):
            ip = str(ipaddress.ip_address(ip)) if ip else "0.0.0.0"
        ip = str(ip or "0.0.0.0")
        if ip in ("0.0.0.0", "0", "::", "None"):
            return None, None
        return ipaddress.ip_address(ip), int(port or 0)
    except Exception:
        return None, None


def gcp_ranges():
    try:
        data = http_json("https://www.gstatic.com/ipranges/cloud.json")
        return [ipaddress.ip_network(p["ipv4Prefix"]) for p in data.get("prefixes", []) if "ipv4Prefix" in p]
    except Exception:
        return None


def summarize(snap, gcp):
    usd = tao_usd(snap)
    block = snap.get("block")
    res = {"block": block, "tao_usd": usd, "time_utc": time.strftime("%FT%TZ", time.gmtime()), "subnets": {}}
    for x in snap.get("subnets", []):
        mg = x.get("mg") or {}
        if not mg or not mg.get("hotkeys") or not x.get("shares") or not usd:
            continue
        n = x["netuid"]
        price = float(x.get("price") or 0)
        sh = x["shares"]
        full = DAY_BLOCKS * float(mg["alpha_out_emission"]) / 1e9 * float(sh.get("miner", 0)) * price * usd
        if full <= 0:
            continue
        f = DAY_BLOCKS / (int(mg["tempo"]) + 1) / 1e9 * price * usd
        hk, ck = mg["hotkeys"], mg["coldkeys"]
        em, dv, inc, reg = mg["emission"], mg["dividends"], mg["incentives"], mg["block_at_registration"]
        ohk, ock = mg.get("owner_hotkey"), mg.get("owner_coldkey")
        pays, newp = [], []
        paid = 0.0
        for i in range(len(hk)):
            if dv[i] > 0 or hk[i] == ohk or ck[i] == ock:
                continue
            v = float(em[i]) * f
            paid += v
            if em[i] > 0:
                pays.append(v)
                if block and block - int(reg[i]) < 7 * DAY_BLOCKS:
                    newp.append(v)
        tot_inc = float(sum(inc)) or 1.0
        own_inc = sum(float(inc[i]) for i in range(len(hk)) if hk[i] == ohk) / tot_inc
        r = {
            "name": x.get("name"),
            "pool": round(full, 1),
            "unpaid": round(max(0.0, 1 - paid / full), 3),
            "owner_inc": round(own_inc, 3),
            "earners": len(pays),
            "med": round(statistics.median(pays), 2) if pays else 0.0,
            "new": len(newp),
            "new_med": round(statistics.median(newp), 2) if newp else 0.0,
            "reg_tao": round(float(mg.get("burn") or 0) / 1e9, 4),
            "uids": mg.get("num_uids"),
            "age_days": round((block - int(mg.get("network_registered_at") or block)) / DAY_BLOCKS, 1) if block else None,
        }
        if n in AXON_NETS and "axons" in mg:
            served = []
            for i, a in enumerate(mg["axons"] or []):
                ip, port = axon_ip_port(a)
                if ip is not None and hk[i] != ohk:
                    served.append((i, ip, port))
            r["served"] = len(served)
            r["served_coldkeys"] = len({ck[i] for i, _, _ in served})
            r["served_ips"] = len({str(ip) for _, ip, _ in served})
            r["served_port_8091"] = sum(1 for _, _, p in served if p == 8091)
            if gcp is not None:
                r["served_in_gcp"] = sum(1 for _, ip, _ in served if ip.version == 4 and any(ip in netw for netw in gcp))
            r["outside_with_incentive"] = sum(1 for i in range(len(hk)) if hk[i] != ohk and ck[i] != ock and inc[i] > 0)
        res["subnets"][str(n)] = r
    return res


def alerts(today, prev):
    msgs = []
    t78 = today["subnets"].get(str(SENTINEL))
    p78 = (prev or {}).get("subnets", {}).get(str(SENTINEL)) if prev else None
    if t78:
        opened = t78["owner_inc"] < 0.99 or t78.get("outside_with_incentive", 0) > 0
        was_open = bool(p78) and (p78["owner_inc"] < 0.99 or p78.get("outside_with_incentive", 0) > 0)
        if opened and not was_open:
            msgs.append(("SN78 Sentinel", f"SN78 Sentinel が外部マイナーへの支払いを始めた（運営UIDの取り分 {p78['owner_inc'] if p78 else '?'} → {t78['owner_inc']}、報酬を受けた外部UID {t78.get('outside_with_incentive', 0)}、マイナー報酬 ${t78['pool']:,.0f}/日）"))
    if prev:
        for n, r in today["subnets"].items():
            p = prev.get("subnets", {}).get(n)
            if not p or r["pool"] < POOL_MIN_ALERT:
                continue
            if p["unpaid"] >= 0.5 and r["unpaid"] <= p["unpaid"] - DROP_ALERT:
                freed = (p["unpaid"] - r["unpaid"]) * r["pool"]
                msgs.append((f"SN{n} {r['name']}", f"SN{n} {r['name']}: 外部マイナーに届かない割合 {p['unpaid']:.0%} → {r['unpaid']:.0%}（約${freed:,.0f}/日が新たに支払いへ。報酬あり {p['earners']} → {r['earners']} UID、新規の中央値 ${r['new_med']}/日、登録 {r['reg_tao']} TAO）"))
    return msgs


def write_outputs(today, prev, msgs, outdir="out", prev_hist=None):
    os.makedirs(outdir, exist_ok=True)
    with open(os.path.join(outdir, "today.json"), "w") as fh:
        json.dump(today, fh)
    s78 = today["subnets"].get(str(SENTINEL), {})
    s11 = today["subnets"].get(str(TRAJ), {})
    row = {"date_utc": today["time_utc"][:10], "block": today["block"], "tao_usd": today["tao_usd"],
           "sn78_pool": s78.get("pool"), "sn78_owner_inc": s78.get("owner_inc"), "sn78_outside_paid": s78.get("outside_with_incentive"),
           "sn78_served": s78.get("served"), "sn78_served_coldkeys": s78.get("served_coldkeys"), "sn78_served_in_gcp": s78.get("served_in_gcp"),
           "sn78_reg_tao": s78.get("reg_tao"), "sn11_pool": s11.get("pool"), "sn11_earners": s11.get("earners"),
           "sn11_new_med": s11.get("new_med"), "sn11_reg_tao": s11.get("reg_tao"), "alerts": len(msgs)}
    hist_rows = []
    if prev_hist and os.path.exists(prev_hist):
        with open(prev_hist) as fh:
            hist_rows = list(csv.DictReader(fh))
    hist_rows = [h for h in hist_rows if h.get("date_utc") != row["date_utc"]] + [row]
    with open(os.path.join(outdir, "history.csv"), "w", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=list(row.keys()))
        w.writeheader()
        for h in hist_rows:
            w.writerow({k: h.get(k) for k in row})
    biggest_unpaid = sorted(((n, r) for n, r in today["subnets"].items() if r["pool"] >= POOL_MIN_ALERT),
                            key=lambda kv: -kv[1]["unpaid"] * kv[1]["pool"])[:10]
    young = sorted(((n, r) for n, r in today["subnets"].items() if (r.get("age_days") or 99) <= 3), key=lambda kv: kv[1]["age_days"])
    lines = [f"# 毎日の記録 {today['time_utc']}（block {today['block']}、TAO ${today['tao_usd']}）", ""]
    lines.append(f"- SN78 Sentinel: マイナー報酬 ${s78.get('pool', 0):,.0f}/日、運営UIDの取り分 {s78.get('owner_inc')}、報酬を受けた外部UID {s78.get('outside_with_incentive')}、接続先を公開したUID {s78.get('served')}（財布 {s78.get('served_coldkeys')}、Google Cloud内 {s78.get('served_in_gcp')}）、登録 {s78.get('reg_tao')} TAO")
    lines.append(f"- SN11 TrajectoryRL: マイナー報酬 ${s11.get('pool', 0):,.0f}/日、報酬あり {s11.get('earners')} UID、新規の中央値 ${s11.get('new_med')}/日、登録 {s11.get('reg_tao')} TAO")
    lines.append("")
    lines.append("## 外部マイナーに届いていない額が大きいサブネット（上位10）")
    for n, r in biggest_unpaid:
        lines.append(f"- SN{n} {r['name']}: 報酬 ${r['pool']:,.0f}/日のうち {r['unpaid']:.0%} が未払い（約${r['unpaid']*r['pool']:,.0f}/日）、報酬あり {r['earners']} UID")
    if young:
        lines.append("")
        lines.append("## 開始3日以内のサブネット")
        for n, r in young:
            lines.append(f"- SN{n} {r['name']}: 開始{r['age_days']}日、報酬 ${r['pool']:,.0f}/日、報酬あり {r['earners']} UID、新規の中央値 ${r['new_med']}/日、登録 {r['reg_tao']} TAO")
    with open(os.path.join(outdir, "summary.md"), "w") as fh:
        fh.write("\n".join(lines) + "\n")
    if msgs:
        title = "【変化あり】" + " / ".join(t for t, _ in msgs)[:200]
        body = ["毎日の記録で変化を検知しました。", ""] + [f"- {m}" for _, m in msgs] + ["", "（この通知は watch/watch.py が自動で作成。チェーンを読むだけで、お金や鍵は使っていません）"]
        with open(os.path.join(outdir, "alert_title.txt"), "w") as fh:
            fh.write(title)
        with open(os.path.join(outdir, "alert_body.md"), "w") as fh:
            fh.write("\n".join(body) + "\n")
    gh_out = os.environ.get("GITHUB_OUTPUT")
    if gh_out:
        with open(gh_out, "a") as fh:
            fh.write(f"alert={'1' if msgs else '0'}\n")


def main():
    if len(sys.argv) > 1:
        with open(sys.argv[1]) as fh:
            snap = json.load(fh)
    else:
        snap = asyncio.run(read_chain())
    gcp = gcp_ranges()
    today = summarize(snap, gcp)
    prev = None
    if os.path.exists("prev/latest.json"):
        try:
            with open("prev/latest.json") as fh:
                prev = json.load(fh)
        except Exception:
            prev = None
    msgs = alerts(today, prev)
    write_outputs(today, prev, msgs, prev_hist="prev/history.csv")
    print(open("out/summary.md").read())
    print("alerts:", len(msgs))


if __name__ == "__main__":
    try:
        main()
    except Exception:
        traceback.print_exc()
        sys.exit(1)
