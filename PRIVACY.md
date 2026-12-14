# Privacy — directory edition

This edition of Evergreen is instructions only: a skill and three commands. It has no code, no hooks, no server, and no telemetry, and its maintainer receives nothing from your use of it.

- **What Claude reads.** The commands tell Claude to read, search, and diff your repository with its own tools. What Claude reads is handled under your agreement with Anthropic ([privacy policy](https://www.anthropic.com/legal/privacy)).
- **GitHub.** `/evergreen:cultivate` asks Claude to run your own `gh repo view`, which reads the repository's live visibility from `api.github.com` under your GitHub credentials ([GitHub privacy statement](https://docs.github.com/en/site-policy/privacy-policies/github-general-privacy-statement)).
- **No second provider.** The commands' second-provider judge needs the Python CLI from the full install. This edition does not include it, so the judge step reports `abstain` and nothing is sent to another model provider.
- **Nothing stored.** The edition writes no files of its own. Reports go where you or Claude put them.

Questions or concerns: [open an issue](https://github.com/ChrisPachulski/evergreen/issues).
