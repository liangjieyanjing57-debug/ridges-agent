"""Regression-suite writer.

Given a problem statement that asks for a pytest regression suite for part of a
Python repository, this agent:

1. reads the in-scope source, docs and the repository's own tests,
2. asks a model for a first suite (split into several files),
3. runs the suite several times on the current code and repairs or removes
   tests that fail or are not stable,
4. checks the suite against behaviour-preserving rewrites of the code
   (AST round-trip, renamed private helpers and locals) and removes tests that
   depend on implementation details,
5. makes small changes to a scratch copy of the code (mutation testing),
   collects the changes the suite does not notice, and asks the model for
   tests that pin down that behaviour,
6. re-checks everything and returns the suite as a unified diff.

The model is only used for writing and repairing tests; every keep/drop
decision is made by running the tests.
"""

import ast
import difflib
import hashlib
import json
import os
import random
import re
import shutil
import subprocess
import sys
import tempfile
import time
import traceback
import xml.etree.ElementTree as ET

import requests

# ---------------------------------------------------------------------------
# Runtime limits
# ---------------------------------------------------------------------------

START = time.time()
_timeout_raw = os.getenv("AGENT_TIMEOUT")
AGENT_TIMEOUT = float(_timeout_raw) if _timeout_raw else 1500.0
# Keep a safety margin to write the patch before the run is terminated.
DEADLINE = START + max(120.0, AGENT_TIMEOUT * 0.85 - 30.0)
MAX_COST = float(os.getenv("RIDGES_MAX_COST_USD") or "0.29")
PROXY = (os.getenv("SANDBOX_PROXY_URL") or "").rstrip("/")

MODELS = [
    m.strip()
    for m in (os.getenv("AGENT_MODELS") or "qwen/qwen3-coder-next,deepseek/deepseek-v3.2,qwen/qwen3-coder").split(",")
    if m.strip()
]

REPEAT_RUNS = 3          # runs of the suite on the current code per stability check
MAX_MUTANTS = 40         # small code changes tried per improvement round
MAX_SURVIVORS_SHOWN = 10 # undetected changes shown to the model per round
IMPROVE_ROUNDS = 2
CONTEXT_CHARS = 150_000  # source + docs + examples sent to the model


def log(*args):
    print("[agent]", *args, flush=True)


def time_left():
    return DEADLINE - time.time()


# ---------------------------------------------------------------------------
# Model access
# ---------------------------------------------------------------------------


class Model:
    def __init__(self):
        self.spent = 0.0
        self.blocked = False
        self.idx = 0
        if PROXY:
            self.url = PROXY + "/api/v1/chat/completions"
        else:
            base = (os.getenv("RIDGES_INFERENCE_BASE_URL") or "https://openrouter.ai/api/v1").rstrip("/")
            self.url = base + "/chat/completions"
        key = os.getenv("RIDGES_INFERENCE_API_KEY") or os.getenv("OPENROUTER_API_KEY") or ""
        self.headers = {"Content-Type": "application/json"}
        if key:
            self.headers["Authorization"] = "Bearer " + key

    def remaining(self):
        if PROXY:
            try:
                r = requests.get(PROXY + "/api/v1/usage", timeout=10)
                if r.status_code == 200:
                    return float(r.json().get("budget_remaining_usd"))
            except Exception:
                pass
        return MAX_COST - self.spent

    def chat(self, messages, max_tokens=14000, min_budget=0.02):
        if self.blocked:
            return None
        if self.remaining() < min_budget:
            log("budget too low for another call")
            return None
        for attempt in range(4):
            if time_left() < 120:
                log("not enough time for another call")
                return None
            model = MODELS[self.idx]
            payload = {
                "model": model,
                "messages": messages,
                "temperature": 0,
                "max_tokens": max_tokens,
                "usage": {"include": True},
            }
            try:
                r = requests.post(
                    self.url,
                    headers=self.headers,
                    data=json.dumps(payload),
                    timeout=max(60.0, min(600.0, time_left() - 60.0)),
                )
            except Exception as e:
                log("request error:", e)
                time.sleep(3)
                continue
            if r.status_code == 200:
                try:
                    j = r.json()
                    content = j["choices"][0]["message"].get("content") or ""
                    usage = j.get("usage") or {}
                    cost = usage.get("cost")
                    if cost is None:
                        tokens = (usage.get("prompt_tokens") or 0) + 4 * (usage.get("completion_tokens") or 0)
                        cost = tokens * 1e-6
                    self.spent += float(cost)
                    log(f"model={model} cost={float(cost):.4f} spent={self.spent:.4f}")
                    return content
                except Exception as e:
                    log("bad response:", e)
                    return None
            body = r.text[:300]
            log(f"status {r.status_code}: {body}")
            if r.status_code == 429 and ("budget" in body.lower() or self.remaining() < min_budget):
                self.blocked = True
                return None
            if r.status_code in (400, 403, 404) and self.idx + 1 < len(MODELS):
                self.idx += 1
                continue
            if r.status_code in (429, 500, 502, 503, 504):
                time.sleep(5 + 5 * attempt)
                continue
            return None
        return None


# ---------------------------------------------------------------------------
# Task context
# ---------------------------------------------------------------------------


