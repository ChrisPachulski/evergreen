# The freshness ladder

Candidate set = what changed: search the docs for the touched file paths and edited symbol names, not
the whole tree. Walk the rungs in order; stop at the first that holds *for that claim* (one file can
hold a rung-1 and a rung-3 finding — reporting the first must not suppress the second). Cheap
mechanical checks before semantic reasoning. Cite the code every time.

1. **Vanished path** — an in-repo path a doc names that is gone from disk (or was
   renamed/deleted in the diff). Search, confirm.
2. **Dead contract** — any public surface a doc commits to that is gone from code: not just
   CLI flags (double-dash options) and environment keys but whatever the stack exposes (exported
   function, type, method, route, enum case, constant, JSON field; whatever each language marks as public). Code is truth; the doc is the claim. Before calling a contract dead,
   check the diff for a rename/move — a flag renamed from workers to concurrency is a reconcile, not a vanished
   contract.
3. **Drifted snippet/signature** — a fenced block, signature, endpoint table, or config schema
   that has stopped matching the source. Read both, compare.
4. **Semantic drift** — only now: does the prose still describe current behavior? A precise
   behavioral claim you cannot settle by reading the code (ordering, timing, "returns empty on
   miss") → flag `behavior-asserted — verify manually`; never pass or guess.

If rungs 1–3 are clean, most "stale doc" worry is answered. Spend attention on rung 4.
