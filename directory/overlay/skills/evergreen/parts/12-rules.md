# Rules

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
