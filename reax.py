"""Read SN92 (REAX) miner commitments and pay from the chain. Read-only."""
import json, os, traceback
import bittensor as bt

out = {"ok": False}
try:
    st = bt.Subtensor(network="finney")
    out["block"] = st.get_current_block()
    try:
        out["commitments"] = {k: str(v) for k, v in (st.get_all_commitments(netuid=92) or {}).items()}
    except Exception as e:
        out["commit_err"] = repr(e)
    mg = st.metagraph(netuid=92, lite=True)
    out["hotkeys"] = list(mg.hotkeys)
    out["coldkeys"] = list(mg.coldkeys)
    out["emission"] = [float(x) for x in mg.emission]
    out["incentive"] = [float(x) for x in mg.incentive]
    out["dividends"] = [float(x) for x in mg.dividends]
    out["axons"] = [f"{a.ip}:{a.port}" for a in mg.axons]
    out["ok"] = True
except Exception:
    out["err"] = traceback.format_exc()
os.makedirs("out", exist_ok=True)
json.dump(out, open("out/reax.json", "w"))
print("ok", out.get("ok"), "commitments", len(out.get("commitments") or {}), out.get("commit_err", "")[:200])
