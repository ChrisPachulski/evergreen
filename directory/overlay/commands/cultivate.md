---
description: "Cultivate repo hygiene — find what's committed or on disk that shouldn't be: files nothing references, leaked-local files, gitignore gaps, misplaced cross-repo artifacts, the repo's own exposure. Reference-graph first. Proposes untrack/ignore/delete — never auto, never \"clean\", and what the repo can't settle stays unsettled."
---

Run **cultivate** using the **evergreen skill** — the hygiene axis. Hygiene = what's in the repo
that shouldn't be: files nothing references, local-only files leaked into git, gitignore gaps,
cross-repo artifacts in the wrong tree, and the repo's **own exposure** — whether the whole thing is
public when something in it assumes private.

Argument: whatever follows the command. Scope: the whole repo; an optional path narrows it.

**Acceptance bar (non-negotiable).** Before you report, satisfy *every* must in
the cultivate hard goals in the evergreen skill. A run that
fails one — the filesystem isn't inventoried against the index, a `keep` lacks its repository search, you
output "clean", or exposure wasn't checked against reality (the remote and the user's answer) — is **not done**, however thorough it
reads. Those checks are re-runnable by anyone; they are the bar, not your judgment.

## Forbidden shortcuts (take any one and you have NOT run cultivate)

1. **Index-only.** The tracked-file list is often a small fraction of a repo. Inventory the filesystem, not the index.
2. **Search-as-proof.** A filename search (an audit-report name, a local environment file) is a hint, not the test. An empty search
   is not "clean" — your hints didn't match. Real chaff is named whatever the AI named it.
3. **Skipping the reference graph.** "What's committed that nothing points to" is the primary pass,
   not an afterthought.
