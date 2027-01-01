# Privacy — directory edition

This edition of Evergreen is instructions only: a skill and three commands. It has no code, no automatic checks, no server, and no telemetry, and its maintainer receives nothing from your use of it.

- **What Claude reads.** The commands tell Claude to read, search, and diff your repository with its own tools. What Claude reads is handled under your agreement with Anthropic and Anthropic's privacy policy.
- **Network calls.** The three commands ask Claude to make none. For release work, the skill's release identity rules ask Claude to check the latest published build or registry version if your session can query it. `/evergreen:cultivate` asks you whether the repository is public rather than querying GitHub.
- **No second provider.** The commands' second-provider judge needs the Python CLI from the full plugin. This edition does not include it, so the judge step reports `abstain` and nothing is sent to another model provider.
- **Nothing stored.** The edition writes no files of its own. Reports go where you or Claude put them.

Questions or concerns: open an issue in the plugin's GitHub repository.
