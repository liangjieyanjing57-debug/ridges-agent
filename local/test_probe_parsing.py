"""Offline checks for the probe-generation parsing (not part of the agent).

usage: python local/test_probe_parsing.py
"""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
import agent  # noqa: E402

agent.log = lambda *a: LOG.append(" ".join(str(x) for x in a))
agent.time_left = lambda: 10_000
LOG = []
FAILS = []


def check(name, cond, detail=""):
    if not cond:
        FAILS.append(f"{name}: {detail}")
    print(("ok   " if cond else "FAIL ") + name + ("" if cond else f"  -> {detail}"))


class Task:
    statement = "Write tests for the public API of textkit."
    pkg_dir = "/nonexistent"
    pkg = None


class FakeModel:
    def __init__(self, replies, area_replies=None):
        self.replies = list(replies)
        self.area_replies = area_replies or {}
        self.blocked = False
        self.last_finish = "stop"
        self.prompts = []

    def chat(self, messages, max_tokens=14000, min_budget=0.02):
        self.prompts.append(messages[-1]["content"])
        return self.replies.pop(0) if self.replies else ""

    def chat2(self, messages, max_tokens=14000, min_budget=0.02):
        user = messages[-1]["content"]
        area = user.split("Write the probes for this area only:\n")[1].split("\n")[0]
        return self.area_replies.get(area.split(" |")[0], ""), "stop"


def setup_of(reply):
    return (agent.setup_from_reply(reply) or "").strip()


# 1. setup cut off by the token limit in the middle of a helper
r = "```python\nfrom textkit import slugify\n\nWORDS = ['a', '']\n\ndef f(x):\n    return slugify(x, sep="
s = setup_of(r)
check("truncated setup keeps the complete statements", s == "from textkit import slugify\n\nWORDS = ['a', '']", repr(s))

# 2. prose before the fence
r = "Here is the setup.\n\n```python\nimport textkit\nA = [1]\n```\n"
check("prose before the fence", setup_of(r) == "import textkit\nA = [1]", repr(setup_of(r)))

# 3. no fence, prose first
r = "Sure, the setup:\nimport textkit\nA = [1]\n"
check("no fence, prose first", setup_of(r) == "import textkit\nA = [1]", repr(setup_of(r)))

# 4. cut in the middle of a string, like the jmespath reply
r = "```python\nimport jmespath\n\nDATA = {'a': 1}\nTEXT = \"abc"
check("cut inside a string", setup_of(r) == "import jmespath\n\nDATA = {'a': 1}", repr(setup_of(r)))

# 5. a long setup is cut back to whole leading statements
long_setup = "import textkit\n" + "\n".join(f"def h{i}(x):\n    return x + {i}\n" for i in range(100))
capped = agent.cap_setup(long_setup)
check("cap keeps whole statements", len(capped.splitlines()) <= agent.SETUP_MAX_LINES and capped.startswith("import textkit"),
      f"{len(capped.splitlines())} lines")
try:
    compile(capped, "<setup>", "exec")
    parsed = True
except SyntaxError:
    parsed = False
check("capped setup parses", parsed)
check("short setup is unchanged", agent.cap_setup("import a\nB = 1") == "import a\nB = 1")
huge_literal = "DATA = [\n" + "\n".join(f"    {i}," for i in range(300)) + "\n]\n"
check("a single long statement is kept", agent.cap_setup(huge_literal) == huge_literal)

# 6. probe replies in several shapes
probe_lines = ["slugify('a')", "slugify('')", "[slugify(w) for w in WORDS]"]
shapes = {
    "probes block": "```probes\n" + "\n".join(probe_lines) + "\n```",
    "python block": "```python\n" + "\n".join(probe_lines) + "\n```",
    "no fences": "\n".join(probe_lines),
    "setup repeated": "```python\nfrom textkit import slugify\n```\n```probes\n" + "\n".join(probe_lines) + "\n```",
    "cut off": "```probes\n" + "\n".join(probe_lines) + "\nslugify('abc', sep=",
}
for name, reply in shapes.items():
    got = agent._probe_lines(agent.probe_text_of(reply).split("\n"))
    check(f"probe reply: {name}", got == probe_lines, repr(got))

