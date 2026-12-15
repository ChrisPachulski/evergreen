# The family — truth, craft, hygiene, creation

The reflex is the *truth* axis. Three on-demand commands, same prove-or-drop creed:

- **The flourish command, given a file — craft.** The sanctioned prose-rewrite exception (explicit request
  only): restructure an accurate-but-ugly doc toward `skills/evergreen/references/readme-style.md`,
  then run the freshness ladder on the rewrite — on a different provider — so nothing ships the
  code can't back. "Why" derived
  from code by default; the manual option markers it; a rationale with no code trace is markered, never
  invented. Flourish is **content-conserving**: it rearranges and rehomes, it never shrinks the
  truth — demote means move verbatim into a collapsed details block or a linked file, every cut is named on a
  ledger with its destination, and sole-copy reference material is never deleted
  (`hard-goals/flourish.md` makes each of those binary).
- **The cultivate command — hygiene.** Repo tidiness: files nothing references, local-only leaks,
  gitignore gaps, misplaced cross-repo artifacts, and the repo's own exposure (public when something
  in it assumes private — checked against the Git host, never the prose). Reference graph first (on disk, not
  the index; an empty search is not "clean"). Every verdict from **executed** evidence — index, prose,
  and recall are not proof. Proposes untrack/ignore/delete, never auto, never "clean"; a file whose
  reachability this repo can't settle is unsettled, naming what would settle it, reported and never
  acted on, because zero search hits is a fact and "unreachable" is a claim drawn from it. A commit-time
  guard check backstops it. The guard inspects the finalized staged index on commit-only calls and
  blocks known leaked-private-value/slop paths, while deletion-only cleanup remains allowed. If one
  tool call both stages and commits, use **separate tool calls**: the check that runs before each
  tool call cannot inspect the index between them, so the compound call is conservatively rejected. The same rule covers every index-writing Git operation (moving or removing tracked files, applying a patch or mailbox, stashing, restoring, checking out, resetting, updating the index, reading a tree, cherry-picking, reverting, merging, rebasing) paired with a commit in one call. Commit modes
  that can source unstaged content (commit-all, include/only, and pathspec forms) are likewise
  rejected; use a separately staged plain commit. The guard's environment off switch bypasses the guard for a
  run — deliberately, on the human's call.
- **The seed command — creation.** The sanctioned doc-creation exception (explicit request
  only), built as a bounded, fail-closed proposer: it proceeds only from a complete surface-shaped
  inventory (`symbol · kind · declaration path:line · rank`, from the full plugin's deterministic
  inventory tool — a path-only ranking is not enough and fails closed), triages the ranking
  until it goes cold, then presents the full worthy list with a recommendation and lets the owner
  choose how many get written (an approval count N given with the invocation pre-authorizes the top N) — each must earn its place with a concrete reader use the
  declaration/signature alone can't recover, and no doc exceeds 60 lines. Every sentence is
  ledgered to a code `file:line` or carries a seed-gap marker for its author to fill, and the whole output
  is winnowed at birth by a different provider (all four rungs, winnow's trial verbatim) before it
  is proposed. Purely
  additive: never rewrites existing prose (flourish's lane), never auto-commits; the uninspected
  tail is `deferred`, never silently dropped (`hard-goals/seed.md` makes each of those binary).

One creed, one trial: each command runs its judgment-call verdicts through "Put the verdict on
trial" above — winnow's drift flags, flourish's "done", cultivate's delete/block, seed's "worth a
doc". Truth, craft, and creation only flag or propose; hygiene alone may block a commit (a leaked
private value or slop dump is irreversible once pushed), always with an escape hatch. The human keeps the
final call.
