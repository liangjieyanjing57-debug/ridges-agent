#!/usr/bin/env python3
"""Read-only phoenixNAP stock watch for the TDX-capable servers needed by SN11.

It reads two things from the Bare Metal Cloud billing API: the server types
with their prices, and which of them are in stock right now. It never creates,
changes or deletes anything, so credentials with the read-only "bmc.read"
scope are enough (and safer).

Environment:
  PNAP_CLIENT_ID, PNAP_CLIENT_SECRET  API credentials (bmc.read scope)
  PNAP_MOCK_DIR                       optional: read products.json and
                                      availability.json from this folder
                                      instead of calling the API (for tests)
Outputs (in ./out):
  pnap_summary.md   what is in stock, in Japanese
  pnap_stock.json   the same as data
  pnap_title.txt / pnap_body.md   issue text when a target type is in stock
and in $GITHUB_OUTPUT: status=ok|nocreds|error and alert=1|0.
"""
import json
import os
import re
import sys
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone

TOKEN_URL = "https://auth.phoenixnap.com/auth/realms/BMC/protocol/openid-connect/token"
BILLING = "https://api.phoenixnap.com/billing/v1"
PORTAL = "https://bmc.phoenixnap.com"

# The portal tagged this Xeon 6 6731E family "SGX TDX".
TARGETS = ["s4.x6.c6.large", "s4.x6.m6.xlarge"]
# Xeon 6 types phoenixNAP said it is racking in Phoenix for late January.
UPCOMING = ["s5.x6.c8.medium", "s5.x6.c5.medium", "s5.x6.c3.medium"]
# CPUs that can run TDX at all: 5th gen Xeon Scalable (x5xx) or Xeon 6 (6xxxE/P).
FIFTH_GEN = re.compile(r"\b[568]5\d{2}[A-Z]{0,2}\+?(?![0-9])")
XEON6 = re.compile(r"\b6\d{3}[EP]\b")

OUT = "out"


def now():
    jst = timezone(timedelta(hours=9))
    return datetime.now(jst).strftime("%Y-%m-%d %H:%M 日本時間")


def set_output(**kv):
    path = os.environ.get("GITHUB_OUTPUT")
    if not path:
        return
    with open(path, "a") as f:
        for k, v in kv.items():
            f.write(f"{k}={v}\n")


def http(req):
    with urllib.request.urlopen(req, timeout=30) as r:
        return json.loads(r.read().decode())


def token(cid, secret):
    body = urllib.parse.urlencode({
        "grant_type": "client_credentials",
        "client_id": cid,
        "client_secret": secret,
    }).encode()
    req = urllib.request.Request(TOKEN_URL, data=body, method="POST",
                                 headers={"Content-Type": "application/x-www-form-urlencoded"})
    return http(req)["access_token"]


def get(path, params, tok):
    url = f"{BILLING}{path}?{urllib.parse.urlencode(params, doseq=True)}"
    req = urllib.request.Request(url, headers={"Authorization": f"Bearer {tok}",
                                               "Accept": "application/json"})
    return http(req)


def load():
    mock = os.environ.get("PNAP_MOCK_DIR")
    if mock:
        with open(os.path.join(mock, "products.json")) as f:
            products = json.load(f)
        with open(os.path.join(mock, "availability.json")) as f:
            avail = json.load(f)
        return products, avail
    cid = os.environ.get("PNAP_CLIENT_ID", "").strip()
    secret = os.environ.get("PNAP_CLIENT_SECRET", "").strip()
    if not cid or not secret:
        return None, None
    tok = token(cid, secret)
    products = get("/products", {"productCategory": "SERVER"}, tok)
    avail = get("/product-availability", {"productCategory": ["SERVER"],
                                          "showOnlyMinQuantityAvailable": "true"}, tok)
    return products, avail


def index_products(products):
    info = {}
    for p in products or []:
        code = p.get("productCode")
        if not code:
            continue
        md = p.get("metadata") or {}
        hourly = {}
        for plan in p.get("plans") or []:
            if plan.get("pricingModel") == "HOURLY" and plan.get("priceUnit") == "HOUR":
                hourly[plan.get("location")] = plan.get("price")
        info[code] = {
            "cpu": md.get("cpu") or "",
            "ram_gb": md.get("ramInGb"),
            "cpu_count": md.get("cpuCount"),
            "cores_per_cpu": md.get("coresPerCpu"),
            "hourly": hourly,
        }
    return info


