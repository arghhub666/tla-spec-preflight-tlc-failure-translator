#!/usr/bin/env python3
"""TLA+ preflight and TLC failure translator.

Heuristic structural checker for .tla (+ optional .cfg), explainer for
pasted TLC output, scaffold generator, and an optional runner that calls
a real TLC install when the user provides one. This script is NOT TLC,
not a TLA+ parser, not a model checker, and not a theorem prover.
Python standard library only. No network access.
"""
import argparse
import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

VERSION = "1.0.1"
STANDARD_MODULES = {
    "Naturals", "Integers", "Reals", "Sequences", "FiniteSets", "Bags",
    "TLC", "Randomization", "Json", "IOUtils", "TLCExt", "CommunityModules",
    "Folds", "FiniteSetTheorems", "NaturalsInduction",
}

# ---------------------------------------------------------------- text utils

def strip_comments_and_strings(text):
    """Blank out comments and string contents, preserving line structure.

    Handles \\* line comments, nested (* *) block comments, and "..."
    strings, so brackets or keywords inside them cannot fool the checks.
    """
    out = []
    i, n = 0, len(text)
    depth = 0
    in_string = False
    while i < n:
        c = text[i]
        two = text[i:i + 2]
        if depth > 0:
            if two == "(*":
                depth += 1
                out.append("  "); i += 2
            elif two == "*)":
                depth -= 1
                out.append("  "); i += 2
            else:
                out.append("\n" if c == "\n" else " "); i += 1
        elif in_string:
            if c == "\\" and i + 1 < n:
                out.append("  "); i += 2
            elif c == '"':
                in_string = False
                out.append('"'); i += 1
            else:
                out.append("\n" if c == "\n" else " "); i += 1
        elif two == "(*":
            depth = 1
            out.append("  "); i += 2
        elif two == "\\*":
            while i < n and text[i] != "\n":
                out.append(" "); i += 1
        elif c == '"':
            in_string = True
            out.append('"'); i += 1
        else:
            out.append(c); i += 1
    return "".join(out)


def line_of(text, pos):
    return text.count("\n", 0, pos) + 1


class Finding:
    def __init__(self, tier, confidence, line, title, evidence, impact, fix):
        self.tier = tier            # ERROR | WARNING | SUGGESTION
        self.confidence = confidence  # high | medium | low
        self.line = line
        self.title = title
        self.evidence = evidence
        self.impact = impact
        self.fix = fix

    def as_dict(self):
        return vars(self).copy()


# ------------------------------------------------------------------- parsing

DEF_RE = re.compile(
    r"^([A-Za-z_][A-Za-z0-9_]*)\s*(?:\(([^)]*)\))?\s*==", re.M)
DECL_RE = re.compile(
    r"^(EXTENDS|CONSTANTS?|VARIABLES?|INSTANCE)\b([^\n]*(?:\n[ \t]+[^\n]*)*)",
    re.M)


