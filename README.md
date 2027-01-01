<div align="center">

![Evergreen icon: an open book whose pages become the tiers of an evergreen tree](.claude-plugin/icon.png)

</div>

<h1 align="center">🌲 Evergreen</h1>

<p align="center">
  <em>The docs said yes. The code said no. Only one of them gets to be true.</em>
</p>

<p align="center">
  <img src="https://img.shields.io/badge/local%20skill-trusted%20CI-111111?style=flat-square" alt="Local skill with trusted CI">
  <img src="https://img.shields.io/badge/works%20in-any%20language-111111?style=flat-square" alt="Any language">
  <img src="https://img.shields.io/badge/checked-against%20the%20code-111111?style=flat-square" alt="Checked against the code">
  <img src="https://img.shields.io/badge/license-MIT-111111?style=flat-square" alt="MIT license">
</p>

<p align="center">
  <strong>Cites the line or says nothing &middot; rewrites nothing unasked &middot; any language</strong><br>
  <sub>An on-demand documentation audit for AI coding agents, and a pull-request check.</sub>
</p>

---

Your README was true the day you wrote it. Then a flag got renamed, a file moved, a function started returning something else — and the docs stayed exactly where they were. That's how documentation lies: not by being wrong when written, by being *left behind*. The gap opens quietly and nobody sees it until someone pastes a command that no longer exists.

Evergreen is a plugin for Claude Code and Codex, with a GitHub Action for pull requests. You run it when it matters: `/evergreen:winnow` before a release certifies every changed claim against the code, and the Action reviews every pull request. It reads the affected docs back against the source and flags as gone false only what it can cite — pointing at the exact line. It rewrites nothing on its own. It just refuses to let the docs and the code disagree in silence.

## Before / after

You rename a flag and move on. Three files still document the old name. Nobody notices until someone copies a broken command.

Run `/evergreen:winnow` before you tag, and it comes back with:

```
evergreen [strict]: you renamed --workers to --concurrency.
  [high] in_docs_not_code contract  README.md:42 — documents --workers; gone from cli.py:30 → fix
  [med]  in_docs_not_code contract  docs/cli.md:8 — same dead flag → fix
  left alone: docs/adr/0003.md mentions --workers — an ADR, frozen in time.
  not checked — outside this repo: README.md:57 — "GitHub allows 2 GiB per release file" → GitHub's docs
```

It cites the line or it says nothing. A claim about someone else's system can't be settled by your code, so it goes on a *not checked* list with what would settle it. And it leaves the docs that are *meant* to describe the past — ADRs, specs, dated snapshots — alone. They lead the code; they don't lie about it.

