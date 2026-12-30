#!/usr/bin/env python3
"""Golden tests for tla_helper.py. Run: python3 tests/run_tests.py

Offline checks always run. Live TLC checks run only when
TLA2TOOLS_JAR points at a real tla2tools.jar and java is on PATH;
otherwise they are skipped (the not-installed path is still tested).
"""
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
HELPER = ROOT / "scripts" / "tla_helper.py"


def ex(rel):
    """Example path; marketplace copies carry a trailing .txt."""
    plain = ROOT / rel
    return str(plain if plain.exists() else ROOT / (rel + ".txt"))
FAILURES = []


def run(*args, stdin=None, cwd=None):
    return subprocess.run([sys.executable, str(HELPER), *args],
                          capture_output=True, text=True, input=stdin,
                          cwd=cwd)


def check(name, condition, detail=""):
    print(("PASS " if condition else "FAIL ") + name +
          ("" if condition else f"  {detail}"))
    if not condition:
        FAILURES.append(name)


# 1. Correct spec + cfg: no errors, exit 0
r = run("check", ex("examples/Counter.tla"),
        "--cfg", ex("examples/Counter.cfg"))
check("correct spec exit 0", r.returncode == 0, r.stdout + r.stderr)
check("correct spec no ERROR tier", "Certain / structural errors: 0" in r.stdout)
check("correct spec fairness seen", "Fairness (WF_/SF_): yes" in r.stdout)

# 2. Broken spec + cfg: planted problems all reported, exit 1
r = run("check", ex("examples/BrokenLock.tla"),
        "--cfg", ex("examples/BrokenLock.cfg"))
check("broken spec exit 1", r.returncode == 1)
for needle in ("Primed variable holder' inside Init",
               "Variable 'queue' is never primed or UNCHANGED",
               "No invariant-like definition",
               "INVARIANT 'MutualExclusion' is not defined",
               "CONSTANT 'Nodes' has no value",
               "Deadlock checking is off",
               "Spec has no fairness"):
    check(f"broken spec reports: {needle}", needle in r.stdout)

# 3. Comments/strings must not fool bracket balance
with tempfile.TemporaryDirectory() as td:
    spec = Path(td) / "Tricky.tla"
    spec.write_text(
        "---- MODULE Tricky ----\n"
        "\\* a comment with ((( unbalanced [ brackets\n"
        "(* block comment with } ] ) and (* nested *) still comment *)\n"
        "EXTENDS Naturals\nVARIABLES x\n"
        "msg == \"a string with (([ brackets\"\n"
        "TypeOK == x \\in Nat\nInit == x = 0\n"
        "Next == x' = x + 1\nSpec == Init /\\ [][Next]_x /\\ WF_x(Next)\n"
        "====\n")
    r = run("check", str(spec))
    check("comments/strings ignored", r.returncode == 0, r.stdout)

# 4. PlusCal is flagged out of scope, not silently mis-checked
with tempfile.TemporaryDirectory() as td:
    spec = Path(td) / "Algo.tla"
    spec.write_text("---- MODULE Algo ----\nEXTENDS Naturals\n"
                    "(* --algorithm Algo\nbegin skip; end algorithm; *)\n"
                    "====\n")
    r = run("check", str(spec))
    check("PlusCal flagged", "PlusCal detected: out of scope" in r.stdout)

# 5. Explain: captured live TLC invariant violation + trace walkthrough.
#    Real TLC prints a bare "count = 3" line for a single variable.
r = run("explain", "--file", ex("examples/tlc-error-sample.txt"))
check("explain invariant", "Invariant violated" in r.stdout
      and "Invariant Bounded is violated" in r.stdout, r.stdout)
check("explain trace states", "State 4 via" in r.stdout
      and "count: 2 -> 3" in r.stdout, r.stdout)
# Multi-variable traces use "/\\ x = v" lines; those must still parse.
r = run("explain", "Error: Invariant MutualExclusion is violated.\n"
        "State 1: <Initial predicate>\n/\\ holder = \"none\"\n"
        "State 2: <Acquire line 1 of module Lock>\n/\\ holder = \"node1\"\n")
check("explain multi-var trace", 'holder: "none" -> "node1"' in r.stdout,
      r.stdout)

# 6. Explain: deadlock / parse / unknown
r = run("explain", "Error: Deadlock reached.")
check("explain deadlock", "Deadlock reached" in r.stdout
      and "fairness" in r.stdout)
r = run("explain", "Parse error at line 9, column 3")
check("explain parse", "Parse error" in r.stdout)
r = run("explain", "Something entirely novel happened in the engine.")
check("explain unknown is honest triage",
      "No known TLC error pattern matched" in r.stdout)
r = run("explain", stdin="")
check("explain empty input exit 2", r.returncode == 2)

