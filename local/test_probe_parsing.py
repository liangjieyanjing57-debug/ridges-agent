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


class FakeModel:
    def __init__(self, replies):
        self.replies = list(replies)
        self.blocked = False
        self.last_finish = "stop"
        self.prompts = []

    def chat(self, messages, max_tokens=14000, min_budget=0.02):
        self.prompts.append(messages[-1]["content"])
        return self.replies.pop(0) if self.replies else ""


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

# 7. full two-step flow: setup, then probes; no top-up when there are enough probes
many = [f"slugify('w{i}')" for i in range(200)]
m = FakeModel(["```python\nfrom textkit import slugify\n```", "```probes\n" + "\n".join(many) + "\n```"])
setup, probes = agent.generate_probes(Task(), m, "CONTEXT")
check("two calls when probes are plentiful", len(m.prompts) == 2, len(m.prompts))
check("setup and probes returned", setup == "from textkit import slugify" and probes == many, (setup, len(probes)))
check("probe call shows the setup", "from textkit import slugify" in m.prompts[1] and "step 2 of 2" in m.prompts[1])

# 8. few probes -> one top-up call; duplicates dropped
m = FakeModel(["```python\nfrom textkit import slugify\n```", "```probes\nslugify('a')\nslugify('b')\n```",
               "```probes\nslugify('b')\nslugify('c')\n```"])
setup, probes = agent.generate_probes(Task(), m, "CONTEXT")
check("top-up call when probes are few", len(m.prompts) == 3 and "far too few" in m.prompts[2], len(m.prompts))
check("top-up adds only new probes", probes == ["slugify('a')", "slugify('b')", "slugify('c')"], probes)

# 9. setup reply that already contains probes: they are kept
m = FakeModel(["```python\nfrom textkit import slugify\n```\n```probes\nslugify('x')\n```",
               "```probes\n" + "\n".join(many) + "\n```"])
setup, probes = agent.generate_probes(Task(), m, "CONTEXT")
check("probes written early are kept", probes[0] == "slugify('x')" and len(probes) == 201, probes[:2])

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

print()
print("\n".join(LOG[-12:]))
print()
print("FAILED:" if FAILS else "all passed", *FAILS, sep="\n")
sys.exit(1 if FAILS else 0)
