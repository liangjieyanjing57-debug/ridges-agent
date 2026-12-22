"""How much wider are moves in windows that contain a scheduled US release? Ratio of the realised return to the size our
models expect (they know nothing about the calendar), by event, minutes from the start of the window to the event, horizon."""
import json, os, sys, urllib.request
src = open("synth/lab/final2.py").read(); a, b = src.split("MODEL, FINAL = {}, {}\n"); exec(a)
RAWU = f"https://raw.githubusercontent.com/liangjieyanjing57-debug/ridges-agent/lab2-{POT}/"
get = lambda f: urllib.request.urlopen(RAWU + f, timeout=60).read().decode(); meta = json.loads(get("meta.json")); FINAL = {}
for h in HS:
    m = meta[str(h)]; FINAL[h] = dict(fe=m["fe"], ms=[lgb.Booster(model_str=get(f"h{h}_{i}.txt")) for i in range(m["n"])], mb=lgb.Booster(model_str=get(f"h{h}_b.txt")) if m["booster"] else None, c=(m["a"], np.log(m["nu"] - 2.05)))
exec(b[b.index("def predict(x, h):"):].split("# ---- predictions on a 5-minute grid")[0])
EVS = {"CPI": EV._u(EV.CPI, "08:30"), "NFP": EV._u(EV.NFP, "08:30"), "FOMC": EV.FED}
PCE = """2026-02-20 2026-03-13 2026-04-09 2026-04-30 2026-05-28 2026-06-25 2026-07-30 2026-08-26 2026-09-30 2026-10-29 2026-11-25""".split(); EVS["PCE"] = EV._u(PCE, "08:30")
rows = []
for i, a in enumerate(CR if not EQ else list(MAIN)):
    b_ = BARS[a]
    for ev, EE in EVS.items():
        for k in ((-30, -15, 0, 15, 30, 45) if POT == "1h" else tuple(range(-60, 1441, 60))):
            T = EE - 60 * k + (off(a) if POT != "1h" else 0); T = np.sort(T[(T > b_.t0 + warm + 86400) & (T < b_.t0 + 60 * (b_.n - 1500))])
            if len(T) < 3: continue
            for h in HS:
                x = build(a, b_, PROF.get(a), T, h, cls(a), i); r = x["_ret"].to_numpy() / np.exp(predict(x, h)); rows += [(ev, k, h, a, int(t), float(v)) for t, v in zip(T, r)]
R = pd.DataFrame(rows, columns=["ev", "to", "h", "asset", "T", "z"]); os.makedirs(f"labdata/m_{POT}", exist_ok=True); R.to_parquet(f"labdata/m_{POT}/events.parquet", index=False)
print(R.groupby(["ev", "to", "h"]).z.agg(lambda z: np.sqrt(np.mean(np.minimum(np.abs(z), 12) ** 2))).unstack().round(2).to_string() if POT == "1h" else R[R.to.isin([-60, 0, 60, 120, 180, 600, 1380])].groupby(["ev", "to", "h"]).z.agg(lambda z: np.sqrt(np.mean(np.minimum(np.abs(z), 12) ** 2))).unstack().round(2).to_string()); print("done")
