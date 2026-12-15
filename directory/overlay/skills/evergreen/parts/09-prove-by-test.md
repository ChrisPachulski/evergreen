# Prove by test (default for executable behavioral claims)

Run only a repository-declared test command with a bounded timeout.
Use a disposable scratch location and remove it only through the host's safe cleanup mechanism.
Do not add, print, or forward private values; declare any existing dependency on a private value before execution.
Disable network access when the host can do so safely; otherwise declare the network requirement before execution.
Refuse privileged, destructive, cleanup, deployment, upload, push, publication, and portal-mutation commands.
If the command, isolation, timeout, dependencies, or test setup cannot be trusted, report inconclusive, never drift.
Classifier output is advisory: allowed still requires the runtime safeguards above.

Inspect the repository's own test manifest or documented test command; do not invent a shell
pipeline. Write the smallest scratch test that encodes the *doc's* claim, show it, and do not commit
it. Use the command classifier only as a conservative helper: `refused` means do not run;
`inconclusive` means do not run without a separately established safe path. `allowed` recognizes a
test-driver shape, not available isolation or permission to skip the safeguards.

A trusted pass certifies by test. A trusted test failure caused by application behavior is not yet
drift, because the scratch test may itself misread the doc (CASCADE's second condition):
A failing scratch test proves drift only when an implementation written from the doc alone, without reading the code, passes the identical test in the same scratch boundary.
If that doc-only implementation also fails, the test is suspect and proves nothing: the claim falls back to certified by reading or `unverified`, never dropped; if it cannot be written or run safely, the claim is `behavior-asserted — verify manually`.
Timeout, compilation/setup failure, missing dependencies, unavailable isolation, or an untrusted
test is inconclusive and falls back to `behavior-asserted — verify manually`.
