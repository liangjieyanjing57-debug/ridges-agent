"""Live watcher of material SEC filings (EDGAR) for the companies behind the equity-type SN50 assets.

LiveEdgar()(ticker, now) -> acceptance times (UTC) of material filings in the last 2 days, from
https://data.sec.gov/submissions/CIK##########.json (public, free). Polled at most every POLL_S per company,
with a short time budget; on any error it returns what it had (never raises). SEC asks for a descriptive
User-Agent with a contact and at most 10 requests per second; this makes 4 requests every few minutes.
"""
import json
import time
import urllib.request

import pandas as pd

CIK = {"AAPL": "0000320193", "NVDA": "0001045810", "GOOGL": "0001652044", "TSLA": "0001318605"}
UA = {"User-Agent": "sn50-synth-miner research (github.com/liangjieyanjing57-debug)", "Accept-Encoding": "identity"}
POLL_S = 180


class LiveEdgar:
    def __init__(self, material_fn, poll_s=POLL_S, budget_s=4.0):
        self.material = material_fn
        self.poll_s = poll_s
        self.budget_s = budget_s
        self.cache = {}   # ticker -> (fetched_at, [timestamps])

    def _fetch(self, ticker):
        req = urllib.request.Request(f"https://data.sec.gov/submissions/CIK{CIK[ticker]}.json", headers=UA)
        with urllib.request.urlopen(req, timeout=self.budget_s) as r:
            d = json.loads(r.read())
        rec = d["filings"]["recent"]
        cut = pd.Timestamp.now(tz="UTC") - pd.Timedelta(days=2)
        out = []
        items = rec.get("items", [""] * len(rec["form"]))
        for i in range(len(rec["form"])):
            try:
                t = pd.Timestamp(rec["acceptanceDateTime"][i])
                t = t.tz_localize("UTC") if t.tzinfo is None else t.tz_convert("UTC")
            except Exception:
                continue
            if t >= cut and self.material(rec["form"][i], items[i]):
                out.append(t)
        return sorted(out)

    def __call__(self, ticker, now):
        if ticker not in CIK:
            return []
        c = self.cache.get(ticker)
        if c is None or time.time() - c[0] > self.poll_s:
            try:
                c = (time.time(), self._fetch(ticker))
            except Exception as e:
                print(f"edgar {ticker}: {type(e).__name__}: {str(e)[:100]}", flush=True)
                c = (time.time(), c[1] if c else [])
            self.cache[ticker] = c
        now = pd.Timestamp(now)
        now = now.tz_localize("UTC") if now.tzinfo is None else now
        return [t for t in c[1] if t <= now]
