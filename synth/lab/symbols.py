"""Which stock, index, metal and energy perpetuals does Binance have, and since when? (public file listing)"""
import os, re, urllib.parse, urllib.request, concurrent.futures as cf
B = "https://s3-ap-northeast-1.amazonaws.com/data.binance.vision?delimiter=/&prefix="
def ls(p):
    out, m = [], ""
    while True:
        x = urllib.request.urlopen(B + p + (f"&marker={urllib.parse.quote(m)}" if m else ""), timeout=60).read().decode(); q = re.findall(r"<Prefix>([^<]+)</Prefix>", x)[1:]; k = re.findall(r"<Key>([^<]+)</Key>", x); out += q + k
        if "<IsTruncated>true" not in x: return out
        m = re.findall(r"<NextMarker>([^<]+)</NextMarker>", x); m = m[0] if m else (q + k)[-1]
S = [q.rstrip("/").split("/")[-1] for q in ls("data/futures/um/monthly/klines/")]; print(len(S), "symbols")
def first(s):
    k = [q for q in ls(f"data/futures/um/monthly/klines/{s}/1m/") if q.endswith(".zip")]; return s, len(k), k[0][-11:-4] if k else "-"
with cf.ThreadPoolExecutor(16) as ex: R = list(ex.map(first, [s for s in S if s.endswith("USDT") and s.isascii()]))
new = sorted([r for r in R if r[2] >= "2025-11"], key=lambda r: r[2]); print("listed since 2025-11:", len(new)); print(" ".join(f"{s[:-4]}:{f}" for s, n, f in new)); print("done")
