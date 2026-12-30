---
name: tla-spec-preflight-tlc-failure-translator
description: TLA+ preflight and TLC failure translator for distributed-systems developers. Heuristically checks a .tla spec together with its TLC .cfg (structure, Init/Next/Spec, invariants, fairness, spec/config name mismatches) in a tiered report with confidence levels, explains pasted TLC errors and counterexample traces, scaffolds an aligned .tla + .cfg from structured inputs with invariant templates, and can run a real TLC install the user provides. Use when someone writes or debugs a TLA+ specification, hits a TLC error, or wants a starting skeleton. It is not TLC and does not model-check by itself.
---

# TLA+ Spec Preflight & TLC Failure Translator

TLA+ is the Temporal Logic of Actions, a language for specifying
systems, especially distributed ones. TLC is its model checker: it
explores a finite model of a spec and reports counterexamples. This
skill is the preflight before TLC and the translator after it. It
catches structural slips before a TLC run, turns TLC failures into
causes and small fixes, and scaffolds a spec and config whose names
agree. It does not replace TLC, and it is not TLAPS, the TLA+ proof
system.

## Script permissions (declared honestly)

The included `scripts/tla_helper.py` (Python 3, standard library only):

- **Reads** only the `.tla`, `.cfg`, or TLC-output files the user
  points it at, plus text pasted or piped to `explain`.
- **Writes** only in `scaffold --write DIR`, creating `Name.tla` and
  `Name.cfg` there; it refuses to overwrite unless `--force` is given.
  In `tlc` mode the real TLC itself writes its usual state and trace
  files (a `states/` directory, and `*_TTrace_*` files on a violation)
  in the working/spec directory; the helper adds no writes of its own.
- **Runs a subprocess** only in the optional `tlc` mode, and only the
  real TLC the user provides: `java -jar <their tla2tools.jar>` or a
  `tlc` command already on their PATH, with a timeout (default 120s).
  No shell is used. If no TLC is available it says so and stops; it
  never simulates a model-check result.
- **Network:** none. No telemetry, no downloads, no API keys.

## When to use which mode

| User situation | Mode |
| --- | --- |
| "Check my spec" / before a TLC run | `check spec.tla --cfg spec.cfg` |
| Pasted TLC error or counterexample | `explain --file output.txt` |
| Starting a new model | `scaffold ...` |
| They have TLC installed and want a run | `tlc spec.tla --cfg spec.cfg --jar path/to/tla2tools.jar` |
| Saved TLC output to summarize | `parse-tlc-output output.txt` |

## Workflow

1. **Preflight.** Run `check` with the `.cfg` whenever one exists:
   spec/config mismatches (an INVARIANT the module never defines, a
   CONSTANT with no value) are among the most common wasted TLC runs.
   Present the report by tier and never flatten it: certain /
   structural errors first, then heuristic warnings (suspicions, each
   with a confidence level), then modeling suggestions. A warning is
   not a verdict: parameters, LET bindings, record fields and
   INSTANCE substitutions can explain names the checker cannot see.
2. **Small patches, not rewrites.** Propose the smallest reviewable
   change per finding (one definition, one config line). Do not
   regenerate the user's whole spec.
3. **Translate failures.** For pasted TLC output run `explain`. Walk
   any counterexample trace state by state: what changed, which
   action produced the state, and the first state where the invariant
   turns false. Keep safety, liveness, deadlock and stuttering
   separate; fairness (WF_vars/SF_vars) is never a cure for deadlock,
   because it cannot enable a disabled action.
4. **Scaffold from structure, with assumptions stated.** Before
   generating, confirm actors, messages, failures, ordering and
   fairness expectations. English-to-formula without those answers is
   guessing. The scaffold emits aligned names, TODO action bodies,
   invariant templates for the system type (lock, queue, leader
   election, replication, generic), and a `.cfg` with small starting
   bounds. Templates use placeholder names the user must adapt.
5. **Run real TLC when available.** If the user has the TLA+ tools,
   `tlc` mode runs them with a timeout and parses the real output:
   states generated/distinct, depth, invariant or temporal violation,
   deadlock. Report bounds and what was checked. "No error found"
   means no counterexample inside that finite model; it is evidence,
   not proof. If TLC is not installed, say so plainly and fall back
   to preflight plus the explainer.
6. **Refinement questions** go through the checklist in
   `references/pitfalls-and-refinement.md`: state/behavior mapping,
   fairness, deadlock, state explosion. Refinement is a mapping
   between specs, not similar names.

## Examples (real output, version 1.0.1)

The marketplace package ships the example specs as
`examples/Counter.tla.txt`, `examples/Counter.cfg.txt`,
`examples/BrokenLock.tla.txt`, `examples/BrokenLock.cfg.txt`,
`examples/UnsafeCounter.tla.txt` and `examples/UnsafeCounter.cfg.txt`
(only text extensions travel in the package). Copy each one and drop
the trailing `.txt` before use, so the file names are `Counter.tla`,
`Counter.cfg`, `BrokenLock.tla`, `BrokenLock.cfg`,
`UnsafeCounter.tla` and `UnsafeCounter.cfg` as in the commands below.
The tests find either name.