# 7. Scaffold: aligned .tla + .cfg, templates, refuse overwrite
with tempfile.TemporaryDirectory() as td:
    r = run("scaffold", "--name", "MsgQueue", "--variables", "queue,acked",
            "--constants", "MaxLen", "--init", "queue = <<>>",
            "--init", "acked = {}", "--actions", "Enqueue,Dequeue",
            "--invariants", "TypeOK,Bounded", "--system-type", "queue",
            "--write", td)
    check("scaffold writes files", r.returncode == 0
          and (Path(td) / "MsgQueue.tla").is_file()
          and (Path(td) / "MsgQueue.cfg").is_file(), r.stdout + r.stderr)
    tla = (Path(td) / "MsgQueue.tla").read_text()
    cfg = (Path(td) / "MsgQueue.cfg").read_text()
    check("scaffold names aligned",
          "MODULE MsgQueue" in tla and "SPECIFICATION Spec" in cfg
          and "INVARIANTS TypeOK Bounded" in cfg
          and "Bounded ==" in tla and "Enqueue ==" in tla)
    check("scaffold queue template present", "Len(queue) <= MaxLen" in tla)
    r2 = run("scaffold", "--name", "MsgQueue", "--write", td)
    check("scaffold refuses overwrite", r2.returncode == 2)
    # Scaffolded skeleton passes the checker without errors
    r3 = run("check", str(Path(td) / "MsgQueue.tla"),
             "--cfg", str(Path(td) / "MsgQueue.cfg"))
    check("scaffold passes check (no ERROR)",
          "Certain / structural errors: 0" in r3.stdout, r3.stdout)

# 8. TLC mode: not-installed path is plain, exit 3, nothing simulated
r = run("tlc", ex("examples/Counter.tla"),
        "--cfg", ex("examples/Counter.cfg"),
        "--jar", "/nonexistent/tla2tools.jar")
check("tlc missing jar exit 3", r.returncode == 3, r.stdout)
check("tlc missing says nothing model-checked",
      "Nothing was model-checked" in r.stdout)

# 9. TLC output parser on the captured live-run output
r = run("parse-tlc-output", ex("examples/tlc-output-sample.txt"))
check("parse captured states", "states generated: 5" in r.stdout
      and "distinct: 4" in r.stdout and "depth: 4" in r.stdout, r.stdout)
check("parse captured no-error wording",
      "no error found within the explored finite model" in r.stdout
      and "not a proof" in r.stdout)

# 10. Bad input handling
r = run("check", "/nonexistent/Nope.tla")
check("missing file exit 2", r.returncode == 2)
r = run("scaffold", "--name", "not a name!")
check("bad scaffold name exit 2", r.returncode == 2)
r = run("--version")
check("version prints", r.returncode == 0 and "1.0.1" in r.stdout)

# 11. Unsafe example is structurally clean (its bug is semantic, for TLC)
r = run("check", ex("examples/UnsafeCounter.tla"),
        "--cfg", ex("examples/UnsafeCounter.cfg"))
check("unsafe spec preflight exit 0, no ERROR",
      r.returncode == 0 and "Certain / structural errors: 0" in r.stdout,
      r.stdout)

# 12. Live TLC checks, only with a real jar + java provided by the user.
#     Specs are copied to a temp dir so TLC state/trace files stay there.
jar = os.environ.get("TLA2TOOLS_JAR")
if jar and Path(jar).is_file() and shutil.which("java"):
    with tempfile.TemporaryDirectory() as td:
        for name in ("Counter", "UnsafeCounter"):
            for ext in (".tla", ".cfg"):
                Path(td, name + ext).write_text(
                    Path(ex(f"examples/{name}{ext}")).read_text())
        r = run("tlc", "Counter.tla", "--cfg", "Counter.cfg",
                "--jar", jar, cwd=td)
        check("live TLC Counter exit 0, no error",
              r.returncode == 0 and "no error found" in r.stdout,
              r.stdout + r.stderr)
        check("live TLC Counter states 5/4 depth 4",
              "states generated: 5, distinct: 4, depth: 4" in r.stdout,
              r.stdout)
        r = run("tlc", "UnsafeCounter.tla", "--cfg", "UnsafeCounter.cfg",
                "--jar", jar, cwd=td)
        check("live TLC UnsafeCounter exit 1, Bounded violated",
              r.returncode == 1
              and "invariant Bounded violated" in r.stdout,
              r.stdout + r.stderr)
        check("live TLC UnsafeCounter trace count 2 -> 3",
              "count: 2 -> 3" in r.stdout, r.stdout)
else:
    print("SKIP live TLC checks (set TLA2TOOLS_JAR to a real "
          "tla2tools.jar and put java on PATH to enable)")

print()
if FAILURES:
    print(f"{len(FAILURES)} FAILURE(S): {FAILURES}")
    sys.exit(1)
print("ALL TESTS PASSED")