class Task:
    def __init__(self, statement):
        self.statement = statement
        self.repo = self._find_repo()
        self.suite_rel = self._find_suite_dir()
        self.suite_dir = os.path.join(self.repo, self.suite_rel)
        self.pkg, self.pkg_dir = self._find_package()
        self.src_root = os.path.dirname(self.pkg_dir) if self.pkg_dir else self.repo
        self.targets = self._find_targets()
        m = re.search(r"under\s+(\d+)\s+seconds", statement)
        self.time_limit = float(m.group(1)) if m else 30.0
        log(f"repo={self.repo} suite={self.suite_rel} pkg={self.pkg} src_root={self.src_root}")
        log("targets:", [os.path.relpath(t, self.repo) for t in self.targets])

    def _find_repo(self):
        m = re.search(r"repository (?:at|in) `(/[^`\s]+)`", self.statement, re.I)
        if m and os.path.isdir(m.group(1).rstrip("/")):
            return m.group(1).rstrip("/")
        for m in re.finditer(r"`(/[^`\s]+)`", self.statement):
            p = m.group(1).rstrip("/")
            if os.path.isdir(p) and (os.path.isdir(os.path.join(p, ".git")) or len(p.split("/")) == 2):
                return p
        for p in (os.getcwd(), "/repo", "/app"):
            if os.path.isdir(p) and os.path.isdir(os.path.join(p, ".git")):
                return p
        return os.getcwd()

    def _find_suite_dir(self):
        m = re.search(r"Add files only under `([^`]+)`", self.statement)
        if m:
            p = m.group(1).rstrip("/")
            if p.startswith("/"):
                rel = os.path.relpath(p, self.repo)
                if not rel.startswith(".."):
                    return rel
            else:
                return p
        return "regression_tests"

    def _find_package(self):
        names = []
        m = re.search(r"Import from `([A-Za-z_][\w.]*)`", self.statement)
        if m:
            names.append(m.group(1).split(".")[0])
        for m in re.finditer(r"`([A-Za-z_]\w*)/[\w/]+\.py`", self.statement):
            names.append(m.group(1))
        m = re.search(r"importable from `[^`]+`", self.statement)
        for n in names + [None]:
            if n is None:
                break
            for base in (self.repo, os.path.join(self.repo, "src"), os.path.join(self.repo, "lib")):
                d = os.path.join(base, n)
                if os.path.isfile(os.path.join(d, "__init__.py")):
                    return n, d
                if os.path.isfile(d + ".py"):
                    return n, d + ".py"
        # Fall back to the top-level package mentioned most in the statement.
        best, best_count = None, -1
        for base in (self.repo, os.path.join(self.repo, "src")):
            if not os.path.isdir(base):
                continue
            for n in sorted(os.listdir(base)):
                d = os.path.join(base, n)
                if os.path.isfile(os.path.join(d, "__init__.py")) and n not in ("tests", "test", "docs"):
                    c = self.statement.count(n)
                    if c > best_count:
                        best, best_count = (n, d), c
        if best:
            return best
        return None, None

    def _find_targets(self):
        found = []
        for m in re.finditer(r"`([\w./-]+\.py)`", self.statement):
            p = os.path.join(self.repo, m.group(1))
            if os.path.isfile(p) and p not in found:
                found.append(p)
        if not found and self.pkg_dir:
            if os.path.isfile(self.pkg_dir):
                found = [self.pkg_dir]
            else:
                for root, _dirs, files in os.walk(self.pkg_dir):
                    for f in sorted(files):
                        if f.endswith(".py"):
                            found.append(os.path.join(root, f))
        return found[:30]


def read(path, limit=None):
    try:
        with open(path, "r", encoding="utf-8", errors="replace") as f:
            s = f.read()
    except Exception:
        return ""
    return s if limit is None else s[:limit]


def build_context(task):
    parts = []
    budget = CONTEXT_CHARS
    for t in task.targets:
        s = read(t, 60_000)
        rel = os.path.relpath(t, task.repo)
        block = f"### SOURCE {rel}\n```python\n{s}\n```\n"
        if len(block) > budget:
            block = block[:budget]
        parts.append(block)
        budget -= len(block)
        if budget <= 0:
            break
    # Documentation mentioning the package.
    doc_files = []
    for d in ("README.rst", "README.md", "README.txt", "README"):
        p = os.path.join(task.repo, d)
        if os.path.isfile(p):
            doc_files.append(p)
    for sub in ("doc", "docs"):
        base = os.path.join(task.repo, sub)
        if os.path.isdir(base):
            for root, _d, files in os.walk(base):
                for f in sorted(files):
                    if f.endswith((".rst", ".md", ".txt")):
                        doc_files.append(os.path.join(root, f))
    doc_budget = min(30_000, max(0, budget))
    for p in doc_files:
        if doc_budget <= 0:
            break
        s = read(p, doc_budget)
        rel = os.path.relpath(p, task.repo)
        parts.append(f"### DOC {rel}\n{s}\n")
        doc_budget -= len(s)
        budget -= len(s)
    # The repository's own tests, for API usage examples.
    ex_budget = min(20_000, max(0, budget))
    names = {os.path.splitext(os.path.basename(t))[0] for t in task.targets}
    for sub in ("tests", "test"):
        base = os.path.join(task.repo, sub)
        if not os.path.isdir(base):
            continue
        cands = []
        for root, _d, files in os.walk(base):
            for f in sorted(files):
                if f.endswith(".py") and f.startswith("test"):
                    p = os.path.join(root, f)
                    score = sum(1 for n in names if n in f)
                    cands.append((-score, p))
        for _s, p in sorted(cands):
            if ex_budget <= 0:
                break
            s = read(p, min(ex_budget, 8_000))
            parts.append(f"### EXISTING TEST {os.path.relpath(p, task.repo)} (excerpt)\n```python\n{s}\n```\n")
            ex_budget -= len(s)
    return "\n".join(parts)


# ---------------------------------------------------------------------------
# Suite files
# ---------------------------------------------------------------------------

FILE_RE = re.compile(r"###\s*FILE:\s*([\w./-]+)\s*\n```(?:python|py)?\s*\n(.*?)```", re.S)


def parse_files(text):
    out = {}
    if not text:
        return out
    for name, body in FILE_RE.findall(text):
        base = os.path.basename(name)
        if not base.endswith(".py"):
            base += ".py"
        if not (base.startswith("test_") or base.endswith("_test.py")):
            base = "test_" + base
        try:
            ast.parse(body)
        except SyntaxError as e:
            log(f"dropping {base}: syntax error {e}")
            continue
        out[base] = body.rstrip() + "\n"
    return out