def parse_module(clean):
    """Lightweight structural parse: header, declarations, definitions."""
    info = {"module": None, "module_line": None, "footer": False,
            "extends": [], "constants": [], "variables": [],
            "instances": [], "definitions": {}}
    m = re.search(r"-{4,}\s*MODULE\s+([A-Za-z_][A-Za-z0-9_]*)\s*-{4,}", clean)
    if m:
        info["module"] = m.group(1)
        info["module_line"] = line_of(clean, m.start())
    if re.search(r"^={4,}\s*$", clean, re.M):
        info["footer"] = True
    for m in DECL_RE.finditer(clean):
        kind, rest = m.group(1), m.group(2)
        names = [x.strip().split("(")[0].strip()
                 for x in re.split(r"[,\n]", rest) if x.strip()]
        names = [x for x in names if re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", x)]
        if kind == "EXTENDS":
            info["extends"] += names
        elif kind.startswith("CONSTANT"):
            info["constants"] += names
        elif kind.startswith("VARIABLE"):
            info["variables"] += names
        elif kind == "INSTANCE":
            info["instances"] += names
    defs = list(DEF_RE.finditer(clean))
    for idx, m in enumerate(defs):
        end = defs[idx + 1].start() if idx + 1 < len(defs) else len(clean)
        footer = re.search(r"^={4,}\s*$", clean[m.start():end], re.M)
        if footer:
            end = m.start() + footer.start()
        entry = {"line": line_of(clean, m.start()),
                 "params": m.group(2) or "",
                 "body": clean[m.end():end]}
        info["definitions"].setdefault(m.group(1), []).append(entry)
    return info


def parse_cfg(text):
    cfg = {"specification": None, "invariants": [], "properties": [],
           "constants": [], "check_deadlock": None, "raw": text}
    clean = "\n".join(re.sub(r"\\\*.*$", "", ln) for ln in text.splitlines())
    for m in re.finditer(r"^\s*SPECIFICATION\s+(\S+)", clean, re.M):
        cfg["specification"] = m.group(1)
    for m in re.finditer(r"^\s*INVARIANTS?\s+(.+)$", clean, re.M):
        cfg["invariants"] += m.group(1).split()
    for m in re.finditer(r"^\s*PROPERTIES\s+(.+)$", clean, re.M):
        cfg["properties"] += m.group(1).split()
    for m in re.finditer(r"^\s*CONSTANTS?\s+([A-Za-z_][A-Za-z0-9_]*)", clean, re.M):
        cfg["constants"].append(m.group(1))
    m = re.search(r"CHECK_DEADLOCK\s+(TRUE|FALSE)", clean)
    if m:
        cfg["check_deadlock"] = (m.group(1) == "TRUE")
    return cfg


# -------------------------------------------------------------------- checks

def check_spec(path, cfg_path=None):
    text = Path(path).read_text(encoding="utf-8", errors="replace")
    clean = strip_comments_and_strings(text)
    info = parse_module(clean)
    defs = info["definitions"]
    findings = []

    def add(tier, conf, line, title, evidence, impact, fix):
        findings.append(Finding(tier, conf, line, title, evidence, impact, fix))

    # PlusCal: out of scope, say so instead of guessing.
    if re.search(r"--\s*(algorithm|fair\s+algorithm|pluscal)\b", text):
        add("WARNING", "high", None, "PlusCal detected: out of scope",
            "The file contains a PlusCal algorithm block.",
            "Checks below cover the translated TLA+ only and may flag "
            "generated names such as pc.",
            "Translate with the PlusCal translator first, then check the "
            "generated .tla; edit the PlusCal source, not generated code.")

    # Module header / footer / filename
    if not info["module"]:
        add("ERROR", "high", 1, "Missing module header",
            "No '---- MODULE Name ----' line found.",
            "TLA+ tools cannot load the file as a module.",
            "Start the file with: ---- MODULE YourName ----")
    else:
        stem = Path(path).stem
        if stem != info["module"]:
            add("WARNING", "high", info["module_line"],
                "Module name does not match file name",
                f"Module is '{info['module']}' but the file is '{stem}.tla'.",
                "TLC and the Toolbox look modules up by file name, so "
                "imports and runs can fail to find this module.",
                f"Rename the file to {info['module']}.tla or rename the module.")
    if not info["footer"]:
        add("ERROR", "high", None, "Missing module footer",
            "No closing '====' line found.",
            "The module is unterminated; parsers reject it.",
            "End the file with a line of ==== characters.")

    # Duplicate definitions
    for name, entries in defs.items():
        if len(entries) > 1:
            add("ERROR", "high", entries[1]["line"],
                f"Operator '{name}' is defined more than once",
                f"Definitions at lines {[e['line'] for e in entries]}.",
                "TLA+ does not allow redefinition in one module.",
                "Rename one definition or remove the duplicate.")

    # Bracket balance on comment/string-free text. << >> counted as pairs.
    pairs = {")": "(", "]": "[", "}": "{"}
    stack = []
    for pos, c in enumerate(clean):
        if c in "([{":
            stack.append((c, line_of(clean, pos)))
        elif c in pairs:
            if stack and stack[-1][0] == pairs[c]:
                stack.pop()
            else:
                add("ERROR", "high", line_of(clean, pos),
                    f"Unmatched closing '{c}'",
                    f"Line {line_of(clean, pos)} closes a bracket that was "
                    "not opened (comments and strings ignored).",
                    "This is a parse error for SANY/TLC.",
                    "Check the expression around this line for a missing "
                    "opening bracket or an extra closing one.")
                break
    if stack:
        c, ln = stack[-1]
        add("ERROR", "high", ln, f"Unclosed '{c}'",
            f"'{c}' opened at line {ln} is never closed "
            "(comments and strings ignored).",
            "This is a parse error for SANY/TLC.",
            "Close the bracket or remove it; check record [..], set {..} "
            "and function [x \\in S |-> ..] syntax.")
    opens, closes = clean.count("<<"), clean.count(">>")
    if opens != closes:
        add("WARNING", "medium", None, "Tuple brackets << >> look unbalanced",
            f"Found {opens} '<<' and {closes} '>>'.",
            "Tuples/sequences need matched << >>; note that nested "
            "comparisons can fool this heuristic.",
            "Check tuple and sequence literals for a missing >>.")

    variables = set(info["variables"])
    constants = set(info["constants"])
    has_state = bool(variables)

    # Init / Next / Spec presence (library modules may legitimately lack them)
    if has_state:
        for needed, why in (
                ("Init", "describes the initial states"),
                ("Next", "describes each step as a disjunction of actions"),
                ("Spec", "combines Init, [][Next]_vars and fairness")):
            if needed not in defs:
                add("WARNING", "medium", None, f"No '{needed}' definition",
                    f"VARIABLES are declared but no {needed} == ... found.",
                    f"A runnable spec normally needs {needed}, which {why}. "
                    "A library module may not need it.",
                    f"Add {needed}, or point the .cfg SPECIFICATION at the "
                    "operator you actually use.")

    # Primed variables inside Init / invariants (state predicates)
    for name in ("Init",):
        for e in defs.get(name, []):
            for v in sorted(variables):
                if re.search(rf"\b{re.escape(v)}\s*'", e["body"]):
                    add("ERROR", "high", e["line"],
                        f"Primed variable {v}' inside {name}",
                        f"{name} (line {e['line']}) mentions {v}'.",
                        f"{name} is a state predicate: it describes one "
                        "state, so primed (next-state) variables do not "
                        "belong in it. TLC cannot evaluate it there.",
                        f"Write {v} = <initial value> in {name}; use {v}' "
                        "only inside actions in Next.")

    invariant_names = [n for n in defs
                       if re.search(r"(?i)(inv|typeok|safety)", n)]
    for name in invariant_names:
        for e in defs[name]:
            if re.search(r"\[\]|<>", e["body"]):
                add("WARNING", "medium", e["line"],
                    f"Temporal operator inside invariant-like '{name}'",
                    f"{name} contains [] or <>.",
                    "Invariants are state predicates checked in every "
                    "reachable state; temporal formulas belong in "
                    "PROPERTIES, not INVARIANTS, in the .cfg.",
                    "Move the temporal formula to a property operator and "
                    "list it under PROPERTIES.")
            if re.search(r"\bENABLED\b", e["body"]):
                add("WARNING", "medium", e["line"],
                    f"ENABLED inside invariant-like '{name}'",
                    f"{name} uses ENABLED.",
                    "ENABLED is about actions, not states; in an invariant "
                    "it usually signals a modeling mix-up and TLC support "
                    "is limited.",
                    "Express the condition on state variables directly.")

    if has_state and not invariant_names:
        add("SUGGESTION", "medium", None, "No invariant-like definition found",
            "No operator name suggests an invariant (Inv/TypeOK/Safety).",
            "Without an invariant, TLC explores states but checks almost "
            "nothing; a TypeOK invariant catches modeling slips early.",
            "Add TypeOK == /\\ var \\in <its type> for each variable and "
            "list it under INVARIANTS in the .cfg.")

    # Next with no primed variable and no UNCHANGED: suspicion only.
    # Calling action operators that do prime variables counts as fine.
    action_like = {n for n, es in defs.items() if n != "Next" and any(
        re.search(r"[A-Za-z_][A-Za-z0-9_]*\s*'|UNCHANGED", e["body"])
        for e in es)}
    for e in defs.get("Next", []):
        calls_action = any(re.search(rf"\b{re.escape(n)}\b", e["body"])
                           for n in action_like)
        if variables and not calls_action and \
                not re.search(r"'\b|'\s|UNCHANGED", e["body"]):
            add("WARNING", "low", e["line"],
                "Next mentions no primed variable or UNCHANGED",
                f"Next (line {e['line']}) has no x' and no UNCHANGED.",
                "Next is an action: it must constrain next-state values, "
                "directly or through action operators it calls. This "
                "heuristic cannot see inside called operators.",
                "Confirm each action determines every variable, with "
                "UNCHANGED for the ones it does not modify.")

    # Variables never primed / never UNCHANGED anywhere: unconstrained.
    for v in sorted(variables):
        primed = re.search(rf"\b{re.escape(v)}\s*'", clean)
        unchanged = re.search(rf"UNCHANGED\s*(<<[^>]*\b{re.escape(v)}\b|"
                              rf"\b{re.escape(v)}\b)", clean)
        if has_state and "Next" in defs and not primed and not unchanged:
            add("WARNING", "medium", None,
                f"Variable '{v}' is never primed or UNCHANGED",
                f"No {v}' and no UNCHANGED {v} anywhere in the module.",
                "Its next value is unconstrained, so TLC can pick any "
                "value each step: usually a modeling slip, occasionally "
                "intended nondeterminism.",
                f"Set {v}' in each action or add UNCHANGED {v} where it "
                "must stay put.")

    # Primed / UNCHANGED names that are not declared variables: suspicion.
    for m in re.finditer(r"\b([A-Za-z_][A-Za-z0-9_]*)\s*'", clean):
        name = m.group(1)
        if name not in variables and name not in defs:
            add("WARNING", "low", line_of(clean, m.start()),
                f"Primed name '{name}' is not a declared variable",
                f"{name}' at line {line_of(clean, m.start())}, but "
                f"VARIABLES are {sorted(variables) or 'none'}.",
                "Only declared variables can be primed. This is a "
                "suspicion: LET bindings, parameters and INSTANCE "
                "substitutions can explain it.",
                f"Declare {name} under VARIABLES or fix the prime.")
            break
    # vars == <<x, y>> style aliases are legal UNCHANGED targets.
    var_aliases = {n for n, es in defs.items() if any(
        re.fullmatch(r"\s*<<[^>]*>>\s*", e["body"]) and
        set(re.findall(r"[A-Za-z_][A-Za-z0-9_]*", e["body"])) <= variables
        for e in es)}
    for m in re.finditer(r"UNCHANGED\s+([A-Za-z_][A-Za-z0-9_]*)", clean):
        if m.group(1) not in variables and m.group(1) not in var_aliases:
            add("WARNING", "medium", line_of(clean, m.start()),
                f"UNCHANGED {m.group(1)} but it is not a declared variable",
                f"Line {line_of(clean, m.start())}.",
                "UNCHANGED applies to variables (or tuples of them).",
                "Check the spelling against the VARIABLES declaration.")
            break

    # Fairness shape and presence
    if re.search(r"\b[WS]F\s*\(", clean):
        add("WARNING", "medium", None, "Fairness written as WF( / SF(",
            "Found WF( or SF( without the _vars subscript.",
            "TLA+ fairness is WF_vars(Action) / SF_vars(Action); the "
            "subscript names the variables the action may change.",
            "Write WF_vars(Action) with your variable tuple, e.g. "
            "WF_<<x, y>>(Next).")
    has_fairness = bool(re.search(r"\b[WS]F_", clean))
    temporal_defs = [n for n, es in defs.items()
                     if any(re.search(r"\[\]\s*<>|<>", e["body"]) for e in es)]
    if has_state and "Spec" in defs and not has_fairness:
        add("SUGGESTION", "medium", defs["Spec"][0]["line"],
            "Spec has no fairness (WF_/SF_)",
            "No WF_ or SF_ found in the module.",
            "Without fairness, stuttering-forever behaviors are allowed, "
            "so liveness properties (something eventually happens) will "
            "fail. Safety-only checking does not need fairness, and "
            "fairness must not be used to paper over a real deadlock.",
            "If you check liveness, add WF_vars(Action) for actions that "
            "must eventually fire; keep deadlock checking on.")

    # ---- .cfg cross-checks
    cfg = None
    if cfg_path:
        cfg = parse_cfg(Path(cfg_path).read_text(encoding="utf-8",
                                                 errors="replace"))
        if cfg["specification"] and cfg["specification"] not in defs:
            add("ERROR", "high", None,
                f".cfg SPECIFICATION '{cfg['specification']}' is not defined",
                "The config names a specification operator the module "
                "does not define.",
                "TLC stops before exploring any state.",
                "Define it (usually Spec == Init /\\ [][Next]_vars) or fix "
                "the name in the .cfg.")
        for inv in cfg["invariants"]:
            if inv not in defs:
                add("ERROR", "high", None,
                    f".cfg INVARIANT '{inv}' is not defined in the module",
                    "No operator with that name is defined here.",
                    "TLC cannot check an invariant it cannot find. If it "
                    "comes from an INSTANCE, reference it as Instance!Name "
                    "in the spec instead.",
                    f"Define {inv} or remove it from INVARIANTS.")
        for prop in cfg["properties"]:
            if prop not in defs:
                add("ERROR", "high", None,
                    f".cfg PROPERTY '{prop}' is not defined in the module",
                    "No operator with that name is defined here.",
                    "TLC cannot check a property it cannot find.",
                    f"Define {prop} or remove it from PROPERTIES.")
        for c in sorted(constants):
            if c not in cfg["constants"]:
                add("WARNING", "medium", None,
                    f"CONSTANT '{c}' has no value in the .cfg",
                    f"{c} is declared but the config assigns no value.",
                    "TLC needs a finite value for every constant; an "
                    "unassigned one stops the run (or must be a model value).",
                    f"Add to the .cfg: CONSTANT {c} = <small finite value>. "
                    "Keep bounds small first; wide bounds explode the "
                    "state space and narrow ones can hide bugs.")
        for c in cfg["constants"]:
            if c not in constants:
                add("WARNING", "medium", None,
                    f".cfg assigns CONSTANT '{c}' which is not declared",
                    "The config assigns a name the module does not declare "
                    "as a constant.",
                    "Usually a renamed constant or a stale config.",
                    "Align the names in the .tla and .cfg.")
        if cfg["check_deadlock"] is False:
            add("SUGGESTION", "medium", None, "Deadlock checking is off",
                "The .cfg sets CHECK_DEADLOCK FALSE.",
                "Deadlocked states will pass silently. That is right only "
                "when termination is intended and modeled.",
                "Turn it back on, or model termination explicitly (a done "
                "flag with a stuttering step) and note why it is off.")
        if cfg["properties"] and not has_fairness:
            add("WARNING", "medium", None,
                "Temporal PROPERTIES checked but no fairness in the spec",
                f"PROPERTIES: {cfg['properties']}; no WF_/SF_ found.",
                "Liveness properties usually need fairness, otherwise "
                "TLC finds a behavior that stutters forever.",
                "Add WF_vars/SF_vars for the actions that must progress, "
                "or confirm the property holds without fairness.")

    summary = {
        "module": info["module"], "extends": info["extends"],
        "constants": sorted(constants), "variables": sorted(variables),
        "definitions": sorted(defs), "invariants_like": invariant_names,
        "fairness": has_fairness, "cfg_checked": bool(cfg_path),
    }
    return summary, findings


# ------------------------------------------------------------- TLC explainer
# Each pattern: regex, title, confidence, common cause, how to check,
# small fix example, diagnostic questions. Pattern match only: the real
# cause always needs the spec and the full TLC output.

ERROR_PATTERNS = [
    (r"Deadlock reached", "Deadlock reached", "high",
     "TLC found a reachable state where Next has no enabled action (and "
     "deadlock checking is on). Either the system genuinely gets stuck, "
     "an action guard is too strong, or termination is intended but not "
     "modeled.",
     "Read the last state in the trace: which action should fire there, "
     "and which guard blocks it? Check whether a variable that should "
     "change was left UNCHANGED or never primed.",
     "If termination is intended, model it: Done == done /\\ UNCHANGED vars, "
     "added to Next. Otherwise weaken the guard that blocks progress. "
     "Do not hide it with fairness: WF/SF cannot enable a disabled action.",
     ["Is this state meant to be terminal?",
      "Which action did you expect to fire, and what blocks it?"]),
    (r"Invariant (\S+) is violated", "Invariant violated", "high",
     "A reachable state breaks the named invariant. Three usual causes: "
     "a real protocol bug, an invariant that is stronger than the design, "
     "or a modeling slip (wrong initial value, unconstrained variable).",
     "Walk the counterexample trace state by state and find the first "
     "state where the invariant turns false; the action before it is "
     "the suspect. Check TypeOK-style invariants first: they point at "
     "modeling slips.",
     "Fix the action that produced the bad state, or correct the "
     "invariant if the design allows that state. Shrink constant bounds "
     "to get a shorter trace while debugging.",
     ["Is the bad state reachable in the real system?",
      "Does the invariant say what the design actually promises?"]),
    (r"Temporal (?:properties|property) .*violated|Temporal property (\S+) is violated",
     "Temporal (liveness) property violated", "high",
     "TLC found a behavior where something that should eventually happen "
     "never does: often missing fairness, a cycle that avoids the good "
     "state, or a property stated too strongly.",
     "Look at the lasso in the trace (the repeating suffix). Ask which "
     "action must fire to make progress and whether WF_vars/SF_vars "
     "covers it. Safety and liveness are different: an invariant "
     "passing says nothing about progress.",
     "Add WF_vars(Action) for actions that stay enabled and must fire, "
     "SF_vars(Action) when enabledness comes and goes. Fairness is not "
     "a cure for deadlock: it cannot enable a disabled action.",
     ["Which action must eventually fire?",
      "Is it continuously enabled, or only sometimes?"]),
    (r"Parse error|parse error|Syntax error", "Parse error", "high",
     "SANY/TLC could not parse the module: unbalanced brackets, a missing "
     "== in a definition, wrong comment syntax, or an operator used "
     "before it is defined.",
     "Go to the reported line and the definition just above it. Check "
     "(* *) comments are closed, \\* line comments, record [a |-> 1] vs "
     "function [x \\in S |-> e] syntax, and that every definition has ==.",
     "Run this helper's check mode first: it reports bracket imbalance "
     "and structural problems with line numbers before TLC starts.",
     ["What changed just above the reported line?",
      "Is a comment or string left unclosed?"]),
    (r"Attempted to apply operator|attempted to apply.*operator",
     "Attempted to apply operator", "medium",
     "Something is applied like an operator/function that is not one, or "
     "with the wrong number of arguments: a missing EXTENDS/INSTANCE, a "
     "name shadowed by a variable, or f(x) where f is a set/record.",
     "Find the named operator: is it defined, imported via EXTENDS or "
     "INSTANCE, and called with the arity it declares? Check whether a "
     "variable or LET binding shadows it.",
     "Add the missing EXTENDS (e.g. Sequences for Head/Tail), fix the "
     "argument count, or use f[x] for function application in TLA+.",
     ["Where is this operator defined?",
      "How many arguments does its definition take?"]),
    (r"not a function|Attempted to compute.*function|is not a function",
     "Value is not a function", "medium",
     "f[x] or DOMAIN f was applied to a value that is not a function: "
     "often a set, a record field mix-up, or an initial value of the "
     "wrong shape.",
     "Check the initial value of the variable and every action that "
     "updates it: functions are [x \\in S |-> e] or records; sets use "
     "\\in, not [ ].",
     "Initialize with a function, e.g. f = [n \\in Nodes |-> \"idle\"], "
     "and update with [f EXCEPT ![n] = \"busy\"].",
     ["What shape does Init give this variable?",
      "Which action last wrote it before the error state?"]),
    (r"Unknown operator|Undefined symbol|undefined identifier|Cannot find.*operator|not defined",
     "Undefined / unknown name", "medium",
     "A name is used but not defined or imported in scope. This is a "
     "suspicion, not a certainty, when judging from text alone: "
     "parameters, LET bindings, record fields and INSTANCE substitutions "
     "can all provide names.",
     "Search the module and its EXTENDS/INSTANCE chain for the name. "
     "Check spelling and case: TLA+ names are case-sensitive.",
     "Define it, EXTEND the module that provides it (Naturals, "
     "Sequences, FiniteSets...), or fix the spelling.",
     ["Is the name defined above its first use?",
      "Does it come from a module you forgot to EXTEND?"]),
    (r"Wrong number of arguments|arity",
     "Wrong number of arguments", "medium",
     "An operator is called with more or fewer arguments than its "
     "definition declares, sometimes because a higher-order operator "
     "parameter needs _ placeholders.",
     "Compare the call site with the definition header, including "
     "operator parameters like Op(_, _).",
     "Match the call to the definition, e.g. Fold(Op(_, _), init, seq).",
     ["What does the definition header declare?"]),
    (r"Cannot find (?:the )?module|module .* not found|File .* not found",
     "Module / file not found", "high",
     "TLC cannot locate a module named in EXTENDS/INSTANCE: the file is "
     "not on the library path, or the file name does not match the "
     "module name inside it.",
     "Check that Name.tla exists next to your spec or on the -library "
     "path, and that its header says MODULE Name.",
     "Rename the file to match the module, or pass the folder with "
     "TLC's library option.",
     ["Does the file name match the MODULE header exactly?"]),
    (r"OutOfMemory|out of memory|Java heap|state space.*too large|too many states",
     "State space explosion / out of memory", "medium",
     "The finite model is too big: constant bounds too wide, too many "
     "symmetric actors, or an unconstrained variable ranging over a "
     "large set.",
     "Look at states generated vs distinct states and the diameter. "
     "Check every constant bound and every variable's TypeOK range.",
     "Shrink bounds first (2-3 actors, small queues), add a state "
     "constraint, and consider symmetry only with care: symmetry and "
     "tight constraints can hide real bugs, so widen again before "
     "trusting a clean run.",
     ["Which constant drives the explosion?",
      "Does the bug you hunt need the large bound to appear?"]),
    (r"ASSUME|Assumption .* false|assertion",
     "Assumption / assertion failed", "medium",
     "An ASSUME in the module evaluates to false for the chosen constant "
     "values, or an assertion inside an operator fired.",
     "Check the .cfg constant values against each ASSUME; assumptions "
     "constrain the model, they do not prove anything.",
     "Fix the constant values or correct the assumption; never delete "
     "an assumption just to make the run start.",
     ["Which constant value breaks the assumption?"]),
    (r"TLC threw|evaluation error|Error evaluating|RuntimeException",
     "TLC evaluation error", "low",
     "TLC hit a value it cannot evaluate: division by zero, Head of an "
     "empty sequence, CHOOSE over an empty set, or an operator applied "
     "outside its intended domain.",
     "The trace shows the state before the error. Find the operator in "
     "the message and check its guards: is the action enabled in a "
     "state where the expression is undefined?",
     "Guard the action, e.g. queue # <<>> before Head(queue), or make "
     "the operator total with an IF.",
     ["In which state was the expression evaluated?",
      "Which guard should have prevented it?"]),
    (r"No error has been found|Model checking completed",
     "No error found (within the explored model)", "high",
     "TLC explored the finite model you configured and found no "
     "counterexample. That is evidence, not proof: it covers only the "
     "constant bounds, invariants and properties in this .cfg.",
     "Record the bounds, states generated/distinct, and which "
     "invariants/properties were checked, so the result is reproducible.",
     "Widen bounds stepwise and add invariants before trusting the "
     "design; a clean small model plus a broken large one is common.",
     ["What bounds were actually explored?",
      "Which properties were not checked in this run?"]),
]


def extract_trace(text):
    """Pull State N blocks out of TLC counterexample text."""
    states = []
    parts = re.split(r"State\s+(\d+):\s*([^\n]*)", text)
    for i in range(1, len(parts) - 2, 3):
        num, label, body = parts[i], parts[i + 1].strip(), parts[i + 2]
        # Real TLC prints "/\ x = v" lines for several variables and a
        # bare "x = v" line for a single variable; accept both.
        assigns = dict(re.findall(
            r"^\s*(?:/\\\s*)?([A-Za-z_][A-Za-z0-9_]*)\s*=\s*([^\n]+)",
            body, re.M))
        states.append({"state": int(num), "label": label,
                       "values": {k: v.strip() for k, v in assigns.items()}})
    return states


def explain_text(text):
    matches = []
    for pattern, title, conf, cause, check, fix, questions in ERROR_PATTERNS:
        m = re.search(pattern, text, re.I | re.S)
        if m:
            matches.append({"title": title, "confidence": conf,
                            "matched": m.group(0)[:120].strip(),
                            "common_cause": cause, "how_to_check": check,
                            "small_fix_example": fix,
                            "diagnostic_questions": questions})
    trace = extract_trace(text)
    return matches, trace


def render_explanation(matches, trace):
    lines = []
    if not matches:
        lines += [
            "No known TLC error pattern matched. Honest triage:",
            "1. Read the first error line, not the last: later lines are "
            "usually fallout.",
            "2. Note the module, line and operator TLC names, and check "
            "that definition first.",
            "3. Decide which family it is: parse (syntax), evaluation "
            "(undefined value), invariant (safety), temporal (liveness), "
            "or deadlock (no enabled action).",
            "4. Shrink constant bounds in the .cfg to get a shorter trace, "
            "then walk the trace state by state.",
            "5. Run this helper's check mode on the .tla and .cfg to rule "
            "out structural problems before the next TLC run.",
            "This explainer matches known patterns only; it cannot "
            "diagnose an error it has never seen.",
        ]
    for m in matches:
        lines += [f"## {m['title']}  (pattern confidence: {m['confidence']})",
                  f"Matched: {m['matched']}",
                  f"Common cause: {m['common_cause']}",
                  f"How to check: {m['how_to_check']}",
                  f"Small fix example: {m['small_fix_example']}",
                  "Diagnostic questions:"]
        lines += [f"  - {q}" for q in m["diagnostic_questions"]]
        lines.append("")
    if trace:
        lines.append("## Counterexample trace walkthrough")
        prev = {}
        for s in trace:
            changed = [f"{k}: {prev.get(k, '(new)')} -> {v}"
                       for k, v in s["values"].items() if prev.get(k) != v]
            label = s["label"] or "(initial state)"
            lines.append(f"State {s['state']} via {label}")
            lines += [f"  changed: {c}" for c in changed] or \
                     ["  changed: (nothing recorded)"]
            prev = dict(s["values"])
        lines.append("Read it as: each state is one snapshot; the action "
                     "label is the step that produced it. The first state "
                     "where your invariant turns false points at the "
                     "action just before it.")
    return "\n".join(lines)


# ------------------------------------------------------------------ scaffold

SYSTEM_TEMPLATES = {
    "lock": [
        ("Safety: mutual exclusion",
         "AtMostOneHolder == Cardinality({n \\in Nodes : state[n] = \"held\"}) <= 1"),
        ("TypeOK", "TypeOK == state \\in [Nodes -> {\"idle\", \"waiting\", \"held\"}]"),
        ("Liveness (needs fairness)",
         "EveryWaiterEventuallyHolds == \\A n \\in Nodes : "
         "[](state[n] = \"waiting\" => <>(state[n] = \"held\"))"),
    ],
    "queue": [
        ("Safety: bounded length", "Bounded == Len(queue) <= MaxLen"),
        ("TypeOK", "TypeOK == queue \\in Seq(Messages)"),
        ("Liveness (needs fairness)",
         "EventuallyDelivered == [](queue # <<>> => <>(queue = <<>>))"),
    ],
    "leader": [
        ("Safety: at most one leader per term",
         "OneLeaderPerTerm == \\A a, b \\in Nodes : "
         "(role[a] = \"leader\" /\\ role[b] = \"leader\" /\\ term[a] = term[b]) => a = b"),
        ("TypeOK", "TypeOK == /\\ role \\in [Nodes -> {\"follower\", \"candidate\", \"leader\"}]"
         "\n           /\\ term \\in [Nodes -> Nat]"),
        ("Liveness (needs fairness)",
         "LeaderEventuallyElected == <>(\\E n \\in Nodes : role[n] = \"leader\")"),
    ],
    "replication": [
        ("Safety: replicas never diverge on committed entries",
         "CommittedAgree == \\A a, b \\in Replicas : "
         "\\A i \\in 1..Min(Len(log[a]), Len(log[b])) : log[a][i] = log[b][i]"),
        ("TypeOK", "TypeOK == log \\in [Replicas -> Seq(Entries)]"),
        ("Liveness (needs fairness)",
         "EventuallyReplicated == [](\\A r \\in Replicas : <>(Len(log[r]) >= 1))"),
    ],
    "generic": [
        ("TypeOK", "TypeOK == /\\ var1 \\in <its type>  \\* one conjunct per variable"),
        ("Safety", "Safety == <the bad thing never happens, as a state predicate>"),
        ("Liveness (needs fairness)",
         "Progress == [](<request> => <>(<response>))"),
    ],
}


def scaffold(name, variables, constants, init, actions, invariants,
             system_type):
    if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", name):
        raise ValueError("module name must be a valid TLA+ identifier")
    var_tuple = "<<%s>>" % ", ".join(variables) if len(variables) > 1 \
        else (variables[0] if variables else "vars")
    lines = [f"---- MODULE {name} ----",
             "\\* Scaffold generated by the TLA+ preflight helper.",
             "\\* Starting point only: supply your protocol actions,",
             "\\* invariants, fairness and finite bounds, then run TLC.",
             "EXTENDS Naturals, Sequences, FiniteSets"]
    if constants:
        lines.append("CONSTANTS " + ", ".join(constants))
    if variables:
        lines.append("VARIABLES " + ", ".join(variables))
    lines += ["", f"vars == {var_tuple}", "", "Init =="]
    lines += [f"    /\\ {c}" for c in init] or \
             ["    /\\ TRUE  \\* TODO: initial value of every variable"]
    lines.append("")
    for act in actions:
        lines += [f"{act} ==",
                  "    /\\ TRUE  \\* TODO: guard (when is this enabled?)",
                  "    /\\ TRUE  \\* TODO: primed value of every variable,",
                  "             \\* or UNCHANGED for variables it keeps",
                  ""]
    lines.append("Next ==")
    lines += [f"    \\/ {a}" for a in actions] or \
             ["    \\/ TRUE  \\* TODO: disjunction of your actions"]
    lines += ["",
              "Spec == Init /\\ [][Next]_vars",
              "\\* Add fairness when checking liveness, e.g.:",
              "\\*   /\\ WF_vars(Next)  -- or WF_vars per action, which is stronger",
              ""]
    for inv in invariants:
        lines += [f"{inv} ==",
                  "    TRUE  \\* TODO: state predicate, no primed variables",
                  ""]
    lines.append("\\* Invariant templates for this system type (adapt names):")
    for title, body in SYSTEM_TEMPLATES.get(system_type,
                                            SYSTEM_TEMPLATES["generic"]):
        for ln in (f"\\* [{title}] " + body).splitlines():
            lines.append(ln)
    lines += ["", "====", ""]
    tla = "\n".join(lines)

    cfg_lines = ["SPECIFICATION Spec", ""]
    if constants:
        cfg_lines.append("\\* Small finite bounds first; widen stepwise.")
        cfg_lines += [f"CONSTANT {c} = 3  \\* TODO: choose a small value"
                      for c in constants]
        cfg_lines.append("")
    if invariants:
        cfg_lines += ["INVARIANTS " + " ".join(invariants), ""]
    cfg_lines += ["\\* PROPERTIES <liveness operator>  \\* needs fairness in Spec",
                  "CHECK_DEADLOCK TRUE", ""]
    return tla, "\n".join(cfg_lines)


# --------------------------------------------------------------- TLC runner

def parse_tlc_output(text):
    """Parse real TLC console output into a clean summary dict."""
    result = {"completed": False, "no_error_found": False,
              "states_generated": None, "distinct_states": None,
              "depth": None, "invariant_violated": None,
              "temporal_violated": False, "deadlock": False,
              "errors": []}
    if "Model checking completed" in text:
        result["completed"] = True
    if "No error has been found" in text:
        result["no_error_found"] = True
    m = re.search(r"([\d,]+) states generated, ([\d,]+) distinct states found",
                  text)
    if m:
        result["states_generated"] = int(m.group(1).replace(",", ""))
        result["distinct_states"] = int(m.group(2).replace(",", ""))
    m = re.search(r"depth of the complete state graph search is (\d+)", text)
    if m:
        result["depth"] = int(m.group(1))
    m = re.search(r"Invariant (\S+) is violated", text)
    if m:
        result["invariant_violated"] = m.group(1)
    if re.search(r"Temporal propert.*violated", text, re.I | re.S):
        result["temporal_violated"] = True
    if "Deadlock reached" in text:
        result["deadlock"] = True
    for ln in text.splitlines():
        if re.search(r"^(Error|Parse error|.*Exception)", ln.strip()):
            result["errors"].append(ln.strip()[:200])
    return result


def render_tlc_summary(r):
    lines = ["TLC run summary (parsed from TLC output text):"]
    if r["states_generated"] is not None:
        lines.append(f"  states generated: {r['states_generated']}, "
                     f"distinct: {r['distinct_states']}, depth: {r['depth']}")
    if r["no_error_found"]:
        lines.append("  result: no error found within the explored finite "
                     "model. That is evidence for those bounds, not a proof.")
    if r["invariant_violated"]:
        lines.append(f"  result: invariant {r['invariant_violated']} violated "
                     "- see the counterexample trace in the full output.")
    if r["temporal_violated"]:
        lines.append("  result: temporal property violated - check fairness "
                     "and the lasso in the trace.")
    if r["deadlock"]:
        lines.append("  result: deadlock reached - a state with no enabled "
                     "action; decide if termination was intended.")
    if r["errors"]:
        lines.append("  error lines:")
        lines += [f"    {e}" for e in r["errors"][:10]]
    if not r["completed"] and not (r["invariant_violated"] or r["deadlock"]
                                    or r["temporal_violated"] or r["errors"]):
        lines.append("  result: output did not show completion; read the "
                     "full output before trusting anything.")
    return "\n".join(lines)


def find_tlc(jar_arg):
    """Return (command_list_prefix, description) or (None, reason)."""
    jar = jar_arg or os.environ.get("TLA2TOOLS_JAR")
    if jar:
        if not Path(jar).is_file():
            return None, f"tla2tools jar not found at: {jar}"
        java = shutil.which("java")
        if not java:
            return None, ("a tla2tools jar was given but no Java runtime "
                          "is on PATH")
        return [java, "-jar", jar], f"java -jar {jar}"
    tlc = shutil.which("tlc")
    if tlc:
        return [tlc], tlc
    return None, ("no TLC found: no --jar / TLA2TOOLS_JAR given and no "
                  "'tlc' command on PATH")


def run_tlc(spec, cfg, jar_arg, timeout):
    prefix, desc = find_tlc(jar_arg)
    if prefix is None:
        return None, desc
    cmd = prefix + (["-config", str(cfg)] if cfg else []) + [str(spec)]
    try:
        proc = subprocess.run(cmd, capture_output=True, text=True,
                              timeout=timeout)
    except subprocess.TimeoutExpired as e:
        out = (e.stdout or b"").decode(errors="replace") \
            if isinstance(e.stdout, bytes) else (e.stdout or "")
        return {"timeout": True, "output": out,
                "summary": parse_tlc_output(out)}, \
            f"TLC timed out after {timeout}s ({desc})"
    out = proc.stdout + ("\n" + proc.stderr if proc.stderr else "")
    return {"timeout": False, "returncode": proc.returncode, "output": out,
            "summary": parse_tlc_output(out)}, desc


# ---------------------------------------------------------------------- main

def render_check(summary, findings):
    lines = [f"Module: {summary['module'] or '(none found)'}",
             f"EXTENDS: {', '.join(summary['extends']) or '(none)'}",
             f"CONSTANTS: {', '.join(summary['constants']) or '(none)'}",
             f"VARIABLES: {', '.join(summary['variables']) or '(none)'}",
             f"Definitions: {', '.join(summary['definitions']) or '(none)'}",
             f"Invariant-like: {', '.join(summary['invariants_like']) or '(none)'}",
             f"Fairness (WF_/SF_): {'yes' if summary['fairness'] else 'no'}",
             f".cfg cross-checked: {'yes' if summary['cfg_checked'] else 'no'}",
             ""]
    for tier, label in (("ERROR", "Certain / structural errors"),
                        ("WARNING", "Heuristic warnings (suspicions)"),
                        ("SUGGESTION", "Modeling suggestions")):
        group = [f for f in findings if f.tier == tier]
        lines.append(f"== {label}: {len(group)}")
        for f in group:
            where = f"line {f.line}" if f.line else "module level"
            lines += [f"[{tier} | confidence {f.confidence} | {where}] {f.title}",
                      f"  evidence: {f.evidence}",
                      f"  impact:   {f.impact}",
                      f"  fix:      {f.fix}"]
        lines.append("")
    lines.append("Heuristic preflight only: passing this check is not a "
                 "proof and does not replace running TLC.")
    return "\n".join(lines)


def split_csv(value):
    return [x.strip() for x in (value or "").split(",") if x.strip()]


def main(argv=None):
    p = argparse.ArgumentParser(
        prog="tla_helper.py",
        description="TLA+ preflight and TLC failure translator. Heuristic "
                    "checker, error explainer and scaffolder; not TLC, "
                    "not a model checker, not a prover.")
    p.add_argument("--version", action="version", version=VERSION)
    sub = p.add_subparsers(dest="cmd", required=True)

    c = sub.add_parser("check", help="heuristic structural check of a .tla")
    c.add_argument("spec")
    c.add_argument("--cfg", help="optional TLC .cfg to cross-check")
    c.add_argument("--json", action="store_true")
    c.add_argument("--strict", action="store_true",
                   help="warnings also make the exit code non-zero")

    e = sub.add_parser("explain", help="explain pasted TLC error output")
    e.add_argument("text", nargs="?", help="error text; omit to read stdin")
    e.add_argument("--file", help="read TLC output from a file")

    s = sub.add_parser("scaffold", help="generate .tla + .cfg skeleton")
    s.add_argument("--name", required=True)
    s.add_argument("--variables", default="")
    s.add_argument("--constants", default="")
    s.add_argument("--init", action="append", default=[],
                   help="one initial condition; repeatable")
    s.add_argument("--actions", default="")
    s.add_argument("--invariants", default="TypeOK")
    s.add_argument("--system-type", default="generic",
                   choices=sorted(SYSTEM_TEMPLATES))
    s.add_argument("--write", metavar="DIR",
                   help="write Name.tla and Name.cfg into DIR")
    s.add_argument("--force", action="store_true",
                   help="overwrite existing files when writing")

    t = sub.add_parser("tlc", help="run a real TLC install if available")
    t.add_argument("spec")
    t.add_argument("--cfg")
    t.add_argument("--jar", help="path to tla2tools.jar "
                                 "(or set TLA2TOOLS_JAR)")
    t.add_argument("--timeout", type=int, default=120)

    o = sub.add_parser("parse-tlc-output",
                       help="parse saved TLC output into a summary")
    o.add_argument("file")

    args = p.parse_args(argv)
    try:
        if args.cmd == "check":
            summary, findings = check_spec(args.spec, args.cfg)
            if args.json:
                print(json.dumps({"summary": summary,
                                  "findings": [f.as_dict() for f in findings]},
                                 indent=2))
            else:
                print(render_check(summary, findings))
            errors = sum(1 for f in findings if f.tier == "ERROR")
            warnings = sum(1 for f in findings if f.tier == "WARNING")
            return 1 if errors or (args.strict and warnings) else 0

        if args.cmd == "explain":
            text = Path(args.file).read_text(encoding="utf-8",
                                             errors="replace") \
                if args.file else (args.text or sys.stdin.read())
            if not text.strip():
                print("No error text given. Paste TLC output or use --file.",
                      file=sys.stderr)
                return 2
            matches, trace = explain_text(text)
            print(render_explanation(matches, trace))
            return 0

        if args.cmd == "scaffold":
            tla, cfg = scaffold(args.name, split_csv(args.variables),
                                split_csv(args.constants), args.init,
                                split_csv(args.actions),
                                split_csv(args.invariants), args.system_type)
            print("Assumptions to confirm: actors, messages, failures, "
                  "ordering and fairness are yours to specify; templates "
                  "use placeholder names; bounds in the .cfg are starting "
                  "points, not recommendations.\n")
            if args.write:
                out = Path(args.write)
                out.mkdir(parents=True, exist_ok=True)
                for fname, content in ((f"{args.name}.tla", tla),
                                       (f"{args.name}.cfg", cfg)):
                    target = out / fname
                    if target.exists() and not args.force:
                        print(f"Refusing to overwrite {target} "
                              "(use --force).", file=sys.stderr)
                        return 2
                    target.write_text(content, encoding="utf-8")
                    print(f"wrote {target}")
            else:
                print(f"--- {args.name}.tla ---\n{tla}")
                print(f"--- {args.name}.cfg ---\n{cfg}")
            return 0

        if args.cmd == "tlc":
            result, desc = run_tlc(args.spec, args.cfg, args.jar,
                                   args.timeout)
            if result is None:
                print(f"TLC not available: {desc}.")
                print("Nothing was model-checked. Install the TLA+ tools "
                      "(tla2tools.jar + Java) and pass --jar, or fall back "
                      "to: check (heuristic preflight) and explain "
                      "(translate TLC output you already have).")
                return 3
            print(f"Ran real TLC via: {desc}")
            print(render_tlc_summary(result["summary"]))
            matches, trace = explain_text(result["output"])
            if matches or trace:
                print()
                print(render_explanation(matches, trace))
            return 0 if result["summary"]["no_error_found"] else 1

        if args.cmd == "parse-tlc-output":
            text = Path(args.file).read_text(encoding="utf-8",
                                             errors="replace")
            print(render_tlc_summary(parse_tlc_output(text)))
            return 0
    except (OSError, ValueError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
