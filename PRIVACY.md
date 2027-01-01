# Privacy

Evergreen has no server, no account, and no telemetry. Its maintainer receives nothing from your use of it. The plugin runs on your machine, except where a step below hands data to a service you already use; the optional GitHub Action runs on your workflow's runner.

## What leaves your machine

- **The second-provider judge.** `/evergreen:winnow`, `/evergreen:seed`, `/evergreen:flourish`, `/evergreen:till`, and `/evergreen:cultivate` run `cli/evergreen judge`. It builds a prompt from the document, report, or inventory being checked, plus supporting files. For a document or report, those are the repository files it names, any `--source` files, files mapped to it in `.evergreen-map.json`, for a document with `--follow-calls` and at least one `--source`, up to 8 tracked files that declare functions the document or a `--source` file calls, R package metadata (`DESCRIPTION`, `NAMESPACE`), and a list of up to 500 repository paths (32 KiB) that can include untracked files git does not ignore. For an inventory, they are the source files its rows point to, sent in batches. Packed supporting source is capped at 40 files and 256 KiB per prompt. It hands that prompt, with tools disabled, to your own `codex` CLI (the default) or `claude` CLI. That CLI sends it under your credentials to the provider it is signed in to: OpenAI (`chatgpt.com`, or `api.openai.com` with an API key) for Codex, Anthropic (`api.anthropic.com`, `platform.claude.com`) for Claude Code, or the Bedrock, Vertex, or gateway endpoint you configured.
- **What is withheld, and what is not.** Supporting files that git ignores, and supporting files whose names match common credential patterns (`.env`, `*.pem`, `*.key`, `id_rsa`, and similar), are not packed unless you name one with `--allow-sensitive-path`. The document or report being checked is sent as it is, without redaction; for an inventory, each included row's symbol, kind, path, and line go with its source batch. This is a filename rule, not a secret scanner: a secret inside an ordinary file, or inside the document being checked, goes out with it.
- **GitHub.** `/evergreen:cultivate` runs your own `gh repo view` to read the repository's live visibility from `api.github.com`. `/evergreen:flourish` on a root README whose `origin` is on github.com runs your own `gh` to read the repository's About fields and latest deployment status from the same host; it proposes a `gh repo edit` command and does not run it.
- **The optional GitHub Action.** When you add it to a workflow, it runs on the workflow's runner. A run that reaches provider review sends the pull request's change manifest and the matching documentation excerpts to Anthropic with the API key you supply; a run with no code-with-docs change, or from a fork, stops before that. It writes its report to the job's step summary and, when `post_comment` is on (the default) and the token allows it, to a pull-request comment, shortened if it is longer than 60,000 characters.

How those providers use and keep that data is set by your agreement with them: [Anthropic's privacy policy](https://www.anthropic.com/legal/privacy), [OpenAI's privacy policy](https://openai.com/policies/privacy-policy/), and [GitHub's privacy statement](https://docs.github.com/en/site-policy/privacy-policies/github-general-privacy-statement).

## What stays on your machine

- The judge runs Codex with `--ephemeral` and Claude Code with `--no-session-persistence`, from a temporary directory that is deleted when the call ends.
- The hooks read your prompts (to notice a mode change) and the Bash commands and staged paths in your session (for the commit guard). They make no network calls.
- In the repository you work in, Evergreen writes `.evergreen-mode` when you set a mode and adds an entry for it to `.git/info/exclude`; in `light` or `strict` mode it keeps a change checksum in `evergreen-stop-sig` inside the repository's git directory. To remove them, delete those two files and Evergreen's line in `info/exclude`. `/evergreen:mode off` stops the nudges but leaves both files in place. Reports and inventories go where you or the command put them.

## Contact

Questions or concerns: [open an issue](https://github.com/ChrisPachulski/evergreen/issues).