class Suite:
    def __init__(self, task):
        self.task = task
        self.files = {}  # name -> content

    def write(self):
        os.makedirs(self.task.suite_dir, exist_ok=True)
        for name, body in self.files.items():
            with open(os.path.join(self.task.suite_dir, name), "w", encoding="utf-8") as fh:
                fh.write(body)

    def copy_to(self, dest):
        os.makedirs(dest, exist_ok=True)
        for name, body in self.files.items():
            with open(os.path.join(dest, name), "w", encoding="utf-8") as fh:
                fh.write(body)

    def count_tests(self):
        n = 0
        for body in self.files.values():
            try:
                tree = ast.parse(body)
            except SyntaxError:
                continue
            for node in ast.walk(tree):
                if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name.startswith("test"):
                    n += 1
        return n

    def remove_tests(self, ids):
        """Remove test functions given junit ids (file, class, func)."""
        by_file = {}
        for fname, cls, func in ids:
            by_file.setdefault(fname, set()).add((cls, func))
        for fname, items in by_file.items():
            if fname not in self.files:
                continue
            new = remove_functions(self.files[fname], items)
            if new is None or self._no_tests(new):
                log(f"dropping file {fname}")
                del self.files[fname]
            else:
                self.files[fname] = new

    @staticmethod
    def _no_tests(body):
        try:
            tree = ast.parse(body)
        except SyntaxError:
            return True
        return not any(
            isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)) and n.name.startswith("test") for n in ast.walk(tree)
        )


FORBIDDEN_IN_TESTS = ("__file__", "getsource", "os.environ", "sys.argv", "time.sleep(", "socket.", "urllib.request")


def hygiene_filter(task, files):
    """Remove tests that reach into private names or depend on paths/environment."""
    out = {}
    pkg = re.escape(task.pkg or "")
    private_import = re.compile(rf"^\s*(from\s+{pkg}(\.\w+)*\s+import\s+.*\b_\w|from\s+{pkg}\._|import\s+{pkg}\._)", re.M) if pkg else None
    allowed_private = {"_replace", "_asdict", "_fields", "_make", "_field_defaults"}

    def touches_private(fn):
        for sub in ast.walk(fn):
            if isinstance(sub, ast.Attribute) and sub.attr.startswith("_") and not sub.attr.startswith("__") \
                    and sub.attr not in allowed_private:
                return True
        return False
    for name, body in files.items():
        if private_import and private_import.search(body):
            log(f"dropping {name}: imports private names")
            continue
        try:
            tree = ast.parse(body)
        except SyntaxError:
            continue
        lines = body.splitlines()
        bad = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.ClassDef):
                for m in node.body:
                    if isinstance(m, (ast.FunctionDef, ast.AsyncFunctionDef)) and m.name.startswith("test"):
                        text = "\n".join(lines[m.lineno - 1:m.end_lineno])
                        if any(t in text for t in FORBIDDEN_IN_TESTS) or touches_private(m):
                            bad.add((node.name, m.name))
        for node in tree.body:
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name.startswith("test"):
                text = "\n".join(lines[node.lineno - 1:node.end_lineno])
                if any(t in text for t in FORBIDDEN_IN_TESTS) or touches_private(node):
                    bad.add(("", node.name))
        if bad:
            log(f"{name}: removing {len(bad)} tests that depend on internals or the environment")
            body = remove_functions(body, bad)
            if body is None or Suite._no_tests(body):
                continue
        out[name] = body
    return out


def remove_functions(body, items):
    try:
        tree = ast.parse(body)
    except SyntaxError:
        return None
    lines = body.splitlines(keepends=True)
    spans = []
    wanted_top = {f for c, f in items if not c}
    wanted_cls = {}
    for c, f in items:
        if c:
            wanted_cls.setdefault(c, set()).add(f)

    def span(node):
        start = min([node.lineno] + [d.lineno for d in node.decorator_list])
        return start, node.end_lineno

    for node in tree.body:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name in wanted_top:
            spans.append(span(node))
        elif isinstance(node, ast.ClassDef) and node.name in wanted_cls:
            methods = [
                n for n in node.body if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))
            ]
            kill = [n for n in methods if n.name in wanted_cls[node.name]]
            remaining_tests = [n for n in methods if n.name.startswith("test") and n not in kill]
            if not remaining_tests:
                spans.append(span(node))
            else:
                spans.extend(span(n) for n in kill)
    if not spans:
        return body
    drop = set()
    for a, b in spans:
        drop.update(range(a, b + 1))
    new = "".join(l for i, l in enumerate(lines, start=1) if i not in drop)
    try:
        ast.parse(new)
    except SyntaxError:
        return None
    return new


# ---------------------------------------------------------------------------
# Running the suite
# ---------------------------------------------------------------------------


def parse_junit(path, stems):
    """Return {(file, class, func, full_name): status}."""
    try:
        root = ET.parse(path).getroot()
    except Exception:
        return None
    results = {}
    for tc in root.iter("testcase"):
        classname = tc.get("classname") or ""
        name = tc.get("name") or ""
        parts = classname.split(".")
        fname, cls = None, ""
        for i, part in enumerate(parts):
            if part in stems:
                fname = part + ".py"
                cls = ".".join(parts[i + 1:])
                break
        if fname is None:
            fname = (parts[-1] + ".py") if parts and parts[-1] else ""
        func = name.split("[")[0]
        status = "pass"
        for child in tc:
            if child.tag in ("failure", "error"):
                status = "fail"
            elif child.tag == "skipped":
                status = "skip"
        results[(fname, cls, func, name)] = status
    return results


