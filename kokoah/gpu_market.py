"""Read-only snapshot of public GPU marketplace offers (no account, no keys): Vast.ai search API.
Looks for 90GB+ GPUs (RTX PRO 6000, B200, B300, H200, H100 NVL) that can be rented right now.
Output: stats/gpu_market.json and one "GPUMARKET" line per offer group on stdout.
"""
import json
import os
import urllib.parse
import urllib.request

UA = {"User-Agent": "Mozilla/5.0", "Content-Type": "application/json", "Accept": "application/json"}


def req(url, body=None, method=None):
    data = json.dumps(body).encode() if body is not None else None
    r = urllib.request.Request(url, data=data, headers=UA, method=method or ("POST" if data else "GET"))
    with urllib.request.urlopen(r, timeout=60) as resp:
        return json.load(resp)


def vast():
    q = {"gpu_ram": {"gte": 80000}, "rentable": {"eq": True}, "rented": {"eq": False},
         "type": "on-demand", "order": [["dph_total", "asc"]], "limit": 1000, "allocated_storage": 250}
    errors = []
    for attempt in ("put", "post", "get"):
        try:
            if attempt == "get":
                url = "https://console.vast.ai/api/v0/bundles/?q=" + urllib.parse.quote(json.dumps(q))
                return req(url), errors
            if attempt == "put":
                return req("https://console.vast.ai/api/v0/search/asks/", {"q": q}, method="PUT"), errors
            return req("https://console.vast.ai/api/v0/bundles/", q, method="POST"), errors
        except Exception as e:
            errors.append(f"{attempt}: {e!r}"[:300])
    return None, errors


def main():
    out = {}
    data, errs = vast()
    out["vast_errors"] = errs
    offers = (data or {}).get("offers") or []
    keep = ("id", "gpu_name", "num_gpus", "gpu_ram", "dph_total", "dph_base", "reliability2", "reliability",
            "verification", "verified", "geolocation", "inet_down", "inet_up", "direct_port_count", "static_ip",
            "public_ipaddr", "cuda_max_good", "driver_version", "vms_enabled", "is_vm_deverified", "cpu_cores_effective",
            "cpu_ram", "disk_space", "duration", "min_bid", "hosting_type", "datacenter", "gpu_frac", "machine_id",
            "storage_cost", "inet_down_cost", "inet_up_cost", "compute_cap")
    rows = [{k: o.get(k) for k in keep} for o in offers]
    out["vast_count"] = len(rows)
    out["vast"] = rows
    os.makedirs("stats", exist_ok=True)
    with open("stats/gpu_market.json", "w") as fh:
        json.dump(out, fh)
    print("GPUMARKET errors", json.dumps(errs)[:600])
    groups = {}
    for r in rows:
        k = (str(r.get("gpu_name")), int(r.get("num_gpus") or 0))
        groups.setdefault(k, []).append(r)
    for (name, n), rs in sorted(groups.items(), key=lambda kv: (kv[0][0], kv[0][1])):
        rs.sort(key=lambda r: r.get("dph_total") or 9e9)
        best = [{"dph": round(r.get("dph_total") or 0, 3), "per_gpu": round((r.get("dph_total") or 0) / max(n, 1), 3),
                 "rel": round(r.get("reliability2") or r.get("reliability") or 0, 4), "ver": r.get("verification"),
                 "geo": r.get("geolocation"), "dc": r.get("datacenter") or r.get("hosting_type"), "ports": r.get("direct_port_count"),
                 "static": r.get("static_ip"), "vm": r.get("vms_enabled"), "cuda": r.get("cuda_max_good"),
                 "drv": r.get("driver_version"), "disk": r.get("disk_space"), "dur_d": round((r.get("duration") or 0) / 86400, 1)}
                for r in rs[:6]]
        print("GPUMARKET", json.dumps({"gpu": name, "n": n, "offers": len(rs), "cheapest": best}))


if __name__ == "__main__":
    main()
