---
name: evergreen
description: Keeps docs and shipped release identity honest with the code they describe. Proves drift before flagging it; the ride-along reflex is opt-in. Use to check doc drift, write/review docs, or do release, version-bump, archive, TestFlight, App Store, or ship work on marketing versions and build numbers.
---

# Evergreen

Keep docs true to the code *right now* — not "recently edited". Flag only what you can prove
against the code; an uncited flag is not a finding. This is a local semantic skill, backed in CI
by a deterministic trust layer; the model does the truth checking with local tools (read, search,
diff, and scratch tests where appropriate).

**Directory edition.** This edition ships three commands: winnow, flourish, and cultivate. The
mode and seed commands, the ride-along reflex, and the commit guard described below come only with
the full plugin from its GitHub repository; here, treat them as unavailable and run on request.

## How this skill is laid out

The skill's rules live in the parts below. Read every part before acting on a request; together
they are the skill, in this order.

- [Persistence](parts/01-persistence.md)
- [Intensity (the mode command: off, light, or strict; per repo)](parts/02-intensity.md)
- [The freshness ladder](parts/03-freshness-ladder.md)
- [Passive provider and map boundary](parts/04-provider-boundary.md)
- [Release identity reflex](parts/05-release-identity.md)
- [Evidence-backed completion receipts](parts/06-receipts.md)
- [Two depths: flag vs winnow](parts/07-two-depths.md)
- [CI trust contract](parts/08-ci-trust.md)
- [Prove by test (default for executable behavioral claims)](parts/09-prove-by-test.md)
- [Put the verdict on trial (the shared harness)](parts/10-verdict-trial.md)
- [Taxonomy](parts/11-taxonomy.md)
- [Rules](parts/12-rules.md)
- [Fix vs flag](parts/13-fix-vs-flag.md)
- [Output](parts/14-output.md)
- [The family — truth, craft, hygiene, creation](parts/15-family.md)
- [When not to flag](parts/16-when-not-to-flag.md)
