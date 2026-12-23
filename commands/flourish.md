---
description: Flourish a doc — restructure an accurate-but-ugly README up to gold-standard, then prove every claim against the code. Craft pass + truth pass. Emits a diff; never silently overwrites.
---

Run **flourish** using the **evergreen skill** — the craft axis. The reflex flags prose and never
rewrites it; flourish is the sanctioned exception — you were invoked to **rewrite**, so rewrite. The
"don't touch accurate prose" instinct governs the reflex, not this command.

Accurate is not the bar, and neither is *structured*. A true-but-unreadable doc (architecture-first,
no hero, no value prop, walls of prose) is what flourish fixes — but a doc that's structurally correct
and **voiceless** is only half-fixed. The bar is the ilk of this repo's own `README.md`: a hook that
makes you feel the problem, a tagline with a point of view, concrete stakes, personality in the seams
— all still code-backed. If you finish and the structure moved but the result reads neutral, you
stopped at the skeleton. Run the voice pass.

Argument: `$ARGUMENTS`. Default scope: the one file path given. With `--all`: every documentation file,
dropping the exempt set (specs/ADRs/roadmaps/CHANGELOG history/dated snapshots). Never flourish a
frozen record.

The "why" is auto-derived from code by default. With `--manual`, never invent rationale — marker it.

## Procedure (per target doc)

1. **Read the project, not just the doc.** Gather raw material: the package manifest (name, scripts,
   entry points), the real feature set, and visual assets (search `public/`, `assets/`, `.github/`,
   `docs/`, `static/` for `*.svg`/`*.png`/logo/screenshot).

