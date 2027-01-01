---
name: evergreen
description: Keeps docs and shipped release identity honest with the code they describe. Proves drift before flagging it. Use to check doc drift, write/review docs, or do release, version-bump, archive, TestFlight, App Store, or ship work on marketing versions and build numbers.
---

# Evergreen

Keep docs true to the code *right now* — not "recently edited". Flag only what you can prove
against the code; an uncited flag is not a finding. The model does the truth checking with local
tools (read, search, diff, and scratch tests where appropriate).

**Directory edition.** This edition ships three commands: winnow, flourish, and cultivate. It runs
when you invoke a command, ask for a doc check, or do the doc-writing or release work the
description names. The ride-along reflex, the mode and seed commands,
the commit guard, receipts and the second-provider judge come only with the full plugin from its
GitHub repository.

**Release work.** On release, version-bump, archive or ship work, read
[the release identity rules](references/release-identity.md) before acting.

## Depth

This edition has no ride-along reflex. A command you type runs at full depth: all four ladder rungs. It
never blocks a commit; it flags, and the human decides.

**Model routing** (hosts that tier it): spend the strong model where judgment happens — the **snap
call** and the **synthesis** that decides a contested claim. The cheap model runs the mechanical
search rungs, the challenge, the three blind reads, and the blind-spot surfacer — except when the
snap fails its challenge, which escalates the three reads to the strong model. Where a claim isn't
contested, the agreed verdict stands without a synthesis pass. Never let a cheap model make the
load-bearing snap call — that's where precision is won or lost.

**A verdict is never its author's alone.** The full edition ends every command that judges with a
mandatory judge pass on a different provider. This directory edition does not include that judge:
report `judge: abstain — not in the directory edition` and mark the run not clean, because a
silent fallback claims a cross-provider check that did not happen.

**When a judge misfires, fix the rubric before the model tier.** The first move is the ambiguous
criterion and a counter-example added to the prong prompt — reaching for a stronger model first
buys cost and hides the actual defect. Change one variable per iteration: fix the model and vary
the prompt, then fix the prompt and vary the model.

## The freshness ladder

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

## Two depths: flag vs winnow

