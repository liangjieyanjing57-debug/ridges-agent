"""List a public weather forecast dataset (no keys): files, sizes, readme, notebook text."""
import json, urllib.request, os, collections
R = "orpheus-zeus/Zeus-API-forecasts"
def get(u, n=None):
    r = urllib.request.Request(u, headers={"User-Agent": "python"})
    return urllib.request.urlopen(r, timeout=120).read(n) if n else urllib.request.urlopen(r, timeout=120).read()
os.makedirs("out", exist_ok=True)
info = json.loads(get(f"https://huggingface.co/api/datasets/{R}"))
print({k: info.get(k) for k in ("id", "lastModified", "downloads", "tags", "cardData")})
sib = [s["rfilename"] for s in info.get("siblings", [])]
print("files", len(sib)); print("\n".join(sib[:40])); print("..."); print("\n".join(sib[-40:]))
json.dump(sib, open("out/files.json", "w"))
print(collections.Counter("/".join(x.split("/")[:-1])[:80] for x in sib).most_common(20))
print(collections.Counter(x.split(".")[-1] for x in sib))
for f in ("README.md",):
    try: t = get(f"https://huggingface.co/datasets/{R}/resolve/main/{f}").decode(); print("=====", f); print(t[:5000]); open("out/" + f, "w").write(t)
    except Exception as e: print(f, repr(e))
for f in [x for x in sib if x.endswith(".ipynb")]:
    try:
        nb = json.loads(get(f"https://huggingface.co/datasets/{R}/resolve/main/{f}")); json.dump(nb, open("out/nb.json", "w"))
        print("=====", f)
        for c in nb["cells"]: print("[%s]" % c["cell_type"], "".join(c["source"])[:2500]); print("--")
    except Exception as e: print(f, repr(e))