2. **Craft pass — impose the gold-standard skeleton** (`skills/evergreen/references/readme-style.md`).
   Restructuring, not light editing. Top of the result, in order:
   - **Hero** — a centered block (`<h1 align="center">` or `<div align="center">`, the two forms the
     scorer's `HERO_RE` accepts) carrying the logo/mark if the repo has one, else the title.
   - **Badges** — one row under the title, after the epigraph if there is one (as this repo's own
     README does), when the repo has any (stack + license are the usual minimum; CI/version where
     they exist). `readme-style.md` calls the row optional, and the face gate passes at four of
     five elements with hero and tagline both required, so a repo with nothing to badge skips it.
   - **One-line value proposition** as the first definitional prose (`[Name] is a [category] that
     [benefit]`), not a paragraph; a hook-first opener may precede it (the voice pass). Pull it from
     the product/docs if buried.
   - **Features** — scannable bullets, each with a **bold lead descriptor**. Never a wall of prose.
   - **Quick start** — install + one minimal runnable example, near the top, before deep architecture.
     Push long/optional setup into collapsible `<details>`.
   - **Visual proof** — a screenshot is highest-impact for a UI product. If you can run the app,
     capture and embed one. Otherwise mark the spot with an **invisible HTML comment only**
     (`<!-- screenshot: ... -->`) pointing at a **tracked** path — run `git check-ignore` first
     (`docs/` is often gitignored; prefer `public/`/`assets/`/`.github/`). Never a visible
     placeholder box or "screenshot goes here" text. Raise a missing screenshot in your summary, not
     the doc.
   - **The "how it works" diagram — mermaid, vertical.** A rewrite that carries a structure claim
     ships one fenced mermaid block, `graph TD` / `flowchart TD`, rendered before it ships. The
     contract (ELK directive, node rules, palette, render check) and the narrow no-structure-claim
     exemption are `skills/evergreen/references/mermaid-diagrams.md`; `hard-goals/flourish.md`
     goal 10 enforces the countable part (a mermaid fence, a `TD`/`TB`/`BT` declaration, no `LR`, no
     box-drawing characters) and the render check stays craft.
   Then **demote** deep technical detail (full architecture, exhaustive dev setup, API surface)
   below the visitor-facing top — and demote means **move, verbatim, into `<details>` or a linked
   doc file**, never compress-to-summary (`eval/flourish/score.py` lets a section pass conservation
   once 70% of its body's unique tokens survive, a body under ten unique tokens passing on its
   heading alone; verbatim is the instruction, 70% is only the floor). A 200-line API reference that comes back as a ten-line "module map" wasn't demoted; it
   was destroyed with better manners. **Cut** is reserved for the never-present set (changelog
   dumps, roadmaps, planning notes, aspirational features), and even a cut runs a destination check
   first: content whose only home is this README — no docs site, no linked file, the norm in
   internal repos — gets rehomed or collapsed, never deleted. Deleting the sole copy of true
   reference material is not craft; it is data loss wearing a hero image. Fill *derivable* gaps from
   the code (install from the manifest, usage from the CLI/exported API, a runnable example). Write
   the "why" from code evidence (auto) or `<!-- evergreen: fill in -->` marker it (`--manual`).
   Restructuring is not fabrication — you rearrange claims the code already backs, not invent new
   ones.
   - **Score the face, not just the spine.** Before any craft verdict, enumerate these gold-standard
     face elements as present/absent: (a) centered visual hero (`<h1 align="center">` or logo), (b)
     a one-line epigraph with voice under the title, (c) a badge row, (d) a vivid/problem-first
     opener before the definitional line, (e) a **vertical mermaid "how it works" diagram** (ASCII
     art scores this element *absent* — it is the thing being replaced). Voice and vividness in (b)
     and (d) are your call: `eval/flourish/score.py`'s face gate checks presence only — a centered
     hero, an italic line distinct from the first prose, a badge row, prose before any architecture
     heading, and an earned visual (a non-badge image, a fenced ASCII diagram, or a `<details>`
     block) — and the mermaid block is its separate diagram gate, where ASCII art fails. A doc with
     a correct spine but a dead face is not at the gold standard — it is "accurate but ugly," which
     is exactly flourish's job.
   - **Diff against a shipped exemplar.** Open one concrete gold-standard README (this plugin's own,
     or one from the 28-repo survey) and compare the target's shape and voice to it — not only the
     abstract style doc. The exemplar catches what the checklist misses.

3. **Voice pass — make it sing.** The skeleton is now right; give it a voice against
   `readme-style.md`'s Voice section: a tagline with a point of view distinct from the value prop,
   a hook-first opener when the product has an opinion, personality in the seams, a show-it-working
   beat, and the don't-flatten guard — a source doc that already has voice is sharpened, never
   replaced with the definitional formula. Voice is not fabrication: every line it adds still faces
   step 4, and a rationale the code can't back is markered.

4. **Verify pass — the truth trial, judged by someone else** — run the freshness ladder (winnow
   depth) on the *rewritten* doc. Every factual claim and auto-written "why" must cite the code
   (rungs 1–4); new badges and feature bullets are claims too. Judgment-call verdicts here go
   through the winnow trial **verbatim** — same claim, verdict space, and prongs as
   `/evergreen:winnow`, per the skill's "Put the verdict on trial". A claim the code can't back is
   **cut**; an ungrounded rationale is reduced to a marker. A "why" with no trace in code (pure
   business/regulatory/external intent) is markered, never invented.

   **Run this pass on a different provider than the one that rewrote the doc.** You just wrote every
   badge and bullet on the page; checking them in the same context is self-assessment wearing a
   trial's clothes. The judge CLI defaults to `codex` (so from a Claude session the provider differs
   by construction) and accepts `--provider claude` for Codex sessions; neither the CLI nor the
   scorer's judge gate inspects who authored the draft, so pass the opposite provider explicitly. Hand the judge the *rewritten doc and the repository* — never the craft
   reasoning, never the source doc's ledger. Run
   `python3 "${CLAUDE_PLUGIN_ROOT}/cli/evergreen" judge --repo <repo> --doc <rewritten doc>`:
   it packs the doc and the in-repo files the doc names into one isolated codex call, resolves the
   model from the host's own codex configuration, and prints a verdict per claim (exit 3 when the
   judge is unavailable or abstains). The report carries its summed block verbatim,
   `judge: <provider> ok — docs K, certified N, drift D, unverified U`; a claim it calls drift goes
   back through the truth trial. If codex is unavailable or the call abstains, the line is `judge:
   abstain — <reason>`, the in-session verification stands on its own, and the rewrite is reported
   as not clean. Never let a fallback pass silently as a cross-provider verification.

5. **Emit the rewrite for approval.** Show it; never write silently. With `--all`, one per doc.

