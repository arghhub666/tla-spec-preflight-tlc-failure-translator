# TLA+ Spec Preflight & TLC Failure Translator

[![CI](https://github.com/arghhub666/tla-spec-preflight-tlc-failure-translator/actions/workflows/ci.yml/badge.svg)](https://github.com/arghhub666/tla-spec-preflight-tlc-failure-translator/actions/workflows/ci.yml)
[![License: MIT](https://img.shields.io/badge/license-MIT-blue.svg)](LICENSE)
[![Agensi](https://img.shields.io/badge/Agensi-free_skill-purple.svg)](https://agensi.io/skills/tla-spec-preflight-tlc-failure-translator)

![Cover](docs/cover.png)

A free AI agent skill for TLA+ developers: preflight a `.tla` spec
together with its TLC `.cfg` before a model-checking run, translate
TLC errors and counterexample traces into causes and small fixes, and
scaffold a spec and config whose names agree.

It is the preflight before TLC and the translator after it. It is not
TLC, does not model-check by itself, and is not TLAPS, the TLA+ proof
system.

## What's inside

- `SKILL.md` — the full agent skill
- `scripts/tla_helper.py` — Python 3, standard library only:
  - `check` — tiered structural report (structure, Init/Next/Spec,
    invariants, fairness, spec/config name mismatches) with
    confidence levels
  - `explain` — plain-language reading of pasted TLC errors and
    counterexample traces
  - `scaffold` — aligned `.tla` + `.cfg` skeleton from structured
    inputs, with invariant templates
  - `tlc` — optional: run a real TLC install you provide
    (`java -jar tla2tools.jar` or `tlc` on PATH)
- `references/` — pitfalls and refinement notes
- `examples/` — Counter, UnsafeCounter, and BrokenLock specs with
  configs, plus sample TLC output
- `tests/run_tests.py` — test suite (live TLC checks run when
  `TLA2TOOLS_JAR` and Java are available)

## Quick start

```bash
python3 scripts/tla_helper.py check examples/Counter.tla examples/Counter.cfg
python3 tests/run_tests.py
```

## Agensi

Also listed as a free skill on Agensi:
https://agensi.io/skills/tla-spec-preflight-tlc-failure-translator
(pending review at the time of publishing; the page goes live once
approved).

## License

MIT. See [LICENSE](LICENSE).
