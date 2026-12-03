"""Public Harnyx monitoring MCP (https://api.harnyx.ai/mcp): champion script, per-task results and
execution logs, saved under out/mcp/ for offline study. Uses only public, unauthenticated tools."""
import base64
import json
import os
import sys
import time
import urllib.error
import urllib.request

URL = "https://api.harnyx.ai/mcp"
OUT = "out/mcp"
BATCH = sys.argv[1] if len(sys.argv) > 1 else ""
OUR_UID = int(sys.argv[2]) if len(sys.argv) > 2 else 21
LOG_TASKS = int(sys.argv[3]) if len(sys.argv) > 3 else 4


class MCP:
    def __init__(self):
        self.sid, self.n, self.schemas = None, 0, {}

    def _post(self, payload):
        headers = {"Content-Type": "application/json", "Accept": "application/json, text/event-stream",
                   "MCP-Protocol-Version": "2025-06-18", "User-Agent": "harnyx-study/1"}
        if self.sid:
            headers["Mcp-Session-Id"] = self.sid
        req = urllib.request.Request(URL, data=json.dumps(payload).encode(), headers=headers, method="POST")
        with urllib.request.urlopen(req, timeout=180) as resp:
            sid = resp.headers.get("Mcp-Session-Id")
            if sid:
                self.sid = sid
            ctype = resp.headers.get("Content-Type", "")
            body = resp.read().decode("utf-8", "replace")
        if "id" not in payload:
            return None
        if "text/event-stream" in ctype:
            found = []
            for block in body.replace("\r\n", "\n").split("\n\n"):
                data = "\n".join(l[5:].lstrip() for l in block.split("\n") if l.startswith("data:"))
                if not data:
                    continue
                try:
                    found.append(json.loads(data))
                except ValueError:
                    pass
            for msg in found:
                if msg.get("id") == payload["id"]:
                    return msg
            return {"_raw": body[:4000]}
        return json.loads(body) if body.strip() else None

    def rpc(self, method, params=None, notify=False):
        payload = {"jsonrpc": "2.0", "method": method, "params": params or {}}
        if not notify:
            self.n += 1
            payload["id"] = self.n
        for attempt in range(4):
            try:
                return self._post(payload)
            except urllib.error.HTTPError as exc:
                text = exc.read().decode("utf-8", "replace")[:1000]
                if exc.code in (400, 401, 403, 404, 422):
                    return {"_http": exc.code, "_body": text}
                time.sleep(3 + 4 * attempt)
            except Exception as exc:
                time.sleep(3 + 4 * attempt)
        return {"_error": "gave up", "method": method}

    def start(self):
        init = self.rpc("initialize", {"protocolVersion": "2025-06-18", "capabilities": {},
                                       "clientInfo": {"name": "harnyx-study", "version": "1"}})
        self.rpc("notifications/initialized", notify=True)
        tools = self.rpc("tools/list")
        for t in ((tools or {}).get("result") or {}).get("tools", []):
            self.schemas[t["name"]] = t.get("inputSchema") or {}
        return init, tools

    def tool(self, name, **args):
        props = (self.schemas.get(name) or {}).get("properties")
        if props:
            args = {k: v for k, v in args.items() if k in props and v is not None}
        res = self.rpc("tools/call", {"name": name, "arguments": args})
        result = (res or {}).get("result") if isinstance(res, dict) else None
        if not isinstance(result, dict):
            return {"_raw": res, "_args": args}
        if result.get("structuredContent") is not None:
            return result["structuredContent"]
        texts = [c.get("text", "") for c in result.get("content", []) if c.get("type") == "text"]
        joined = "\n".join(texts)
        try:
            return json.loads(joined)
        except ValueError:
            return {"_text": joined, "_isError": result.get("isError"), "_args": args}


def save(name, obj):
    with open(os.path.join(OUT, name), "w") as handle:
        json.dump(obj, handle, indent=1, ensure_ascii=False)


def find(obj, key):
    """First value for key anywhere inside obj."""
    if isinstance(obj, dict):
        if key in obj:
            return obj[key]
        for v in obj.values():
            got = find(v, key)
            if got is not None:
                return got
    elif isinstance(obj, list):
        for v in obj:
            got = find(v, key)
            if got is not None:
                return got
    return None


