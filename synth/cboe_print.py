"""Print recent daily closes of CBOE volatility indices (VIX, VXN, GVZ, OVX, VIX9D, VIX1D) as CSV lines in the log."""
import urllib.request

for ix in ("VIX", "VIX9D", "VIX1D", "VXN", "GVZ", "OVX"):
    u = f"https://cdn.cboe.com/api/global/us_indices/daily_prices/{ix}_History.csv"
    try:
        req = urllib.request.Request(u, headers={"User-Agent": "Mozilla/5.0 sn50-research"})
        lines = urllib.request.urlopen(req, timeout=30).read().decode().strip().splitlines()
        print(f"##{ix} header {lines[0]} rows {len(lines) - 1}")
        for ln in lines[-90:]:
            print(f"#{ix},{ln}")
    except Exception as e:
        print(f"##{ix} FAIL {type(e).__name__} {e}")
