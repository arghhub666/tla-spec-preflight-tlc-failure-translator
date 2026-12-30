---- MODULE BrokenLock ----
\* Deliberately broken example for the checker demo.
\* Problems planted: primed variable in Init, a variable that is
\* never primed or UNCHANGED, no invariant, no fairness, and the
\* companion .cfg names an invariant that does not exist.
EXTENDS Naturals, FiniteSets
CONSTANTS Nodes
VARIABLES holder, queue

Init == /\ holder' = "none"
        /\ queue = <<>>

Acquire(n) ==
    /\ holder = "none"
    /\ holder' = n

Release(n) ==
    /\ holder = n
    /\ holder' = "none"

Next == \E n \in Nodes : Acquire(n) \/ Release(n)

Spec == Init /\ [][Next]_<<holder, queue>>
====
