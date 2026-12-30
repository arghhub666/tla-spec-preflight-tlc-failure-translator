---- MODULE UnsafeCounter ----
\* Deliberately unsafe example: the counter increments past Max,
\* so the Bounded invariant fails and TLC reports a counterexample.
EXTENDS Naturals
CONSTANTS Max
VARIABLES count

vars == <<count>>

TypeOK == count \in Nat

Init == count = 0

Increment == count' = count + 1

Next == Increment

Spec == Init /\ [][Next]_vars

Bounded == count <= Max
====
