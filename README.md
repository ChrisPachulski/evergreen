![Evergreen icon: an open book whose pages become the tiers of an evergreen tree](.claude-plugin/icon.png)

# Evergreen — directory edition

*The docs said yes. The code said no. Only one of them gets to be true.*

Evergreen keeps documentation honest with the code it describes. It flags only drift it can prove, and cites the line of code for every finding. This is the edition listed in Anthropic's plugin directory: the skill and three commands, written as instructions for Claude, with no hooks and no code of its own.

## Commands

| Command | What it does |
|---------|--------------|
| `/evergreen:winnow [base-ref]` | **Truth, deep.** Walks every documented claim that changed since a ref and certifies it true or surfaces it as drift, citing the code. Exempt docs (specs, plans, changelogs) are never gated. |
| `/evergreen:flourish <file>` | **Craft.** Restructures an accurate-but-ugly doc up to a high standard, then proves every claim against the code. Emits a diff; never silently overwrites. |
| `/evergreen:cultivate [path]` | **Hygiene.** Finds what is committed or on disk that shouldn't be: files nothing references, leaked local files, gitignore gaps, the repo's own exposure. Proposes untrack, ignore or delete; never acts on its own. |

The `evergreen` skill also loads when you ask Claude to check docs for drift or to write or review docs.

## What this edition leaves out

The directory accepts hooks and bundled programs only from Verified organizations, so these parts ship only with the full install:

- the opt-in ride-along reflex and `/evergreen:mode`
- the commit-time hygiene guard and release gate
- the second-provider judge; in this edition the commands report `judge: abstain`, so a run never reads as fully clean
- cultivate's live visibility check through `gh`; this edition asks you instead
- `/evergreen:impact`, `/evergreen:till`, `/evergreen:seed`, receipts, and the GitHub Action

Full install, from the source repository:

```
/plugin marketplace add ChrisPachulski/evergreen
/plugin install evergreen@evergreen
```

## Privacy

See [PRIVACY.md](PRIVACY.md). In short: no code, no server, no telemetry. The edition makes no network calls of its own: `/evergreen:cultivate` asks you whether the repository is public instead of querying GitHub.

## License

[MIT](LICENSE). Source: https://github.com/ChrisPachulski/evergreen