# 7. area plan unusable -> single probe call; no top-up when there are enough probes
many = [f"slugify('w{i}')" for i in range(200)]
m = FakeModel(["```python\nfrom textkit import slugify\n```", "no plan here", "still no plan",
               "```probes\n" + "\n".join(many) + "\n```"])
setup, probes = agent.generate_probes(Task(), m, "CONTEXT")
check("fallback: setup, plan, plan again, probe call, edge call", len(m.prompts) == 5, len(m.prompts))
check("plan asked again when it has too few areas", "fewer than 6 AREA lines" in m.prompts[2], m.prompts[2][-200:])
check("setup and probes returned", setup.startswith("from textkit import slugify\n") and "def attrs_of(" in setup
      and probes[:len(many)] == many, (setup, len(probes)))
check("probe call shows the setup", "from textkit import slugify" in m.prompts[3] and "step 2 of 2" in m.prompts[3])
check("fallback also runs the edge round", "normal use never goes" in m.prompts[4], m.prompts[4][-200:])

# 7b. area plan -> one call per area, probes kept in area order, blocks closed early and prose between them
plan = "1. AREA: slugs | slugify | basics\n- **AREA**: options | slugify(sep=...) | separators\nAREA: errors | x | y\n"
m = FakeModel(["```python\nfrom textkit import slugify\n```", plan],
              area_replies={"slugs": "```probes\nslugify('a')\n```\nand more:\n```\nslugify('b')\n```",
                            "options": "slugify('a')\nslugify('c', sep='_')",
                            "errors": "```python\nslugify(None)\n"})
setup, probes = agent.generate_probes(Task(), m, "CONTEXT")
check("areas parsed from varied list styles", agent.parse_areas(plan) == ["slugs | slugify | basics",
      "options | slugify(sep=...) | separators", "errors | x | y"], agent.parse_areas(plan))
check("probes gathered across areas in order",
      probes == ["slugify('a')", "slugify('b')", "slugify('c', sep='_')", "slugify(None)"], probes)
check("after areas: one edge call, no single probe call",
      len(m.prompts) == 3 and "normal use never goes" in m.prompts[2], len(m.prompts))

# 8. few probes -> one top-up call; duplicates dropped
m = FakeModel(["```python\nfrom textkit import slugify\n```", "", "", "```probes\nslugify('a')\nslugify('b')\n```",
               "```probes\nslugify('b')\nslugify('c')\n```"])
setup, probes = agent.generate_probes(Task(), m, "CONTEXT")
check("top-up call when probes are few", len(m.prompts) == 6 and "far too few" in m.prompts[4], len(m.prompts))
check("top-up adds only new probes", probes[:3] == ["slugify('a')", "slugify('b')", "slugify('c')"], probes)

# 9. setup reply that already contains probes: they are kept
m = FakeModel(["```python\nfrom textkit import slugify\n```\n```probes\nslugify('x')\n```", "", "",
               "```probes\n" + "\n".join(many) + "\n```"])
setup, probes = agent.generate_probes(Task(), m, "CONTEXT")
check("probes written early are kept", probes[0] == "slugify('x')" and len(probes) == 201, probes[:2])

# 9c. feedback on raising probes only when it looks like misuse
raised = [dict(expr=f"f({i})", exc="ParseError", msg="bad") for i in range(10)]
check("feedback given when many raise", "10 raised" in agent.raised_feedback(raised, 20))
check("no feedback when few raise", agent.raised_feedback(raised[:3], 20) == "")
check("no feedback when the share is small", agent.raised_feedback(raised, 100) == "")

# 9b. prose plus a try block before the data; truncated docstring does not shrink the setup to a tail
r = "Setup below\ntry:\n    import textkit\nexcept ImportError:\n    textkit = None\nA = 1"
check("leading prose dropped, try block kept", setup_of(r).startswith("try:"), repr(setup_of(r)))
r = "```python\nimport textkit\n\ndef f():\n    \"\"\"Doc\nx = 1"
check("cut inside a docstring keeps the import", setup_of(r) == "import textkit", repr(setup_of(r)))

