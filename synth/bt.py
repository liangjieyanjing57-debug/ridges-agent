"""Backtest our SN50 model (and the starter GBM as a control) against the live field with synth-lib.

Run from inside a synth-lib checkout: `uv run python ../synth/bt.py`.
Prints lines prefixed BT for the summary.
"""
import dataclasses
import json
import os
import sys
from concurrent.futures import ProcessPoolExecutor
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pandas as pd

sys.path.insert(0, "synth_lib/benchmark")
import generate_predictions as gp  # noqa: E402
from synth.validator.competition_config import CRYPTO_1H, CRYPTO_24H  # noqa: E402
from synth_lib.backtester.earnings import _compute_earnings_df  # noqa: E402
from synth_lib.backtester.loading import get_daily_miner_pool_usd, get_miner_scores  # noqa: E402
from synth_lib.backtester.orchestration import run_backtest  # noqa: E402
from synth_lib.backtester.scripts.build_offline_bundle import build_bundle  # noqa: E402

HERE = Path(__file__).resolve().parent
EVAL_END = datetime(2026, 12, 17, tzinfo=UTC)
ASSETS = ["BTC", "ETH", "SOL", "XRP"]
MODELS = {"ours": HERE / "modeling.py", "gbm": Path("synth_lib/benchmark/scaffold/workspace/agent/modeling.py")}
RUNS = [(CRYPTO_24H, 14, "crypto-24h"), (CRYPTO_1H, 8, "crypto-1h")]
ENV = "SYNTH_BACKTESTER_OFFLINE_DATA_ROOT"
MINER_ID = 999


def main():
    out = {}
    for comp0, days, slug in RUNS:
        comp = dataclasses.replace(comp0, asset_list=ASSETS)
        root = Path("offline_data") / f"{slug}_{days}d"
        os.environ.pop(ENV, None)
        build_bundle(slug=slug, days=days, eval_end=EVAL_END, assets=ASSETS, out=root)
        os.environ[ENV] = str(root)
        start = EVAL_END - timedelta(days=days + 1)
        for name, mpath in MODELS.items():
            pred_dir = Path("preds") / name
            module = gp.load_module(mpath)
            cdays = gp.context_days_of(module)
            for asset in ASSETS:
                sc = get_miner_scores(start, EVAL_END, asset, comp.time_length, comp.time_increment)
                times = sorted(pd.to_datetime(sc["start_time"], utc=True).unique())
                times = [pd.Timestamp(t) for t in times]
                if not times:
                    print("BT no prompts", slug, asset); continue
                prices = gp.load_minute_prices(Path("market_data"), asset, times[0] - pd.Timedelta(days=cdays), EVAL_END)
                g, r = gp.generate(module.simulate, asset, times[0], times[-1] + pd.Timedelta(minutes=1), prices, pred_dir,
                                   cadence_minutes=5, time_increment=comp.time_increment, time_length=comp.time_length,
                                   num_simulations=1000, prompt_times=times, issuance_lead=None,
                                   context_mode="ohlcv", context_days=cdays)
                print("BT gen", name, slug, asset, "prompts", len(times), "generated", g)
            with ProcessPoolExecutor(max_workers=max((os.cpu_count() or 4) - 1, 1)) as ex:
                results, combined = run_backtest(f"{name}_{slug}", comp, days, predictions_dir=pred_dir,
                                                 miner_id=MINER_ID, scoring_executor=ex, eval_end=EVAL_END)
            for res in results:
                s = res.summary
                print("BT asset", name, slug, json.dumps({k: (round(v, 4) if isinstance(v, float) else v) for k, v in s.items()}, default=str)[:400])
            if combined is None or combined.empty:
                print("BT no combined", name, slug); continue
            combined = combined.copy()
            combined["updated_at"] = pd.to_datetime(combined["updated_at"])
            ranks = []
            for t, grp in combined.groupby("updated_at"):
                g2 = grp.sort_values("reward_weight", ascending=False).reset_index(drop=True)
                pos = g2.index[g2["miner_uid"] == MINER_ID]
                if len(pos):
                    ranks.append((t, int(pos[0]) + 1, len(g2), float(g2.loc[pos[0], "reward_weight"]),
                                  float(g2.loc[min(7, len(g2) - 1), "reward_weight"])))
            rk = pd.DataFrame(ranks, columns=["t", "rank", "n", "rw", "rw_rank8"])
            pool = get_daily_miner_pool_usd(start - timedelta(days=2), EVAL_END)
            earn = _compute_earnings_df(combined, MINER_ID, pool)
            daily = earn.groupby("date")["usd_per_round"].sum() if not earn.empty else pd.Series(dtype=float)
            # same estimate for the field's rank-8 weight, for comparison
            print("BT RESULT", name, slug, "rounds", len(rk), "rank_median", float(rk["rank"].median()) if len(rk) else None,
                  "rank_last", int(rk["rank"].iloc[-1]) if len(rk) else None, "of", int(rk["n"].iloc[-1]) if len(rk) else None,
                  "rank_best", int(rk["rank"].min()) if len(rk) else None, "rank_worst", int(rk["rank"].max()) if len(rk) else None)
            print("BT USD_DAY", name, slug, {str(k.date()): round(v, 1) for k, v in daily.items()})
            print("BT POOL", {str(k.date()): round(v) for k, v in pool.items()})
            out[f"{name}_{slug}"] = {"ranks": rk.assign(t=rk["t"].astype(str)).to_dict("records"),
                                     "usd_day": {str(k.date()): v for k, v in daily.items()}}
    Path("bt_out.json").write_text(json.dumps(out, default=str))


if __name__ == "__main__":
    main()