def in_stock(avail):
    rows = []
    for a in avail or []:
        code = a.get("productCode")
        for d in a.get("locationAvailabilityDetails") or []:
            qty = d.get("availableQuantity") or 0
            if d.get("minQuantityAvailable") and qty > 0:
                rows.append({"code": code, "location": d.get("location"), "qty": qty})
    return rows


def tdx_capable_cpu(cpu):
    return bool(FIFTH_GEN.search(cpu) or XEON6.search(cpu))


def classify(rows, info):
    targets, upcoming, others = [], [], []
    for r in rows:
        meta = info.get(r["code"], {})
        r = dict(r, cpu=meta.get("cpu", ""), ram_gb=meta.get("ram_gb"),
                 hourly=(meta.get("hourly") or {}).get(r["location"]))
        if r["code"] in TARGETS:
            targets.append(r)
        elif r["code"] in UPCOMING:
            upcoming.append(r)
        elif tdx_capable_cpu(r["cpu"]):
            others.append(r)
    key = lambda r: (r["code"], r["location"])
    return sorted(targets, key=key), sorted(upcoming, key=key), sorted(others, key=key)


def line(r):
    price = f"${r['hourly']:.2f}/時" if isinstance(r.get("hourly"), (int, float)) else "時間単価不明"
    ram = f"{r['ram_gb']:g}GB" if isinstance(r.get("ram_gb"), (int, float)) else "?GB"
    return f"- {r['code']}（{r['cpu']}、{ram}）：{r['location']}に{r['qty']}台、{price}"


def write(status, targets=(), upcoming=(), others=(), note=""):
    os.makedirs(OUT, exist_ok=True)
    stamp = now()
    alert = 1 if (targets or upcoming) else 0
    md = [f"# phoenixNAP在庫（{stamp}）", ""]
    if status == "nocreds":
        md.append("APIの資格情報（PNAP_CLIENT_ID / PNAP_CLIENT_SECRET）が未設定なので、確認していません。")
    elif status == "error":
        md.append(f"APIの呼び出しに失敗しました：{note}")
    else:
        md.append("## TDX表示のある型（s4.x6）")
        md += [line(r) for r in targets] or ["- 在庫なし"]
        md += ["", "## 1月下旬に入る予定の型（s5.x6、TDXは未確認）"]
        md += [line(r) for r in upcoming] or ["- 在庫なし"]
        md += ["", "## その他、CPUはTDX対応世代の型（phoenixNAPでのTDXは未確認）"]
        md += [line(r) for r in others] or ["- 在庫なし"]
    with open(os.path.join(OUT, "pnap_summary.md"), "w") as f:
        f.write("\n".join(md) + "\n")
    with open(os.path.join(OUT, "pnap_stock.json"), "w") as f:
        json.dump({"checked": stamp, "status": status, "targets": list(targets),
                   "upcoming": list(upcoming), "others": list(others)}, f,
                  ensure_ascii=False, indent=1)
    if alert:
        first = (list(targets) + list(upcoming))[0]
        title = f"phoenixNAP在庫あり：{first['code']} {first['location']}"
        body = [
            f"{stamp}の確認で、TDX試験に使える型の在庫が出ました。",
            "",
            *[line(r) for r in list(targets) + list(upcoming)],
            "",
            "試験の手順（費用は上の時間単価×1時間）：",
            f"1. {PORTAL} →「Deploy New Server」",
            "2. 上の場所 → 上の型 → 課金は「Hourly」→ OSはUbuntu → 登録済みのSSHキーを選んでデプロイ",
            "3. 起動したらClaudeに知らせる（TDXの確認コマンドを渡します）",
            "4. 確認が終わったら削除（1時間未満でも1時間分の請求）",
            "",
            "在庫は数時間で消えることがあります。在庫がなくなるとこのissueは自動で閉じます。",
        ]
        with open(os.path.join(OUT, "pnap_title.txt"), "w") as f:
            f.write(title)
        with open(os.path.join(OUT, "pnap_body.md"), "w") as f:
            f.write("\n".join(body) + "\n")
    set_output(status=status, alert=alert)
    print("\n".join(md))


def main():
    try:
        products, avail = load()
    except urllib.error.HTTPError as e:
        detail = e.read().decode(errors="replace")[:200].replace("\n", " ")
        write("error", note=f"HTTP {e.code} {detail}")
        return 0
    except Exception as e:  # network or JSON trouble: report, don't crash the job
        write("error", note=f"{type(e).__name__}: {str(e)[:200]}")
        return 0
    if products is None:
        write("nocreds")
        return 0
    info = index_products(products)
    targets, upcoming, others = classify(in_stock(avail), info)
    write("ok", targets, upcoming, others)
    return 0


if __name__ == "__main__":
    sys.exit(main())