# 10. unusable setup -> no probe call
m = FakeModel(["I cannot help with that."])
setup, probes = agent.generate_probes(Task(), m, "CONTEXT")
check("unusable setup stops early", setup is None and probes == [] and len(m.prompts) == 1, (setup, len(m.prompts)))

# 11. truncated test file in an improve reply is salvaged
reply = "### FILE: test_more.py\n```python\nimport textkit\n\ndef test_a():\n    assert textkit.slugify('a') == 'a'\n\ndef test_b():\n    assert textkit.slugify('b"
files = agent.parse_files(reply)
check("truncated test file salvaged", "test_more.py" in files and "def test_a" in files["test_more.py"]
      and "test_b" not in files["test_more.py"], files)

# 12. library methods that share a builtin's name are allowed; the builtins themselves are not
class T2:
    statement = "x"
    pkg_dir = "/nonexistent"
    pkg = None
jm_setup = """import jmespath
from jmespath import functions

DATA = {"a": {"b": [1, 2, 3]}, "people": [{"name": "x", "age": 3}]}

def compiled(expr, data):
    parsed = jmespath.compile(expr)
    return [parsed.expression, parsed.search(data)]

class Custom(functions.Functions):
    @functions.signature({'types': ['string']})
    def _func_twice(self, s):
        return s * 2
"""
problems = agent.setup_problems(T2(), jm_setup)
check("jmespath.compile in a helper is allowed", not any("not allowed" in p for p in problems), problems)
for bad_src, needle in [("def f():\n    print(1)\n", "print("), ("import os\ndef f():\n    return os.environ\n", "os.environ"),
                        ("def f():\n    return open('x')\n", "open("), ("def f(x):\n    return x.__dict__\n", ".__dict__")]:
    problems = agent.setup_problems(T2(), bad_src)
    check(f"setup with {needle} is rejected and named", any(needle in p for p in problems), problems)
check("print( inside a string is fine", not agent.setup_problems(T2(), 'WORDS = ["print(x)", "open(f)"]\n'))
probe_cases = {
    "jmespath.compile('a.b').search({'a': {'b': 1}})": True,
    "jmespath.search('foo', {'foo': 'print(1)'})": True,
    "natsorted(['import', 'b'])": True,
    "obj._private": False,
    "print(1)": False,
    "eval('1')": False,
    "os.getcwd()": False,
    "x.__class__": False,
    "lib.time.now": True,
}
for expr, allowed in probe_cases.items():
    got = agent._probe_lines([expr]) == [expr]
    check(f"probe {'kept' if allowed else 'dropped'}: {expr}", got == allowed, got)
check("code_only blanks strings only", agent.code_only("f('print(x)') + g()") == 'f("' + " " * 8 + '") + g()',
      repr(agent.code_only("f('print(x)') + g()")))

# 13. multi-line probes are put back on one line; trailing comments are dropped
reply = """```probes
natsorted(['a10', 'a2'])
natsorted(
    ['x1', 'x10', 'x2'],
    alg=ns.IGNORECASE,
)
humansorted(['B', 'a'])  # case-insensitive
data = [
  1, 2]
f('(')
natsort_keygen()('a5')
```"""
got = agent._probe_lines(agent.probe_text_of(reply).split("\n"))
want = ["natsorted(['a10', 'a2'])", "natsorted(['x1', 'x10', 'x2'], alg=ns.IGNORECASE)", "humansorted(['B', 'a'])",
        "f('(')", "natsort_keygen()('a5')"]
check("multi-line probes joined, comments dropped", got == want, got)
files, _ = agent.emit_recorded("import x", [dict(expr=p, kind="ok", value=1) for p in got], {"mode": "none"})
try:
    compile(list(files.values())[0], "<emitted>", "exec")
    ok = True
except SyntaxError as e:
    ok = repr(e)
check("emitted tests compile", ok is True, ok)

