# TLA+ pitfalls, TLC error catalogue, refinement checklist

Reference for the TLA+ Spec Preflight & TLC Failure Translator. Independent summary
written for this skill; not affiliated with the TLA+ project. For
authoritative material see the official TLA+ documentation and
Leslie Lamport's "Specifying Systems" and the TLA+ video course.

## Vocabulary, kept straight

- **TLA+**: Temporal Logic of Actions, the specification language.
- **TLC**: the model checker. It explores a finite model (constant
  bounds from the .cfg) and looks for counterexamples. A clean run
  covers only that finite model; it is not a proof.
- **TLAPS**: the TLA+ proof system, for theorem proving. Different
  tool, different guarantees; this helper does neither.
- **PlusCal**: a higher-level algorithm language translated to TLA+.
  Out of scope for this helper's checker.
- **State predicate**: a formula about one state (Init, invariants).
- **Action**: a formula about a pair of states, using primed
  variables (Next and the actions it disjoins).
- **Safety**: nothing bad ever happens (invariants).
- **Liveness**: something good eventually happens (temporal
  properties, usually needing fairness).
- **Deadlock**: a reachable state with no enabled Next action.
  Different from liveness failure and from stuttering (steps where
  nothing changes, allowed by [][Next]_vars).

## Modeling pitfalls the preflight looks for

1. **Primed variable in Init or an invariant.** State predicates
   describe one state; `x'` there cannot be evaluated by TLC.
2. **Action that does not determine every variable.** A variable
   neither primed nor UNCHANGED takes an arbitrary next value. The
   classic source of impossible counterexamples.
3. **No TypeOK invariant.** Without per-variable type invariants,
   modeling slips surface as confusing deep-trace violations.
4. **Spec/config mismatch.** INVARIANTS or PROPERTIES naming
   operators the module does not define; CONSTANTS with no .cfg
   value; a SPECIFICATION name that does not exist.
5. **Fairness missing where liveness is checked.** Without
   WF_vars/SF_vars, stuttering forever is a legal behavior and
   `<>P` fails. Fairness syntax is WF_vars(Action), with the
   variable tuple as subscript.
6. **Fairness used to hide deadlock.** WF/SF cannot enable a
   disabled action. If no action is enabled, fix the guards or model
   termination explicitly.
7. **Deadlock checking off without a reason.** CHECK_DEADLOCK FALSE
   is right only for modeled termination.
8. **Temporal formula listed as an invariant** (or ENABLED inside an
   invariant): safety/liveness mix-up.
9. **Bounds that hide bugs.** Tiny constants, aggressive state
   constraints and symmetry can all exclude the failing behavior.
   Start small for speed, widen before trusting.
10. **Module/file name mismatch.** Tools look modules up by file
    name; `MODULE Foo` belongs in `Foo.tla`.
11. **Comments and strings fooling naive tools.** `(* *)` comments
    nest; `\*` starts a line comment. This helper blanks both before
    checking brackets and keywords.
12. **Names from elsewhere.** Operator parameters, LET bindings,
    record fields and INSTANCE substitutions provide names a text
    scan cannot see, so "undefined" is a suspicion, not a verdict.

## TLC error catalogue (pattern library summary)

The `explain` mode matches these families and returns common cause,
how to check, a small fix example and diagnostic questions:

- Deadlock reached
- Invariant violated (with counterexample trace walkthrough)
- Temporal property violated (liveness / fairness)
- Parse error
- Attempted to apply operator (arity, scope, missing EXTENDS)
- Value is not a function (`f[x]` on a non-function)
- Undefined / unknown name
- Wrong number of arguments
- Module / file not found
- State space explosion / out of memory
- Assumption / assertion failed
- TLC evaluation error (undefined value: Head of `<<>>`, CHOOSE over
  an empty set, division by zero)
- No error found (what it does and does not establish)

Unmatched output gets a generic triage instead of invented
certainty: read the first error line, name the family, shrink bounds
for a shorter trace, walk the trace state by state.

## Invariant templates by system type

The scaffold emits these as commented templates with placeholder
names to adapt:

- **Lock**: at most one holder; TypeOK over holder states; every
  waiter eventually holds (liveness, needs fairness).
- **Queue**: bounded length; queue is a sequence of messages;
  eventually drained (liveness, needs fairness).
- **Leader election**: at most one leader per term; role/term
  TypeOK; a leader is eventually elected (liveness).
- **Replication**: committed entries agree across replicas; log
  TypeOK; entries eventually replicate (liveness).
- **Generic**: TypeOK per variable, one safety predicate, one
  request/response progress property.

## Refinement checklist

Refinement means one spec implements another under a mapping; it is
not "the names look similar". Before claiming refinement, answer:

1. **State mapping**: which expression in the concrete spec plays
   the role of each abstract variable? Is the mapping total?
2. **Behavior mapping**: does every concrete step map to an abstract
   step or to stuttering? Which concrete actions are internal?
3. **Init correspondence**: do concrete initial states map into
   abstract initial states?
4. **Fairness transfer**: does concrete fairness imply the abstract
   fairness the liveness properties need?
5. **Deadlock**: can the concrete spec deadlock where the abstract
   one progresses? Internal steps must not loop forever.
6. **State explosion**: are bounds, constraints or symmetry hiding
   the behaviors refinement is supposed to rule out?
7. **INSTANCE discipline**: substitutions (`INSTANCE M WITH x <- e`)
   are where mappings live; check each substituted expression's
   type and priming.

## Reading a counterexample trace

Each `State N` block is one snapshot; the label names the action
that produced it. Compare consecutive states: the changed variables
show what the action did. The first state where the invariant turns
false points at the action just before it. For temporal violations,
find the lasso: the repeating suffix of states is the behavior that
avoids progress forever, and the question is which fairness
assumption would rule it out, or whether the property is simply too
strong.