Check a correct spec and its config:

```bash
python3 scripts/tla_helper.py check examples/Counter.tla --cfg examples/Counter.cfg
```

```text
Module: Counter
EXTENDS: Naturals
CONSTANTS: Max
VARIABLES: count, done
Definitions: Bounded, EventuallyDone, Finish, Increment, Init, Next, Spec, TypeOK, vars
Invariant-like: TypeOK
Fairness (WF_/SF_): yes
.cfg cross-checked: yes

== Certain / structural errors: 0

== Heuristic warnings (suspicions): 0

== Modeling suggestions: 0

Heuristic preflight only: passing this check is not a proof and does not replace running TLC.
```

Check a deliberately broken lock spec: the checker reports, among
other findings, a primed variable inside `Init` (an error: `Init` is
a state predicate), a variable never primed or `UNCHANGED`, a `.cfg`
invariant that does not exist, a constant with no config value,
deadlock checking switched off, and no fairness. Exit code 1.

Explain a captured live TLC invariant violation with its trace
(`examples/tlc-error-sample.txt` is real TLC output from the unsafe
counter below, local paths shortened):

```bash
python3 scripts/tla_helper.py explain --file examples/tlc-error-sample.txt
```

It names the pattern, the common causes, how to check, a small fix,
diagnostic questions, and a state-by-state walkthrough showing which
variables changed at each step (`count: 2 -> 3`, the step that broke
the `Bounded` invariant).

Scaffold a message-queue model:

```bash
python3 scripts/tla_helper.py scaffold --name MsgQueue \
  --variables queue,acked --constants MaxLen \
  --init 'queue = <<>>' --init 'acked = {}' \
  --actions Enqueue,Dequeue --invariants TypeOK,Bounded \
  --system-type queue --write ./model
```

Run real TLC when the user provides it (live-tested 2026-12-30 with
TLC2 Version 2026.12.27.014309 from tlaplus v1.8.0 on Eclipse
Temurin JRE 21.0.13.1+2; the jar and Java are the user's, never
bundled):

```bash
python3 scripts/tla_helper.py tlc examples/Counter.tla \
  --cfg examples/Counter.cfg --jar path/to/tla2tools.jar
```

Summary lines of the real output (the explainer section follows):

```text
Ran real TLC via: java -jar path/to/tla2tools.jar
TLC run summary (parsed from TLC output text):
  states generated: 5, distinct: 4, depth: 4
  result: no error found within the explored finite model. That is evidence for those bounds, not a proof.
```

The same mode on `examples/UnsafeCounter.tla` (which increments past
its bound) reports the real violation: 4 states generated, 4
distinct, depth 4, invariant `Bounded` violated, exit code 1, with
the counterexample trace walked state by state. Without a jar or a
`tlc` command it exits 3 and says nothing was model-checked.

## Accuracy rules the agent must keep

- Actions are predicates on pairs of states, not assignments or code.
  Do not suggest imperative fixes.
- Primed variables (`x'`) belong in actions, not in `Init` or
  invariants. Every action should determine every variable, with
  `UNCHANGED` for the ones it keeps.
- Invariants are state predicates (safety); temporal formulas belong
  in PROPERTIES and usually need fairness. Do not mix the two.
- "Undefined" from text alone is always a suspicion, never a
  certainty.
- Symmetry, state constraints and tight constant bounds can hide
  bugs. Widen bounds stepwise before trusting a clean run.
- PlusCal is out of scope: the checker flags it and covers only the
  translated TLA+. Edit PlusCal source, not generated code.
- Never claim model checking, proof, or verification happened unless
  a real TLC run in this session produced that output.

## Honest limits

- This is a heuristic preflight linter, error explainer and
  scaffolder. It is not a TLA+ parser or type checker, not TLC, not
  a model checker, not a theorem prover, and not a PlusCal
  translator. Findings can include false positives and false
  negatives; passing the check proves nothing.
- Error explanations are pattern-based. An unmatched error gets an
  honest generic triage, not invented certainty.
- The optional TLC mode needs the user's own TLA+ tools install
  (tla2tools.jar plus Java, or `tlc` on PATH). Without it, nothing
  is model-checked. It was live-tested against exactly the two
  example specs above on TLC2 2026.12.27.014309 (tlaplus v1.8.0) with
  Temurin JRE 21.0.13.1+2; other TLC versions and larger specs are
  the user's to verify.
- Scaffolds are starting points: protocol actions, invariants,
  fairness and bounds remain the user's design decisions.
- Independent helper, not affiliated with the TLA+ project.

## Troubleshooting

- **Exit code 1 from `check`:** structural errors found (or warnings
  under `--strict`). Read the ERROR tier first.
- **Exit code 2:** bad input, such as a missing file or an invalid
  scaffold name. The message says which.
- **Exit code 3 from `tlc`:** no TLC install found. Pass
  `--jar path/to/tla2tools.jar` or set `TLA2TOOLS_JAR`.
- **A warning looks wrong:** check for LET bindings, operator
  parameters, INSTANCE substitutions and `vars == <<...>>` aliases;
  the checker already handles comments, strings and the common alias.
- **`--json` on `check`** gives machine-readable findings for CI.