def run_suite(task, suite, variant_src=None, timeout=None, stop_first=False):
    """Run the suite. Returns (results_or_None, rc, seconds)."""
    timeout = timeout or max(20.0, task.time_limit * 2)
    tmp = tempfile.mkdtemp(prefix="rsuite_")
    try:
        sdir = os.path.join(tmp, os.path.basename(task.suite_rel) or "regression_tests")
        suite.copy_to(sdir)
        work = os.path.join(tmp, "home")
        os.makedirs(work)
        paths = []
        if variant_src:
            paths.append(variant_src)
        paths.append(task.src_root)
        paths += [p for p in (os.environ.get("PYTHONPATH") or "").split(os.pathsep) if p and p not in paths]
        env = {
            "PATH": os.environ.get("PATH", "/usr/bin:/bin"),
            "HOME": work,
            "TMPDIR": work,
            "PYTHONHASHSEED": "0",
            "PYTHONDONTWRITEBYTECODE": "1",
            "PYTHONPATH": os.pathsep.join(paths),
            "LANG": "C.UTF-8",
        }
        junit = os.path.join(tmp, "junit.xml")
        cmd = [
            sys.executable, "-m", "pytest", sdir, "-q", "-p", "no:cacheprovider",
            "-c", os.devnull, "--rootdir", tmp, "--junitxml", junit,
        ]
        if stop_first:
            cmd.append("-x")
        t0 = time.time()
        try:
            p = subprocess.run(cmd, cwd=tmp, env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                               timeout=timeout)
            rc, out = p.returncode, p.stdout.decode("utf-8", "replace")
        except subprocess.TimeoutExpired:
            return None, "timeout", time.time() - t0
        dt = time.time() - t0
        res = parse_junit(junit, {os.path.splitext(n)[0] for n in suite.files})
        if res is not None:
            res["__output__"] = out[-6000:]
        return res, rc, dt
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def failing_ids(res):
    return {(k[0], k[1], k[2]) for k, v in res.items() if k != "__output__" and v == "fail"}


def collect_errors_by_file(task, suite):
    """Drop files that fail to import/collect on the current code."""
    bad = []
    for name in list(suite.files):
        one = Suite(task)
        one.files = {name: suite.files[name]}
        res, rc, _dt = run_suite(task, one, timeout=60)
        if res is None or rc in (2, 3, 4, 5) or rc == "timeout":
            # rc 5 = no tests collected
            ok_tests = res and any(k != "__output__" and v == "pass" for k, v in res.items())
            if not ok_tests:
                bad.append(name)
    for name in bad:
        log(f"dropping {name}: does not collect/run")
        del suite.files[name]


def failure_report(res, limit=12000):
    out = res.get("__output__", "") if res else ""
    return out[-limit:]


# ---------------------------------------------------------------------------
# Variants of the code: rewrites (must not be detected) and mutants
# ---------------------------------------------------------------------------


