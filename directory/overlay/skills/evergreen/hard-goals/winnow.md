# Hard goals — `winnow`

**Frozen contract.** A winnow run that fails any goal below is *not done*, no matter how good its
prose reads. These are pre-committed: the bar is fixed before the work, so "done" can't be redefined
afterward to match whatever got produced.

## What makes a goal "hard" (the test for any goal added here)

1. **Binary** — pass or fail. No "looks good", "should work", "mostly".
2. **Checkable without trusting the AI** — proven by an executed command, a `file:line`, or a count
   that a third party (or the same AI on a later run) re-runs and gets the identical yes/no.
3. **Pre-committed** — written before the work starts.
4. **Covers the hard part** — doing the easy 80% and skipping the painful 20% must *fail* the bar.

If a goal's check needs the AI's opinion to pass, it isn't hard — rewrite it until it doesn't.

## The goals

1. **Must enumerate the whole claim set before judging any of it.**
   CHECK: the run states `N` = documented claims in scope **and shows the command** that produced N
   (a search of the claim-bearing lines in the changed docs). Pass = N is shown with its command.

2. **Must give each of the N claims its own verdict** — `certified` / `drift` / `unverified`. No
   claim folded into a summary.
   CHECK: number of verdict rows == N. Pass = every claim has a row; nothing says "the rest are fine".

3. **Must cite a code `file:line` on every `certified` row** — the code that makes the claim true,
   not the doc. One exception: a claim that points the reader to another doc in this repo cites that doc.
   CHECK: search the certified rows for a code `path:line`, or one in the doc the claim names. Pass = zero
   certified rows without one.

4. **Must prove every `drift` row** — the path/flag/symbol it calls gone is actually gone from the code.
   CHECK: re-run the search for each cited thing against the code → empty. Pass = all empty (nothing it
   called dead is actually present).

5. **Must surface every claim it could not settle** as `unverified — <why>`, never silently pass or
   drop it.
   CHECK: `certified + drift + unverified == N`. Pass = the three counts sum to N.

6. **Must keep exempt docs (specs / ADRs / roadmaps / dated snapshots) out of findings** — listed
   only under a trailing `left alone:` note.
   CHECK: no exempt-doc path appears on a `certified` or `drift` row. Pass = zero.

7. **Must list every checkable claim about another system** under a trailing
   `not checked — outside this repo:` note, one row each with the doc `file:line`, the claim, and what
   would settle it. Never drop one, and never give one a verdict.
   CHECK: every row has all three parts, and no row repeats a verdict row. Pass = both hold.

## Why the checks stand on their own

Every CHECK is a search or a count that anyone — a human, or the same model on a later pass — re-runs to
the same answer. The frozen contract *is* the arbiter of these goals; none of them needs a model's
opinion to pass. The full plugin's second-provider judge is a separate pass over the verdicts, carried as its own row and gated by the eval scorer: it double-checks
the judgment, it does not make the checks re-runnable. A run that reads great but fails goal 4 is a
failed run, full stop.