# 14. module-level values built by calls become lazy functions; reads become calls
lz_setup = """from tenacity import Retrying, stop_after_attempt, wait_fixed
STOP3 = stop_after_attempt(3)
WAITS = [wait_fixed(1), wait_fixed(2)]
PAIR = (STOP3, 1)
NUMS = [1, 2, 3]

def attempts(fn, stop=STOP3):
    r = Retrying(stop=STOP3)
    return r

class K:
    X = STOP3

    def m(self):
        return STOP3
"""
lz_probes = ["STOP3", "WAITS[0]", "attempts(lambda: 1)", "PAIR[0]", "NUMS", "(lambda STOP3: STOP3)(5)", "K().m()"]
new_setup, new_probes, lazy = agent.lazify(lz_setup, lz_probes)
check("lazy names found, data left alone", lazy == ["PAIR", "STOP3", "WAITS"], lazy)
check("probes read lazy values through calls", new_probes == ["STOP3()", "WAITS()[0]", "attempts(lambda: 1)", "PAIR()[0]",
      "NUMS", "(lambda STOP3: STOP3)(5)", "K().m()"], new_probes)
check("function bodies call, defaults and class bodies untouched",
      "Retrying(stop=STOP3())" in new_setup and "stop=STOP3)" in new_setup and "X = STOP3\n" in new_setup
      and "return STOP3()" in new_setup and "def PAIR():\n    return (STOP3(), 1)" in new_setup, new_setup)
check("lazy setup passes the module-level rule",
      not any("module level" in p for p in agent.setup_problems(Task(), new_setup)), agent.setup_problems(Task(), new_setup))
check("nothing to do leaves the setup as it is", agent.lazify("A = [1]\n", ["A"]) == ("A = [1]\n", ["A"], []))

# 15. replies of any shape: helpers and probes mixed, prose, unparseable tails
reply = """Here you go.
```python
def a3_run(fn):
    calls = []
    return calls

R = Retrying(stop=stop_after_attempt(2))
a3_run(len)
```
Then:
```probes
a3_run(len)
R.statistics
```
```python
x = [1,
a3_run(str)
```
loose_probe(1)
"""
adds, probes = agent.split_reply(reply)
check("split_reply: defs and assignments become setup additions",
      "def a3_run(fn):" in adds and "R = Retrying(stop=stop_after_attempt(2))" in adds, adds)
check("split_reply: expressions anywhere become probes, deduplicated",
      probes == ["a3_run(len)", "R.statistics", "a3_run(str)", "loose_probe(1)"], probes)

# 16. merging helpers: a bad statement is dropped alone, values built by calls become lazy
class T3:
    statement = "x"
    pkg_dir = "/nonexistent"
    pkg = "tenacity"
base = "from tenacity import Retrying, stop_after_attempt\n"
adds = "import os\nR = Retrying(stop=stop_after_attempt(2))\ndef a1_go():\n    print('x')\ndef a1_ok():\n    return R.statistics"
merged, new = agent.merge_setup(T3(), base, adds, ["R.statistics", "a1_ok()"])
check("merge: forbidden statement dropped, the rest kept", "def a1_go" not in merged and "def a1_ok" in merged
      and "import os" in merged, merged)
check("merge: module-level call made lazy in setup and probes",
      "def R():" in merged and "return R().statistics" in merged and new == ["R().statistics", "a1_ok()"], (merged, new))
check("merge: nothing to add leaves setup alone", agent.merge_setup(T3(), base, "", ["p()"]) == (base, ["p()"]))

# 17. every public name importable from the probes
class T4:
    statement = "Import from `boltons.iterutils`; do not import private names."
    pkg = "boltons"
s4 = agent.ensure_imports(T4(), "from boltons.iterutils import chunked\n")
check("ensure_imports adds the package and a star import of the import module",
      s4.startswith("import boltons\nfrom boltons.iterutils import *\n"), s4)
check("ensure_imports does not repeat itself", agent.ensure_imports(T4(), s4) == s4)

# 18. repair is asked for when many probes misuse the API, even if they are under 40% of all probes
calls = []
class M5(FakeModel):
    def chat(self, messages, max_tokens=14000, min_budget=0.02):
        calls.append(messages[-1]["content"])
        return ""
own = [dict(expr=f"r{i}()", kind="raises", exc="NameError", where="probe", msg="x") for i in range(30)]
got = {"records": [], "raised": own}
agent.repair_raising(Task(), M5([]), "S = 1\n", [f"p{i}()" for i in range(200)], got)
check("repair asked for 30 NameErrors among 200 probes", len(calls) == 1, len(calls))

