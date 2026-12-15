# Release identity reflex

Treat every shipped version as executable documentation. Inspect release identity on package,
binary, app, archive, registry, deployed-docs, or version-bump work even when prose omits it.

Release identity spans package manifests, registry versions, and version-reporting CLI output.
Audit version-bearing badges, version-reporting examples of the shipped command, generated API version labels or headers, and deployed docs version labels as linked release claims.
Interpret each claim's meaning: current source and latest published release may legitimately differ.
Keep independently versioned packages and platforms as independent release streams unless repository policy explicitly couples them.
Without direct registry, store, or deployment evidence, report external release state unverified.
Never publish, upload, push, deploy, or mutate a portal or registry without explicit user authority.

1. **Inventory streams and sources.** Find each stream's checked-in source of truth (the Node package manifest,
   the Python project manifest, the Rust crate manifest, app manifest, or repository-declared equivalent). A lockfile,
   generated project, badge, tag, or release note is not automatically the owner.
2. **Reconcile linked claims.** First identify whether each version-bearing surface promises the
   current source or latest published release, then compare it with the source that owns that
   meaning. Regenerate owned output from its source; do not hand-edit a generated artifact.
3. **Separate local proof from external state.** A checked-in mismatch can prove
   release-identity drift only when the claim and source describe the same meaning. A registry
   version, store build, or deployed docs label is evidence only when directly queried for the same
   stream; otherwise report it unverified.
4. **Apply repository version policy.** Use the stream's declared SemVer/calendar/build policy and
   product evidence, not elapsed commits alone. Put a material milestone judgment on trial.

### Apple app and binary builds

Preserve the Apple-specific two-counter policy:

1. **Find the source of truth.** Prefer the checked-in manifest. For Xcode/XcodeGen this is usually
   the marketing version key plus the project build number key.
   Never edit a generated Xcode project file when a generator manifest owns it.
2. **Keep the two counters distinct.** The marketing version is a SemVer product milestone; the
   project/build version is a monotonically increasing integer for each uploaded binary. Rebuilds
   and ordinary commits do not inherently change either.
   - Another candidate for the same unreleased product version: keep the marketing version and
     increment only the build (build 72 becomes build 73, same version).
   - A declared patch-only release: increment patch and build (the patch number and the build both go up by one).
   - A backward-compatible feature milestone: increment minor, reset patch, and increment build.
   - A breaking or evidenced stable/public milestone: increment major according to repository
     policy; do not equate “uploaded” with “1.0”.
3. **Derive the next build safely.** Take the higher of the local build and the latest published build on every related
   platform, and add one. If App Store Connect/TestFlight cannot be queried, use the local build plus one and
   state `external build state unverified`; never claim the number is upload-safe.
4. **Audit milestone drift.** Compare the current product with the commit where the marketing
   version last changed: elapsed releases, feature/fix scope, architecture, supported platforms,
   and test surface. Do not bump from commit count alone. A material milestone judgment goes
   through the trial harness before calling the version stale.
5. **Keep related targets aligned.** A Universal Purchase app and its extensions use one marketing
   version and, unless the repository explicitly documents otherwise, one build number.
6. **Verify the resolved result.** Regenerate from the source manifest, inspect the build configuration of
   every shippable target, run the repository's release preflight, and scan living docs/release
   notes for stale version claims.

Report proven drift as release-identity drift. Example: a product that stayed at version zero point one while
moving from an initial shell through eight evidenced pre-1.0 milestone waves may warrant
version zero point nine; its next binary after build 71 is build 72 of that version. This is a worked application of the
rules, not a universal eight-waves formula. Reserve version one for the repository's evidenced stable
or public-release gate.
