"""Field-free check while the Synth API is down: our model variants vs the starter GBM, mean CRPS
with the validator's own formula on the same prompts (local Binance minute data). Prints CMP lines."""
import importlib.util
import json
import os
import sys
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, "synth_lib/benchmark")
import generate_predictions as gp  # noqa: E402
from synth_lib.backtester.orchestration import score_crps  # noqa: E402

HERE = Path(__file__).resolve().parent
ASSETS = ["BTC", "ETH", "SOL", "XRP"]
END = pd.Timestamp("2026-12-16T22:00:00Z")
FORMATS = [(86400, 300, 12, 90), (3600, 60, 8, 30)]  # time_length, increment, days, cadence_min


def variant(path, name, **over):
    spec = importlib.util.spec_from_file_location(name, path)
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    for k, v in over.items():
        setattr(m, k, v)
    return m


M = HERE / "modeling.py"
MODELS = {"gbm": variant(Path("synth_lib/benchmark/scaffold/workspace/agent/modeling.py"), "gbm"),
          "base": variant(M, "base", REVERT_TAU_MIN={3600: 600.0, 86400: 1440.0})}
T = {3600: 1440.0, 86400: 4320.0}
GRID = {
    "c20_t3_p45": dict(REVERT_TAU_MIN=T, CONTEXT_DAYS=20, PATH_VOL_SD={3600: 0.45, 86400: 0.45}),
    "c30_t3_p45": dict(REVERT_TAU_MIN=T, CONTEXT_DAYS=30, PATH_VOL_SD={3600: 0.45, 86400: 0.45}),
    "c20_t3_p60": dict(REVERT_TAU_MIN=T, CONTEXT_DAYS=20, PATH_VOL_SD={3600: 0.6, 86400: 0.6}),
    "c20_tinf_p45": dict(REVERT_TAU_MIN={3600: 1e9, 86400: 1e9}, CONTEXT_DAYS=20, PATH_VOL_SD={3600: 0.45, 86400: 0.45}),
    "c20_t3_p45_hl": dict(REVERT_TAU_MIN=T, CONTEXT_DAYS=20, PATH_VOL_SD={3600: 0.45, 86400: 0.45}, HALFLIFE_MIN={3600: 90.0, 86400: 720.0}),
    "c20_t3_p45_hs": dict(REVERT_TAU_MIN=T, CONTEXT_DAYS=20, PATH_VOL_SD={3600: 0.45, 86400: 0.45}, HALFLIFE_MIN={3600: 20.0, 86400: 120.0}),
}
for k, v in GRID.items():
    MODELS[k] = variant(M, k, **v)


def main():
    res = {}
    with ProcessPoolExecutor(max_workers=max((os.cpu_count() or 4) - 1, 1)) as ex:
        for tl, ti, days, cad in FORMATS:
            start = END - pd.Timedelta(days=days) - pd.Timedelta(seconds=tl)
            stop = END - pd.Timedelta(seconds=tl)
            for name, mod in MODELS.items():
                cdays = gp.context_days_of(mod)
                out = Path("cmp") / name
                means = []
                for a in ASSETS:
                    prices = gp.load_minute_prices(Path("market_data"), a, start - pd.Timedelta(days=cdays), END)
                    gp.generate(mod.simulate, a, start, stop, prices, out, cadence_minutes=cad, time_increment=ti,
                                time_length=tl, num_simulations=1000, context_days=cdays)
                    r = score_crps(miner_name=name, asset=a, time_length=tl, time_increment=ti, predictions_dir=out,
                                   scoring_executor=ex)
                    s = r.summary
                    means.append(float(s.get("mean_crps", np.nan)))
                    print("CMP", tl, name, a, json.dumps({k: (round(v, 4) if isinstance(v, float) else v) for k, v in s.items()}, default=str)[:300], flush=True)
                res[f"{tl}_{name}"] = means
                print("CMPSUM", tl, name, [round(x, 3) for x in means], flush=True)
    base = {tl: res[f"{tl}_gbm"] for tl, *_ in FORMATS}
    for k, v in res.items():
        tl = int(k.split("_")[0])
        rel = [round(x / b, 3) for x, b in zip(v, base[tl])]
        print("CMPREL", k, "vs gbm", rel, "mean", round(float(np.mean(rel)), 3))


if __name__ == "__main__":
    main()