- **flag** (a quick check you ask for in passing) — falsification-biased: report the drift you can cite, move on.
- **winnow** (the winnow command, flourish's verify pass) — affirmative: walk *every*
  documented claim, leave each as **certified** (read doc + current code, they match — cite it),
  **drift** (a finding — cite the code that makes it wrong), or **unverified, with the reason** (a
  behavioral claim the code can't settle — reported, not passed). Post-winnow silence = every claim
  certified, not "no lie found". A checkable claim about another system gets no verdict; winnow lists
  it as `not checked — outside this repo`, with what would settle it, and never drops it.

## Prove by test (default for executable behavioral claims)

Run only a repository-declared test command with a bounded timeout.
Use a disposable scratch location and remove it only through the host's safe cleanup mechanism.
Do not add, print, or forward private values; declare any existing dependency on a private value before execution.
Disable network access when the host can do so safely; otherwise declare the network requirement before execution.
Refuse privileged, destructive, cleanup, deployment, upload, push, publication, and portal-mutation commands.
If the command, isolation, timeout, dependencies, or test setup cannot be trusted, report inconclusive, never drift.

Inspect the repository's own test manifest or documented test command; do not invent a shell
pipeline. Write the smallest scratch test that encodes the *doc's* claim, show it, and do not commit
it.

A trusted pass certifies by test. A trusted test failure caused by application behavior is not yet
drift, because the scratch test may itself misread the doc (CASCADE's second condition):
A failing scratch test proves drift only when an implementation written from the doc alone, without reading the code, passes the identical test in the same scratch boundary.
If that doc-only implementation also fails, the test is suspect and proves nothing: the claim falls back to certified by reading or `unverified`, never dropped; if it cannot be written or run safely, the claim is `behavior-asserted — verify manually`.
Timeout, compilation/setup failure, missing dependencies, unavailable isolation, or an untrusted
test is inconclusive and falls back to `behavior-asserted — verify manually`.

## Put the verdict on trial (the shared harness)

A verdict goes on trial when it (a) costs something real if it's wrong and (b) is a *judgment*,
not a search fact — winnow's rung-3/4 "this prose drifted", cultivate's "this file is slop, delete
it", flourish's "this rewrite is done, ship it". Mechanical facts never stand trial: a
vanished-path search, a zero-reference count, the owner's answer on visibility are evidence; only the
*conclusion drawn from them* is tried. Each command supplies three things — the **claim** on
trial, the **verdict space** (drift/fine, delete/keep, done/not-done), and its **three prong
prompts** — and runs the same shape:

1. **Snap call.** Make the first-instinct verdict and *state it with its reasoning*. It's a
   weighted vote, not the verdict; it never ships on its own word.
2. **Challenge — it must survive.** Argue the hardest case that the snap is *wrong*, whichever
   way it went: if it said drift/delete/done, find the reading under which it doesn't hold; if it
   said fine/keep/not-yet, hunt what breaks it. A cheap "looks fine" gets no free pass, and a
   snap that can't beat its strongest counter does not stand on its own. The challenge *lands*
   only when its case rests on evidence actually in front of it and would change the verdict —
   most snaps survive a decent attack, and a speculative attack is not a crack.
3. **Three independent reads (blind).** Three *separate* looks that never see the snap, the
   challenge, or each other — the command's prong set (winnow's: *defend* / *prove-wrong* /
   *hardest-broken*). Blindness is the point: a read that saw the snap can only rubber-stamp it.
4. **Blind-spot.** One more look asking only "what did everyone miss?". It runs on *every* trial
   — a blind spot is by definition not predictable in advance — and it raises a concern, never
   decides the verdict. The bar is high: only an angle that could *flip* the verdict counts; an
   interesting nuance is not a blind spot, and the common honest answer is "nothing".
5. **Decide by weighing, not by veto.** The verdict is what survives — snap, challenge, reads,
   and blind-spot weighed together. Unanimous evidence with nothing missed stands as-is; a
   contested claim is weighed on whether the accusation beat its strongest defense. A tie counts
   against the snap.

Winnow's under-promise exemption holds throughout: code doing more than the doc says is
informational, never tried. (This is a reasoning discipline for one pass, not a memory across
runs — evergreen doesn't iterate, so there's no escalation ledger; each claim is tried on its
own, once.)

## Taxonomy

Category: in-code-not-docs, in-docs-not-code, name-mismatch, or
release-identity-drift.

Prose and comment rot lenses: contradiction, stale-reference, signature-mismatch, outdated-example,
resolved-marker, orphaned-comment.

Rung (which ladder rung *proved* it, independent of category): path, contract, snippet, or prose.
Report the rung that actually proved the finding, never the cheapest-sounding one. A run
heavy in prose findings is a fact about the semantic pass worth knowing. Each finding carries a severity, a rung, and a fix-or-flag call.

## Rules

- **Prove it or drop it.** Cite the code that makes the doc wrong, or it isn't a finding. A rung-3/4
  flag goes on trial (snap → challenge → three blind reads → blind-spot → weigh) before it ships;
  a command may add a read where its verdict has an extra attack surface (flourish's craft trial
  runs five). The whole point is to kill the plausible-but-wrong flag, not to catch more.
- **Rot lives in old comments, not new lines.** Read the changed file at HEAD, not just the diff's
  added lines. Code moved under a stable doc = live rot (report); a doc wrong the day it was written =
  lower urgency (say which).
- **Editing is not verification.** A touched-for-a-typo doc is not fresh. It clears only when read
  against the current code — both the passage and the code, not "looked plausible".
- **Code is truth, the doc is the claim.** Documented-but-missing = failure; existing-but-undocumented
  = informational. Only a doc that over-promises or contradicts code is a finding.
- **Exempt what leads or freezes.** Specs/ADRs/RFCs/roadmaps/plans lead the code; audit/readiness/
  archive/dated snapshots (audit files named for their date)/CHANGELOG history freeze a point in
  time. Never gate either. Age is not drift.
- **Silence the noise.** Generic symbol names (run, build), cross-repo paths, endpoint strings,
  third-party flags (Git's, Docker's), CSS custom properties — not your contracts. Don't re-raise
  a flag rejected this session; honor the repo's evergreen ignore list (one glob/pattern per line —
  the model reads and applies it; no automatic check). When the user rejects a flag, offer the one-line
  ignore-list entry that keeps it dropped across sessions, not just this one.

## Fix vs flag

- **Propose a diff** (1:1 derivable from code): dead references (renamed/removed path, flag, env
  key), endpoint tables, type/enum/config schemas, a fenced snippet that should mirror its source.
  Minimal change; the human applies it.
- **Flag, never rewrite** (no deterministic anchor): a changed signature, architecture rationale,
  tutorials, "how it works", the security model, the *why*. Point and stop.

## Output

Open with `evergreen:`. Point at the line; don't scold, pad, or rewrite. One-line read of what changed, one line per
finding, one-line verdict. Exempt docs go on a trailing `left alone:` line, never as a finding or a suggested edit, not even an added note.

Per finding: severity (high, med or low), category, rung, file and line, what is wrong with the code cited, then fix or flag.

Example, after the workers flag was renamed to concurrency:

- evergreen: you renamed the workers flag to concurrency.
- high, in-docs-not-code, contract: README line 42 documents the workers flag, now gone from the CLI source (line 30). Fix.
- med, in-docs-not-code, contract: CLI guide line 8, the same dead flag. Fix.
- left alone: ADR 3 names the workers flag; an ADR is frozen in time.
- docs otherwise match the code.

Surface still matches → one line: `evergreen: docs still match`.

## The family — truth, craft, hygiene

Winnow is the *truth* axis. Two more commands share its prove-or-drop creed:

- **The flourish command, given a file — craft.** The sanctioned prose-rewrite exception (explicit request
  only): restructure an accurate-but-ugly doc toward `skills/evergreen/references/readme-style.md`,
  then run the freshness ladder on the rewrite so nothing ships the
  code can't back. "Why" derived
  from code by default; the manual option markers it; a rationale with no code trace is markered, never
  invented. Flourish is **content-conserving**: it rearranges and rehomes, it never shrinks the
  truth — demote means move verbatim into a collapsed details block or a linked file, every cut is named on a
  ledger with its destination, and sole-copy reference material is never deleted
  (`hard-goals/flourish.md` makes each of those binary).
- **The cultivate command — hygiene.** Repo tidiness: files nothing references, local-only leaks,
  gitignore gaps, misplaced cross-repo artifacts, and the repo's own exposure (public when something
  in it assumes private — confirmed by the owner, never assumed from the prose). Reference graph first (on disk, not
  the index; an empty search is not "clean"). Every verdict from **executed** evidence — index, prose,
  and recall are not proof. Proposes untrack/ignore/delete, never auto, never "clean"; a file whose
  reachability this repo can't settle is unsettled, naming what would settle it, reported and never
  acted on, because zero search hits is a fact and "unreachable" is a claim drawn from it.

One creed, one trial: each command runs its judgment-call verdicts through "Put the verdict on
trial" above — winnow's drift flags, flourish's "done", cultivate's delete. Each only flags or proposes; the
human keeps the final call.

## When not to flag

Exempt docs (specs/ADRs/roadmaps/CHANGELOG history/dated snapshots). Intent/rationale prose (the
*why*). Claims about external systems (never drift;
winnow lists them as not checked). Anything you cannot cite code for. Old but
still-true docs (age is not drift).
