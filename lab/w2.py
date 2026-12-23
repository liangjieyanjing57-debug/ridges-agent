"""Check the public sources: truth (ERA5 zarr), published forecasts, open ensemble data."""
import json, os, time, urllib.request, re, sys
import numpy as np
os.makedirs("out", exist_ok=True)
def get(u, rng=None, t=180):
    h = {"User-Agent": "python"}
    if rng: h["Range"] = f"bytes={rng[0]}-{rng[1]}"
    return urllib.request.urlopen(urllib.request.Request(u, headers=h), timeout=t).read()
Z = "https://storage.googleapis.com/gcp-public-data-arco-era5/ar/full_37-1h-0p25deg-chunk-1.zarr-v3"
for f in (".zattrs", "zarr.json", ".zmetadata"):
    try:
        b = get(f"{Z}/{f}"); print(f, len(b)); print(b[:900].decode())
        if f == ".zmetadata":
            m = json.loads(b)["metadata"]
            for v in ("2m_temperature", "100m_u_component_of_wind", "surface_solar_radiation_downwards", "time"):
                print(v, m.get(v + "/.zarray"))
    except Exception as e: print(f, repr(e)[:200])
sib = json.loads(get("https://huggingface.co/api/datasets/orpheus-zeus/Zeus-API-forecasts"))["siblings"]
sib = [s["rfilename"] for s in sib]
pick = [x for x in sib if "/2026112000/" in x]; print(pick)
f = pick[0]; t0 = time.time()
b = get("https://huggingface.co/datasets/orpheus-zeus/Zeus-API-forecasts/resolve/main/" + f, t=900); open("/tmp/a.nc", "wb").write(b)
print(f, len(b) / 1e6, "MB", time.time() - t0, "s")
import netCDF4
d = netCDF4.Dataset("/tmp/a.nc"); print(d); print({k: (v.shape, v.dtype, v.filters(), v.chunking()) for k, v in d.variables.items()})
for k in d.variables:
    if d.variables[k].ndim <= 1: print(k, d.variables[k][:5], d.variables[k][-3:], getattr(d.variables[k], "units", ""))
B = "https://ecmwf-forecasts.s3.eu-central-1.amazonaws.com"
for p in ("20261119/", "20261119/12z/", "20261119/12z/aifs-ens/", "20261119/12z/aifs-ens/0p25/", "20261119/12z/aifs-ens/0p25/enfo/", "20261119/12z/ifs/0p25/enfo/", "20261119/12z/aifs-single/0p25/oper/"):
    try:
        x = get(f"{B}/?list-type=2&prefix={p}&delimiter=/&max-keys=400").decode()
        ks = re.findall(r"<Key>(.*?)</Key>.*?<LastModified>(.*?)</LastModified>.*?<Size>(\d+)</Size>", x, re.S); cp = re.findall(r"<CommonPrefixes><Prefix>(.*?)</Prefix>", x)
        print(p, "dirs", cp, "files", len(ks), [(k.split("/")[-1], t, round(int(s) / 1e6)) for k, t, s in ks[:4]], [(k.split("/")[-1], t, round(int(s) / 1e6)) for k, t, s in ks[-3:]])
        idx = [k for k, t, s in ks if k.endswith(".index")]
        if idx:
            L = [json.loads(l) for l in get(f"{B}/{idx[1]}").decode().splitlines()]
            print(idx[1], len(L), L[0]); import collections
            print(collections.Counter(l["param"] for l in L if l.get("levtype") == "sfc"))
            print([l for l in L if l["param"] in ("2t", "100u", "ssrd")][:3])
    except Exception as e: print(p, repr(e)[:200])