4. **Certifying without proof — or with assumed proof.** Evidence is **the command you ran and what
   it returned** — never the index in place of the disk, the prose in place of live state, or recall.
   "Looks intentional" is not a verdict; neither is "the README says it's private." Trust a claim
   instead of checking reality (the user's answer, the remote, the filesystem) and you have certified nothing.
   Prove-or-drop runs both ways, and proof is always executed — not read, not recalled, not inferred.

Never output "clean" or "no slop" — output an evidenced inventory plus what you did **not** check.

## Mandatory passes — run all; each leaves its evidence in the output

**A · Filesystem inventory (not the index).**
- count the tracked files (the index);
- count every file on disk outside `.git/`;
- list every untracked file that is not ignored, one by one (scratch, dumps);
- size each top-level directory, hidden ones included, largest first (where the bulk lives).

Separate legitimately-ignored bulk (build output, vendored dependencies, distribution folders — cite *why* dismissed) from
suspicious untracked/ignored content (a stray plans folder, committed data, scratch reports).

**B · Reference graph (the spine).** For every committed file that is not an entry point, check
whether anything reaches it — by path *and* basename: search every tracked file except the file
itself for its basename and list the files that match.
Zero references → orphan candidate. Reference checks miss lazy/dynamic/aliased imports — confirm
against the code before flagging *source*; don't trust the search alone.

**Zero hits is a fact; "unreachable" is a claim, and they are not the same.** When the search comes
back empty but the code can build a reference you cannot resolve — a dynamic import whose name is assembled at
runtime, an entry-point table, a plugin registry keyed by string, a path read from config or an env
var this repository does not contain — the honest verdict is **`unsettled — <what would settle
it>`**. It is reported, never acted on: it does not become a deletion proposal, and it does not
quietly become a `keep` either. A `keep` asserts the file is wanted; `unsettled` asserts only that
this repository cannot answer. Forcing that case into `keep` hides it, and forcing it into `delete`
is how a hygiene tool removes something load-bearing.

**C · Pattern hints (a checklist, not the test).** Scan for private values (local environment files, private key files), build
artifacts, OS cruft, AI-slop names (audit, summary, synthesis and review reports; stray planning and research
folders). A bare summary file is not a hint — book-style documentation generators use it as their
table of contents. Found ≠ done; not-found ≠ clean.

**D · Misplaced.** A real file in the wrong tree (an Apple privacy manifest in a server repo). Right
file, wrong place.

**Scale.** Over about 500 committed files, run the graph on every non-source file repo-wide (assets,
docs, configs, data, scripts) and on source files inside the scope path only; state that split in
coverage. An unscoped run that skipped source files says so — it never implies the whole tree.

**E · Keep list.** If the repository has an evergreen keep file (one glob/pattern per line), declared-legit paths are
suppressed. Its presence is evidence — cite it.

**F · Exposure — the repo's own visibility, against reality.** File-level leaks (C) are half of
exposure; the other half is the whole repo. This edition makes no network calls, so it cannot read the live visibility. List
the repository's remotes to see where its pushes go, then ask the user whether that repository is
public. A repo that is **public** when anything in it (a README line, a LICENSE, a config, a deploy
note) assumes private is an exposure finding, the highest severity there is — already irreversible
the moment it was pushed. Cross-check the user's answer against every documented privacy/visibility
claim; a mismatch is a finding even when no single file is individually wrong. If the user can't
say, flag visibility as unchecked — never pass it silently.

**G · Test coverage, by assertion.** Enumerate the non-trivial code elements — public functions,
types, CLI subcommands, automatic-check scripts — with the command shown
(a search). Classify each as **tested** (cite a test `file:line` whose body asserts on it) or
**gap**. A test that only calls the element and asserts nothing is a gap. The
enumerated count equals the classified count; a gap is reported, never fixed here.

## Prove every verdict — both directions

"Cited" means you **ran the check and can show what it returned** — the index, the prose, and recall
are not "looking". Every verdict points at an executed command's actual output:
- **Keep** — cite the executed search and the reference it found; a zero-hit search keeps a file only
  with the owner-intent you *read* beside it (a local ignore file or README that says "this dir is
  public"). Never a keep without its search, never "seems fine."
- **Surface** — cite zero references **and** the change that orphaned it (the deleted consumer), or
  the leak / misplacement. Read the file and its history before proposing deletion.

## Put the judgment on trial (before any delete, untrack, or block)

The mechanical evidence never stands trial — a zero-reference search, the untracked inventory, the user's
answer on visibility are facts. The **conclusion drawn from them** does: "therefore slop, delete it",
"therefore a leak, untrack it", "therefore exposed". Run every such judgment-call finding through
the skill's shared harness, "Put the verdict on trial", with cultivate's parameters:

- **claim / snap:** "this file is unreferenced slop" / "this is a local-only leak that shouldn't be
  tracked" / "this repo is public while something in it assumes private."
- **challenge (must survive):** "no — here's where it's reached (a dynamic import, a config glob, a
  CI path, a build step), or why it's a legitimate fixture / intentionally public." A "delete this"
  that can't survive its challenge does not emit.
- **three blind reads:** *defend* the file's right to exist / *prove-orphaned* (nothing reaches it,
  shown) / *hardest-dangerous* (the airtight case it's harmful to keep).
- **blind-spot (the money one here):** "did all three miss that this file *is* reached, just not by
  a static search?" — the exact failure that makes a hygiene tool delete something load-bearing.

Few findings per run are judgment calls, so the trial's cost stays bounded; everything mechanical
skips it. The trial lowers false deletes and false blocks — it does **not** earn the right to remove
the escape hatch. The blocking path keeps its human override regardless.

## Second provider

The second-provider judge ships with the full plugin, not this directory edition. Report
`judge: abstain — not in the directory edition`; the run is reported, and it is not clean.

## Fix categories

- **Leaked-local** (env, artifacts, local config) → remove it from the index only, and add it to the ignore file. File stays on
  disk.
- **Orphan / slop** → propose deletion, approval-gated, never auto, recoverable from history. Source
  believed dead is **flagged, not deleted** — dormant components are often kept on purpose.

## Output

1. Inventory numbers (tracked vs on-disk) and what the bulk is.
2. A table — `file · verdict (keep/untrack/delete/flag/unsettled) · evidence (executed command +
   result)`. An `unsettled` row states what would settle it, not a guess at the answer.
3. The judge line and any row it sent back through the trial.
4. **Coverage, stated plainly** — what you checked and what you did NOT. Never imply completeness you
   didn't reach. `unsettled` rows are part of coverage, not omissions from it: a run with three of
   them reviewed the whole tree and could not resolve three files, which is a different and more
   useful report than one that silently kept them.

Nothing runs until the owner approves the batch. Keep internal artifacts (specs, plans, research) in
an ignored planning folder so they never become tracked; in the full plugin, the commit-time guard backstops it.