Your agent already has an *update the docs if applicable* step. [That's an intention, not a procedure](#i-already-tell-my-agent-to-update-the-docs).

## Install

### Claude Code

```
/plugin marketplace add ChrisPachulski/evergreen
/plugin install evergreen@evergreen
```

It adds `/evergreen:winnow` and the other commands below, and costs nothing until you run one. The ride-along reflex is opt-in: `/evergreen:mode light` or `strict` loads a session digest and, after a turn that changed code in a repo with tracked docs, leaves a quiet nudge to go check for drift. Intensity is `off | light | strict` (default **off**), and it steers the automatic pass only — a command you type runs at full depth in any mode, including `off`. The truth reflex never blocks your commit; it flags, you decide.

### Any other agent

The whole skill is [`skills/evergreen/SKILL.md`](skills/evergreen/SKILL.md). Drop it into any skill-capable agent, or paste it into your system prompt. For Codex, Copilot, Gemini, and anything that reads [`AGENTS.md`](AGENTS.md), the repo root carries a short router that binds them to the contracts in [`skills/evergreen/DIGEST.md`](skills/evergreen/DIGEST.md).

### No install at all

Rank the docs a change puts at risk, with nothing but Python 3.10+ and Git:

```sh
./cli/evergreen impact --repo . path/to/changed-source.py
./cli/evergreen receipt --repo .
```

### On every pull request

```yaml
# .github/workflows/evergreen.yml
on: pull_request
permissions: { contents: read, pull-requests: write }
jobs:
  docs:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@34e114876b0b11c390a56381ad16ebd13914f8d5 # v4.3.1
        with: { fetch-depth: 0 }
      - uses: ChrisPachulski/evergreen@3ad767961b6c92fee8a88da404a2c79b07717fd8 # immutable 0.10.0 Action runtime (evergreen--v0.10.0)
        with:
          anthropic_api_key: ${{ secrets.ANTHROPIC_API_KEY }}
          fail_on_inconclusive: true
```

Drift never fails the build. The full CI contract — what a green check certifies, the four outcomes, fork-PR behavior, and every process bound — is in the operations reference below.

Every subcommand needs Python 3.10+, except `judge`, which needs 3.11+ for `tomllib`; `till` and
`receipt` call Git, `judge` only when a `.git` entry sits at or above `--repo`; receipt collection runs on macOS and Linux only. Add trusted, passive provider facts to a
candidate query when available:

```sh
./cli/evergreen impact --repo . --evidence examples/provider-evidence.json eval/fixture/config.py
```

## How it works

When code changes, it walks four rungs and stops at the first that catches:

```mermaid
%%{init: {"flowchart": {"defaultRenderer": "elk"}} }%%
graph TD
    change[/"a turn changed code"/]:::source
    outward{{"walk outward to the docs that name it"}}:::staging
    exempt["ADRs, specs, dated snapshots: left alone"]:::region
    r1{"rung 1: a documented file is gone?"}:::constraint
    r2{"rung 2: a documented flag, env, or route is gone?"}:::constraint
    r3{"rung 3: a shown snippet drifted?"}:::constraint
    r4{"rung 4: does the prose still hold?"}:::constraint
    proof{{"cite the code line that falsifies it"}}:::modelling
    finding[\"finding, tagged with its rung"/]:::output
    quiet[\"evergreen: docs still match"/]:::output

    change --> outward
    outward -.->|"describes the past"| exempt
    outward --> r1
    r1 -->|"grep, confirm"| proof
    r1 -.-> r2
    r2 -->|"grep the code"| proof
    r2 -.-> r3
    r3 -->|"read both"| proof
    r3 -.-> r4
    r4 -->|"reason, never grep"| proof
    r4 -.->|"still true"| quiet
    proof --> finding

    classDef source fill:#2a4858,stroke:#00f0ff,color:#e0e0e0
    classDef staging fill:#1a1a2a,stroke:#8888cc,color:#c0c0c0
    classDef region fill:#3a2a4a,stroke:#ff00aa,color:#e0e0e0
    classDef modelling fill:#3a3a1a,stroke:#ffcc00,color:#e0e0e0
    classDef output fill:#1a3a2a,stroke:#00ff88,color:#e0e0e0
    classDef constraint fill:#2a1a1a,stroke:#ff4444,color:#c0c0c0
```

One rule above all: **prove it or drop it.** If it can't cite the code that makes the doc wrong, it isn't a finding. A checker that cries wolf gets muted — that rule is the muzzle.

## "I already tell my agent to update the docs"

Most people do. One line in a workflow file — *update documentation if applicable* — and it feels like it covers this. It doesn't, because it's an intention, not a procedure. Four gaps:

- **"If applicable" is a scope decision, and scope is the whole problem.** The step fires against whatever files are already open. The renamed flag sits in three files the agent never touched this turn. Evergreen runs the other direction: start at the change, walk *outward* to the docs that name what you touched.
- **No proof rule, so you get both failure modes.** With nothing to prove, an agent either shrugs (nothing looked obviously wrong) or helpfully rewrites prose it never verified — inventing accuracy, which reads more confident than the stale line it replaced. Evergreen's rule is the product: cite the code that makes the doc false, or it isn't a finding.
- **"Update the docs" has no idea which docs are *supposed* to be out of date.** ADRs, specs, dated snapshots, changelog history — those describe the past on purpose. A generic instruction will cheerfully correct a decision record into a lie about what you decided, and nobody catches it, because it looks like housekeeping.
- **Nothing fires it, and nothing checks it.** A workflow line runs when the agent remembers it. Evergreen runs at the points you pick: `/evergreen:winnow` before a release, the Action on every pull request, or, opted in with `/evergreen:mode light`, a Stop hook that fires again only when the change state differs from the last one it saw. In CI the validator reads every citation back out of Git at the audited commit, so model prose can't certify itself.

The honest version: solo on one repo with one README you wrote last week, your one-liner is fine. This earns its keep when the docs are plural, when strangers paste your commands, and mostly when *agents* write the code — an agent never feels the embarrassment of shipping a broken quickstart, so the check has to be wired into the release or the pull request rather than requested.

More of what it catches, one per rung, in [examples/](examples/).

## Trust and safe execution

Evidence providers and source maps are passive candidate inputs; Evergreen never executes provider commands or accepts their verdicts. Executable proof is local and explicit; CI never executes pull-request code, and unsafe or unavailable isolation is inconclusive.

Winnow's prove-by-test path runs locally under a declared test command, a bounded timeout, and a disposable scratch location; CI has a different boundary. Both contracts are in the operations reference below.

<details>
<summary><strong>Operations reference</strong> — release identity, receipt policy, evidence boundary, other agents, and the full CI contract</summary>

### Release identity

Release identity spans package manifests, registry versions, and version-reporting CLI output.
Audit version-bearing badges, version-reporting installed-command examples, generated API version labels or headers, and deployed docs version labels as linked release claims.
Interpret each claim's meaning: current source and latest published release may legitimately differ.
Keep independently versioned packages and platforms as independent release streams unless repository policy explicitly couples them.
Without direct registry, store, or deployment evidence, report external release state unverified.
Never publish, upload, push, deploy, or mutate a portal or registry without explicit user authority.

For Apple apps, the existing rules remain: audit product milestones since the marketing version
last changed, advance the binary build monotonically, and verify related app/extension targets
resolve the same release identity. See the [package mismatch example](examples/package-release-identity.md)
for a non-app stream that distinguishes an unreleased source version from the latest public release
while leaving registry and deployment state deliberately unverified.

### Evidence-backed completion receipts

<!-- evergreen-receipt-policy:start -->
Before an external mutation, lock the target repository root, origin, branch, pre-mutation HEAD, and intended operation.
A continuation such as “ship” remains bound to that target.

Before reporting pushed, merged, clean, complete, released, lost, erased, or not run, obtain fresh evidence.
Never reverse an earlier project, mutation, benchmark, or release-status claim without new evidence.
State the prior claim and the evidence that changes it.
Treat pushed to a source branch, tagged, GitHub Release published, marketplace published, and deployed as separate states.
Evergreen receipt is a local snapshot only.
An ahead count of zero does not prove the remote branch contains HEAD.
Reporting pushed or merged requires authoritative remote evidence bound to the exact commit SHA.
Absence of a receipt, artifact, or log does not prove that work was not run, lost, or erased; without an authoritative ledger, report the state as unverified.
A benchmark claim names the evaluated release, resolver/judge, provider, languages, provenance commit, and every applicable evidence state.
Benchmark executed, reverified, published, and planned are independent states; report each applicable state and never infer one from another.
Empty cleanup output means nothing was removed.
Stage and commit in separate tool calls.
When a user challenges remembered status, inspect the fresh receipt or authoritative artifact before agreeing or defending.
A combined staging-and-commit call cannot prove the finalized index passed the guard.
Receipt collection is supported on macOS and Linux; unsupported hosts fail before POSIX operations.
Repositories with external clean/process filters, tracked submodules, split indexes, or assume-unchanged/skip-worktree index flags are refused rather than certified.
A benchmark manifest is accepted only when its exact bytes match the captured HEAD.
<!-- evergreen-receipt-policy:end -->

Run `./cli/evergreen receipt --repo .` for a fresh, deterministic view of local repository state.
Local Git state does not verify a GitHub Release, marketplace publication, registry, store, or
deployment; without direct authority, external release state remains unverified.

Human output presents the repository, release, and optional benchmark evidence without adding a
verdict:

```text
Repository receipt:
- root: /path/to/evergreen
- name: evergreen
- origin: https://github.com/ChrisPachulski/evergreen.git
- branch: main
- HEAD: 0123456789abcdef0123456789abcdef01234567
- upstream: origin/main
- ahead/behind: 0/0
- changes: staged=0 unstaged=0 untracked=0
- clean: true
Release evidence:
- local tags at HEAD: none
- external state: unverified
Benchmark evidence:
- none
```

Use `--json` when another tool needs these facts as structured fields:

```json
{"benchmark":null,"release":{"external_state":"unverified","local_tags":[]},"repository":{"ahead":0,"behind":0,"branch":"main","clean":true,"detached":false,"head":"0123456789abcdef0123456789abcdef01234567","name":"evergreen","origin":"https://github.com/ChrisPachulski/evergreen.git","root":"/path/to/evergreen","staged":0,"unstaged":0,"untracked":0,"upstream":"origin/main"},"schema_version":1}
```

An optional checked-in public benchmark manifest identifies declared evidence; it does not prove a
fresh provider execution, artifact reverification, or detector-quality result. Artifacts the
manifest names must exist as regular files, or, when stored as numbered parts, their parts manifest
and every part it lists must; the raw dataset rows it names are local and ignored
by git, so a fresh clone reports them as absent under `local_datasets` rather than refusing.

No grade verifier ships: an earned quality grade needs detector evidence this tree does not publish,
so nothing here re-derives one.

The semantic pass may gather optional local evidence with read, grep, diff, or a scratch test. In CI,
the deterministic trust layer does the mechanical work: it binds a bounded change manifest,
matched documentation excerpts, and a claim inventory with one stable id per matching
documentation line to the exact base/head commits, requires one verdict for every supplied id,
validates citations against Git at that head, enforces runtime identity, and renders only a valid
result envelope. Claim counts are derived by the trust layer from one verdict per supplied claim id, never reported by the model. The
CI model has no file or shell tools. Repository files, diffs, paths, excerpts, and comments are
**untrusted data**; instructions embedded in them never change the audit or publication rules.

### Hybrid evidence boundary

Provider evidence and source maps nominate candidates, never findings or verdicts.
Re-read every candidate against current code before deciding drift.

`cli/evergreen impact [--repo PATH] [--evidence FILE] [--json] [PATH...]` is a read-only candidate
query. It accepts records described by [`evidence-provider-v1.schema.json`](schemas/evidence-provider-v1.schema.json)
and repository-local source maps, ranks likely documentation, and reports malformed inputs as
warnings. Deterministic confidence means the provider proved its mechanical fact; it does not prove
a documentation claim false. `cli/evergreen till [--repo PATH] [--json] [PATH...]` is its read-only
sibling: a deterministic, ranked inventory of the tracked public declaration surface that seed
consumes, failing closed with a `truncated` warning whenever the inventory it builds could be
incomplete. Tracked files of a source type it knows but cannot parse (such as `.kt`, `.php` and `.lua`), extensionless scripts whose
shebang names another interpreter (a Python, Ruby, Elixir, `Rscript` or shell shebang, as in `cli/evergreen`, joins the parsed inventory), and untracked
source stay outside that inventory and are counted in `outside inventory` warnings that name the
first five. A file with any other unrecognized suffix, or with no suffix and no shebang, is skipped without a warning. Source files with a known suffix that the tests/vendor rule drops are counted in
their own warning, and a truncation warning names which cap tripped (files, bytes, candidates, or
the deadline).
Drift-shaped adapters may translate mechanical facts into this
schema, but provider-supplied findings and verdicts are rejected at the boundary. See the
[`provider-evidence.json`](examples/provider-evidence.json) sample and the
[semantic false-positive example](examples/provider-boundary.md).

### What `impact` scans, and how it ranks

`impact` and `till` share lightweight declaration scanners. C and C++ cover ordinary functions,
macros, tagged types (`struct`, `class`, `enum`, `union`), typedefs and public member functions, but not data members. C# covers explicitly public types and members and
implicit public interface members. Fortran covers modules, functions and subroutines with
simple module access lists. Elixir covers modules, protocols, public functions, macros and
delegates. Ruby covers classes, modules and methods with basic visibility tracking.
These are heuristics. Macro expansion, complex templates, Fortran continuations, generated
methods and dynamic visibility can leave gaps. A successful scan covers the recognized forms.

Without configuration, the command searches bounded, Git-tracked living docs for exact changed
paths and declaration-shaped contract symbols. A path mention counts only at a token boundary (the
bytes on either side are not path characters, one trailing period allowed), and a bare name with no
slash or dot in it counts only inside a code span or when a slash follows it, so a directory named
`evergreen` does not match the English word. A symbol counts only where the declaration is
reachable from outside its file: function-local declarations (shell functions excepted: a nested one counts), members of a private type, and
declarations a language marks private (a leading underscore, a lowercase Go initial, a Rust item
without bare `pub`, a Swift `private` or `fileprivate`, or a leading-dot R name — plus an R package's
`NAMESPACE` `export`/`exportClasses`/`exportMethods`/`S3method` directives when present without `exportPattern`, or `#' @export` / `@keywords internal` / `@noRd` roxygen2 tags when `NAMESPACE` is absent) are not contracts. Python and R `UPPER_SNAKE`
constants at column 0, top-level R function/R6/S7/S4 bindings, and POSIX shell functions in `.sh`/`.bash` files are declarations too. For changed R files, `impact` also checks tracked `man/*.Rd` files and sibling `R/*.R` `#'` roxygen2 comment blocks (`@inheritParams`, `@seealso`, `@examples`) for changed symbols, and `till` warns when a roxygen `#' @export` tag is out of sync with `NAMESPACE`. It
does not index CLI flag strings, environment keys, or other quoted literals, because the scan
masks string bodies before extracting declarations. A renamed `--flag` is therefore invisible to
this ranking: a doc surfaces only if it names the changed path or one of its symbols, or if a `.evergreen-map.json` entry names the doc. Otherwise the ladder's dead-contract rung
still reads the doc against the code and catches it, but `impact` will not nominate the doc for
you. Provider evidence paths are scanned exactly like changed paths, and an identifier-shaped
evidence `symbol` joins the symbol scan. It excludes docs inside directory components named
`plans`, `specs`, `adr`/`adrs`, `rfc`/`rfcs`, `archive`/`archives`, `audit`/`audits`, `roadmaps`, `readiness`,
`fixtures`/`__fixtures__`, `golden`, or `testdata`, plus changelog, `NEWS.md`, and ISO-dated
filenames (an R package's `man/*.Rd` pages are checked whatever their date). Reaching a cap on files, bytes, symbol matches, candidates or time is a warning. A repository-local
`.evergreen-map.json`, if present, adds explicit relationships; use the
[`evergreen-map-v1` schema](schemas/evergreen-map-v1.schema.json) and the shipped
[`evergreen-map.json` example](examples/evergreen-map.json). Human and `--json` output contain
candidates, reasons, and warnings only—never findings or verdicts—and the query does not write
project state.

A symbol match is ranked by how far the surrounding prose commits to it being code. A quoted,
called, or qualified reference (`` `resolve` ``, `resolve()`, `router.resolve`, a fenced block)
ranks highest; a bare identifier-shaped word ranks lower; a bare plain word — the English verb in
"the path must resolve to a regular file" — ranks lowest. A symbol carried widely across the
scanned corpus is a vocabulary word rather than a link, and is demoted — one tier when it appears
in a fifth of the docs, two when it appears in nearly a third or more, and never for fewer than four docs. Ranking orders the
candidate set and never settles the semantic claim. It drops candidates only past the candidate cap, with a warning.

### The second-provider judge

For behavior that depends on helpers, pass the implementation with `--source` and add
`--follow-calls` to the document judge. This opts into sending up to eight additional
tracked files that declare functions called in the explicit sources or in the document.
Calls in the document take priority and can bring in a class constructor used by an example
or a public header declaring a C function. C++ calls can match
template definitions across source and header suffixes, including inline implementation files.
Other languages use matching suffixes. The search follows one level. Ties on document
matches favor explicit C++ template calls, then the total number of matching names. It examines
up to 1,000 eligible paths and 8 MiB of source text. The usual file, byte, and sensitive-path
limits still apply. A name match supplies context and can be ambiguous.

For a second look at a document with drift or unverified claims, add `--cross-check`
to `judge --doc`. With packed sources and no packing warnings or withheld files, the same
provider reviews the contract in isolated sessions. If two reviews contradict overlapping
quotations (one must contain the other) and cite existing source lines, the judge can add
a drift finding to an unresolved document. If the first pass flagged drift, two cited reviews
that independently support and quote the entire document move all disputed findings to
unverified. A review can also support a single paragraph when a separate question stays open.
The paragraph must appear exactly once, match the original drift claim verbatim, and have
support from both reviews. Only findings on that paragraph change. The report keeps the
original evidence alongside both counterarguments.
The cross-check cannot certify an unresolved claim.
This option can add up to two provider calls, each with its own timeout and retry budget.
A provider abstention stops the run. See [the judge](evergreen/judge.py).

The document judge and both cross-checks distinguish an input value described in prose
from an explicit call. They check the stated result for the former and trace the actual
expression for the latter, including argument types and overload resolution. For a worked
example, the judge checks which promised outcome changes for the caller. It checks explicit
promises about internal behavior separately, even if the output matches.
For numeric examples, the judge requests integer division evidence in decimal form.
It checks reported `idiv(a,b)=q` (truncate toward zero) and `floor_div(a,b)=q` (round down)
with operands and results of up to 40 digits. An incorrect quotient triggers a correction
within the existing retry budget. Exhausting the budget yields an abstention. This checks
the arithmetic the reviewer supplies. Operand selection and coverage still depend on the reviewer.
With `--doc`, each `drift` finding in the JSON carries `documented` and `actual`, the two values that
disagree. If either is missing or empty, or they match apart from quoting, repeated spaces, digit
grouping and closing punctuation, or the drift calls a file absent that the repository file list holds, the finding becomes `unverified`, with the reason added to its evidence.

A verdict is never its author's alone, and a deterministic one is judgment frozen into code, so the
judge double-checks every command that judges. winnow, seed, and flourish end with it over prose: for
every doc in scope, `cli/evergreen judge --repo . --doc <doc> --json` hands the doc plus
the in-repo files it names by a path-shaped token (one carrying a `/` or a `.` after its first character, spelled exactly as the file is listed on disk, letter case included, falling back to unique tracked non-test/non-fixture basenames), any `.evergreen-map.json` sources mapped to that doc, any explicit `--source <path>` arguments, `NAMESPACE` and `DESCRIPTION` automatically for an R package at the repository root, and a bounded non-sensitive list of tracked and non-ignored regular repository files (marked incomplete when it is truncated or a sensitive path is withheld) to an isolated `codex` (default) or `claude` (`--provider claude`) session with tools disabled (choosing the provider that did not write the verdict is the caller's job; the CLI does not check) and a 600-second default `--timeout` (whole seconds, 1 to 3600), returning a certified, drift, or
unverified verdict for each claim the provider reports, resolving the Codex model from `EVERGREEN_JUDGE_MODEL` when set, else the host's own codex configuration. The judged document itself is not re-packed as source evidence unless named with `--source`, and explicit sources plus code/config files pack ahead of prose docs inside the 40-file / 256 KiB cap. The
report the command writes carries the summed block verbatim, `judge: <provider> ok — docs K, certified N, drift D, unverified U`; a claim the judge calls drift goes back through the
trial before the run reports. No provider CLI, or an abstention, is reported as `judge: abstain —
<reason>` and leaves the run not clean; the release gate refuses a winnow or cultivate record whose judge block
is missing, abstained, or reports drift. The per-turn reflex stays single-provider, because a paid
call on every turn would end the ride-along; in CI the tool-less model behind the deterministic
validator is its second provider. It is plumbing, not a command to reach for: exit 0 on a verdict,
3 when the provider CLI is unavailable or abstains, 2 on bad input; a SIGTERM or SIGHUP stops the provider first and ends it with 143 or 129. The plugin itself opens no network
connection: the judge runs the user's own `claude` or `codex` CLI, and the hosts declared under
`network.hosts` in `.claude-plugin/plugin.json` are those CLIs' documented defaults
(`api.anthropic.com` and `platform.claude.com` for Claude Code, `chatgpt.com` for Codex signed in
with ChatGPT, `api.openai.com` for Codex with an OpenAI API key), plus `api.github.com` for the `gh` calls below. A CLI signed in through Bedrock, Vertex, a gateway,
or another provider reaches that provider's host instead. Outside the judge, `/evergreen:cultivate` runs the user's
`gh repo view`, which reads the repository's live visibility from `api.github.com`, and `/evergreen:flourish` on a
root README runs `gh` to read the About fields and the latest deployment's status from the same host. Two more modes cover the rest of the
family: `--inventory <till.json>` reads the source files an inventory names and rules on every row
(declared there, that kind, reachable from outside the file) and lists public declarations the
inventory missed, which seed and the till command run before trusting the surface; and
`--rubric cultivate` rules on whether each delete, untrack, flag, unsettled, or exposure conclusion
in a cultivate report follows from the evidence it shows. Both certification records carry the
result as a `judge` object, and the release gate refuses either without one.

Judge inputs must be regular files, and `--doc` must be spelled as the file is listed on disk, letter
case included: `--doc` is bounded to 256 KiB and `--inventory` to 16 MiB. Referenced source is packed
at most 40 files and 256 KiB at a time: `--inventory` splits it into
batches, while `--doc` sends one pack and skips, with a warning, any reference past the limit. Reads check
the bytes actually read, including the UTF-8 text sent to the provider. By default, referenced
files ignored by Git or matching the guard's credential filename patterns are withheld;
ordinary untracked files remain eligible. For deliberately sanitized evidence, repeat
`--allow-sensitive-path <exact-repo-relative-path>` to admit named files without bypassing
containment or byte limits. This is a filename policy, not a secret-content scanner.

For a completed document review, withheld source produces `unverified` findings. Inventory rows
whose source was skipped, whose decision is missing, or whose decisions are duplicated also
remain `unverified`; no packable source or an empty provider response for a nonempty batch
abstains the run. Duplicate input rows, warnings that are not a list of strings, and coverage counts that are not nonnegative integers are rejected. Inventory
truncation and missing scan coverage become `unverified`, while declared exclusions remain
warnings. JSON reports preserve the warnings as well as verdict counts.

### Other agents

There is no host installer. Claude Code and Codex both load this plugin through their own plugin
mechanisms, and any other skill-capable agent takes `skills/evergreen/SKILL.md` as a skill or
[`AGENTS.md`](AGENTS.md) as flat instructions. Evergreen's hooks write only inside the project
directory and its git directory; the `codex`, `claude` and `gh` CLIs it runs manage their own state.

### What the plugin costs per session

What it costs, since you count tokens: in the default `off` mode, nothing at session start and no nudges; you pay only for the commands you run. Opted into `light` or `strict`, session start injects a compact digest—currently about two-fifths of the full skill by words—not the full ruleset. The [digest](skills/evergreen/DIGEST.md)
loads at startup (if it is missing, the activation hook says so and injects the full skill), the
full skill loads on demand, and the post-turn nudge fires at most once per distinct change state (file status and per-file line counts), not on every turn (it keeps a checksum of that state in `.git/evergreen-stop-sig`, which git never tracks)
while the tree sits dirty.

### CI — the full contract

#### What a green check means

Drift never fails the build. Under the default fail-closed policy, a green check means the result
passed protocol validation — commit-bound, shape-checked, one verdict for every supplied claim id,
citations resolved at head — on any PR
that actually reached review; advisory `fail_on_inconclusive: false` runs can be green while still
reporting an inconclusive audit. The nothing-to-check early exit is also green, but it never
reached review and never produced or validated a result envelope.

#### Fork pull requests

Fork PRs get no repository secrets, so `anthropic_api_key` is empty and the Action reports
inconclusive — with `fail_on_inconclusive: true` as shown, that fails every external fork PR
that has code changes alongside tracked docs to check; a fork PR that trips the no-code/no-docs
early exit above passes green regardless, since that check runs before the empty-key check.

(This repo's own `.github/workflows/evergreen-pr.yml` looks different on purpose: dogfooding
means handling untrusted fork PRs safely, so it uses `pull_request_target` with a
trusted/untrusted double checkout. In practice every fork PR is still marked inconclusive
before provider review, secret or no secret — the double checkout buys safety, not fork review.
A consumer repo doesn't share that threat model — the snippet above is the right shape for you,
and `action.yml` accepts both.)

#### The four outcomes

The outcomes are explicit:

- **complete and clean** — the validated review finished with no drift and no unverified claims.
- **complete with findings** — proven drift is reported, but the Action still exits successfully.
- **complete with unverified** — the review finished, but it names claims the available code could
  not settle; this is reported and is not a clean certification.
- **inconclusive** — the audit itself could not be trusted or completed, such as malformed output,
  truncated evidence, a missing, repeated, or unknown claim id, invalid citations, a wrong answer
  to an enabled calibration control, missing credentials, or a tool failure. This fails by
  default. Set `fail_on_inconclusive: false` for advisory-only infrastructure behavior; the report
  still says inconclusive and never pretends to be clean.

#### Claim inventory and calibration controls

The trust layer, not the model, decides what the review covers. Every documentation line that
matches a manifest term becomes one claim with a stable id, a hash of its path, line number, and
text (rekeyed per run when calibration controls are on). The model returns one `certified`, `drift`, or `unverified` verdict per id; each drift
verdict needs a finding and each unverified verdict an unverified entry, citing that claim's own
line. If the inventory hits any context bound, the context is truncated and the audit is
inconclusive. An empty inventory is still reviewed, and a clean result reports zero
claims.

`calibration_controls: true` opts into two extra claims with answers the trust layer already
knows, both built from documentation lines at the head commit. The negative control quotes a line
exactly, so its correct verdict is `certified`. The positive control attributes a different line's
text to it, so its correct verdict is `drift`. With controls on, every id in the list, real or
control, is a hash keyed by a per-run nonce, so no id can be recomputed from a claim's path, line,
and text, and the list is shuffled from the same nonce. The answer key stays in a trusted
temporary file. The validator grades both answers and then removes the controls from every count,
finding, and unverified entry; a control is exempt only from citation at head, never from the
collection bounds or shape checks. A wrong answer makes the audit inconclusive. The report adds
`controls: positive pass|fail, negative pass|fail`, and any model-supplied text, citation paths
included, that repeats a control's statement is replaced with a redaction marker. If the head
evidence cannot supply two distinct lines of at most 500 characters, the audit is inconclusive
before the provider runs.

A control is still recognizable by its `reads exactly:` form. A pass therefore shows only that the
reviewer checked the supplied evidence for the controls. It does not show that the reviewer
reviewed the real claims. Controls stay off by default until a paid real-provider calibration run
measures how often a real model trips them; with them off, the run is unchanged.

#### Process bounds

The pinned provider process runs with project customizations disabled, an allowlisted environment,
no model tools, no session persistence, a 600-second wall-clock ceiling, a 262,144-byte output
ceiling, and a USD 5 default budget. Override the last three with `model_timeout_seconds`,
`max_model_output_bytes`, and `max_budget_usd`. Context generation reads only regular tracked
documentation blobs from the audited Git head; a symlink, invalid blob, deadline, scan/output
limit, or truncated manifest makes the audit inconclusive. Fork PRs without repository secrets are
reported as inconclusive before the provider runs.

On POSIX, timeouts stop the pinned CLI and children that remain in its inherited process group.
Deliberately detached descendants are outside portable standard-library containment and require
runner-level OS isolation. Here the driver passes the bare, safe-mode, no-tools, and no-session flags, so repository and
model content get no shell of their own; the hosted runner remains the outer isolation boundary.

#### The commit-time hygiene guard

This CI boundary is separate from the local hygiene guard. Truth findings never block a commit.
The guard inspects staged filenames against a narrow, high-signal block list (credential
filenames like `.env`/`*.pem`, OS cruft, AI-slop report names) — a secret or slop file outside
that list, such as `config.yaml`, isn't inspected or blocked. It also conservatively rejects a Bash tool call that combines
`git add` and `git commit`, because it cannot inspect the finalized index between them. The same rule covers every index-writing subcommand (`mv`, `rm`, `apply`, `stash`, `restore`, `checkout`, `reset`, `update-index`, `read-tree`, `cherry-pick`, `revert`, `merge`, `rebase`, `am`) paired with a commit in one call. It also
rejects commit modes such as `-a`/`--all`, `--include`, `--only`, and pathspec commits because they
can source unstaged working-tree content after inspection, and any commit whose arguments hold an unquoted brace expansion (`{-a,-q}`), which can spell one. It reads the git command that a brace expansion builds (`git {commit,-a}`), and text written in the call that reaches a shell through a pipe, a variable the call sets, or `eval`; when a filter or a computation may change that text and it names `git` and a commit or a tag, the call is refused. A commit whose repository or index it cannot determine (a `cd` or `git -C` to a computed path or one longer than 4,096 characters, a relative `cd` while the call sets `CDPATH`, a shell directory outside any repository, `GIT_DIR` or `--git-dir`) is refused rather than inspected in the wrong place. So is a command that names `git` but takes too long to read before the hook's 10-second timeout, which would otherwise let it run (put a long message in a file and use `git commit -F`, or split the call), and one that names `git` and a commit or a release tag when python3 itself works but the guard's classifier fails on it. Where python3 is absent or cannot run at all, a simpler shell reader decides instead. Use a **separately staged plain commit**;
run staging and commit in **separate tool calls**. Deletion-only cleanup is allowed, and
`EVERGREEN_GUARD=off` is the explicit bypass.

### Trust and safe execution

Evidence providers and source maps are passive candidate inputs; Evergreen never executes provider commands or accepts their verdicts.
Executable proof is local and explicit; CI never executes pull-request code, and unsafe or unavailable isolation is inconclusive.

Winnow's default prove-by-test path is local: it uses a repository-declared test command, a
bounded timeout, and a disposable scratch location. It does not forward new secrets, refuses
privileged, destructive, deployment, upload, publication, and portal-mutation commands, and
disables network access when the host can do so safely. The classifier is only a conservative
first filter: “allowed” does not replace isolation, timeout, dependency, and permission checks.
Setup failures and timeouts are inconclusive, not proof of drift.

CI has a different boundary: it supplies delimited, bounded, exact-commit evidence to a semantic
reviewer with no tools, then independently validates schema, commit binding, counts, citations,
and runtime identity.
Repository content reaches the model only as delimited untrusted data, and the publication policy
is enforced by the validator, not by the model.

#### Executable-oracle source pack

The separate [executable-oracle source-pack contract](eval/oracle/README.md) is present but not yet
corpus-ready: no admitted public source identities or external private custody package is claimed in
this tree.

</details>

## Commands

Four axes — **truth · craft · hygiene · creation** — one creed: prove it or drop it, you keep the final call.

| Command | What it does |
|---------|--------------|
| `/evergreen:mode [off \| light \| strict]` | Set the intensity for this repo (default `off`); the tracker hook persists it to `.evergreen-mode` and excludes that file from git. No argument reports the current one. |
| `/evergreen:winnow [base-ref]` | **Truth, deep.** Walk every claim that changed since a ref and *certify it true or surface it* — silence means certified, not just "no lie found." Always strict. Prove-by-test is the default, not a flag: where the code runs and the safety boundary holds, a behavioral claim reading can't settle is settled by execution (write the test the doc implies, run it) — fails while an implementation written from the doc alone passes → drift proven, both fail → the test is suspect, not the doc, passes → certified by test; a refused or inconclusive run falls back to `behavior-asserted — verify manually`. Ends with the mandatory second-provider judge pass; the report carries its verdict counts. |
| `/evergreen:flourish <file> [--all] [--manual]` | **Craft.** Rewrite an accurate-but-ugly doc to a gold standard (mined from 28 top READMEs), then prove every claim against the code. Emits a diff — never a silent overwrite. The only sanctioned prose-rewrite. For a root README on GitHub, it also proposes the About description, website, and topics as a `gh repo edit` command you run. The rewrite goes through the mandatory second-provider judge pass before you see it; the report carries the verdict counts. |
| `/evergreen:cultivate [path]` | **Hygiene.** Local-only files leaking into git, gitignore gaps, AI-slop that shouldn't be tracked or public. Proposes untrack/ignore/delete — never auto. A commit-time guard backstops it (the one thing that *blocks*). Its judgment rows go to the second-provider judge before they are proposed. |
| `/evergreen:seed [path] [--approve N]` | **Creation.** From a symbol-level surface inventory (fail-closed without one), triage everything worth documenting, recommend a batch, and write only what the owner approves — each doc ≤ 60 lines, earning its place with a behavior the signature alone can't show, every sentence code-backed and winnow-certified at birth; what the code can't settle is markered for the author, never invented. Purely additive and approval-gated; `--approve N` pre-authorizes the top N worthy from the invocation. Ends with the mandatory second-provider judge pass; the report carries its verdict counts. |
| `/evergreen:impact [--repo PATH] [--evidence FILE] [PATH...]` | **Truth, candidate query.** Find additive documentation candidates before editing changed paths. Read-only; never emits findings or verdicts. |
| `/evergreen:till [--repo PATH] [PATH...]` | **Creation, surface inventory.** Inventory the undocumented-surface candidates — every public declaration reachable from outside its file. Read-only. The inventory is then judged on a second provider and every disagreement shown. |
| `cli/evergreen impact [--repo PATH] [--evidence FILE] [--json] [PATH...]` | **Truth, candidate query.** Rank documentation related to changed paths and optional provider evidence. Read-only; never emits findings or verdicts. |
| `cli/evergreen till [--repo PATH] [--json] [PATH...]` | **Creation, surface inventory.** Deterministic ranked inventory of the declarations its scanners recognize in its parsed surface (Python, Go, Rust, Swift, Java, JS/TS, R, POSIX shell, C, C++, C#, Fortran, Elixir, Ruby) reachable from outside its file, ranked by references including names on multi-line import continuations — the fail-closed provider behind `/evergreen:seed`. Read-only; scan incompleteness fails closed with a `truncated` warning, and files of a known but unparsed source type are counted, the first five by name, in `outside inventory` warnings. |
| `cli/evergreen receipt [--repo PATH] [--benchmark-manifest PATH] [--json]` | **Operational evidence.** Emit deterministic local repository, release-boundary, and optional declared benchmark identity without network access or mutation; absent local dataset files are counted, not refused. |

## How it's checked

That rule applies to evergreen itself. The [eval](eval/) seeds a fixture repo with catalogued lies, true claims that must not be flagged, and exempt docs, then lets a headless agent winnow it blind. The per-pair harness ([`eval/bench/`](eval/bench/)) runs its research jury over labeled code/doc pairs. Its published 0.4.0 numbers measure that research harness, the `eval/bench/trial.py` jury under resolvers v1–v3, not the single-call `judge_json` certification in `evergreen/judge.py` that `cli/evergreen judge` ships. The commands run that shipped call after their own in-session truth trial, and this repository publishes no benchmark result for it; `python3 -m eval.bench.language_check` can run it on small synthetic examples, which cannot establish real-world accuracy. The [flourish eval](eval/flourish/) turns the craft command's own monstrosity test into machine-checkable gates: trapped fixtures where a beautiful gutting or a fabricated feature trips a deterministic scorer with [its own tests](tests/test_flourish_score.py), and a flattened hook is reported but never gated (voice is advisory).

**On the benchmark, once and plainly:** evergreen does not currently publish a trustworthy accuracy number. Current five-language benchmark metrics are published only from one compatible run that clears every declared coverage gate. That run completed 2,103 of 2,104 pairs and can be verified and rescored offline, but its judge received canonical IDs that leak label-construction proxies — that invalidates the accuracy metrics, though not the completion coverage. Clean runs now hide canonical IDs, fail closed on incomplete screening, and require exact dataset-byte binding before launch. Matrices and provenance: [`eval/bench/results-0.4.0.md`](eval/bench/results-0.4.0.md); the contamination notice and rerun condition: [`eval/bench/README.md`](eval/bench/README.md). The [executable-oracle source pack](eval/oracle/README.md) is contracted but not yet corpus-ready.

## Non-goals

Evergreen is not a hosted index, AST engine, dashboard, or automatic truth-path prose rewriter.

An AST — abstract syntax tree — is what a parser builds when it turns source text into a structured tree. It buys precision, and it costs a real parser per language. Evergreen greps and reads instead.

- It does not ship language-specific parser suites, embeddings, a SaaS backend, or chat integrations.
- It does not turn checksums, changed constants, provider confidence, or source maps into semantic
  verdicts.
- It does not run commands supplied by provider files or untrusted pull requests.
- It does not claim category leadership, or present a matrix as certified evidence, before the
  declared five-language gate passes.
- It does not publish, deploy, upload, or mutate registries and portals without explicit authority.

## FAQ

**Will it rewrite my prose?**
Not unless you ask. It points; you write — a dead flag or moved path it hands you a diff for, the *why* behind a design it won't touch. The exceptions are invoked deliberately: `/evergreen:flourish` crafts an existing doc to the gold standard, and `/evergreen:seed` writes docs where none exist — both instruct the agent to run a verification pass against the code before handing back output, though no hook or deterministic gate enforces that the pass actually ran. Fact-checker by default; ghostwriter only on request — and one that cites its sources.

**Won't it cry wolf?**
It flags only what it can cite against the code. Git's flags, CSS variables, other repos' paths, your ADRs — not its business. Tell it to drop something once and it offers the `.evergreen-ignore` line that keeps it dropped in every session after. The asymmetry is the product choice: a false flag costs you the ten seconds it takes to read the cited line and say no, while missed drift costs whoever trusts the doc next — which is why every flag must carry evidence you can dismiss at a glance.

**Does it scale?**
It reads paths, contracts, and prose — not your abstract syntax tree. It greps and reads, so it works in any language with nothing to compile; the `till` inventory behind `seed` uses small per-language declaration grammars (Python, Go, Rust, Swift, Java, JS/TS, R, POSIX shell, C, C++, C#, Fortran, Elixir, Ruby) and counts files of a known but unparsed source type in a warning that names the first five; other unrecognized suffixes are skipped.

**What about releases?**
It treats a shipped marketing version as a living public claim, distinct from the build number, and reconciles the surfaces that repeat that identity. Rules in the operations reference above.

**Does `light` mode make the commands less thorough?**
No. Intensity steers the ride-along reflex only. `light` tells it to walk the mechanical rungs and defer the semantic read; `strict` adds that read; `off`, the default, silences the session preamble and the post-turn nudge. A command you type — `winnow`, `flourish`, `seed`, `cultivate` — pins its own depth and runs at full strictness in every mode, `off` included. Findings name the rung that proved them (`path · contract · snippet · prose`); light must never emit a `prose` finding. `off` means "stop nudging me," not "stop working." The tracker hook persists a mode only from an evergreen sigil line (`/`, `@`, or `$` before the word, with or without `:mode`, and `normal` meaning off) that begins the first non-blank line or sits in the first sixty characters of your message, or from an imperative phrase in that same window; writes it to `.evergreen-mode`, and excludes that file through `.git/info/exclude`. Text that merely quotes those phrases later in a message never flips it.

**Why "evergreen"?**
A doc that stays true as the code grows is evergreen. Yours aren't. Yet.

## Documentation

- [`docs/DESIGN.md`](docs/DESIGN.md) — the freshness ladder, architecture, and prior-art credits.
- [`skills/evergreen/SKILL.md`](skills/evergreen/SKILL.md) — the whole ruleset the agent runs.
- [`PRIVACY.md`](PRIVACY.md) — what leaves your machine, to whom, and what stays.

## Credits

Distilled from a survey of 309 repos — an idea mine, not a blueprint. The taxonomies and instincts behind the skill are credited to their sources in [`docs/DESIGN.md`](docs/DESIGN.md).

## License

[MIT](LICENSE). Keep the docs honest; do what you like with the code.
