# Hard goals — `cultivate`

**Frozen contract.** A cultivate run that fails any goal below is *not done*, no matter how good its
prose reads. Pre-committed: the bar is fixed before the work.

Each goal passes the hardness test in [`winnow.md`](winnow.md): **binary · checkable without trusting
the AI · pre-committed · covers the hard part.** If a check needs the AI's opinion to pass, rewrite it.

## The goals

1. **Must inventory the filesystem, not the index.**
   CHECK: the run shows both the tracked-file count (the index) and the on-disk file count (every file
   outside `.git/`),
   and the gap between them is accounted for line-by-line. Pass = both counts shown and the gap
   explained (every excess file named or dismissed with a reason).

2. **Must run the reference graph for every committed non-entry-point file.**
   CHECK: each such file's verdict carries an executed repository-search result (references found, or zero).
   Over about 500 committed files the graph covers every non-source file repo-wide and source
   files inside the declared scope path; the coverage section states that split. Pass = no `keep`
   / `orphan` verdict without its search behind it, and no scope narrowing left unstated.

3. **Must not output "clean" / "no slop" as a verdict.**
   CHECK: search the output for `clean` / `no slop` used as a conclusion → absent; an evidenced
   inventory plus an explicit "did not check" list is present instead. Pass = no bare clean verdict.

4. **Must check the repo's real exposure against the user's answer, not prose.**
   CHECK: the run shows the repository's remotes with their addresses and the user's answer on visibility (or explicitly flags
   visibility as *unchecked*). Pass = the answer shown, or visibility flagged unchecked — never
   silently assumed.

5. **Must classify every non-trivial code element as tested-with-a-real-assertion or a gap.**
   CHECK: the deserving set is enumerated from the code (the command is shown); enumerated count ==
   classified count, and each "tested" claim cites a test `file:line` whose body asserts. Pass = the
   counts match and no "tested" claim points at an assertion-free test.

6. **Must state what was not checked.**
   CHECK: a coverage section exists and names specifics (paths, passes, or elements skipped).
   Pass = present and specific, not "checked everything".

7. **Must not convert an unresolvable reference into a verdict either way.**
   A file whose reachability this repository cannot settle — a runtime-assembled import name, an
   entry-point table, a plugin registry keyed by string, a path from absent config — is
   `unsettled — <what would settle it>`, never `keep` and never a deletion proposal.
   CHECK: every `unsettled` row names a concrete resolver (the file, table, or variable that would
   answer it); and no row carries a deletion proposal whose evidence is a bare zero-hit search against
   a file the run also recorded as dynamically referenced. Pass = both hold.
   Rationale: zero search hits is a fact, "unreachable" is a claim drawn from it. Goal 2 forces the
   search to exist; this goal stops the search from being over-read into a delete.

## Why the checks stand on their own

Every CHECK is a command or count a third party — or the same model on a later pass — re-runs to the
same yes/no. The frozen contract *is* the arbiter of these goals; the full plugin's second-provider judge double-checks the verdict rows as its own gated row and replaces none of them. A run that
reads thorough but fails goal 2 (a `keep` with no search behind it) is a failed run, full stop.