6. **About pass — the GitHub sidebar, proposed and never applied.** Run it once per run, only when the
   target is the repository's root README and `origin` is on github.com. Any other host, no remote, or
   no working `gh` skips the pass with one line, `about: skipped — <reason>`. Read the live state first:
   ```sh
   git remote get-url origin   # take <owner/repo> from here; a bare gh call in a fork can pick the parent
   gh repo view <owner/repo> --json nameWithOwner,description,homepageUrl,repositoryTopics
   gh api 'repos/<owner/repo>/deployments?per_page=1' --jq '.[0] | {id, environment, created_at}'
   gh api 'repos/<owner/repo>/deployments/<id>/statuses?per_page=1' --jq '.[0].state'   # if one exists
   ```
   - **Fill what is empty.** Take the description from the verified value proposition (plain text, 350
     characters at most), topics from the stack and platforms the code proves (lowercase letters,
     digits, and hyphens), and a website only from a URL the repository already documents as its own.
     No such URL means no website.
   - **Leave what a person wrote.** A description, website, or topic already set stays, unless the code
     contradicts it; then show the old and new text side by side with the citation.
   - **Hand over one command.** Print `gh repo edit <owner/repo>` with only the flags that change
     something (`--description`, `--homepage`, `--add-topic`), values single-quoted for the shell.
     The owner approves it separately from the diff; approving the rewrite does not approve this.
   - **Report, don't repair.** A latest deployment in `failure` or `error` gets one line with its
     environment and date. Never redeploy, delete a deployment, or publish a release or package; an
     empty Releases or Packages box is not a finding.

## The monstrosity test (before you call it done)

Hold the result against `readme-style.md`. Five floors — **structure, conservation, voice, the
stranger, and the visitor** — and failing any of them means you're not done.

Only conclude "already at gold standard, no changes" after showing the face scorecard (the five
elements from the craft pass, each present/absent) **and** the spine check — both must pass. "Spine
present" alone never justifies changing nothing; a voiceless doc with correct sections still gets
the craft pass.

**Structure floor.** First screenful is hero → badges → value prop → features → quick start (not
architecture); a visual product shows a screenshot or an invisible comment marker (never a visible
"screenshot goes here" box); **"how it works" is a vertical mermaid block — no ASCII art, no `LR`**
(or the goal-10 exemption, declared);
features are bullets, not paragraphs; deep internals sit below the
visitor top; the never-present set (changelog/roadmap/aspirational) is cut, not prettied — and an
inline API reference is *rehomed* (linked docs or `<details>`), never deleted.

**Conservation floor** (the floor this test exists to never skip again). Flourish rearranges the
truth; it does not shrink it. Check mechanically, not by feel: every `##`/`###` section of the
source doc is either (a) present in the result, (b) moved verbatim into a `<details>` block or a
file the result links to, or (c) named in your summary as an explicit cut with its reason. Diff the
heading sets. A result that passes face and spine but fails this is the *third* monstrosity — the
beautiful gutting — and it is a failed flourish even if every surviving line is true.

**Voice floor** (the one flourish keeps skipping). Read the first three lines aloud: do they make you
*feel the problem*, or do they only define the tool? Is there a tagline with a point of view, distinct
from the value prop? Do section intros / FAQ carry personality, or are they generic? If the source had
a voice, is the rewrite at least as evocative — or did you flatten it to the template? A README that
passes structure but reads neutral **fails this floor** — an in-session judgment; the scorer reports
voice and never gates on it. The bar is this repo's own README; if yours is
plainer than that, run the voice pass again.

