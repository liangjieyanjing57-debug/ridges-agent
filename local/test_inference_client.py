"""Fake sandbox proxy: checks the agent's standard-library inference client offline. Run with a Python that has no requests.

usage: python local/test_inference_client.py {openai_route|legacy_only|refuse_model|bad_request}
"""
import json, os, sys, threading
from http.server import BaseHTTPRequestHandler, HTTPServer

MODE = sys.argv[1]
seen = []

class H(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass
    def do_GET(self):
        if self.path == "/api/v1/usage":
            self._send(200, {"budget_remaining_usd": 0.25, "models": ["qwen/qwen3-coder-next"]})
        else:
            self._send(404, {"error": "not found"})
    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        seen.append((self.path, body.get("model"), sorted(body)))
        if MODE == "refuse_model" and body.get("model") != "qwen/qwen3-coder-next":
            return self._send(403, {"error": "model not allowed"})
        if MODE == "bad_request":
            return self._send(400, {"error": "context too long"})
        if self.path == "/api/v1/chat/completions" and MODE in ("openai_route", "refuse_model"):
            self._send(200, {"choices": [{"message": {"content": "hello"}, "finish_reason": "stop"}],
                             "usage": {"prompt_tokens": 10, "completion_tokens": 2, "cost": 0.001}})
        elif self.path == "/api/inference" and MODE == "legacy_only":
            self._send(200, "legacy hello")
        else:
            self._send(404, {"error": "no route"})
    def _send(self, code, obj):
        data = json.dumps(obj).encode()
        self.send_response(code); self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data))); self.end_headers(); self.wfile.write(data)

srv = HTTPServer(("127.0.0.1", 0), H)
threading.Thread(target=srv.serve_forever, daemon=True).start()
os.environ["SANDBOX_PROXY_URL"] = f"http://127.0.0.1:{srv.server_port}"
os.environ["RIDGES_INFERENCE_BASE_URL"] = "http://127.0.0.1:9/api/v1"   # refused: stands in for an unreachable host
os.environ["OPENROUTER_API_KEY"] = "sk-test"
os.environ["AGENT_MODELS"] = "deepseek/deepseek-v3.2,qwen/qwen3-coder-next" if MODE == "refuse_model" else "qwen/qwen3-coder-next"
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
try:
    import requests  # noqa
    print("WARNING: requests is importable in this interpreter")
except ImportError:
    print("requests not installed (as in the task container)")
import agent
m = agent.Model()
out = m.chat([{"role": "user", "content": "hi"}], max_tokens=10)
print("content:", repr(out), "finish:", m.last_finish, "blocked:", m.blocked, "models:", m.models)
print("requests seen:", [(p, mo) for p, mo, _k in seen])
print("remaining:", m.remaining())