def make_variant(task, replacements):
    """Copy the package to a temp src root, replacing some files. Returns src path."""
    tmp = tempfile.mkdtemp(prefix="rvar_")
    if os.path.isdir(task.pkg_dir):
        dest = os.path.join(tmp, os.path.basename(task.pkg_dir))
        shutil.copytree(task.pkg_dir, dest, ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
        for path, content in replacements.items():
            rel = os.path.relpath(path, task.pkg_dir)
            if rel.startswith(".."):
                continue
            with open(os.path.join(dest, rel), "w", encoding="utf-8") as fh:
                fh.write(content)
    else:
        dest = os.path.join(tmp, os.path.basename(task.pkg_dir))
        content = replacements.get(task.pkg_dir, read(task.pkg_dir))
        with open(dest, "w", encoding="utf-8") as fh:
            fh.write(content)
    return tmp


def variant_imports(task, src):
    env = dict(PATH=os.environ.get("PATH", ""), PYTHONPATH=os.pathsep.join([src, task.src_root]),
               PYTHONDONTWRITEBYTECODE="1")
    try:
        p = subprocess.run([sys.executable, "-c", f"import {task.pkg}"], env=env, cwd=src,
                           stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=60)
        return p.returncode == 0
    except Exception:
        return False


def in_package(task, path):
    if not task.pkg_dir:
        return False
    if os.path.isfile(task.pkg_dir):
        return os.path.abspath(path) == os.path.abspath(task.pkg_dir)
    return not os.path.relpath(path, task.pkg_dir).startswith("..")


class Renamer(ast.NodeTransformer):
    def __init__(self, mapping):
        self.mapping = mapping

    def visit_Name(self, node):
        if node.id in self.mapping:
            node.id = self.mapping[node.id]
        return node

    def visit_FunctionDef(self, node):
        if node.name in self.mapping:
            node.name = self.mapping[node.name]
        self.generic_visit(node)
        return node

    visit_AsyncFunctionDef = visit_FunctionDef

    def visit_ClassDef(self, node):
        if node.name in self.mapping:
            node.name = self.mapping[node.name]
        self.generic_visit(node)
        return node


class LocalRenamer(ast.NodeTransformer):
    """Rename plain local variables (not parameters, globals or closures)."""

    def visit_FunctionDef(self, node):
        self.generic_visit(node)
        params = {a.arg for a in node.args.args + node.args.kwonlyargs + node.args.posonlyargs}
        if node.args.vararg:
            params.add(node.args.vararg.arg)
        if node.args.kwarg:
            params.add(node.args.kwarg.arg)
        declared = set()
        unsafe = False
        for sub in ast.walk(node):
            if isinstance(sub, (ast.Global, ast.Nonlocal)):
                declared.update(sub.names)
            if isinstance(sub, ast.Call) and isinstance(sub.func, ast.Name) and sub.func.id in ("locals", "vars", "eval", "exec"):
                unsafe = True
            if sub is not node and isinstance(sub, (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda, ast.ClassDef)):
                unsafe = True  # closures may read locals
        if unsafe:
            return node
        assigned = set()
        string_bound = set()  # names bound through plain strings in the AST; leave them alone
        for sub in ast.walk(node):
            if isinstance(sub, ast.Name) and isinstance(sub.ctx, ast.Store):
                assigned.add(sub.id)
            elif isinstance(sub, ast.ExceptHandler) and sub.name:
                string_bound.add(sub.name)
            elif isinstance(sub, ast.alias):
                string_bound.add((sub.asname or sub.name).split(".")[0])
            elif hasattr(ast, "MatchAs") and isinstance(sub, (ast.MatchAs, ast.MatchStar)) and sub.name:
                string_bound.add(sub.name)
            elif hasattr(ast, "MatchMapping") and isinstance(sub, ast.MatchMapping) and sub.rest:
                string_bound.add(sub.rest)
        names = sorted(assigned - params - declared - string_bound)
        mapping = {n: f"{n}_rw" for n in names if not n.startswith("__")}
        if mapping:
            for sub in ast.walk(node):
                if isinstance(sub, ast.Name) and sub.id in mapping:
                    sub.id = mapping[sub.id]
        return node

    visit_AsyncFunctionDef = visit_FunctionDef


def rewrite_variants(task):
    """Behaviour-preserving rewrites of the target files."""
    targets = [t for t in task.targets if in_package(task, t)]
    sources = {}
    for t in targets:
        try:
            sources[t] = ast.parse(read(t))
        except SyntaxError:
            pass
    variants = []
    # 1. AST round trip (formatting, comments).
    rt = {}
    for t, tree in sources.items():
        try:
            rt[t] = ast.unparse(tree) + "\n"
        except Exception:
            pass
    if rt:
        variants.append(("roundtrip", rt))
    # 2. Private module-level names and plain locals renamed.
    all_pkg_text = ""
    if os.path.isdir(task.pkg_dir):
        for root, _d, files in os.walk(task.pkg_dir):
            for f in files:
                if f.endswith(".py"):
                    all_pkg_text += read(os.path.join(root, f)) + "\n"
    ren = {}
    for t in sources:
        tree = ast.parse(read(t))
        own = read(t)
        private = set()
        for node in tree.body:
            names = []
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                names = [node.name]
            elif isinstance(node, ast.Assign):
                names = [x.id for x in node.targets if isinstance(x, ast.Name)]
            for n in names:
                if n.startswith("_") and not n.startswith("__"):
                    # only names not referenced from other modules
                    if all_pkg_text.count(n) == own.count(n):
                        private.add(n)
        # Names that also appear inside string literals may be looked up by name; leave them.
        strings = " ".join(
            n.value for n in ast.walk(tree) if isinstance(n, ast.Constant) and isinstance(n.value, str)
        )
        mapping = {n: n + "_impl" for n in private if n not in strings}
        if not mapping:
            continue
        tree = Renamer(mapping).visit(tree)
        try:
            ren[t] = ast.unparse(ast.fix_missing_locations(tree)) + "\n"
        except Exception:
            pass
    if ren:
        variants.append(("renamed", ren))
    return variants


SWAP_CMP = {ast.Lt: ast.LtE, ast.LtE: ast.Lt, ast.Gt: ast.GtE, ast.GtE: ast.Gt, ast.Eq: ast.NotEq,
            ast.NotEq: ast.Eq, ast.Is: ast.IsNot, ast.IsNot: ast.Is, ast.In: ast.NotIn, ast.NotIn: ast.In}
SWAP_BIN = {ast.Add: ast.Sub, ast.Sub: ast.Add, ast.Mult: ast.Div, ast.Div: ast.Mult,
            ast.FloorDiv: ast.Div, ast.Mod: ast.FloorDiv, ast.Pow: ast.Mult}
SKIP_FUNCS = {"__repr__", "__str__", "__format__"}


def _func_ranges(tree):
    out = []
    for node in ast.walk(tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            out.append((node.lineno, node.end_lineno, node.name))
    return out


def _owner(ranges, lineno):
    best = None
    for a, b, name in ranges:
        if a <= lineno <= b and (best is None or a >= best[0]):
            best = (a, b, name)
    return best[2] if best else None


def mutation_sites(tree):
    ranges = _func_ranges(tree)
    docstrings = set()
    for node in ast.walk(tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef, ast.Module)):
            body = getattr(node, "body", [])
            if body and isinstance(body[0], ast.Expr) and isinstance(getattr(body[0], "value", None), ast.Constant):
                docstrings.add(id(body[0].value))
    sites = []
    for idx, node in enumerate(ast.walk(tree)):
        line = getattr(node, "lineno", None)
        if line is None:
            continue
        owner = _owner(ranges, line)
        if owner is None or owner in SKIP_FUNCS:
            # keep signature defaults (owner is the function itself) but skip module level
            if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                continue
        if isinstance(node, ast.Compare):
            for j, op in enumerate(node.ops):
                if type(op) in SWAP_CMP:
                    sites.append((idx, "cmp", j, owner))
        elif isinstance(node, ast.BinOp) and type(node.op) in SWAP_BIN:
            sites.append((idx, "bin", 0, owner))
        elif isinstance(node, ast.BoolOp):
            sites.append((idx, "bool", 0, owner))
        elif isinstance(node, ast.UnaryOp) and isinstance(node.op, ast.Not):
            sites.append((idx, "not", 0, owner))
        elif isinstance(node, ast.Constant) and id(node) not in docstrings:
            if isinstance(node.value, bool):
                sites.append((idx, "boolconst", 0, owner))
            elif isinstance(node.value, (int, float)) and abs(node.value) < 10_000:
                sites.append((idx, "num", 0, owner))
        elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name not in SKIP_FUNCS:
            for j, d in enumerate(node.args.defaults + node.args.kw_defaults):
                if isinstance(d, ast.Constant) and d.value is not None:
                    sites.append((idx, "default", j, node.name))
    return sites


def apply_mutation(source, site):
    tree = ast.parse(source)
    idx, kind, j, _owner_name = site
    for k, node in enumerate(ast.walk(tree)):
        if k != idx:
            continue
        if kind == "cmp":
            node.ops[j] = SWAP_CMP[type(node.ops[j])]()
        elif kind == "bin":
            node.op = SWAP_BIN[type(node.op)]()
        elif kind == "bool":
            node.op = ast.Or() if isinstance(node.op, ast.And) else ast.And()
        elif kind == "not":
            return _replace(tree, node, node.operand)
        elif kind == "boolconst":
            node.value = not node.value
        elif kind == "num":
            node.value = node.value + 1
        elif kind == "default":
            d = (node.args.defaults + node.args.kw_defaults)[j]
            v = d.value
            if isinstance(v, bool):
                d.value = not v
            elif isinstance(v, (int, float)):
                d.value = v + 1
            elif isinstance(v, str):
                d.value = v + "x"
            else:
                return None
        break
    try:
        return ast.unparse(ast.fix_missing_locations(tree)) + "\n"
    except Exception:
        return None


def _replace(tree, old, new):
    class R(ast.NodeTransformer):
        def generic_visit(self, node):
            for field, value in ast.iter_fields(node):
                if isinstance(value, list):
                    value[:] = [new if v is old else v for v in value]
                elif value is old:
                    setattr(node, field, new)
            return super().generic_visit(node)

    R().visit(tree)
    try:
        return ast.unparse(ast.fix_missing_locations(tree)) + "\n"
    except Exception:
        return None


def _section(text, title_re):
    m = re.search(rf"^#+\s*{title_re}.*?$(.*?)(?=^#+\s|\Z)", text, re.M | re.S | re.I)
    return m.group(1) if m else ""


def scope_identifiers(statement):
    """Identifiers named as in scope (and not only in the exclusions)."""
    def idents(text):
        found = set(re.findall(r"`([A-Za-z_][\w.]*)(?![\w./])", text))
        return found | {i.split(".")[-1] for i in found}

    scope = _section(statement, r"scope") or statement
    inc = idents(scope)
    return inc


def pick_mutants(task, limit):
    targets = [t for t in task.targets if in_package(task, t)]
    pool = []
    for t in targets:
        src = read(t)
        try:
            tree = ast.parse(src)
        except SyntaxError:
            continue
        for s in mutation_sites(tree):
            pool.append((t, s))
    if not pool:
        return []
    seed = int(hashlib.sha256("".join(sorted(task.targets)).encode()).hexdigest()[:8], 16)
    rng = random.Random(seed)
    # Spread over functions: round robin by owner.
    by_owner = {}
    for t, s in pool:
        by_owner.setdefault((t, s[3]), []).append((t, s))
    idents = scope_identifiers(task.statement)
    class_of = {}
    for t in targets:
        try:
            tree = ast.parse(read(t))
        except SyntaxError:
            continue
        for node in ast.walk(tree):
            if isinstance(node, ast.ClassDef):
                for sub in ast.walk(node):
                    if isinstance(sub, (ast.FunctionDef, ast.AsyncFunctionDef)):
                        class_of.setdefault((t, sub.name), node.name)
    in_scope, rest = [], []
    for key, g in by_owner.items():
        t, owner = key
        cls = class_of.get((t, owner))
        entry = owner in ("__init__", "__call__", "__iter__", "__next__", "__enter__", "__exit__", "__or__",
                          "__and__", "__add__", "__eq__", "__contains__", "__getitem__", "__len__")
        cls_named = bool(cls) and cls in idents and cls != task.pkg
        (in_scope if (owner in idents or (cls_named and entry)) else rest).append(g)
    for g in in_scope + rest:
        rng.shuffle(g)
    rng.shuffle(in_scope)
    rng.shuffle(rest)
    picked = []
    for groups in (in_scope, rest):  # everything in scope first, then the rest
        while len(picked) < limit and any(groups):
            for g in groups:
                if g and len(picked) < limit:
                    picked.append(g.pop())
    return picked


def mutant_diff(original_rt, mutated, rel):
    d = difflib.unified_diff(original_rt.splitlines(), mutated.splitlines(), f"a/{rel}", f"b/{rel}", n=3, lineterm="")
    return "\n".join(list(d)[:40])


# ---------------------------------------------------------------------------
# Prompts
# ---------------------------------------------------------------------------

SYSTEM = """You are a senior Python engineer who writes regression test suites with pytest.
A good regression suite pins down the observable behaviour of the code precisely, so that any change in that
behaviour makes at least one test fail, while staying independent of implementation details so that it keeps
passing when the code is restructured without changing behaviour.

Rules you always follow:
- Follow every instruction in the task statement exactly, including scope, exclusions and hygiene rules.
- Test only through the public API named in the statement. Never import names that start with an underscore,
  never inspect source code, file paths, internal attributes, reprs or error message text unless the statement
  says they are part of the contract.
- Assert exact values (results, state, call counts, sequences, raised exception classes when they are in the
  contract), not just that a call did not crash.
- Cover normal use, boundaries, defaults, invalid or unusual inputs, combinations of options, and state across
  several calls.
- Deterministic and fast: no sleeping, no real clock, no network, no randomness without a fixed seed, no
  dependence on the environment. Use tmp_path for any files.
- Do not call the library at import or collection time. Parametrize only with literal values written in the file.
- Each test checks one behaviour, so that one wrong expectation only costs one small test.

Output format: one or more files, each exactly like this:
### FILE: test_<area>.py
```python
<full file content>
```
Split the suite into 3 to 6 files by area. Output nothing else."""


def first_prompt(task, context):
    return [
        {"role": "system", "content": SYSTEM},
        {"role": "user", "content": (
            f"TASK STATEMENT:\n{task.statement}\n\n"
            f"REPOSITORY MATERIAL:\n{context}\n\n"
            "Write the regression suite now. Work out expected values carefully from the code; "
            "where the documentation and the code disagree, the current code's behaviour is the reference.")},
    ]


def repair_prompt(task, suite, report):
    files = "\n".join(f"### FILE: {n}\n```python\n{b}```" for n, b in sorted(suite.files.items()))
    return [
        {"role": "system", "content": SYSTEM},
        {"role": "user", "content": (
            f"TASK STATEMENT:\n{task.statement}\n\n"
            f"CURRENT SUITE:\n{files}\n\n"
            f"Running this suite on the current, correct code gave these failures:\n```\n{report}\n```\n\n"
            "The code is correct; the tests are wrong. For each failing test, correct the expected value to match "
            "what the code actually does (the output above shows actual values), or delete the test if it depends "
            "on something outside the contract or is not deterministic. Return only the files you changed, "
            "complete, in the same format.")},
    ]


def improve_prompt(task, suite, context, survivors):
    files = "\n".join(f"### FILE: {n}\n```python\n{b}```" for n, b in sorted(suite.files.items()))
    changes = "\n\n".join(f"Change {i + 1}:\n```diff\n{d}\n```" for i, d in enumerate(survivors))
    return [
        {"role": "system", "content": SYSTEM},
        {"role": "user", "content": (
            f"TASK STATEMENT:\n{task.statement}\n\n"
            f"REPOSITORY MATERIAL:\n{context}\n\n"
            f"CURRENT SUITE:\n{files}\n\n"
            "To check the suite I made small edits to a scratch copy of the code. The current suite still passes "
            "with each of the edits below, so it does not protect that behaviour:\n\n"
            f"{changes}\n\n"
            "For each edit that changes observable behaviour within the scope of the statement, write tests that "
            "pass on the current code and would fail with that edit. Skip edits that only touch excluded areas or "
            "that do not change observable behaviour. Expected values must be those of the current code. "
            "Put the new tests in NEW files (for example test_more_<area>.py); do not repeat existing tests.")},
    ]


# ---------------------------------------------------------------------------
# Pipeline steps
# ---------------------------------------------------------------------------


def stabilise(task, suite, model, allow_repair=True):
    """Make the suite pass reliably on the current code."""
    if not suite.files:
        return
    collect_errors_by_file(task, suite)
    for round_no in range(2):
        if not suite.files or time_left() < 60:
            return
        bad = set()
        id_sets = []
        last = None
        slow = False
        for i in range(REPEAT_RUNS):
            res, rc, dt = run_suite(task, suite)
            if res is None:
                log(f"run {i}: no report (rc={rc})")
                collect_errors_by_file(task, suite)
                return
            if dt > task.time_limit * 0.6:
                slow = True
            last = res
            bad |= failing_ids(res)
            id_sets.append({k for k in res if k != "__output__"})
        # Collected test set must be identical across runs.
        if id_sets and any(s != id_sets[0] for s in id_sets):
            unstable = set()
            for s in id_sets:
                for k in s ^ id_sets[0]:
                    unstable.add((k[0], k[1], k[2]))
            log(f"unstable collection: {len(unstable)}")
            bad |= unstable
        log(f"stability round {round_no}: {len(bad)} failing, tests={suite.count_tests()}, slow={slow}")
        if not bad:
            return
        if round_no == 0 and allow_repair and model is not None:
            fixed = parse_files(model.chat(repair_prompt(task, suite, failure_report(last)), max_tokens=12000))
            changed = hygiene_filter(task, {n: b for n, b in fixed.items() if n in suite.files})
            if changed:
                suite.files.update(changed)
                collect_errors_by_file(task, suite)
                continue
        suite.remove_tests(bad)
    # final pass: drop anything still failing
    res, rc, _dt = run_suite(task, suite)
    if res is not None:
        suite.remove_tests(failing_ids(res))


_REPO_TEST_BASELINE = {}


def repo_tests_failures(task, variant_src=None, timeout=90):
    """Failing test ids of the repository's own tests (None if they cannot be run)."""
    tdir = None
    for sub in ("tests", "test"):
        p = os.path.join(task.repo, sub)
        if os.path.isdir(p):
            tdir = p
            break
    if not tdir:
        return None
    tmp = tempfile.mkdtemp(prefix="rrepo_")
    try:
        paths = ([variant_src] if variant_src else []) + [task.src_root]
        paths += [p for p in (os.environ.get("PYTHONPATH") or "").split(os.pathsep) if p and p not in paths]
        env = {"PATH": os.environ.get("PATH", ""), "HOME": tmp, "TMPDIR": tmp, "PYTHONHASHSEED": "0",
               "PYTHONDONTWRITEBYTECODE": "1", "PYTHONPATH": os.pathsep.join(paths), "LANG": "C.UTF-8"}
        junit = os.path.join(tmp, "j.xml")
        cmd = [sys.executable, "-m", "pytest", tdir, "-q", "-p", "no:cacheprovider", "-c", os.devnull,
               "--rootdir", tmp, "--import-mode=importlib", "--junitxml", junit]
        try:
            subprocess.run(cmd, cwd=tmp, env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                           timeout=timeout)
        except subprocess.TimeoutExpired:
            return None
        try:
            root = ET.parse(junit).getroot()
        except Exception:
            return None
        fails = set()
        total = 0
        for tc in root.iter("testcase"):
            total += 1
            if any(c.tag in ("failure", "error") for c in tc):
                fails.add((tc.get("classname"), tc.get("name")))
        return fails if total else None
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def rewrite_is_sound(task, src):
    """A rewrite is trusted only if the repository's own tests agree it changes nothing."""
    if "base" not in _REPO_TEST_BASELINE:
        _REPO_TEST_BASELINE["base"] = repo_tests_failures(task) if time_left() > 400 else None
    base = _REPO_TEST_BASELINE["base"]
    if base is None:
        return True  # nothing to compare with; rely on the >50% guard
    got = repo_tests_failures(task, variant_src=src)
    if got is None:
        return True
    return not (got - base)


def check_rewrites(task, suite):
    """Remove tests that fail on behaviour-preserving rewrites."""
    if not suite.files or not task.pkg_dir:
        return
    for name, repl in rewrite_variants(task):
        if time_left() < 60:
            return
        src = make_variant(task, repl)
        try:
            if not variant_imports(task, src):
                log(f"rewrite {name}: does not import, skipped")
                continue
            res, rc, _dt = run_suite(task, suite, variant_src=src)
            if res is None:
                log(f"rewrite {name}: no report, skipped")
                continue
            bad = failing_ids(res)
            total = sum(1 for k in res if k != "__output__")
            if total and len(bad) > 0.5 * total:
                log(f"rewrite {name}: {len(bad)}/{total} failing, treating the rewrite as unreliable")
                continue
            if bad and not rewrite_is_sound(task, src):
                log(f"rewrite {name}: the repository's own tests disagree with it, skipped")
                continue
            if bad:
                log(f"rewrite {name}: removing {len(bad)} implementation-dependent tests")
                suite.remove_tests(bad)
        finally:
            shutil.rmtree(src, ignore_errors=True)


def find_survivors(task, suite, limit):
    if not suite.files or not task.pkg_dir:
        return [], 0
    base_res, _rc, base_dt = run_suite(task, suite)
    if base_res is None:
        return [], 0
    per_run = max(1.0, base_dt)
    budget_runs = int(max(0, time_left() - 300) * 0.4 / per_run)
    limit = max(0, min(limit, budget_runs))
    picked = pick_mutants(task, limit)
    survivors, tried = [], 0
    rt_cache = {}
    for path, site in picked:
        if time_left() < 300:
            break
        src = read(path)
        if path not in rt_cache:
            try:
                rt_cache[path] = ast.unparse(ast.parse(src)) + "\n"
            except Exception:
                continue
        mutated = apply_mutation(src, site)
        if not mutated or mutated == rt_cache[path]:
            continue
        vsrc = make_variant(task, {path: mutated})
        try:
            if not variant_imports(task, vsrc):
                continue
            tried += 1
            res, rc, _dt = run_suite(task, suite, variant_src=vsrc, stop_first=True)
            if rc == "timeout":
                continue
            if res is not None and not failing_ids(res) and rc == 0:
                survivors.append(mutant_diff(rt_cache[path], mutated, os.path.relpath(path, task.repo)))
        finally:
            shutil.rmtree(vsrc, ignore_errors=True)
    log(f"mutation check: tried={tried} undetected={len(survivors)}")
    return survivors, tried


def make_patch(task, suite):
    chunks = []
    for name in sorted(suite.files):
        body = suite.files[name]
        if not body.endswith("\n"):
            body += "\n"
        rel = os.path.join(task.suite_rel, name).replace(os.sep, "/")
        lines = body.splitlines()
        chunks.append(
            f"diff --git a/{rel} b/{rel}\nnew file mode 100644\n--- /dev/null\n+++ b/{rel}\n"
            f"@@ -0,0 +1,{len(lines)} @@\n" + "".join("+" + l + "\n" for l in lines)
        )
    return "".join(chunks)


def fallback_suite(task):
    pkg = task.pkg or "module"
    return {
        "test_import.py": (
            "import importlib\n\n\n"
            "def test_package_imports():\n"
            f"    mod = importlib.import_module({pkg!r})\n"
            "    assert mod is not None\n"
        )
    }


def solve(statement):
    task = Task(statement)
    model = Model()
    suite = Suite(task)
    context = build_context(task)

    suite.files = hygiene_filter(task, parse_files(model.chat(first_prompt(task, context), max_tokens=16000)))
    log(f"first suite: files={len(suite.files)} tests={suite.count_tests()}")
    stabilise(task, suite, model)
    check_rewrites(task, suite)

    for round_no in range(IMPROVE_ROUNDS):
        if time_left() < 400 or model.blocked or model.remaining() < 0.05:
            break
        survivors, _tried = find_survivors(task, suite, MAX_MUTANTS)
        if not survivors:
            break
        before = dict(suite.files)
        new = parse_files(model.chat(improve_prompt(task, suite, context, survivors[:MAX_SURVIVORS_SHOWN]),
                                     max_tokens=12000))
        new = hygiene_filter(task, {n: b for n, b in new.items() if n not in suite.files})
        if not new:
            break
        trial = Suite(task)
        trial.files = new
        # New files must work on their own and next to the existing suite.
        stabilise(task, trial, model)
        check_rewrites(task, trial)
        suite.files.update(trial.files)
        stabilise(task, suite, None, allow_repair=False)
        if not suite.files:
            suite.files = before
        log(f"after round {round_no}: files={len(suite.files)} tests={suite.count_tests()}")

    # Final checks on the complete suite.
    stabilise(task, suite, None, allow_repair=False)
    check_rewrites(task, suite)
    if not suite.files:
        suite.files = fallback_suite(task)
    suite.write()
    return make_patch(task, suite)


def agent_main(input):
    statement = (input or {}).get("problem_statement", "")
    try:
        patch = solve(statement)
        log(f"done in {time.time() - START:.0f}s")
        return patch
    except Exception:
        log("error:", traceback.format_exc())
        try:
            task = Task(statement)
            s = Suite(task)
            s.files = fallback_suite(task)
            return make_patch(task, s)
        except Exception:
            return ""