**Stranger floor** (the expert's blind spot). Read the result as someone who has never seen the
project: list every concept, term, or moving part the doc *leans on before it explains* — the
judge, the trial, the artifact, the split, whatever this repo's load-bearing nouns are. A doc can
be true, structured, and voiced and still silently assume its reader already knows how the thing
works; the other floors cannot catch that, because they only inspect what is on the page. The fix
is cheap where it's real: a one-sentence in-place introduction, or one short "how it works"
section high on the page — never a glossary dump. This floor is a judgment, not a count (which is
why it has no entry in `hard-goals/flourish.md`): the deliverable is the named list, and an empty
list is a claim like any other — it goes through the craft trial with the rest.

**Visitor floor** (the floor that counts, because judgments drift). The other four ask whether the
doc is *right*; this one asks whether a stranger with thirty seconds ever gets to the point. It is
the only floor with numbers, and both derive from `readme-style.md`'s budgets. Run both, print both:

```sh
# 1. words before the quick start — hard goal 7, must be <= 400 (no install heading: exempt)
awk '/^#{2,3} *(Install|Quick ?start|Getting started|Usage)/{exit} {c+=NF} END{print c}' RESULT.md
# 2. open-page words, <details> excluded — hard goal 8, must be <= 2500
python3 -c "import re,sys;t=open('RESULT.md').read();print(len(re.sub(r'<details>.*?</details>','',t,flags=re.S).split()))"
```

Then name, in the report, every **caveat repeated outside `<details>`** — a benchmark limitation, an
unverified-state disclaimer, a not-yet-supported note. Honesty is a placement problem, not a
repetition problem: said once with a link it is retained, said three times it reads as a project
apologizing for itself and the reader retains nothing. Repetition is not extra rigor; it is the same
rigor, spent worse. Collapse each caveat to one home and link the rest.

A doc failing this floor is the *fourth* monstrosity — **the true, conserved, voiced, correctly
ordered document nobody finishes**. Every other floor passes it, which is precisely why it needs
counting. The fix is never deletion: it is goals 1–3's demotion path, `<details>` or a linked file.

**Put "done" on trial — the craft trial.** The five floors are the evidence; the verdict that you've
cleared them is a judgment, and it runs the skill's shared harness, "Put the verdict on trial",
with flourish's craft parameters. A scorecard read once is a checklist; a scorecard that survives
an attack is a verdict — this is what stops the structurally-correct-but-voiceless doc that has
sailed through before.

- **claim / snap:** "this rewrite is at the gold standard — ship it."
- **challenge (must survive):** "no — it's still flat: here's the definitional opener with no hook,
  the missing centered hero, the toneless section intro." A "looks done" that can't beat "it's
  still ugly" does not ship.
- **blind reads:** *defend* it's done / *attack the prose* (voice, hook, tagline, personality in
  the seams) / *attack the structure* (hero, spine, badges, earned visual) / *attack the loss*
  (which section, table, formula, or gotcha from the source doc has no home in the result? name
  one and the verdict flips) / *attack the assumptions* (name one load-bearing concept the doc
  uses before any reader could know it — a first-screen dependency on insider knowledge flips
  the verdict; a deep-detail one is flagged, not fatal).
- **blind-spot:** "did everyone miss that a badge or feature bullet claims something the code
  can't back?" — a hit here routes back to the truth trial (step 4), because a beautiful lie is
  still a lie. A beautiful gutting is too — a loss hit routes back to the conservation floor.
- **attack the patience** — "a stranger with thirty seconds bounces before the install line."
  Answered only by the two visitor-floor counts, printed. Prose cannot beat a number here; if
  either count is over, the verdict flips regardless of how good the writing is.

The craft verdict is fuzzier than the truth one — "survives the attack that it's ugly" is a
discipline against an over-confident "done", not a precision metric. Don't dress it up as one.

The craft trial stays **in-session**, deliberately, where the truth pass (step 4) does not. Taste
is the author's call and has no external arbiter; a factual claim has one, and it is the code.
`eval/flourish/score.py` grades conservation, truth, the face, the visitor counts, and the diagram
mechanically against a frozen fixture, plus the report's claim counts, shown output, verification
line, and judge row when a report is supplied (voice is reported, never gated; the stranger floor
has no gate) — that, not a second provider, is the outside check on this verdict.

Open with a one-line read of what you restructured *and how you sharpened the voice*, the verify
verdict (certified / cut / markered), the conservation ledger (sections kept / demoted / rehomed /
cut-with-reason; goals 1–3 in `skills/evergreen/hard-goals/flourish.md` make that ledger binary,
while the stranger ledger and the caveat list that follow have no goal and stay judgments), the
stranger ledger (concepts a first-time reader must bring — each either introduced in place or named
as assumed-with-reason), the **visitor counts** (words-to-quick-start and open-page words, both
printed from the commands above, with the repeated-caveat list), the repository check command
and its verdict line (hard goal 9), the About pass result (the proposed command, `about: no change`, or
`about: skipped — <reason>`), then the diff.
