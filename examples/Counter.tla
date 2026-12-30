---- MODULE Counter ----
\* A tiny correct example: a counter that increments up to a bound,
\* then stays put (modeled termination, so no deadlock).
EXTENDS Naturals
CONSTANTS Max
VARIABLES count, done

vars == <<count, done>>

TypeOK == /\ count \in 0..Max
          /\ done \in BOOLEAN

Init == /\ count = 0
        /\ done = FALSE

Increment ==
    /\ ~done
    /\ count < Max
    /\ count' = count + 1
    /\ done' = (count + 1 = Max)

Finish ==
    /\ done
    /\ UNCHANGED vars

Next == Increment \/ Finish

Spec == Init /\ [][Next]_vars /\ WF_vars(Increment)

Bounded == count <= Max

EventuallyDone == <>(done = TRUE)
====
