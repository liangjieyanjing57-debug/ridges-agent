"""SEC EDGAR filings (form, acceptance time) for the companies behind the equity-type SN50 assets, Nov 15 - Dec 21 2026."""
import json, urllib.request
CIK = {"AAPL": "0000320193", "NVDA": "0001045810", "GOOGL": "0001652044", "TSLA": "0001318605"}
UA = {"User-Agent": "sn50-research ryosuke-research@example.com", "Accept-Encoding": "identity"}
for t, c in CIK.items():
    try:
        d = json.loads(urllib.request.urlopen(urllib.request.Request(f"https://data.sec.gov/submissions/CIK{c}.json", headers=UA), timeout=30).read())
        r = d["filings"]["recent"]
        rows = [(r["acceptanceDateTime"][i], r["form"][i], r.get("items", [""] * len(r["form"]))[i]) for i in range(len(r["form"]))
                if "2026-11-15" <= r["filingDate"][i] <= "2026-12-31"]
        print(f"EDGAR {t} n={len(rows)}")
        for a, f, it in sorted(rows):
            if f not in ("4", "144"):
                print(f"EDGAR {t} {a} {f} items={it}")
        print(f"EDGAR {t} form4/144 count={sum(1 for _, f, _ in rows if f in ('4', '144'))}")
    except Exception as e:
        print("EDGAR_ERR", t, type(e).__name__, str(e)[:200])