# 19. test files that would run library code at import are recognised
check("import-time work: module-level call", agent.import_time_work("from x import f\nY = f(1)\ndef test_a():\n    pass\n") is not None)
check("import-time work: parametrize with a call", agent.import_time_work(
    "import pytest\nfrom x import f\n@pytest.mark.parametrize('a', f())\ndef test_a(a):\n    pass\n") is not None)
check("import-time work: literals, fixtures and marks are fine", agent.import_time_work(
    "import pytest\npytestmark = pytest.mark.filterwarnings('ignore')\nD = [1, 2]\n@pytest.fixture\ndef d():\n"
    "    return D\n@pytest.mark.parametrize('a', [1, 2])\ndef test_a(a, d):\n    pass\n") is None)

# 20. setup statements: rule breakers dropped one by one; failing imports and lines removed
class T5:
    statement = "x"
    pkg = "fakelib"
s5 = agent.drop_bad_statements(T5(), "import fakelib\nimport os\nX = os.environ['A']\ndef f():\n    return 1\n")
check("drop_bad_statements keeps the good statements", "X = os.environ" not in s5 and "def f" in s5 and "import os" in s5, s5)
fixed = agent.fix_setup_error("from fakelib import ok, Nope\nY = 1\n", {"setup_error": "ImportError: cannot import name 'Nope' from 'fakelib'"})
check("fix_setup_error removes a name that cannot be imported", fixed == "from fakelib import ok\nY = 1\n", fixed)
fixed = agent.fix_setup_error("import fakelib\nY = {}['k']\nZ = 2\n", {"setup_error": "KeyError: 'k'", "setup_line": 2})
check("fix_setup_error removes the failing statement", fixed == "import fakelib\nZ = 2\n", fixed)

# 21. the patch: only newlines split lines; names already present get a suffix
import tempfile, os as _os
d = tempfile.mkdtemp()
_os.makedirs(_os.path.join(d, "regression_tests"))
open(_os.path.join(d, "regression_tests", "test_a.py"), "w").write("x")
class T6:
    repo = d
    suite_rel = "regression_tests"
    suite_dir = _os.path.join(d, "regression_tests")
s6 = agent.Suite(T6())
s6.files = {"test_a.py": "S = 'a\u2028b\x0cc'\n"}
patch = agent.make_patch(T6(), s6)
check("patch renames a file that already exists", "b/regression_tests/test_a_2.py" in patch and "b/regression_tests/conftest.py" in patch)
check("patch keeps unicode line separators inside lines", "+S = 'a\u2028b\x0cc'\n" in patch)

# 22. which change each probe was written for, from '# change N' lines
labels = agent.probe_labels("```probes\n# change 1\nf(1)\nf( 2 )\n# Change 2: the default\ng()\n```")
check("probe_labels maps probes to their change", labels == {"f(1)": 1, "f(2)": 1, "g()": 2}, labels)

# 23. probes run on a changed copy tell the change apart (or not)
import shutil as _sh
fx = _os.path.join(_os.path.dirname(_os.path.abspath(__file__)), "fixtures")
work = tempfile.mkdtemp()
_sh.copytree(_os.path.join(fx, "fakelib"), _os.path.join(work, "fakelib"))
class T7:
    src_root = work
    pkg_dir = _os.path.join(work, "fakelib")
    repo = work
    pkg = "fakelib"
src = open(_os.path.join(work, "fakelib", "__init__.py")).read()
mut = {"path": _os.path.join(work, "fakelib", "__init__.py"), "mutated": src.replace("return x * 2", "return x * 3")}
setup7 = "from fakelib import ok\n"
orig7 = {r["expr"]: r for r in agent._record_once(T7(), setup7, ["ok(1)", "ok(0)"], "o")["records"]}
check("a probe whose result changes detects the change", agent.detects_change(T7(), setup7, ["ok(0)", "ok(1)"], mut, orig7))
check("a probe whose result does not change does not", not agent.detects_change(T7(), setup7, ["ok(0)"], mut, orig7))

print()
print("\n".join(LOG[-12:]))
print()
print("FAILED:" if FAILS else "all passed", *FAILS, sep="\n")
sys.exit(1 if FAILS else 0)
