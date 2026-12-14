"""Hone dashboard: find its data endpoints and save what they return (public, read-only)."""
import json, os, re, urllib.request
OUT = "stats/cand3/honedash"; os.makedirs(OUT, exist_ok=True)
def get(u, t=60):
    with urllib.request.urlopen(urllib.request.Request(u, headers={"User-Agent": "Mozilla/5.0 (research)"}), timeout=t) as r:
        return r.read()
base = "https://honedashboard.com"
html = get(base + "/").decode("utf-8", "ignore")
open(f"{OUT}/index.html", "w").write(html)
found = set(re.findall(r'["\'`]((?:https?://[A-Za-z0-9._:-]+)?/(?:api|v1|data|stats)[A-Za-z0-9_/\-.?=&]*)["\'`]', html))
for s in re.findall(r'src="([^"]+\.js[^"]*)"', html)[:30]:
    u = s if s.startswith("http") else base + (s if s.startswith("/") else "/" + s)
    try:
        js = get(u).decode("utf-8", "ignore")
        for kw in ("aggregates", "attempts"):
            for m in re.finditer(kw, js):
                print("HONEDASH ctx", kw, js[max(0, m.start()-400):m.start()+300].replace("\n", " "))
        found |= set(re.findall(r'["\'`]((?:https?://[A-Za-z0-9._:-]+)?/(?:api|v1|data|stats)[A-Za-z0-9_/\-.?=&${}]*)["\'`]', js))
        found |= set(re.findall(r'https?://[A-Za-z0-9._-]+\.(?:workers\.dev|supabase\.co|vercel\.app|onrender\.com|fly\.dev|amazonaws\.com|r2\.dev)[A-Za-z0-9_/\-.?=&]*', js))
    except Exception as e:
        print("HONEDASH js err", u[:80], repr(e)[:80])
print("HONEDASH endpoints", sorted(found)[:60])
for e in sorted(found)[:40] + ["/api/aggregates", "/api/attempts", "/api/aggregates?hours=24", "/api/attempts?limit=200"]:
    if "$" in e or "{" in e: continue
    u = e if e.startswith("http") else base + e
    try:
        b = get(u, 30)
        name = re.sub(r"[^A-Za-z0-9]+", "_", u)[-90:]
        open(f"{OUT}/{name}.json", "wb").write(b)
        print("HONEDASH ok", u, len(b), b[:300])
    except Exception as ex:
        print("HONEDASH fail", u, repr(ex)[:80])
