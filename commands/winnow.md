---
description: Winnow documentation against the code — the deep prove-true pass. Walk every documented claim, certify it true or surface it; separate certified grain from drift. Never gate exempt docs.
---

Run an evergreen **winnow** using the **evergreen skill** — the deep freshness pass. A reasoning
pass, not a tool run: do the checking with your own tools (read, grep, diff) and cite the code for
every finding.

**Acceptance bar (non-negotiable).** Before you report, satisfy *every* MUST in
[`skills/evergreen/hard-goals/winnow.md`](../skills/evergreen/hard-goals/winnow.md). A run that fails
one — the claim count isn't enumerated from a shown command, a `certified` row lacks a code
`file:line`, a `drift` isn't proven gone by grep, or the counts don't sum to N — is **not done**,
however good it reads. Those checks are re-runnable by anyone; they are the bar, not your judgment.

Where the reflex only flags lies it can cite, winnow is **affirmative**: walk *every* documented
claim and either **certify** it (cite the code that makes it true) or **surface** it. Post-winnow
silence = every claim certified, not "no lie found". Always runs at **strict** depth (all four rungs)
regardless of the repo's ambient mode.

Scope: `$ARGUMENTS` names the base ref to diff against (default `origin/main` when empty); if that
ref does not exist, winnow the docs against the current tree.

Walk the ladder, cheapest rung first, stop reporting at the first that holds:

1. **Vanished paths** — every in-repo path a doc names must still exist on disk (or be tracked).
   Renamed/deleted in the diff but still cited = drift.
2. **Dead contracts** — every CLI flag (`--word`), env/config key (`UPPER_SNAKE`), function, route,
   or type a doc documents must still exist in the code. Grep it.
3. **Drifted snippets/signatures** — fenced blocks, signatures, endpoint tables, config schemas that
   no longer match the source. Read both, compare.
4. **Semantic drift** — does the prose still describe what the code does? Reason with the code in
   front of you.

**Put the judgment on trial (rungs 3–4).** A judgment-call flag is not a finding until it survives
the skill's shared harness, "Put the verdict on trial". Winnow's parameters: the **claim** is the
doc's assertion against the current code; the **verdict space** is drift / fine / `unverified`; the
**prongs** are *defend* (the reading that makes it hold) / *prove-wrong* (the exact code token that
breaks it) / *hardest-broken* (the airtight case for drift). Snap, challenge, three blind reads,
blind-spot, weigh — a drift ships only if the accusation beat its strongest defense.
Where the code runs, **prove by test is the default** for behavioral claims, within this boundary:

Run only a repository-declared test command with a bounded timeout.
Use a disposable scratch location and remove it only through the host's safe cleanup mechanism.
Do not add, print, or forward secrets; declare any existing secret dependency before execution.
Disable network access when the host can do so safely; otherwise declare the network requirement before execution.
Refuse privileged, destructive, cleanup, deployment, upload, push, publication, and portal-mutation commands.
If the command, isolation, timeout, dependencies, or test setup cannot be trusted, report inconclusive, never drift.
Classifier output is advisory: allowed still requires the runtime safeguards above.

Write the smallest scratch test that encodes what the *doc* claims; show it and do not commit it.
Use argv, not a shell string. A trusted pass certifies by test. A trusted application-behavior
failure faces one more condition before it blames the doc:
A failing scratch test proves drift only when an implementation written from the doc alone, without reading the code, passes the identical test in the same scratch boundary.
If that doc-only implementation also fails, the test is suspect and proves nothing: the claim falls back to certified by reading or `unverified`, never dropped; if it cannot be written or run safely, the claim is `behavior-asserted — verify manually`.
Any refused, inconclusive, timed-out, unavailable, or setup-failed run falls back to
`behavior-asserted — verify manually`.

**Second provider — mandatory.** After the ladder and the trial, run
`python3 "${CLAUDE_PLUGIN_ROOT}/cli/evergreen" judge --repo . --doc <doc> --json` for every doc in scope,
adding `--source <path>` for each code file your `certified` rows cite, so the judge is also given
the code those verdicts rest on (within its size limit), not only the files the doc happens to name.
Sum the verdicts into one line the report carries verbatim:
`judge: <provider> ok — docs K, certified N, drift D, unverified U`. A claim you certified that the
judge calls drift goes back through the trial; it ships as drift only if the accusation beats its defence, and either way the
disagreement is named. No codex, or an abstention, is `judge: abstain — <reason>`: the run is
reported, not clean, and never claims a cross-provider check that did not happen. A certification
record for the release gate carries the same numbers as a `judge` object.

**Affirmative verification** — every claim is left in one of three states, never silently passed:
- **certified** — you read the doc passage and the current code and they match; cite the code.
- **drift** — a finding (a category below); cite the code that makes it wrong.
- **`unverified — <why>`** — a precise behavioral claim you can't settle (ordering/timing/"returns
  empty on miss"). Surface as `behavior-asserted — verify manually`. Reported, not dropped.

A checkable claim about **another system** (another product's API, limits, prices, or behavior) gets no
verdict, because no code here can make it true or false. It is never dropped: list each one after the
findings as `not checked — outside this repo: file:line — "<claim>" → <what would settle it>`. These
rows stay out of N and the three counts. Any part this repo's code can settle (the version it pins, the
endpoint it calls) is its own claim in N. A bare mention, such as a third-party flag, URL, or command
in passing, is not a claim and needs no row.

For each surviving drift, classify: category (`in_code_not_docs` / `in_docs_not_code` /
`name_mismatch` / `release_identity_drift`), rung (the ladder rung that proved it:
`path · contract · snippet · prose`), severity, and whether it's a derivable fix or a
human-judgment flag.

Report verdict-first, one line per finding:
`[sev] category rung  file:line — what's wrong (cited) → fix or flag`.
For derivable drift (dead references, endpoint/type/config tables, a snippet that should mirror its
source) propose a minimal diff. For prose/intent/signature drift, flag — never rewrite.

Do NOT flag as drift: exempt docs (specs/ADRs/roadmaps/CHANGELOG history/dated snapshots), claims
about other systems (list them as not checked), or anything you cannot cite code for.