def main():
    os.makedirs(OUT, exist_ok=True)
    m = MCP()
    init, tools = m.start()
    save("initialize.json", init)
    save("tools.json", tools)
    print("tools:", sorted(m.schemas))

    champ = m.tool("get_champion")
    save("champion.json", champ)
    script_id = find(champ, "script_id")
    bench = m.tool("get_benchmark")
    save("benchmark.json", bench)
    save("validators.json", m.tool("get_validators"))
    ids = [i for i in {script_id, find(bench, "script_id"), find(bench, "champion_artifact_id")} if i]
    for i in ids:
        script = m.tool("get_miner_script", artifact_id=i, include_content=True)
        content = find(script, "content_b64")
        if content:
            with open(os.path.join(OUT, "script_%s.py" % i[:8]), "wb") as handle:
                handle.write(base64.b64decode(content))
            if isinstance(script, dict):
                script = {k: v for k, v in script.items() if k != "content_b64"}
        save("script_meta_%s.json" % i[:8], script)
        print("script", i, "content" if content else "no content")

    batches = m.tool("list_miner_task_batches")
    save("batches.json", batches)
    batch_id = BATCH or find(batches, "batch_id")
    detail = m.tool("get_miner_task_batch", batch_id=batch_id)
    save("batch_detail.json", detail)
    save("batch_comparison.json", m.tool("get_miner_task_batch_comparison", batch_id=batch_id))
    index = m.tool("list_miner_task_batch_artifact_comparisons", batch_id=batch_id)
    save("artifact_index.json", index)

    artifacts = find(detail, "artifacts") or []
    champion_artifact = find(detail, "champion_artifact_id")
    ours = [a.get("artifact_id") for a in artifacts if isinstance(a, dict) and a.get("uid") == OUR_UID]
    wanted = [x for x in [champion_artifact] + ours if x]
    # Also the best few challengers by the index, when it carries scores.
    rows = find(index, "artifacts") or find(index, "items") or (index if isinstance(index, list) else [])
    scored = []
    for r in rows if isinstance(rows, list) else []:
        if isinstance(r, dict) and r.get("artifact_id"):
            s = r.get("overall_score") or r.get("score") or find(r, "overall") or 0
            try:
                scored.append((float(s), r["artifact_id"]))
            except (TypeError, ValueError):
                pass
    for _s, a in sorted(scored, reverse=True)[:4]:
        if a not in wanted:
            wanted.append(a)
    print("artifacts studied:", wanted)

    tasks = find(detail, "tasks") or []
    task_ids = [t.get("task_id") for t in tasks if isinstance(t, dict) and t.get("task_id")]
    for a in wanted:
        save("artifact_%s.json" % a[:8], m.tool("get_miner_task_batch_artifact_comparison",
                                                batch_id=batch_id, artifact_id=a))
        pages, cursor = [], None
        for _ in range(20):
            page = m.tool("get_miner_task_batch_results", batch_id=batch_id, artifact_id=a, limit=200,
                          cursor=cursor)
            pages.append(page)
            cursor = find(page, "next_cursor")
            if not cursor:
                break
        save("results_%s.json" % a[:8], pages)

    # Full detail with execution logs for the champion and for us, then the logged requests for a few tasks.
    for a in [x for x in [champion_artifact] + ours if x]:
        logged = 0
        for t in task_ids:
            res = m.tool("get_task_results", batch_id=batch_id, artifact_id=a, task_id=t)
            save("task_%s_%s.json" % (a[:8], t[:8]), res)
            if logged >= LOG_TASKS:
                continue
            results = find(res, "results") or []
            if not results:
                continue
            first = results[0]
            hotkey = first.get("validator_hotkey")
            entries = []
            attempts = first.get("attempts") or []
            if attempts:
                for att in attempts:
                    for e in att.get("execution_log") or []:
                        entries.append((att.get("attempt_number"), e.get("entry_index")))
            for e in first.get("execution_log") or []:
                entries.append((None, e.get("entry_index")))
            got = []
            for attempt_number, entry_index in entries[:60]:
                if entry_index is None:
                    continue
                got.append(m.tool("get_task_execution_log_entry", batch_id=batch_id, artifact_id=a, task_id=t,
                                  validator_hotkey=hotkey, entry_index=entry_index,
                                  attempt_number=attempt_number))
            save("log_%s_%s.json" % (a[:8], t[:8]), got)
            logged += 1
    print("done")


if __name__ == "__main__":
    main()
