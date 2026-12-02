"""Production rehearsal (offline; not part of the agent).

Runs agent.py the way the Ridges sandbox does, with a scripted model behind a local OpenAI-style server:
1. copies the task repository to a fresh git checkout, as the task container's /app;
2. starts the official runtime (ridges_harbor/ridges_miner_runtime.py from the Ridges repository) with the
   task container's interpreter: Python, pytest and the library's own dependencies only, no requests;
3. after the agent returns, runs the harness's agent-side check on the raw patch in that same checkout
   (size limit, then `git apply --check`), where any file the agent left behind makes the check fail;
4. grades the patch with local/verify.py, which follows the sample verifier's rules.

usage: python rehearsal.py <task_dir> <app_dir> <probe_file> <extra_file> <python_of_task_env> <ridges_repo>
"""
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, ".."))
import agent  # noqa: E402  (only for split_probe_text, to read the scripted probe file)

MAX_PATCH_BYTES = 8_000_000


class Script:
    AREAS = 4

    def __init__(self, probe_text, extra_text):
        self.setup, self.probes = agent.split_probe_text(probe_text)
        self.extra = extra_text
        self.calls = []
        self.lock = threading.Lock()

    def answer(self, user):
        if "split the behaviour in scope into" in user:
            kind, out = "areas", "\n".join(f"AREA: part {i + 1} | names | behaviours" for i in range(self.AREAS))
        elif "Write the probes for this area only" in user:
            i = int(user.split("Write the probes for this area only:\n")[1].split("part ")[1].split(" ")[0]) - 1
            kind, out = "area_probes", "```probes\n" + "\n".join(self.probes[i::self.AREAS]) + "\n```"
        elif "This is step 1 of 2" in user:
            kind, out = "setup", f"```python\n{self.setup}\n```"
        elif "so the probes do not yet observe that behaviour" in user:
            kind = "more_probes"
            with self.lock:
                out = self.extra if "more_probes" not in self.calls else ""
        else:
            kind, out = "other", ""
        with self.lock:
            self.calls.append(kind)
        return out


def serve(script):
    class H(BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def _send(self, code, obj):
            data = json.dumps(obj).encode()
            self.send_response(code)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def do_GET(self):
            if self.path == "/api/v1/usage":
                self._send(200, {"budget_remaining_usd": 0.25, "models": ["qwen/qwen3-coder-next"]})
            else:
                self._send(404, {"error": "no route"})

        def do_POST(self):
            body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            if self.path != "/api/v1/chat/completions" or body.get("model") != "qwen/qwen3-coder-next":
                return self._send(404, {"error": "no route"})
            out = script.answer(body["messages"][-1]["content"])
            self._send(200, {"choices": [{"message": {"content": out}, "finish_reason": "stop"}],
                             "usage": {"prompt_tokens": 1000, "completion_tokens": len(out) // 4, "cost": 0.001}})

    srv = ThreadingHTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv


def main(task_dir, app_dir, probe_file, extra_file, task_python, ridges_repo):
    script = Script(open(probe_file).read(), open(extra_file).read())
    srv = serve(script)
    root = tempfile.mkdtemp(prefix="rehearsal_")
    app = os.path.join(root, "app")
    subprocess.run(["git", "clone", "-q", app_dir, app], check=True)
    os.makedirs(os.path.join(app, "regression_tests"), exist_ok=True)  # the images create it empty
    installed = os.path.join(root, "installed-agent")
    os.makedirs(installed)
    shutil.copy(os.environ.get("REHEARSAL_AGENT") or os.path.join(HERE, "..", "agent.py"),
                os.path.join(installed, "agent.py"))
    for f in ("ridges_miner_runtime.py", "_stdlib_contract.py"):
        shutil.copy(os.path.join(ridges_repo, "ridges_harbor", f), os.path.join(installed, f))
    instruction = os.path.join(installed, "instruction.md")
    with open(instruction, "w") as fh:
        fh.write(open(os.path.join(task_dir, "instruction.md")).read().replace("/app", app))
    logs = os.path.join(root, "logs-agent")
    os.makedirs(logs)
    toml = open(os.path.join(task_dir, "task.toml")).read()
    timeout = re.search(r"\[agent\][^\[]*?timeout_sec\s*=\s*([\d.]+)", toml, re.S).group(1)
    env = {
        "PATH": os.environ["PATH"], "HOME": root, "PYTHONPATH": app, "LANG": "C.UTF-8",
        "AGENT_TIMEOUT": timeout, "RIDGES_MAX_COST_USD": "0.29", "EVALUATION_RUN_ID": "rehearsal",
        "SANDBOX_PROXY_URL": f"http://127.0.0.1:{srv.server_port}",
        "OPENROUTER_API_KEY": "sk-rehearsal",
        # openrouter.ai cannot be intercepted here, so the scripted server stands in for it:
        "RIDGES_INFERENCE_BASE_URL": f"http://127.0.0.1:{srv.server_port}/api/v1",
    }
    raw = os.path.join(logs, "raw-patch.diff")
    t0 = time.time()
    cmd = [task_python, "-u", os.path.join(installed, "ridges_miner_runtime.py"), "--agent",
           os.path.join(installed, "agent.py"), "--instruction", instruction, "--patch", raw,
           "--runtime", os.path.join(logs, "runtime.json")]
    with open(os.path.join(logs, "runtime.log"), "w") as fh:
        p = subprocess.run(cmd, cwd=app, env=env, stdout=fh, stderr=subprocess.STDOUT, timeout=float(timeout))
    print(f"[rehearsal] runtime exit {p.returncode} after {time.time() - t0:.0f}s; model calls: {script.calls}")
    if p.returncode != 0:
        print(open(os.path.join(logs, "runtime.log")).read()[-3000:])
        print("REHEARSAL FAILED: the runtime did not produce a patch")
        return 1
    size = os.path.getsize(raw)
    check = subprocess.run(["git", "apply", "--check", raw], cwd=app, capture_output=True, text=True)
    status = subprocess.run(["git", "status", "--porcelain"], cwd=app, capture_output=True, text=True).stdout
    print(f"[rehearsal] patch {size} bytes (limit {MAX_PATCH_BYTES}); agent-side git apply --check: "
          f"{'ok' if check.returncode == 0 else 'FAILED: ' + check.stderr.strip()[:500]}")
    print(f"[rehearsal] files the agent left in the checkout: {status.strip() or 'none'}")
    if size > MAX_PATCH_BYTES or check.returncode != 0:
        print("REHEARSAL FAILED: the harness would reject this patch")
        return 1
    out = subprocess.run([sys.executable, os.path.join(HERE, "verify.py"), task_dir, app_dir, raw],
                         capture_output=True, text=True)
    print("[rehearsal] verify:", out.stdout.strip())
    shutil.rmtree(root, ignore_errors=True)
    return 0


if __name__ == "__main__":
    sys.exit(main(*sys.argv[1:7]))
