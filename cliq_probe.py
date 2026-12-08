"""Diagnose W&B access for the CliqueAI logs (read-only)."""
import json, os, traceback
out = {}
try:
    import wandb
    api = wandb.Api(api_key=os.environ["WANDB_API_KEY"], timeout=60)
    try:
        v = api.viewer
        out["viewer"] = {"username": getattr(v, "username", None), "entity": getattr(v, "entity", None)}
    except Exception as e:
        out["viewer_err"] = repr(e)[:300]
    for ent in ("toptensor-ai", "toptensor", "TopTensor"):
        try:
            out[f"projects_{ent}"] = [p.name for p in api.projects(ent)][:30]
        except Exception as e:
            out[f"projects_{ent}_err"] = repr(e)[:200]
    for path in ("toptensor-ai/CliqueAI", "toptensor-ai/cliqueai", "toptensor/CliqueAI"):
        try:
            rs = api.runs(path, per_page=5)
            out[f"runs_{path}"] = [(r.id, r.name, str(r.created_at)) for r, _ in zip(rs, range(5))]
        except Exception as e:
            out[f"runs_{path}_err"] = repr(e)[:200]
except Exception:
    out["err"] = traceback.format_exc()[-1200:]
os.makedirs("out", exist_ok=True)
json.dump(out, open("out/cliq_probe.json", "w"), default=str)
print(json.dumps(out, default=str)[:2000])
