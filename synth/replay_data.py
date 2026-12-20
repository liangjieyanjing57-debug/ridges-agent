"""Collect the public SN50 data needed to rebuild one or more 12 h BX blocks offline (no scoring code here).

Env: POT (1h | 24h_crypto | 24h_eq), BLOCKS (comma list of block starts, e.g. 2026-12-18T00:00:00Z), LOOKBACK (days, 10).
Writes replay_data/: small credit/price tables, prices_all.parquet (deduplicated grid prices of the pot's assets),
counts/<date>.parquet (binned counts = the scorer's ens rows, pot assets only), binance/<asset>.parquet (1-min closes for our model).
"""
import io, json, os, time, urllib.error, urllib.request
from datetime import datetime, timedelta, timezone
import pandas as pd, pyarrow as pa, pyarrow.parquet as pq

B = "https://sn50-validator-test-450480.s3.us-east-2.amazonaws.com/v1/"
POT = os.environ.get("POT", "1h")
BLOCKS = [datetime.fromisoformat(b.replace("Z", "+00:00")) for b in os.environ.get("BLOCKS", "2026-12-18T00:00:00Z").split(",")]
LOOK = int(os.environ.get("LOOKBACK", "10"))
CRYPTO = ["BTC", "ETH", "SOL", "XRP", "HYPE"]
EQ = ["XAU", "SP500", "NVDAX", "GOOGLX", "TSLAX", "AAPLX", "WTIOIL", "SPCX"]
ASSETS = EQ if POT == "24h_eq" else CRYPTO
COMP = "1h" if POT == "1h" else "24h"
OUT = "replay_data"
os.makedirs(f"{OUT}/counts", exist_ok=True); os.makedirs(f"{OUT}/binance", exist_ok=True)


def get(rel):
    for i in range(4):
        try:
            return urllib.request.urlopen(B + rel, timeout=300).read()
        except urllib.error.HTTPError as e:
            if e.code == 404:
                return None
            time.sleep(3)
        except Exception:
            time.sleep(3)
    return None


for rel in ("bx_pot_credit/rounds.parquet", "bx_pot_credit/px1m.parquet", "bx_pot_credit/dvol.parquet",
            "bx_pot_credit/blocks.parquet", "bx_pot_credit/blocks_meta.parquet", "bx_pot_credit/epochs.parquet",
            "bx_pot_credit/current.parquet", "keys/publisher_pubkey.txt", "keys/receipt_pubkey.txt"):
    b = get(rel)
    if b is None:
        print("missing", rel); continue
    os.makedirs(os.path.dirname(f"{OUT}/{rel}"), exist_ok=True)
    open(f"{OUT}/{rel}", "wb").write(b)

b_lo, b_hi = min(BLOCKS), max(BLOCKS)
p0 = b_lo - timedelta(days=LOOK, hours=8 + 12)
p1 = b_hi + timedelta(hours=12 + (2 if COMP == "1h" else 26) + 1)
frames, t = [], p0.replace(minute=0, second=0, microsecond=0)
while t <= p1:
    b = get(f"prices/date={t:%Y-%m-%d}/hour={t:%H}/prices.parquet")
    if b is not None:
        d = pq.read_table(io.BytesIO(b), columns=["asset", "grid_ts", "price"]).to_pandas()
        frames.append(d[d["asset"].isin(ASSETS)].drop_duplicates(["asset", "grid_ts"]))
    t += timedelta(hours=1)
P = pd.concat(frames, ignore_index=True).drop_duplicates(["asset", "grid_ts"])
pq.write_table(pa.Table.from_pandas(P, preserve_index=False), f"{OUT}/prices_all.parquet", compression="zstd")
print("prices rows", len(P))

c0 = (b_lo - timedelta(days=LOOK + 7, hours=12)).date()
c1 = (b_hi + timedelta(hours=12)).date()
d = c0
while d <= c1:
    b = get(f"bx_pot_credit/binned/competition={COMP}/date={d:%Y-%m-%d}/counts.parquet")
    if b is None:
        print("no counts", d)
    else:
        tb = pq.read_table(io.BytesIO(b)).to_pandas()
        tb = tb[tb["asset"].isin(ASSETS)]
        pq.write_table(pa.Table.from_pandas(tb, preserve_index=False), f"{OUT}/counts/{d:%Y-%m-%d}.parquet", compression="zstd")
        print("counts", d, len(tb))
    d += timedelta(days=1)

BIN = os.environ.get("BINANCE_API_HOST", "https://data-api.binance.vision")
k0 = int((b_lo - timedelta(days=LOOK + 7 + 31)).timestamp() * 1000)
k1 = int((b_hi + timedelta(hours=13)).timestamp() * 1000)
for a in [x for x in ASSETS if x in ("BTC", "ETH", "SOL", "XRP")]:
    out, s = [], k0
    while s < k1:
        k = []
        for i in range(5):
            try:
                k = json.load(urllib.request.urlopen(f"{BIN}/api/v3/klines?symbol={a}USDT&interval=1m&startTime={s}&endTime={k1}&limit=1000", timeout=60)); break
            except Exception:
                time.sleep(2)
        if not k:
            break
        out += [(r[0] // 1000, float(r[2]), float(r[3]), float(r[4]), float(r[5]), int(r[8])) for r in k]
        s = k[-1][0] + 60_000
    pd.DataFrame(out, columns=["ts", "high", "low", "close", "volume", "trades"]).to_parquet(f"{OUT}/binance/{a}.parquet")
    print("binance", a, len(out))
