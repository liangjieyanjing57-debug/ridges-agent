"""Try to read CliqueAI's public validator logs on W&B anonymously. Read-only."""
import json, os, traceback
out = {}
try:
    import wandb
    api = wandb.Api(timeout=60)
    runs = api.runs("toptensor-ai/CliqueAI", per_page=10, order="-created_at")
    rows = []
    for i, run in enumerate(runs):
        if i >= 6: break
        info = {"id": run.id, "name": run.name, "created": str(run.created_at), "state": run.state}
        try:
            h = run.history(samples=40, pandas=False)
            info["history_rows"] = len(h)
            info["sample"] = h[:30]
        except Exception as e:
            info["history_err"] = repr(e)[:300]
        rows.append(info)
    out["runs"] = rows
    out["ok"] = True
except Exception:
    out["err"] = traceback.format_exc()[-1500:]
os.makedirs("out", exist_ok=True)
json.dump(out, open("out/cliq.json", "w"), default=str)
print("ok", out.get("ok"), out.get("err", "")[-300:])
