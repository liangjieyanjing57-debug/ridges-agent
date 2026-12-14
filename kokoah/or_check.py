"""OpenRouter: list current coding-capable models with prices, and the key's remaining credit (read-only)."""
import json, os, re, urllib.request
def get(url, key=None):
    h = {"User-Agent": "research"}
    if key: h["Authorization"] = "Bearer " + key
    with urllib.request.urlopen(urllib.request.Request(url, headers=h), timeout=60) as r:
        return json.loads(r.read())
os.makedirs("stats/cand3", exist_ok=True)
m = get("https://openrouter.ai/api/v1/models")["data"]
pat = re.compile(r"^(deepseek|qwen|moonshotai|z-ai|minimax|x-ai|openai|anthropic|google|mistralai|meta-llama|xiaomi|stepfun|bytedance|inclusionai|nvidia)/")
rows = []
for x in m:
    if not pat.match(x["id"]): continue
    p = x.get("pricing", {})
    try:
        pi, po = float(p.get("prompt", 0)) * 1e6, float(p.get("completion", 0)) * 1e6
    except Exception:
        continue
    rows.append({"id": x["id"], "in": round(pi, 3), "out": round(po, 3), "cache_read": p.get("input_cache_read"),
                 "ctx": x.get("context_length"), "created": x.get("created"), "params": "tools" in (x.get("supported_parameters") or []),
                 "reasoning": "reasoning" in (x.get("supported_parameters") or [])})
rows.sort(key=lambda r: -(r["created"] or 0))
json.dump(rows, open("stats/cand3/or_models.json", "w"))
for r in rows[:120]:
    print("ORM", json.dumps(r))
key = os.environ.get("OR_KEY")
if key:
    try:
        c = get("https://openrouter.ai/api/v1/credits", key)["data"]
        print("ORCREDIT total", c.get("total_credits"), "used", c.get("total_usage"), "left", round(float(c.get("total_credits", 0)) - float(c.get("total_usage", 0)), 4))
    except Exception as e:
        print("ORCREDIT err", repr(e)[:200])
    try:
        k = get("https://openrouter.ai/api/v1/key", key)["data"]
        print("ORKEY", {a: k.get(a) for a in ("limit", "limit_remaining", "usage", "usage_daily", "is_free_tier")})
    except Exception as e:
        print("ORKEY err", repr(e)[:200])
