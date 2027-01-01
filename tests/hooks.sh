#!/usr/bin/env bash
# One self-contained check for evergreen's hooks (the only deterministic part of the skill).
# No framework. Run: bash tests/hooks.sh
set -u

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
HOOKS="$ROOT/hooks"
export CLAUDE_PLUGIN_ROOT="$ROOT"
# Match CI: no global or system git config, so a machine-wide core.hooksPath (a secret-scanning
# pre-commit, say) cannot refuse the fixture commits this suite makes on purpose.
export GIT_CONFIG_GLOBAL=/dev/null GIT_CONFIG_NOSYSTEM=1

fails=0
ok(){ printf 'ok   - %s\n' "$1"; }
no(){ printf 'FAIL - %s\n' "$1"; fails=$((fails+1)); }
has(){ printf '%s' "$1" | grep -q "$2" && ok "$3" || no "$3"; }
hasnt(){ printf '%s' "$1" | grep -q "$2" && no "$3" || ok "$3"; }
empty(){ [ -z "$1" ] && ok "$2" || no "$2 (got: $1)"; }
eq(){ [ "$1" = "$2" ] && ok "$3" || no "$3 (got '$1' want '$2')"; }

TMP="$(mktemp -d)"
trap 'rm -rf "$TMP"' EXIT
git -C "$TMP" init -q
git -C "$TMP" config user.email t@t.t; git -C "$TMP" config user.name t
printf '# doc\n' > "$TMP/README.md"
printf 'x\n' > "$TMP/app.py"
printf '.evergreen-mode\n' > "$TMP/.gitignore"
git -C "$TMP" add -A; git -C "$TMP" commit -qm init >/dev/null
export CLAUDE_PROJECT_DIR="$TMP"

# --- activate (SessionStart injection, mode-filtered) ---
rm -f "$TMP/.evergreen-mode"
empty "$(bash "$HOOKS/evergreen-activate.sh")" "activate: no mode file -> off, injects nothing"
printf 'light' > "$TMP/.evergreen-mode"
out="$(bash "$HOOKS/evergreen-activate.sh")"
has "$out" "EVERGREEN REFLEX ACTIVE" "activate: opted-in light injects the ruleset"
has "$out" "rungs 1-3" "activate: light preamble present"
hasnt "$out" "all four rungs" "activate: light defers full rung-4 (negative assertion)"
hasnt "$out" "name: evergreen" "activate: YAML frontmatter stripped from injection"
has "$out" "session digest" "activate: injects the digest, not the full skill"
hasnt "$out" "## Taxonomy" "activate: full SKILL body not injected (negative assertion)"
# Losing the digest silently spends about two and a half times the session tokens it budgeted.
NO_DIGEST="$TMP/no-digest"
mkdir -p "$NO_DIGEST/skills/evergreen"
cp "$ROOT/skills/evergreen/SKILL.md" "$NO_DIGEST/skills/evergreen/SKILL.md"
fallback_out="$(CLAUDE_PLUGIN_ROOT="$NO_DIGEST" bash "$HOOKS/evergreen-activate.sh")"
has "$fallback_out" "digest missing, injecting full skill" "activate: a missing digest is announced"
has "$fallback_out" "## Taxonomy" "activate: the missing-digest fallback injects the full skill"
rm -rf "$NO_DIGEST"
# Digest must not drift from the skill it condenses — every load-bearing token in both.
for tok in "Prove it or drop it" "Vanished path" "Dead contract" "left alone:" \
           "docs still match" "Age is not drift" "behavior-asserted"; do
  if grep -q "$tok" "$ROOT/skills/evergreen/DIGEST.md" && grep -q "$tok" "$ROOT/skills/evergreen/SKILL.md"; then
    ok "digest/skill agree on: $tok"
  else
    no "digest/skill agree on: $tok"
  fi
done

if ROOT="$ROOT" python3 - <<'PY'
import os
from pathlib import Path
import re

root = Path(os.environ["ROOT"])
digest = re.findall(r"\b[\w'-]+\b", (root / "skills/evergreen/DIGEST.md").read_text())
skill = re.findall(r"\b[\w'-]+\b", (root / "skills/evergreen/SKILL.md").read_text())
ratio = len(digest) / len(skill)
readme = (root / "README.md").read_text()
assert 0.35 <= ratio <= 0.45, ratio
assert "compact digest—currently about two-fifths of the full skill by words" in readme
assert "~40-line" not in readme
PY
then
  ok "README describes the measured digest/skill relationship without a line-count claim"
else
  no "README describes the measured digest/skill relationship without a line-count claim"
fi

# Passive providers and source maps may expand review scope, never decide the review.
for tok in \
  "Provider evidence and source maps nominate candidates, never findings or verdicts." \
  "Re-read every candidate against current code before deciding drift."; do
  if grep -Fq "$tok" "$ROOT/README.md" \
     && grep -Fq "$tok" "$ROOT/docs/DESIGN.md" \
     && grep -Fq "$tok" "$ROOT/skills/evergreen/SKILL.md" \
     && grep -Fq "$tok" "$ROOT/skills/evergreen/DIGEST.md"; then
    ok "provider candidate boundary agrees across product/Claude: $tok"
  else
    no "provider candidate boundary agrees across product/Claude: $tok"
  fi
done

for file in "$ROOT/README.md" "$ROOT/docs/DESIGN.md" "$ROOT/skills/evergreen/SKILL.md"; do
  grep -Fq "Drift-shaped" "$file" \
    && ok "Drift-shaped interoperability documented in ${file#"$ROOT/"}" \
    || no "Drift-shaped interoperability documented in ${file#"$ROOT/"}"
done

# Codex reads AGENTS.md on every response. Since 2026-09-05 it is a router under the 800-word cap,
# not a fifth copy of the policy text: it names DIGEST.md as the binding text for the four shared
# contracts and carries no copy of the receipt block, because a second copy in another document is
# drift. The four remaining surfaces above still carry the contracts sentence for sentence.
for tok in "skills/evergreen/DIGEST.md" "receipt policy" "release identity" "safe prove by test" "provider"; do
  grep -Fqi "$tok" "$ROOT/AGENTS.md" \
    && ok "AGENTS.md routes Codex to DIGEST.md: $tok" \
    || no "AGENTS.md routes Codex to DIGEST.md: $tok"
done
grep -Fq "evergreen-receipt-policy:start" "$ROOT/AGENTS.md" \
  && no "AGENTS.md carries no second copy of the receipt block" \
  || ok "AGENTS.md carries no second copy of the receipt block"
[ "$(wc -w < "$ROOT/AGENTS.md" | tr -d ' ')" -le 800 ] \
  && ok "AGENTS.md stays under the 800-word cap" \
  || no "AGENTS.md stays under the 800-word cap"

if ROOT="$ROOT" python3 - <<'PY'
import json
import os
from pathlib import Path
import sys

root = Path(os.environ["ROOT"])
sys.path.insert(0, str(root))
from evergreen.evidence import load_evidence

path = root / "examples/provider-evidence.json"
records = json.loads(path.read_text())
assert len(records) == 2
assert {record["type"] for record in records} == {
    "constant-value-changed", "return-contract-changed",
}
assert all(record["confidence"] == "deterministic" for record in records)
assert all(not ({"finding", "verdict", "drift", "status"} & set(record)) for record in records)
assert next(record for record in records if record["type"] == "return-contract-changed")["line"] == 11
loaded, warnings = load_evidence(path, root)
assert len(loaded) == 2 and warnings == []

fixture = (root / "examples/provider-boundary.md").read_text()
assert "Expected: finding" in fixture
assert "Expected: no finding" in fixture
assert "per-project timeout override remains true" in fixture
PY
then
  ok "provider evidence and semantic false-positive fixtures"
else
  no "provider evidence and semantic false-positive fixtures"
fi

# The shipped docs and both host instruction surfaces must describe one CI trust contract.
for tok in "deterministic trust layer" "complete with findings" "complete with unverified" \
           "fail_on_inconclusive" "untrusted data" "separate tool calls" \
           "Claim counts are derived by the trust layer from one verdict per supplied claim id, never reported by the model."; do
  if grep -Fq "$tok" "$ROOT/README.md" \
     && grep -Fq "$tok" "$ROOT/docs/DESIGN.md" \
     && grep -Fq "$tok" "$ROOT/skills/evergreen/SKILL.md" \
     && grep -Fq "$tok" "$ROOT/skills/evergreen/DIGEST.md"; then
    ok "trust semantics agree across product/Claude: $tok"
  else
    no "trust semantics agree across product/Claude: $tok"
  fi
done

grep -Fq "Under the default fail-closed policy, a green check means" "$ROOT/README.md" \
  && ok "README qualifies green-check meaning by the default fail-closed policy" \
  || no "README qualifies green-check meaning by the default fail-closed policy"

# Release identity must reach both Claude's injected digest/full skill and Codex's AGENTS rules.
for tok in "MARKETING_VERSION" "CURRENT_PROJECT_VERSION" "release_identity_drift" \
           "external build state unverified" "0.9.0 (72)" "0.9.1 (73)" \
           "upload-safe" "Universal Purchase" "upload, push"; do
  if grep -q "$tok" "$ROOT/skills/evergreen/SKILL.md" \
     && grep -q "$tok" "$ROOT/skills/evergreen/DIGEST.md"; then
    ok "release identity agrees across Claude: $tok"
  else
    no "release identity agrees across Claude: $tok"
  fi
done

# Package, registry, CLI, and deployed-doc release claims share one cross-host contract.
for tok in \
  "Release identity spans package manifests, registry versions, and version-reporting CLI output." \
  "Audit version-bearing badges, version-reporting installed-command examples, generated API version labels or headers, and deployed docs version labels as linked release claims." \
  "Interpret each claim's meaning: current source and latest published release may legitimately differ." \
  "Keep independently versioned packages and platforms as independent release streams unless repository policy explicitly couples them." \
  "Without direct registry, store, or deployment evidence, report external release state unverified." \
  "Never publish, upload, push, deploy, or mutate a portal or registry without explicit user authority."; do
  if grep -Fq "$tok" "$ROOT/README.md" \
     && grep -Fq "$tok" "$ROOT/docs/DESIGN.md" \
     && grep -Fq "$tok" "$ROOT/skills/evergreen/SKILL.md" \
     && grep -Fq "$tok" "$ROOT/skills/evergreen/DIGEST.md"; then
    ok "general release identity agrees across product/Claude: $tok"
  else
    no "general release identity agrees across product/Claude: $tok"
  fi
done

# Intensity and finding provenance must read the same on every surface an agent loads.
# Added 2026-08-08: the rung field and the mode header shipped while AGENTS.md and
# DESIGN.md still described the old contract. Prose parity was enforced for release identity and
# the receipt policy but not for these, so the drift was invisible to CI.
for tok in \
  "path · contract · snippet · prose" \
  "light must never emit a \`prose\` finding"; do
  if grep -Fq "$tok" "$ROOT/README.md" \
     && grep -Fq "$tok" "$ROOT/docs/DESIGN.md" \
     && grep -Fq "$tok" "$ROOT/skills/evergreen/SKILL.md" \
     && grep -Fq "$tok" "$ROOT/skills/evergreen/DIGEST.md"; then
    ok "intensity and rung provenance agree across product/Claude: $tok"
  else
    no "intensity and rung provenance agree across product/Claude: $tok"
  fi
done

# Completion and status claims must use one evidence contract on every host surface.
if python3 - "$ROOT" <<'PY'
from pathlib import Path
import sys

root = Path(sys.argv[1])
paths = (
    root / "README.md",
    root / "docs/DESIGN.md",
    root / "skills/evergreen/SKILL.md",
    root / "skills/evergreen/DIGEST.md",
)
start = "<!-- evergreen-receipt-policy:start -->"
end = "<!-- evergreen-receipt-policy:end -->"
blocks = []
for path in paths:
    text = path.read_text()
    assert text.count(start) == 1, path
    assert text.count(end) == 1, path
    block = text.split(start, 1)[1].split(end, 1)[0].strip()
    blocks.append(block)
    for line in (line for line in block.splitlines() if line):
        assert text.count(line) == 1, (path, line)
assert all(block == blocks[0] for block in blocks[1:])
PY
then
  ok "completion receipt policy block is exact, ordered, and singular"
else
  no "completion receipt policy block is exact, ordered, and singular"
fi

for tok in \
  "Before an external mutation, lock the target repository root, origin, branch, pre-mutation HEAD, and intended operation." \
  "A continuation such as “ship” remains bound to that target." \
  "Before reporting pushed, merged, clean, complete, released, lost, erased, or not run, obtain fresh evidence." \
  "Never reverse an earlier project, mutation, benchmark, or release-status claim without new evidence." \
  "State the prior claim and the evidence that changes it." \
  "Treat pushed to a source branch, tagged, GitHub Release published, marketplace published, and deployed as separate states." \
  "Evergreen receipt is a local snapshot only." \
  "An ahead count of zero does not prove the remote branch contains HEAD." \
  "Reporting pushed or merged requires authoritative remote evidence bound to the exact commit SHA." \
  "Absence of a receipt, artifact, or log does not prove that work was not run, lost, or erased; without an authoritative ledger, report the state as unverified." \
  "A benchmark claim names the evaluated release, resolver/judge, provider, languages, provenance commit, and every applicable evidence state." \
  "Benchmark executed, reverified, published, and planned are independent states; report each applicable state and never infer one from another." \
  "Empty cleanup output means nothing was removed." \
  "Stage and commit in separate tool calls." \
  "When a user challenges remembered status, inspect the fresh receipt or authoritative artifact before agreeing or defending." \
  "A combined staging-and-commit call cannot prove the finalized index passed the guard." \
  "Receipt collection is supported on macOS and Linux; unsupported hosts fail before POSIX operations." \
  "Repositories with external clean/process filters, tracked submodules, split indexes, or assume-unchanged/skip-worktree index flags are refused rather than certified." \
  "A benchmark manifest is accepted only when its exact bytes match the captured HEAD."; do
  if grep -Fq "$tok" "$ROOT/README.md" \
     && grep -Fq "$tok" "$ROOT/docs/DESIGN.md" \
     && grep -Fq "$tok" "$ROOT/skills/evergreen/SKILL.md" \
     && grep -Fq "$tok" "$ROOT/skills/evergreen/DIGEST.md"; then
    ok "completion receipt policy agrees across product/Claude: $tok"
  else
    no "completion receipt policy agrees across product/Claude: $tok"
  fi
done

if ROOT="$ROOT" python3 - <<'PY'
import os
import json
import re
from pathlib import Path

root = Path(os.environ["ROOT"])
fixture = (root / "examples/package-release-identity.md").read_text()

def fenced(heading, language):
    marker = f"### {heading}\n"
    assert marker in fixture, f"missing section {heading}"
    section = fixture.split(marker, 1)[1].split("\n### ", 1)[0]
    match = re.search(rf"```{language}\n(.*?)\n```", section, re.DOTALL)
    assert match, f"missing {language} example for {heading}"
    return match.group(1).strip()

manifest_version = json.loads(fenced("`package.json` — current source", "json"))["version"]
cli_source = fenced("CLI version source — current source", "javascript")
cli_output = fenced("CLI version output — current source", "text")
assert "package.json" in cli_source and cli_output == manifest_version == "1.4.0"

def only_version(text):
    versions = re.findall(r"\b\d+\.\d+\.\d+\b", text)
    assert len(versions) == 1, versions
    return versions[0]

published_claims = {
    "registry badge": fenced("Registry badge — latest published release", "markdown"),
    "installed command": fenced("Installed-command example — latest published release", "console"),
    "deployed docs": fenced("Deployed docs label — latest published release", "text"),
}
assert {only_version(value) for value in published_claims.values()} == {"1.3.2"}
api_header = fenced("Generated API header — current source", "html")
assert only_version(api_header) == "1.3.2" != manifest_version

assert "registry badge may be correct while `1.4.0` remains unreleased" in fixture
assert "Expected: release_identity_drift — the generated API header" in fixture
assert "Expected: external release state unverified" in fixture
assert "independent release stream" in fixture
PY
then
  ok "package release example parses ownership-aware version claims and compares them"
else
  no "package release example parses ownership-aware version claims and compares them"
fi

# Final product docs and release identity must agree across every shipped host surface.
for tok in \
  "Evidence providers and source maps are passive candidate inputs; Evergreen never executes provider commands or accepts their verdicts." \
  "Executable proof is local and explicit; CI never executes pull-request code, and unsafe or unavailable isolation is inconclusive." \
  "Current five-language benchmark metrics are published only from one compatible run that clears every declared coverage gate." \
  "Evergreen is not a hosted index, AST engine, dashboard, or automatic truth-path prose rewriter."; do
  if grep -Fq "$tok" "$ROOT/README.md" && grep -Fq "$tok" "$ROOT/docs/DESIGN.md"; then
    ok "final product boundary agrees across README/design: $tok"
  else
    no "final product boundary agrees across README/design: $tok"
  fi
done

for tok in \
  "./cli/evergreen impact --repo ." \
  "./cli/evergreen receipt --repo ."; do
  grep -Fq "$tok" "$ROOT/README.md" \
    && ok "README documents shipped local/host command: $tok" \
    || no "README documents shipped local/host command: $tok"
done

if ROOT="$ROOT" python3 - <<'PY'
import json
import os
from pathlib import Path
import subprocess
import sys

root = Path(os.environ["ROOT"])
completed = subprocess.run(
    [sys.executable, str(root / "cli/evergreen"), "receipt", "--json", "--repo", str(root)],
    check=True, capture_output=True, text=True,
)
payload = json.loads(completed.stdout)
assert {"repository", "release", "benchmark"} <= payload.keys()
assert payload["release"]["external_state"] == "unverified"
PY
then
  ok "receipt JSON reports repository, release, benchmark, and unverified external state"
else
  no "receipt JSON reports repository, release, benchmark, and unverified external state"
fi

if ROOT="$ROOT" python3 - <<'PY'
import json
import os
from pathlib import Path
import subprocess
import sys

root = Path(os.environ["ROOT"])
completed = subprocess.run(
    [sys.executable, str(root / "cli/evergreen"), "receipt", "--json", "--repo", str(root),
     "--benchmark-manifest", "eval/bench/public/0.4.0/manifest.json"],
    check=True, capture_output=True, text=True,
)
benchmark = json.loads(completed.stdout)["benchmark"]
assert benchmark["artifact_count"] == 5
assert benchmark["evidence_state"] == "declared_publication"
PY
then
  ok "receipt accepts the published 0.4.0 benchmark manifest"
else
  no "receipt accepts the published 0.4.0 benchmark manifest"
fi

if ROOT="$ROOT" python3 - <<'PY'
import json
import os
from pathlib import Path

root = Path(os.environ["ROOT"])
claude = json.loads((root / ".claude-plugin/plugin.json").read_text())
codex = json.loads((root / ".codex-plugin/plugin.json").read_text())
marketplace = json.loads((root / ".claude-plugin/marketplace.json").read_text())
entry = next(item for item in marketplace["plugins"] if item["name"] == "evergreen")

assert {claude["version"], codex["version"], entry["version"]} == {"0.10.0"}
assert all("build" not in item and "build_number" not in item for item in (claude, codex, entry))
assert "0.10.0" in marketplace["description"]
for description in (
    claude["description"], codex["description"], marketplace["description"], entry["description"],
):
    lowered = description.lower()
    assert "impact" in lowered and "judge" in lowered and "release identity" in lowered
PY
then
  ok "release 0.10.0 agrees across Claude/Codex/marketplace without a build counter"
else
  no "release 0.10.0 agrees across Claude/Codex/marketplace without a build counter"
fi

# Execute both passive-input examples and both semantic branches they nominate.
if ROOT="$ROOT" python3 - <<'PY'
import json
import os
from pathlib import Path
import runpy
import subprocess
import sys
import tempfile

root = Path(os.environ["ROOT"])
command = root / "cli/evergreen"

provided = subprocess.run(
    [sys.executable, str(command), "impact", "--json", "--repo", str(root),
     "--evidence", str(root / "examples/provider-evidence.json"),
     "eval/fixture/config.py"],
    check=True, capture_output=True, text=True,
)
provider_payload = json.loads(provided.stdout)
assert provider_payload["warnings"] == []
# The live tree may add later docs that name fixture symbols, at any rank (eval/fixture-r
# mirrors the Python fixture's symbol names and ranks alongside it); pin the relative order
# of the known set, never absolute positions.
expected_order = [
    "eval/fixture/docs/usage.md",
    "eval/fixture/README.md",
    "eval/seed/README.md",
    "examples/provider-boundary.md", "README.md",
    "eval/fixture/config.py",
]
ranked = [item["path"] for item in provider_payload["candidates"]]
assert [path for path in ranked if path in expected_order] == expected_order
config_candidate = provider_payload["candidates"][ranked.index("eval/fixture/config.py")]
assert len(config_candidate["reasons"]) == 3
assert any("changed path" in reason for reason in config_candidate["reasons"])

with tempfile.TemporaryDirectory() as temporary:
    repo = Path(temporary)
    subprocess.run(["git", "init", "-q", str(repo)], check=True)
    (repo / "src/public-api").mkdir(parents=True)
    (repo / "docs").mkdir()
    (repo / "src/public-api/client.py").write_text("value = 1\n")
    (repo / "docs/api.md").write_text("# API\n")
    (repo / "README.md").write_text("# Example\n")
    (repo / ".evergreen-map.json").write_text(
        (root / "examples/evergreen-map.json").read_text()
    )
    identity = dict(
        os.environ,
        GIT_AUTHOR_NAME="hooks", GIT_AUTHOR_EMAIL="hooks@test",
        GIT_COMMITTER_NAME="hooks", GIT_COMMITTER_EMAIL="hooks@test",
    )
    subprocess.run(["git", "-C", str(repo), "add", "-A"], check=True, env=identity)
    subprocess.run(
        ["git", "-C", str(repo), "commit", "-q", "-m", "seed"], check=True, env=identity
    )
    mapped = subprocess.run(
        [sys.executable, str(command), "impact", "--json", "--repo", str(repo),
         "src/public-api/client.py"],
        check=True, capture_output=True, text=True,
    )
    map_payload = json.loads(mapped.stdout)
    assert map_payload["warnings"] == []
    assert [item["path"] for item in map_payload["candidates"][:2]] == [
        "docs/api.md", "README.md",
    ]

load_config = runpy.run_path(str(root / "eval/fixture/config.py"))["load_config"]
with tempfile.TemporaryDirectory() as temporary:
    missing = Path(temporary) / "missing.json"
    missing.write_text("{}")
    try:
        load_config(missing)
    except KeyError:
        pass
    else:
        raise AssertionError("missing project must raise KeyError")

    override = Path(temporary) / "override.json"
    override.write_text(json.dumps({"project": "demo", "timeout": 45}))
    assert load_config(override)["timeout"] == 45
PY
then
  ok "provider evidence, source map, mismatch, and false-positive branches execute directly"
else
  no "provider evidence, source map, mismatch, and false-positive branches execute directly"
fi

printf 'strict' > "$TMP/.evergreen-mode"
out="$(bash "$HOOKS/evergreen-activate.sh")"
has "$out" "all four rungs" "activate: strict includes the full semantic pass"
printf 'off' > "$TMP/.evergreen-mode"
out="$(bash "$HOOKS/evergreen-activate.sh")"
empty "$out" "activate: off injects nothing operative"

# --- mode tracker (sole writer; grammar + precedence) ---
rm -f "$TMP/.evergreen-mode"
printf '{"prompt":"/evergreen strict"}' | bash "$HOOKS/evergreen-mode-tracker.sh" >/dev/null
eq "$(cat "$TMP/.evergreen-mode")" "strict" "tracker: /evergreen strict -> strict"
printf '{"prompt":"please set evergreen to light"}' | bash "$HOOKS/evergreen-mode-tracker.sh" >/dev/null
eq "$(cat "$TMP/.evergreen-mode")" "light" "tracker: set evergreen to light -> light"
printf '{"prompt":"stop evergreen"}' | bash "$HOOKS/evergreen-mode-tracker.sh" >/dev/null
eq "$(cat "$TMP/.evergreen-mode")" "off" "tracker: stop evergreen -> off"
printf '{"prompt":"just a normal message"}' | bash "$HOOKS/evergreen-mode-tracker.sh" >/dev/null
eq "$(cat "$TMP/.evergreen-mode")" "off" "tracker: unrelated prompt leaves mode untouched"
rm -f "$TMP/.evergreen-mode"
printf '{"prompt":"is that the normal mode for this feature?"}' | bash "$HOOKS/evergreen-mode-tracker.sh" >/dev/null
[ ! -f "$TMP/.evergreen-mode" ] && ok "tracker: bare 'normal mode' does not flip state" || no "tracker: bare 'normal mode' wrote $(cat "$TMP/.evergreen-mode")"
printf '{"prompt":"do not stop evergreen"}' | bash "$HOOKS/evergreen-mode-tracker.sh" >/dev/null
[ ! -f "$TMP/.evergreen-mode" ] && ok "tracker: negated request does not flip state" || no "tracker: negation wrote $(cat "$TMP/.evergreen-mode")"
printf '{"prompt":"hi","context":"set evergreen to strict"}' | bash "$HOOKS/evergreen-mode-tracker.sh" >/dev/null
[ ! -f "$TMP/.evergreen-mode" ] && ok "tracker: non-prompt JSON field does not flip state" || no "tracker: non-prompt field wrote $(cat "$TMP/.evergreen-mode")"
printf '{"prompt":"The evergreen strict mode is documented in the README"}' | bash "$HOOKS/evergreen-mode-tracker.sh" >/dev/null
[ ! -f "$TMP/.evergreen-mode" ] && ok "tracker: prose mentioning 'evergreen strict' does not flip state" || no "tracker: prose mention wrote $(cat "$TMP/.evergreen-mode")"
printf '{"prompt":"I read a post comparing evergreen: light docs approaches"}' | bash "$HOOKS/evergreen-mode-tracker.sh" >/dev/null
[ ! -f "$TMP/.evergreen-mode" ] && ok "tracker: prose mentioning 'evergreen: light' does not flip state" || no "tracker: prose mention wrote $(cat "$TMP/.evergreen-mode")"
printf '{"prompt":"@evergreen: off"}' | bash "$HOOKS/evergreen-mode-tracker.sh" >/dev/null
eq "$(cat "$TMP/.evergreen-mode" 2>/dev/null)" "off" "tracker: sigiled @evergreen: off -> off"
rm -f "$TMP/.evergreen-mode"

# A sigil form must begin a line and an imperative form must open the prompt. A background
# notification echoing a command, and the skill body naming the forms it documents, both carry
# them mid-sentence; both rewrote this file before the rules existed.
prompt_payload(){ python3 -c 'import json, sys; print(json.dumps({"prompt": sys.argv[1]}))' "$1"; }
track(){ printf '%s' "$(prompt_payload "$1")" | bash "$HOOKS/evergreen-mode-tracker.sh"; }
skill_prose="$(python3 -c 'print("Off with \"stop evergreen\" or /evergreen off. " * 12, end="")')"
track "/evergreen strict
$skill_prose" >/dev/null
eq "$(cat "$TMP/.evergreen-mode" 2>/dev/null)" "strict" \
  "tracker: the expanded command body obeys its own sigil, not the off phrases it documents"
rm -f "$TMP/.evergreen-mode"
track "$(python3 -c 'print("x"*200 + "/evergreen strict" + "y"*183, end="")')" >/dev/null
[ ! -f "$TMP/.evergreen-mode" ] && ok "tracker: a sigil quoted at character 200 does not flip state" \
  || no "tracker: a quoted sigil wrote $(cat "$TMP/.evergreen-mode")"
track "$(cat "$ROOT/skills/evergreen/SKILL.md")" >/dev/null
[ ! -f "$TMP/.evergreen-mode" ] && ok "tracker: the whole skill body as a prompt does not flip state" \
  || no "tracker: the skill body wrote $(cat "$TMP/.evergreen-mode")"
track "here is the notification that just arrived in the channel, quoted in full: please run /evergreen strict on that repo" >/dev/null
[ ! -f "$TMP/.evergreen-mode" ] && ok "tracker: a sigil quoted mid-line past the window does not flip state" \
  || no "tracker: a mid-line sigil wrote $(cat "$TMP/.evergreen-mode")"
# A background agent's report that quotes the docs puts a sigil at the start of a later line;
# that is quotation too, and only the first non-blank line may carry a sigil past the window.
track "Background agent finished. Its report quoted the docs verbatim, which say:

/evergreen strict adds the full rung-4 read" >/dev/null
[ ! -f "$TMP/.evergreen-mode" ] && ok "tracker: a sigil beginning a later quoted line does not flip state" \
  || no "tracker: a later-line sigil wrote $(cat "$TMP/.evergreen-mode")"
# Blank lines before an expanded command body's sigil can push it past the window, so the first
# non-blank line counts wherever it falls.
track "


$(python3 -c 'print(" " * 70, end="")')
/evergreen strict" >/dev/null
eq "$(cat "$TMP/.evergreen-mode" 2>/dev/null)" "strict" \
  "tracker: a sigil on the first non-blank line writes past the window"
rm -f "$TMP/.evergreen-mode"
track "here is the command you asked for:
/evergreen strict" >/dev/null
eq "$(cat "$TMP/.evergreen-mode" 2>/dev/null)" "strict" \
  "tracker: a sigil on the second line inside the window still writes"
rm -f "$TMP/.evergreen-mode"
# The shipped slash command carries its own name, raw or expanded, so both must be recognized.
track "/evergreen:mode strict" >/dev/null
eq "$(cat "$TMP/.evergreen-mode" 2>/dev/null)" "strict" "tracker: the raw /evergreen:mode form writes"
rm -f "$TMP/.evergreen-mode"
mode_body="$(sed -n '/^---$/,/^---$/!p' "$ROOT/commands/mode.md")"
track "${mode_body/\$ARGUMENTS/strict}" >/dev/null
eq "$(cat "$TMP/.evergreen-mode" 2>/dev/null)" "strict" \
  "tracker: the expanded /evergreen:mode body writes the intensity it carries"
rm -f "$TMP/.evergreen-mode"
track "${mode_body/\$ARGUMENTS/}" >/dev/null
[ ! -f "$TMP/.evergreen-mode" ] && ok "tracker: the same body with no argument reports without writing" \
  || no "tracker: the no-argument body wrote $(cat "$TMP/.evergreen-mode")"
track "/evergreen:winnow off" >/dev/null
[ ! -f "$TMP/.evergreen-mode" ] && ok "tracker: another command's name is not the mode sigil" \
  || no "tracker: /evergreen:winnow wrote $(cat "$TMP/.evergreen-mode")"
# A negative word after the form is the reason for the request, not a negation of it.
for case_row in \
  "stop evergreen, I don't need it right now|off" \
  "/evergreen off - I don't want the nudges|off" \
  "/evergreen strict, and never skip prose|strict"; do
  rm -f "$TMP/.evergreen-mode"
  track "${case_row%|*}" >/dev/null
  eq "$(cat "$TMP/.evergreen-mode" 2>/dev/null)" "${case_row##*|}" \
    "tracker: a reason after the command does not negate it: ${case_row%|*}"
done
rm -f "$TMP/.evergreen-mode"
# Each form ends at a word boundary, and the window's edge must not make one: the last row's window
# closes on the final letter of the off phrase, inside a longer word.
for prompt in \
  "please do not run /evergreen strict here" \
  "please stop evergreening the docs" \
  "set evergreen to lighter wording" \
  "one more thing about the docs in my repo, stop evergreening them"; do
  track "$prompt" >/dev/null
  [ ! -f "$TMP/.evergreen-mode" ] && ok "tracker: does not flip state: $prompt" \
    || no "tracker: wrote $(cat "$TMP/.evergreen-mode") for: $prompt"
  rm -f "$TMP/.evergreen-mode"
done

# The flag is per-repo state, not content: consumer repositories must never see it as untracked.
exclude_file="$TMP/.git/info/exclude"
: > "$exclude_file"
track "/evergreen light" >/dev/null
has "$(cat "$exclude_file")" '^\.evergreen-mode$' "tracker: a write excludes the flag from git status"
track "/evergreen strict" >/dev/null
eq "$(grep -c '^\.evergreen-mode$' "$exclude_file")" "1" \
  "tracker: the exclude entry is written once, not once per mode change"
printf 'notes' > "$exclude_file"   # a final line with no newline must not swallow the pattern
rm -f "$TMP/.evergreen-mode"
track "/evergreen off" >/dev/null
eq "$(grep -c '^\.evergreen-mode$' "$exclude_file")" "1" \
  "tracker: an exclude file lacking a trailing newline still gets its own line"
: > "$exclude_file"
rm -f "$TMP/.evergreen-mode"

UNWRITABLE="$TMP/unwritable"
mkdir -p "$UNWRITABLE"; chmod 555 "$UNWRITABLE"
tracker_error="$(printf '%s' "$(prompt_payload "/evergreen strict")" \
  | CLAUDE_PROJECT_DIR="$UNWRITABLE" bash "$HOOKS/evergreen-mode-tracker.sh" 2>&1 >/dev/null)"
has "$tracker_error" "could not write" "tracker: an unwritable project directory reports the failure"
chmod 755 "$UNWRITABLE"; rm -rf "$UNWRITABLE"

# --- stop hook (post-turn audit request; guards + mode gate) ---
rm -f "$TMP/.evergreen-mode"
printf 'y\n' >> "$TMP/app.py"
empty "$(bash "$HOOKS/evergreen-stop.sh")" "stop: no mode file -> off, silent despite code change"
git -C "$TMP" checkout -q -- app.py
printf 'light' > "$TMP/.evergreen-mode"
empty "$(bash "$HOOKS/evergreen-stop.sh")" "stop: clean tree -> silent"
printf 'y\n' >> "$TMP/app.py"
has "$(bash "$HOOKS/evergreen-stop.sh")" "freshness pass" "stop: unstaged code change -> fires"
git -C "$TMP" add app.py
has "$(bash "$HOOKS/evergreen-stop.sh")" "freshness pass" "stop: staged code change -> fires"
git -C "$TMP" reset -q >/dev/null; git -C "$TMP" checkout -q -- app.py
printf 'z\n' > "$TMP/new.py"
has "$(bash "$HOOKS/evergreen-stop.sh")" "freshness pass" "stop: untracked source -> fires"
rm -f "$TMP/new.py"
printf 'more\n' >> "$TMP/README.md"
empty "$(bash "$HOOKS/evergreen-stop.sh")" "stop: doc-only change -> silent"
git -C "$TMP" checkout -q -- README.md
# Git C-quotes a non-ASCII name by default, and the closing quote hid the doc extension.
printf 'cv\n' > "$TMP/résumé.md"
empty "$(bash "$HOOKS/evergreen-stop.sh")" "stop: only an untracked résumé.md -> silent"
git -C "$TMP" add résumé.md
empty "$(bash "$HOOKS/evergreen-stop.sh")" "stop: only a staged résumé.md -> silent"
git -C "$TMP" reset -q >/dev/null; rm -f "$TMP/résumé.md"
UNICODE_DOC="$TMP/unicode-doc"
mkdir -p "$UNICODE_DOC"
git -C "$UNICODE_DOC" init -q
git -C "$UNICODE_DOC" config user.email t@t.t; git -C "$UNICODE_DOC" config user.name t
printf 'cv\n' > "$UNICODE_DOC/résumé.md"; printf 'x\n' > "$UNICODE_DOC/app.py"
git -C "$UNICODE_DOC" add -A; git -C "$UNICODE_DOC" commit -qm init
printf 'light' > "$UNICODE_DOC/.evergreen-mode"
printf 'y\n' >> "$UNICODE_DOC/app.py"
has "$(CLAUDE_PROJECT_DIR="$UNICODE_DOC" bash "$HOOKS/evergreen-stop.sh")" "freshness pass" \
  "stop: code change where résumé.md is the only doc -> fires"
rm -rf "$UNICODE_DOC"
printf 'q\n' >> "$TMP/app.py"
printf 'off' > "$TMP/.evergreen-mode"
empty "$(bash "$HOOKS/evergreen-stop.sh")" "stop: off -> silent despite code change"
git -C "$TMP" checkout -q -- app.py; printf 'light' > "$TMP/.evergreen-mode"

# --- stop hook dedup (fire once per change state, not every turn) ---
printf 'w\n' >> "$TMP/app.py"
has "$(bash "$HOOKS/evergreen-stop.sh")" "freshness pass" "stop: fresh code change -> fires"
empty "$(bash "$HOOKS/evergreen-stop.sh")" "stop: same dirty tree next turn -> silent (dedup)"
printf 'w2\n' >> "$TMP/app.py"
has "$(bash "$HOOKS/evergreen-stop.sh")" "freshness pass" "stop: further edit -> fires again"
git -C "$TMP" checkout -q -- app.py

# The mode flag is this plugin's own state. Counting it as a code change made the turn that only
# switched modes ask for a freshness pass over nothing.
printf 'light' > "$TMP/.evergreen-mode"
git -C "$TMP" add -f .evergreen-mode
empty "$(bash "$HOOKS/evergreen-stop.sh")" "stop: a staged .evergreen-mode is not a code change"
git -C "$TMP" rm -q --cached .evergreen-mode; rm -f "$TMP/.evergreen-mode"

# --- guard (PreToolUse commit backstop) ---
PYTHON3="$(command -v python3)"
# The guard follows the shell's own directory, so payloads carry `cwd` as the host sends it.
guard_payload(){ "$PYTHON3" -c 'import json, sys; print(json.dumps({"cwd": sys.argv[2], "tool_input": {"command": sys.argv[1]}}))' "$1" "${GUARD_CWD:-$CLAUDE_PROJECT_DIR}"; }
guard_input(){ printf '%s' "$1" | bash "$HOOKS/evergreen-guard.sh" 2>&1; }
guard_cmd(){ guard_input "$(guard_payload "$1")"; }
guard(){ guard_cmd "git commit -m x"; }
guard_rc(){ payload="$(guard_payload "$1")"; printf '%s' "$payload" | bash "$HOOKS/evergreen-guard.sh" >/dev/null 2>&1; printf '%s' "$?"; }
printf 'k\n' > "$TMP/.env"; git -C "$TMP" add -f .env
has "$(guard)" "secret/credential" "guard: staged .env -> blocked"
has "$(guard_cmd "git -C $TMP commit -m x")" "secret/credential" "guard: git -C commit inspects staged index"
has "$(guard_cmd "git -C \"$TMP\" commit -m x")" "secret/credential" "guard: git -C quoted path inspects staged index"
has "$(guard_cmd "git -c color.ui=false commit -m x")" "secret/credential" "guard: git -c commit inspects staged index"
has "$(guard_cmd "git --no-pager commit -m x")" "secret/credential" "guard: ordinary global option commit inspects staged index"
printf '.env\n' > "$TMP/.evergreen-keep"
empty "$(guard_cmd "git -C $TMP commit -m x")" "guard: .evergreen-keep suppresses the block"
rm -f "$TMP/.evergreen-keep"
# The keep file is the way out the block message names, so an editor's line endings must not close it.
for case_row in \
  '.env|no final newline' \
  '.env\r\n|CRLF line endings' \
  '# legit\r\n\r\n.env|a comment, a blank line, and an unterminated last line'; do
  printf "${case_row%|*}" > "$TMP/.evergreen-keep"
  empty "$(guard)" "guard: .evergreen-keep works with ${case_row##*|}"
done
printf '#.env\r\n\r\n' > "$TMP/.evergreen-keep"
has "$(guard)" "secret/credential" "guard: CRLF comments and blank lines in .evergreen-keep keep nothing"
rm -f "$TMP/.evergreen-keep"
empty "$(EVERGREEN_GUARD=off guard)" "guard: EVERGREEN_GUARD=off bypasses"
git -C "$TMP" rm -q --cached .env; rm -f "$TMP/.env"
# Bare `*.env` (no leading dot) plus the OpenSSH private-key basenames beyond id_rsa/id_ed25519.
for secret in backend.env id_dsa id_ecdsa id_ecdsa_sk id_ed25519_sk; do
  printf 'k\n' > "$TMP/$secret"; git -C "$TMP" add -f "$secret"
  has "$(guard)" "secret/credential" "guard: staged $secret -> blocked"
  git -C "$TMP" rm -q --cached "$secret"; rm -f "$TMP/$secret"
done
# Keys match as exact basenames, never `id_*` — the public half stays committable.
printf 'ssh-ed25519 AAAA\n' > "$TMP/id_ed25519.pub"; git -C "$TMP" add -f id_ed25519.pub
empty "$(guard)" "guard: id_ed25519.pub public half -> allowed"
git -C "$TMP" rm -q --cached id_ed25519.pub; rm -f "$TMP/id_ed25519.pub"
printf 's\n' > "$TMP/SESSION_SUMMARY.md"; git -C "$TMP" add SESSION_SUMMARY.md
has "$(guard)" "AI-slop report" "guard: staged SESSION_SUMMARY.md -> blocked"
git -C "$TMP" rm -q --cached SESSION_SUMMARY.md; rm -f "$TMP/SESSION_SUMMARY.md"
mkdir -p "$TMP/src"; printf '# toc\n' > "$TMP/src/SUMMARY.md"; git -C "$TMP" add src/SUMMARY.md
empty "$(guard)" "guard: mdBook src/SUMMARY.md -> allowed"
git -C "$TMP" rm -q --cached src/SUMMARY.md; rm -rf "$TMP/src"
printf '# toc\n' > "$TMP/SUMMARY.md"; git -C "$TMP" add SUMMARY.md
empty "$(guard)" "guard: GitBook root SUMMARY.md -> allowed"
git -C "$TMP" rm -q --cached SUMMARY.md; rm -f "$TMP/SUMMARY.md"
# git C-quotes a non-ASCII name by default ("cl\303\251.pem"), and the quotes defeated every pattern.
for case_row in "clé.pem|secret/credential" "dist/bündle.js|build artifact"; do
  name="${case_row%|*}"
  mkdir -p "$TMP/$(dirname "$name")"; printf 'k\n' > "$TMP/$name"; git -C "$TMP" add -f "$name"
  has "$(guard)" "${case_row##*|}" "guard: staged non-ASCII $name -> blocked"
  git -C "$TMP" rm -q --cached "$name"; rm -f "$TMP/$name"
done
rm -rf "$TMP/dist"
for name in __pycache__/mod.cpython-312.pyc pkg/__pycache__/mod.cpython-312.pyc; do
  mkdir -p "$TMP/$(dirname "$name")"; printf 'k\n' > "$TMP/$name"; git -C "$TMP" add -f "$name"
  has "$(guard)" "build artifact" "guard: staged $name -> blocked"
  git -C "$TMP" rm -q --cached "$name"; rm -f "$TMP/$name"
done
rm -rf "$TMP/__pycache__" "$TMP/pkg"
# The index inspected must be the one the commit uses, not the project root's.
OTHER="$(mktemp -d)"
git -C "$OTHER" init -q; printf 'k\n' > "$OTHER/.env"; git -C "$OTHER" add -f .env
has "$(guard_cmd "git -C $OTHER commit -m x")" "secret/credential" \
  "guard: git -C into another repository inspects that repository's index"
has "$(guard_cmd "cd $OTHER && git commit -m x")" "secret/credential" \
  "guard: cd into another repository inspects that repository's index"
empty "$(guard_cmd "cd $TMP && git commit -m x")" \
  "guard: cd into the clean project repository still allows the commit"
# An earlier call may have left the shell outside the project root: the payload's cwd is where the
# commit runs, so that repository's index is the one inspected.
git -C "$TMP" worktree add -q --detach "$OTHER-tree"
printf 'k\n' > "$OTHER-tree/.env"; git -C "$OTHER-tree" add -f .env
mkdir -p "$TMP/sub" "$OTHER-plain"
degrade(){ mkdir -p "$OTHER-nopy"; printf '#!/bin/sh\nexit 127\n' > "$OTHER-nopy/python3"; chmod +x "$OTHER-nopy/python3"
  printf '%s' "$1" | PATH="$OTHER-nopy:$PATH" bash "$HOOKS/evergreen-guard.sh" 2>&1; }
for dir in "$OTHER" "$OTHER-tree"; do
  for cmd in "git commit -m x" "sh -c 'git commit -m x'" "cd $TMP; git commit -m x"; do
    has "$(GUARD_CWD="$dir" guard_cmd "$cmd")" "secret/credential" "guard: $cmd from ${dir##*/} inspects that shell's repository"
  done
  eq "$(GUARD_CWD="$dir" guard_rc "git commit -m x")" "2" "guard: a commit from ${dir##*/} exits 2"
  for cmd in "cd $TMP && git commit -m x" "git -C $TMP commit -m x"; do
    empty "$(GUARD_CWD="$dir" guard_cmd "$cmd")" "guard: $cmd from ${dir##*/} runs only in the clean repository"
  done
  empty "$(GUARD_CWD="$dir" EVERGREEN_GUARD=off guard_cmd "git commit -m x")" "guard: EVERGREEN_GUARD=off bypasses from ${dir##*/}"
  has "$(degrade "$(GUARD_CWD="$dir" guard_payload "git commit -m x")")" "secret/credential" \
    "guard: without python3 a commit from ${dir##*/} still inspects that repository"
done
# Only a cd or pushd the shell itself runs leaves the starting directory: env, nice, and nohup run a
# child that exits 0 and moves nothing (`command cd` too in zsh, which finds /usr/bin/cd), `command -v`
# prints, `pushd -n` edits the stack, and after another command's words `{` and `cd` are arguments.
for prefix in "env cd" "env -i cd" "nice cd" "nice -n 5 cd" "nohup cd" "time cd" "command -v cd" "command -V cd" \
              "command cd" "command -p cd" "command -- cd" "command pushd" "command builtin cd" "command env cd" "/usr/bin/command cd" "pushd -n" "command pushd -n" "git status { cd"; do
  cmd="$prefix $TMP && git commit -m x"
  has "$(GUARD_CWD="$OTHER" guard_cmd "$cmd")" "secret/credential" \
    "guard: $prefix leaves the starting repository inspected"
  eq "$(GUARD_CWD="$OTHER" guard_rc "$cmd")" "2" "guard: $prefix before a commit there exits 2"
done
for prefix in "cd" "cd -P" "pushd" "builtin cd" "X=1 cd" "{ cd" "if cd"; do
  empty "$(GUARD_CWD="$OTHER" guard_cmd "$prefix $TMP >/dev/null && git commit -m x")" \
    "guard: $prefix moves the shell, so only its target is inspected"
done
has "$(guard_cmd "pushd && git commit -m x")" "cannot tell which repository" \
  "guard: a bare pushd goes where the directory stack says and is refused"
has "$(GUARD_CWD="$TMP/sub" guard_cmd "git -C ../../${OTHER##*/} commit -m x")" "secret/credential" \
  "guard: a relative -C resolves from the shell's directory"
has "$(guard_cmd "f(){ git commit -m x; }; cd $OTHER; f")" "secret/credential" \
  "guard: a function called after a cd commits where the cd led"
has "$(guard_cmd "cd $TMP && while git commit -m x; do cd $OTHER; done")" "secret/credential" \
  "guard: a loop that changes directory commits in both"
empty "$(GUARD_CWD="$TMP/sub" guard_cmd "git commit -m x")" "guard: a commit from inside the clean project root is allowed"
for dir in "$OTHER-plain" "$OTHER-absent" "relative"; do
  has "$(GUARD_CWD="$dir" guard_cmd "git commit -m x")" "cannot tell which repository" "guard: a commit from ${dir##*/} is refused"
  eq "$(GUARD_CWD="$dir" guard_rc "git commit -m x")" "2" "guard: a commit from ${dir##*/} exits 2"
done
null_payload='{"cwd": null, "tool_input": {"command": "git commit -m x"}}'
bare_payload='{"tool_input": {"command": "git commit -m x"}}'
has "$(guard_input "$null_payload")" "cannot tell which repository" "guard: a commit with a null cwd is refused"
has "$(degrade "$null_payload")" "cannot tell which repository" "guard: without python3 a commit with a null cwd is refused"
has "$(cd "$OTHER" && guard_input "$bare_payload")" "cannot tell which repository" \
  "guard: a commit payload without cwd is refused when the hook runs outside the project root"
has "$(cd "$OTHER" && degrade "$bare_payload")" "cannot tell which repository" \
  "guard: without python3 a commit payload without cwd is refused outside the project root"
empty "$(cd "$TMP" && guard_input "$bare_payload")" "guard: a commit payload without cwd run from the clean project root is allowed"
empty "$(GUARD_CWD="$OTHER-plain" guard_cmd "git add x")" "guard: a lone add outside any repository is not refused"
git -C "$TMP" worktree remove --force "$OTHER-tree"; rm -rf "$OTHER-plain" "$OTHER-nopy" "$TMP/sub"
# A wrapper option's operand (`env -u NAME`) or a leading keyword is not the command word, so the
# assignments after it still redirect the index; `env -C` moves the command like a cd.
for cmd in "GIT_INDEX_FILE=.git/alt git commit -qm x" "cd \"\$OTHER_DIR\" && git commit -m x" \
           "git --git-dir=$OTHER/.git commit -m x" \
           "env -u UNUSED GIT_INDEX_FILE=.git/alt git commit -m x" \
           "env --unset=UNUSED GIT_INDEX_FILE=.git/alt git commit -m x" \
           "env - GIT_INDEX_FILE=.git/alt git commit -m x" \
           "nice -n 5 env GIT_INDEX_FILE=.git/alt git commit -m x" \
           "if GIT_INDEX_FILE=.git/alt git commit -m x; then :; fi" \
           "while :; do GIT_INDEX_FILE=.git/alt git commit -m x; done" \
           "env -C $OTHER git commit -m x"; do
  has "$(guard_cmd "$cmd")" "cannot tell which repository" "guard: $cmd is refused, not inspected elsewhere"
  eq "$(guard_rc "$cmd")" "2" "guard: $cmd exits 2"
done
# Only a cd in command position changes directory; a commit message reading `cd` or `popd` does not.
for cmd in "git commit -m popd" "git commit -m cd -m x -m y" "git commit -m pushd"; do
  empty "$(guard_cmd "$cmd")" "guard: $cmd is not a directory change"
  eq "$(guard_rc "$cmd")" "0" "guard: $cmd exits 0"
done
has "$(guard_cmd "if cd $OTHER; then git commit -m x; fi")" "secret/credential" \
  "guard: a cd opening an if condition still counts"
# A -C resolves against the directory in effect where it runs: after `cd / &&` a relative -C names
# an absolute path, not one under the project root. A cd that may be skipped resolves both ways.
empty "$(guard_cmd "cd / && git -C ${TMP#/} commit -m x")" \
  "guard: a relative -C after cd / && resolves from /"
has "$(guard_cmd "cd / && git -C ${OTHER#/} commit -m x")" "secret/credential" \
  "guard: a relative -C after cd / && inspects the repository it reaches"
for cmd in "true || cd / && git -C ${OTHER#/} commit -m x" "(cd /); git -C ${OTHER#/} commit -m x" \
           "echo \";\" cd / && git -C ${OTHER#/} commit -m x"; do
  has "$(guard_cmd "$cmd")" "cannot tell which repository" "guard: $cmd resolves from both directories"
done
# git and `cd -P` follow a link before the `..` after it; a plain cd drops the link's name unread.
mkdir -p "$OTHER/inner" "$TMP/inner"; ln -s "$OTHER/inner" "$TMP/hop"; ln -s "$TMP" "$OTHER-alias"
for cmd in "cd -P hop/.. && git commit -m x" "git -C hop/.. commit -m x" "git -C hop -C .. commit -m x" "cd hop && git -C .. commit -m x" \
           "pushd hop > /dev/null && git -C .. commit -m x" "set -P; cd hop/.. && git commit -m x" "set -eo physical; cd hop/.. && git commit -m x" \
           "setopt CHASE_LINKS; cd hop/.. && git commit -m x" "bash -P -c 'cd hop/.. && git commit -m x'" "cd -P -L hop/.. && git commit -m x"; do
  has "$(guard_cmd "$cmd")" "secret/credential" "guard: $cmd inspects the repository the link leads to"
  eq "$(guard_rc "$cmd")" "2" "guard: $cmd exits 2"
done
for cmd in "cd hop/.. && git commit -m x" "cd -L hop/.. && git commit -m x" "cd hop/../inner && git commit -m x" "cd -- hop/.. && git commit -m x" \
           "cd -P $OTHER-alias/inner/.. && git commit -m x" "git -C $OTHER-alias/inner/.. commit -m x"; do
  empty "$(guard_cmd "$cmd")" "guard: $cmd stays in the clean repository and is allowed"
done
rm -rf "$TMP/hop" "$TMP/inner" "$OTHER-alias"
# A lone surrogate in a path cannot be printed, and the crash fell back to a reader that inspected only
# the starting directory. No text may crash the classifier, and a classifier that fails refuses.
has "$(guard_input '{"cwd": "'"$TMP"'", "tool_input": {"command": "cd '"$OTHER"'; cd /\ud800; git commit -m x"}}')" \
  "cannot tell which repository" "guard: a lone surrogate in a path does not hide the commit beside it"
empty "$(guard_input '{"cwd": "'"$TMP"'", "tool_input": {"command": "git commit -m \"x \ud800\""}}')" \
  "guard: a lone surrogate in a message is allowed"
has "$(guard_input '{"cwd": "'"$TMP"'", "tool_input": {"command": "gi\u0000t commit -m x"}}')" \
  "cannot tell which repository" "guard: a NUL in a command that names git is refused"
empty "$(guard_input '{"cwd": "'"$TMP"'", "tool_input": {"command": "ls \u0000 \ud800 \u001b"}}')" \
  "guard: control characters without git pass through"
# An array element's assignment is a prefix like any other, and CDPATH sends a relative cd elsewhere.
mkdir -p "$OTHER/cdp" "$TMP/cdp"
for cmd in "a[0]=1 cd $OTHER && git commit -m x" "a[ 1 ]=2 cd $OTHER && git commit -m x" "a+=1 cd $OTHER && git commit -m x" "a[1]+=1 b=2 git -C $OTHER commit -m x"; do
  has "$(guard_cmd "$cmd")" "secret/credential" "guard: the cd after the assignment in $cmd is followed"
  eq "$(guard_rc "$cmd")" "2" "guard: $cmd exits 2"
done
for cmd in "CDPATH=$OTHER cd cdp && git commit -m x" "export CDPATH=$OTHER; cd cdp && git commit -m x" "CDPATH=$OTHER; pushd cdp; git commit -m x" "CDPATH=.. cd cdp && git commit -m x" "cdpath=($OTHER); cd cdp && git commit -m x" \
           "read CDPATH <<< $OTHER; cd cdp && git commit -m x" ": \${CDPATH:=$OTHER}; cd cdp && git commit -m x" "x[0]=1 CDPATH=$OTHER cd cdp && git tag evergreen--v9.9.9"; do
  has "$(guard_cmd "$cmd")" "while CDPATH is set" "guard: $cmd may land outside ./cdp and is refused"
  eq "$(guard_rc "$cmd")" "2" "guard: $cmd exits 2"
done
for cmd in "cd cdp && git commit -m x" "CDPATH= cd cdp && git commit -m x" "unset CDPATH; cd cdp && git commit -m x" "CDPATH=.: cd cdp && git commit -m x" "export CDPATH=$OTHER; cd ./cdp && git commit -m x" "CDPATH=$OTHER cd $TMP && git commit -m x" \
           "echo \$CDPATH; cd cdp && git commit -m x" "X=$OTHER cd cdp && git commit -m x" "a[0]=1 cd cdp && git commit -m x" "CDPATH=$OTHER; cd cdp && git status"; do
  empty "$(guard_cmd "$cmd")" "guard: $cmd stays in the clean repository and is allowed"
done
rm -rf "$OTHER/cdp" "$TMP/cdp"
# No system call takes a path past PATH_MAX, so a longer one is not followed.
long_path="$OTHER$("$PYTHON3" -c 'print("/." * 2100, end="")')"
for cmd in "cd $long_path && git commit -m x" "git -C $long_path commit -m x" "cd $long_path && git tag evergreen--v9.9.9"; do
  has "$(guard_cmd "$cmd")" "longer than the system accepts" "guard: ${cmd%%/*}... with a 4 KB path is refused"
done
empty "$(guard_cmd "cd $long_path; ls; git status")" "guard: a 4 KB path without a commit is allowed"
empty "$(guard_cmd "cd $TMP$("$PYTHON3" -c 'print("/." * 400, end="")') && git commit -m x")" "guard: a path of several hundred characters is followed"
# The classifier alone fails: python3 runs everything else.
mkdir -p "$OTHER-badpy"
bad_python(){ printf '#!/bin/sh\n%s\n' "$1" > "$OTHER-badpy/python3"; chmod +x "$OTHER-badpy/python3"; }
bad_guard(){ guard_payload "$1" | PATH="$OTHER-badpy:$PATH" bash "$HOOKS/evergreen-guard.sh" 2>&1; }
for stub in "exit 1" "echo junk; exit 0" "kill -9 \$\$"; do
  bad_python "case \"\$1\" in *evergreen-guard-command.py) $stub ;; esac; exec \"$PYTHON3\" \"\$@\""
  for cmd in "cd $OTHER && git commit -m x" "git commit -m x" '"git" commit -m x' "git tag evergreen--v9.9.9"; do
    has "$(bad_guard "$cmd")" "classifier failed" "guard: $cmd is refused when only the classifier fails ($stub)"
  done
  for cmd in "ls -la" "git status" "cat .github/commit.yml"; do
    empty "$(bad_guard "$cmd")" "guard: $cmd passes when only the classifier fails ($stub)"
  done
done
# A python3 that cannot run at all, as the macOS stub without developer tools, is no python3: the shell
# fallback inspects the index itself, and commits are not refused wholesale.
for stub in "echo 'xcode-select: note: No developer tools were found, requesting install.' >&2; exit 1" "echo junk" "kill -9 \$\$" "exit 127"; do
  bad_python "$stub"
  for cmd in "git commit -m x" "ls -la" "git status"; do
    empty "$(bad_guard "$cmd")" "guard: $cmd passes when python3 cannot run ($stub)"
  done
  has "$(GUARD_CWD="$OTHER" bad_guard "git commit -m x")" ".env" "guard: the fallback names the staged .env when python3 cannot run ($stub)"
  has "$(bad_guard "git tag evergreen--v9.9.9")" "without python3 the records cannot be verified" \
    "release gate: a tag is refused when python3 cannot run ($stub)"
done
rm -rf "$OTHER-badpy"
# Resolving every -C against every cd emitted 40,401 lines for 200 of each; the count is bounded.
expansion_cmd=""
for i in $(seq 1 200); do expansion_cmd="$expansion_cmd cd /r$i; git -C c$i commit -m x;"; done
eq "$(guard_payload "$expansion_cmd" | "$PYTHON3" "$HOOKS/evergreen-guard-command.py" | wc -l | tr -d ' ')" "1" \
  "guard: 200 cds and 200 -C chains classify in one line"
has "$(guard_cmd "$expansion_cmd")" "cannot tell which repository" \
  "guard: more directories than the bound are refused"
# A substitution inside a -C or cd operand computes the whole path, however literal the rest of the
# word looks; reading the literal prefix inspected a directory the commit never runs in. A
# repository copied or moved earlier in the same command does not exist yet when the hook runs.
for cmd in "git -C $(dirname "$OTHER")/\"\$(printf $(basename "$OTHER"))\" commit -m x" \
           "cd $(dirname "$OTHER")/\`printf $(basename "$OTHER")\` && git commit -m x" \
           "cp -R $OTHER $OTHER-copy && git -C $OTHER-copy commit -m x" \
           "mv $OTHER $OTHER-moved && cd $OTHER-moved && git commit -m x"; do
  has "$(guard_cmd "$cmd")" "cannot tell which repository" "guard: $cmd is refused, not inspected elsewhere"
  eq "$(guard_rc "$cmd")" "2" "guard: $cmd exits 2"
done
rm -rf "$OTHER"
# Two identical relative cds lead to child/child, not child: each change counts, not each distinct one.
NEST="$(mktemp -d)"
git init -q "$NEST/child/child"; git init -q "$NEST/child"; git init -q "$NEST"
printf 'k\n' > "$NEST/child/child/.env"; git -C "$NEST/child/child" add -f .env
has "$(CLAUDE_PROJECT_DIR="$NEST" guard_cmd "cd child && cd child && git commit -m x")" \
  "cannot tell which repository" "guard: a repeated relative cd is refused, not read as one"
rm -rf "$NEST"
printf 'k\n' > "$TMP/.env"; git -C "$TMP" add -f .env
empty "$(printf '{"tool_input":{"command":"ls -la"}}' | bash "$HOOKS/evergreen-guard.sh" 2>&1)" \
  "guard: non-git command -> pass-through despite staged secret"
has "$(guard_cmd "echo git add && echo git commit")" "separate" \
  "guard: conservative policy blocks recognizable Git intents in one call"
git -C "$TMP" rm -q --cached .env; rm -f "$TMP/.env"

# Staging and committing in one Bash call must be split: the PreToolUse hook cannot inspect the
# index after the add but before the commit. This applies through supported Git global options.
printf 'k\n' > "$TMP/.env"
for case_row in \
  "git add -f .env && git commit -m x|ampersand" \
  "git add -f .env; git commit -m x|semicolon" \
  "git -C $TMP add -f .env && git -C $TMP commit -m x|git -C" \
  "git -C \"$TMP\" add -f .env && git -C \"$TMP\" commit -m x|quoted git -C" \
  "git -c color.ui=false add -f .env && git -c color.ui=false commit -m x|git -c" \
  "git --no-pager add -f .env && git --no-pager commit -m x|global option" \
  "git add . && (git commit -m x)|parenthesized commit" \
  "command git add . && command git commit -m x|command wrapper" \
  "git add . && env X=1 git commit -m x|env wrapper" \
  "sh -c 'git add . && git commit -m x'|sh -c wrapper" \
  "/bin/bash -c 'git add . && git commit -m x'|path-qualified bash -c wrapper" \
  "/bin/sh -c 'git add . && git commit -m x'|path-qualified sh -c wrapper" \
  "bash -lc 'git add . && git commit -m x'|combined -lc wrapper" \
  "bash -xc 'git add . && git commit -m x'|combined -xc wrapper" \
  "sh -ec 'git add . && git commit -m x'|combined -ec wrapper" \
  "bash --norc -c 'git add . && git commit -m x'|interposed --norc -c wrapper" \
  "/usr/bin/git add . && /usr/bin/git commit -m x|path-qualified git" \
  "git -C '/tmp/my repo' add . && git -C '/tmp/my repo' commit -m x|single-quoted git -C" \
  "git -C \"/tmp/my repo\" add . && git -C \"/tmp/my repo\" commit -m x|double-quoted git -C" \
  "git -C /tmp/my\\ repo add . && git -C /tmp/my\\ repo commit -m x|escaped git -C" \
  "git add . && { git commit -m x; }|brace group" \
  "stage(){ git add .; }; stage && git commit -m x|shell function" \
  "git add . && if true; then git commit -m x; fi|conditional" \
  "eval 'git add .' && git commit -m x|eval wrapper" \
  "git add . & wait; git commit -m x|background and wait" \
  "g''it add . && git commit -m x|quoted git fragment" \
  "git a''dd . && git commit -m x|quoted add fragment" \
  "git add . && git com''mit -m x|quoted commit fragment" \
  "g\\it a\\dd . && g\\it com\\mit -m x|backslash-split words" \
  "git add . && git commit -m 'add stuff'|intent words in quoted message" \
  "echo \`git add .env\`; git commit -m x|backtick substitution" \
  "\`git add .env\`git commit -m x|backtick glued to the git word" \
  "git commit -m \"\$(git add .env)\"|substitution inside a double-quoted message" \
  "git commit -m \"\`git add .env\`\"|backtick inside a double-quoted message"; do
  cmd="${case_row%|*}"
  label="${case_row##*|}"
  has "$(guard_cmd "$cmd")" "separate" "guard: compound $label stage-and-commit is blocked"
  eq "$(guard_rc "$cmd")" "2" "guard: compound $label exits 2"
done
newline_compound_cmd=$'git add .\ngit commit -m x'
has "$(guard_cmd "$newline_compound_cmd")" "separate" \
  "guard: compound newline-separated stage-and-commit is blocked"
eq "$(guard_rc "$newline_compound_cmd")" "2" "guard: compound newline-separated exits 2"
# An unquoted heredoc delimiter expands substitutions even in a commit-message body.
expanding_body_cmd=$'git commit -F - <<EOF\nsubject $(git add .env)\nEOF'
has "$(guard_cmd "$expanding_body_cmd")" "separate" \
  "guard: a substitution in an unquoted-delimiter message body is compound"
# Nesting past the cap is refused, not crashed through: 1050 levels once exhausted the stack and
# the crash fell back to a classifier that allowed the commit. 5000 sits far above that ceiling.
deep_cmd="$(python3 -c 'print("git commit -m \"" + "$(" * 5000 + "git add .env" + ")" * 5000 + "\"", end="")')"
has "$(guard_cmd "$deep_cmd")" "nests too much" "guard: 5000 nested substitutions are refused"
eq "$(guard_rc "$deep_cmd")" "2" "guard: 5000 nested substitutions exit 2"
deep_cmd="$(python3 -c 'print("git commit -m \"" + "$(" * 1050 + "git add .env" + ")" * 1050 + "\"", end="")')"
has "$(guard_cmd "$deep_cmd")" "nests too much" "guard: 1050 nested substitutions are refused"
eq "$(guard_rc "$deep_cmd")" "2" "guard: 1050 nested substitutions exit 2"
deep_cmd="$(python3 -c 'print("git commit -m \"" + "$(" * 200 + "git add .env" + ")" * 200 + "\"", end="")')"
has "$(guard_cmd "$deep_cmd")" "cannot tell which repository" "guard: 200 nested substitutions are refused"
eq "$(guard_rc "$deep_cmd")" "2" "guard: 200 nested substitutions exit 2"
# Counting parentheses cannot tell a case pattern's `)` or one in a comment from the end of the
# substitution, so a body carrying either is refused rather than delimited by a guess that left
# the `git add` after it reading as message text.
for cmd in 'git commit -m "$(case x in x) git add -f .env;; esac; printf x)"' \
           $'git commit -m "$(printf x # )\ngit add -f .env\n)"'; do
  has "$(guard_cmd "$cmd")" "cannot tell which repository" "guard: $cmd is refused"
  eq "$(guard_rc "$cmd")" "2" "guard: $cmd exits 2"
done
empty "$(guard_cmd 'echo "$(case x in x) printf y;; esac)"')" \
  "guard: a case pattern in a command that names no git passes through"
# The usual message-through-substitution form stays a plain commit, whatever its message says.
claude_commit_cmd=$'git commit -m "$(cat <<\'EOF\'\nfix(guard): don\'t block 1) a git add . or git commit -am mention\n`git add -p` too\nEOF\n)"'
empty "$(guard_cmd "$claude_commit_cmd")" \
  "guard: a quoted-heredoc message read through a substitution is not compound"
empty "$(guard_cmd "git commit -m 'literal \`git add .env\` text'")" \
  "guard: a backtick inside single quotes is literal"
spaced_json='{ "tool_input": { "command": "git add . && git commit -m x" } }'
has "$(guard_input "$spaced_json")" "separate" "guard: JSON whitespace serialization is classified"
eq "$(printf '%s' "$spaced_json" | bash "$HOOKS/evergreen-guard.sh" >/dev/null 2>&1; printf '%s' "$?")" "2" \
  "guard: JSON whitespace serialization exits 2"
for case_row in \
  "git commit -m x && git add .|reverse commit-then-add" \
  "git add . || git commit -m x|mutually exclusive add-or-commit"; do
  cmd="${case_row%|*}"
  label="${case_row##*|}"
  has "$(guard_cmd "$cmd")" "separate" "guard: conservative policy blocks $label"
  has "$(guard_cmd "$cmd")" "EVERGREEN_GUARD=off" "guard: $label rejection names bypass"
  eq "$(guard_rc "$cmd")" "2" "guard: conservative $label exits 2"
done
empty "$(EVERGREEN_GUARD=off guard_cmd "git add -f .env && git commit -m x")" \
  "guard: EVERGREEN_GUARD=off bypasses compound rejection"

# `add` is only the most common way to write the index. A rename, a cached patch, or a popped
# stash stages content just as finally, and the index this hook reads is the one from BEFORE the
# call — so any of them paired with a commit hides what the commit finalizes, exactly as add does.
for case_row in \
  "git mv secrets.txt .env && git commit -m x|mv" \
  "git apply --cached patch.diff && git commit -m x|apply" \
  "git stash pop && git commit -m x|stash" \
  "git restore --staged app.py && git commit -m x|restore" \
  "git reset app.py && git commit -m x|reset" \
  "git rm --cached app.py && git commit -m x|rm"; do
  cmd="${case_row%|*}"
  label="${case_row##*|}"
  has "$(guard_cmd "$cmd")" "separate" "guard: $label paired with a commit is compound"
  eq "$(guard_rc "$cmd")" "2" "guard: $label paired with a commit exits 2"
done
# Each alone stages nothing this hook can judge yet; the commit that follows is what gets inspected.
for case_row in \
  "git mv secrets.txt .env|mv" \
  "git apply --cached patch.diff|apply" \
  "git stash pop|stash" \
  "git restore --staged app.py|restore" \
  "git reset app.py|reset" \
  "git rm --cached app.py|rm"; do
  cmd="${case_row%|*}"
  label="${case_row##*|}"
  empty "$(guard_cmd "$cmd")" "guard: $label alone is allowed"
  eq "$(guard_rc "$cmd")" "0" "guard: $label alone exits 0"
done

mkdir -p "$TMP/no-python"
printf '#!/bin/sh\nexit 127\n' > "$TMP/no-python/python3"
chmod +x "$TMP/no-python/python3"
plain_payload="$(guard_payload "ls -la")"
empty "$(printf '%s' "$plain_payload" | PATH="$TMP/no-python:$PATH" bash "$HOOKS/evergreen-guard.sh" 2>&1)" \
  "guard: unavailable Python does not block unrelated commands"
compound_payload="$(guard_payload "git add . && git commit -m x")"
has "$(printf '%s' "$compound_payload" | PATH="$TMP/no-python:$PATH" bash "$HOOKS/evergreen-guard.sh" 2>&1)" \
  "separate" "guard: unavailable Python still blocks obvious compound Git"
eq "$(printf '%s' "$compound_payload" | PATH="$TMP/no-python:$PATH" bash "$HOOKS/evergreen-guard.sh" >/dev/null 2>&1; printf '%s' "$?")" \
  "2" "guard: unavailable Python compound Git exits 2"
unsafe_payload="$(guard_payload "git commit -am x")"
has "$(printf '%s' "$unsafe_payload" | PATH="$TMP/no-python:$PATH" bash "$HOOKS/evergreen-guard.sh" 2>&1)" \
  "separately staged plain commit" "guard: unavailable Python blocks unsafe commit modes"
eq "$(printf '%s' "$unsafe_payload" | PATH="$TMP/no-python:$PATH" bash "$HOOKS/evergreen-guard.sh" >/dev/null 2>&1; printf '%s' "$?")" \
  "2" "guard: unavailable Python unsafe commit mode exits 2"
joined_payload="$(guard_payload "g''it a''dd . && g''it com''mit -m x")"
has "$(printf '%s' "$joined_payload" | PATH="$TMP/no-python:$PATH" bash "$HOOKS/evergreen-guard.sh" 2>&1)" \
  "separate" "guard: unavailable Python joins quoted Git fragments"
escaped_payload="$(guard_payload "g\\it a\\dd . && g\\it com\\mit -m x")"
has "$(printf '%s' "$escaped_payload" | PATH="$TMP/no-python:$PATH" bash "$HOOKS/evergreen-guard.sh" 2>&1)" \
  "separate" "guard: unavailable Python joins backslash-split Git words"
continued_git_payload="$(guard_payload $'g\\\nit add . && git commit -m x')"
has "$(printf '%s' "$continued_git_payload" | PATH="$TMP/no-python:$PATH" bash "$HOOKS/evergreen-guard.sh" 2>&1)" \
  "separate" "guard: unavailable Python joins continued git word"
continued_add_payload="$(guard_payload $'git a\\\ndd . && git commit -m x')"
has "$(printf '%s' "$continued_add_payload" | PATH="$TMP/no-python:$PATH" bash "$HOOKS/evergreen-guard.sh" 2>&1)" \
  "separate" "guard: unavailable Python joins continued add word"
continued_commit_payload="$(guard_payload $'git add . && git com\\\nmit -m x')"
has "$(printf '%s' "$continued_commit_payload" | PATH="$TMP/no-python:$PATH" bash "$HOOKS/evergreen-guard.sh" 2>&1)" \
  "separate" "guard: unavailable Python joins continued commit word"
newline_split_payload="$(guard_payload $'git add .\ngit commit -m x')"
has "$(printf '%s' "$newline_split_payload" | PATH="$TMP/no-python:$PATH" bash "$HOOKS/evergreen-guard.sh" 2>&1)" \
  "separate" "guard: unavailable Python blocks newline-separated compound Git"
wrapped_compound_payload="$(guard_payload "sh -c 'git add . && git commit -m x'")"
has "$(printf '%s' "$wrapped_compound_payload" | PATH="$TMP/no-python:$PATH" bash "$HOOKS/evergreen-guard.sh" 2>&1)" \
  "separate" "guard: unavailable Python still blocks wrapped compound Git"
eq "$(printf '%s' "$wrapped_compound_payload" | PATH="$TMP/no-python:$PATH" bash "$HOOKS/evergreen-guard.sh" >/dev/null 2>&1; printf '%s' "$?")" \
  "2" "guard: unavailable Python wrapped compound Git exits 2"
# Quoted-argument words must not create intent even on the degraded no-python path.
quoted_pathspec_payload="$(guard_payload "git add -- \"my commit log.txt\"")"
empty "$(printf '%s' "$quoted_pathspec_payload" | PATH="$TMP/no-python:$PATH" bash "$HOOKS/evergreen-guard.sh" 2>&1)" \
  "guard: unavailable Python quoted pathspec stays a plain add"
# A spaced heredoc operator owns its delimiter word; it is not a positional pathspec.
spaced_heredoc_payload="$(guard_payload $'git commit -F - << \'MSG\'\nsubject\nMSG')"
empty "$(printf '%s' "$spaced_heredoc_payload" | PATH="$TMP/no-python:$PATH" bash "$HOOKS/evergreen-guard.sh" 2>&1)" \
  "guard: unavailable Python spaced heredoc delimiter is not a pathspec"
regression_message_payload="$(guard_payload "git -C $TMP commit -m \"feat(bench): add resolver-v2 split manifest and deterministic split generator\"")"
empty "$(printf '%s' "$regression_message_payload" | PATH="$TMP/no-python:$PATH" bash "$HOOKS/evergreen-guard.sh" 2>&1)" \
  "guard: unavailable Python quoted message with intent word is not blocked"
git -C "$TMP" add -f .env
commit_payload="$(guard_payload "git commit -m x")"
has "$(printf '%s' "$commit_payload" | PATH="$TMP/no-python:$PATH" bash "$HOOKS/evergreen-guard.sh" 2>&1)" \
  "secret/credential" "guard: unavailable Python commit still inspects staged index"
quoted_message_payload="$(guard_payload "git commit -m \"add stuff\"")"
quoted_message_out="$(printf '%s' "$quoted_message_payload" | PATH="$TMP/no-python:$PATH" bash "$HOOKS/evergreen-guard.sh" 2>&1)"
has "$quoted_message_out" "secret/credential" \
  "guard: unavailable Python quoted message commit still inspects staged index"
hasnt "$quoted_message_out" "separate Bash tool calls" \
  "guard: unavailable Python quoted message commit is not compound"
git -C "$TMP" rm -q --cached .env
rm -rf "$TMP/no-python"
rm -f "$TMP/.env"

# Commit modes that can pull tracked working-tree content around the inspected index must be
# rejected. A plain commit still inspects only the separately finalized staged index.
printf 'baseline\n' > "$TMP/.env"; git -C "$TMP" add -f .env
git -C "$TMP" commit -qm "track env fixture"
printf 'unstaged secret\n' > "$TMP/.env"
for case_row in \
  "git commit -am x|-am" \
  "git commit -qam x|combined -qam" \
  "git commit --all -m x|--all" \
  "git commit --include .env -m x|--include" \
  "git commit --only .env -m x|--only" \
  "git commit -i .env -m x|short -i" \
  "git commit -o .env -m x|short -o" \
  "git commit -p -m x|short -p" \
  "git commit -m x .env|positional pathspec" \
  "git commit -m x -- .env|double-dash pathspec" \
  "git commit --pathspec-from-file=paths -m x|pathspec file" \
  "git -C $TMP commit -am x|git -C wrapper" \
  "command git commit --all -m x|command wrapper" \
  "env X=1 git commit --include .env -m x|env wrapper" \
  "sh -c 'git commit -am x'|sh -c wrapper" \
  "/bin/bash -c 'git commit -am x'|path-qualified bash -c wrapper" \
  "bash -lc 'git commit -am x'|combined -lc wrapper" \
  "/usr/bin/git commit -am x|path-qualified git" \
  "eval 'git commit --all -m x'|eval wrapper" \
  "git commit -am 'add stuff'|unsafe -a with intent words in message" \
  "git commit -m update --untracked-files -a|-a after a bare --untracked-files" \
  "MSG=wip; git commit -q -m \${MSG} -a|-a after an unquoted \${...} message" \
  "git commit -m \${MSG} .env|pathspec after an unquoted \${...} message" \
  "fd=1; git commit >&\"\$fd\" -am update|-am after a variable file-descriptor duplication"; do
  cmd="${case_row%|*}"
  label="${case_row##*|}"
  has "$(guard_cmd "$cmd")" "separately staged plain commit" \
    "guard: unsafe commit mode $label is blocked"
  eq "$(guard_rc "$cmd")" "2" "guard: unsafe commit mode $label exits 2"
done
empty "$(guard_cmd "git commit -m 'message mentions --all and .env'")" \
  "guard: unsafe-looking words inside commit message are not options"
for cmd in 'git commit -m ${MSG}' 'git commit -m "${MSG:-wip}"' '(git commit -m ${MSG}) && echo done'; do
  empty "$(guard_cmd "$cmd")" "guard: an expanded message alone is safe in $cmd"
done
empty "$(guard_cmd "git commit --author 'Only Person' -m x")" \
  "guard: safe option values are not pathspecs"
empty "$(guard_cmd "git commit -qm x")" \
  "guard: combined safe commit options remain allowed"
empty "$(guard_cmd "git commit --amend --no-edit")" \
  "guard: amend without unstaged-content modes remains allowed"
empty "$(guard_cmd "git commit -m x --untracked-files=no")" \
  "guard: an attached --untracked-files mode remains allowed"
empty "$(EVERGREEN_GUARD=off guard_cmd "git commit -am x")" \
  "guard: EVERGREEN_GUARD=off bypasses unsafe commit-mode rejection"

# Redirections, heredoc bodies, and newline-separated follow-on commands are shell plumbing or
# data — never arguments to the commit. Scanning them as arguments read every message word as a
# positional pathspec, so an ordinary `git commit -F - <<MSG` was blocked as unsafe.
heredoc_commit_cmd=$'git commit -F - <<\'MSG\'\nfeat: identifier-shaped word handling\n\nA bare word-boundary match is not evidence.\nMSG'
empty "$(guard_cmd "$heredoc_commit_cmd")" \
  "guard: heredoc commit-message body is not a pathspec"
heredoc_amend_cmd=$'git commit --amend -F - <<\'MSG\'\nsubject only\nMSG'
empty "$(guard_cmd "$heredoc_amend_cmd")" \
  "guard: amend reading a heredoc message remains allowed"
heredoc_tab_cmd=$'git commit -F - <<-MSG\n\tsubject only\n\tMSG'
empty "$(guard_cmd "$heredoc_tab_cmd")" \
  "guard: tab-stripping heredoc body is not a pathspec"
heredoc_then_cmd=$'git commit -F - <<\'MSG\'\nsubject only\nMSG\ngit log --oneline -2'
empty "$(guard_cmd "$heredoc_then_cmd")" \
  "guard: command after a heredoc terminator is not a pathspec"
newline_follow_cmd=$'git commit -m x\ngit log --oneline'
empty "$(guard_cmd "$newline_follow_cmd")" \
  "guard: newline-separated follow-on command is not a pathspec"
empty "$(guard_cmd "git commit --amend --no-edit > /tmp/out.txt")" \
  "guard: separated redirection target is not a pathspec"
empty "$(guard_cmd "git commit -m x >/tmp/out.txt")" \
  "guard: glued redirection target is not a pathspec"
empty "$(guard_cmd "git commit -m x 2>/dev/null")" \
  "guard: numbered stderr redirection is not a pathspec"
empty "$(guard_cmd "git commit -F /tmp/message.txt")" \
  "guard: message file read with -F is not a pathspec"
# Skipping plumbing must not skip what follows it.
for case_row in \
  "git commit -m x > /tmp/out .env|pathspec written after a redirection" \
  "git commit >/tmp/out -a -m x|unsafe short flag after a redirection"; do
  cmd="${case_row%|*}"
  label="${case_row##*|}"
  has "$(guard_cmd "$cmd")" "separately staged plain commit" \
    "guard: $label is still blocked"
  eq "$(guard_rc "$cmd")" "2" "guard: $label exits 2"
done
heredoc_unsafe_cmd=$'bash <<\'EOF\'\ngit commit -am x\nEOF'
has "$(guard_cmd "$heredoc_unsafe_cmd")" "separately staged plain commit" \
  "guard: unsafe commit inside a heredoc fed to a shell is blocked"
heredoc_compound_cmd=$'bash <<\'EOF\'\ngit add . && git commit -m x\nEOF'
has "$(guard_cmd "$heredoc_compound_cmd")" "separate" \
  "guard: compound stage-and-commit inside a heredoc is blocked"
heredoc_piped_cmd=$'cat <<\'EOF\' | bash\ngit add . && git commit -m x\nEOF'
has "$(guard_cmd "$heredoc_piped_cmd")" "separate" \
  "guard: heredoc piped into a shell is still code"
# Three body shapes are provably not shell code -- a commit message, a payload copied into a file,
# a script for a language that is not the shell -- and each is inert exactly like a quoted -m
# message. Describing git commands inside one of them must not manufacture intent.
heredoc_about_git_cmd=$'git commit -F - <<\'MSG\'\nfix: explain the rule\n\nAn ordinary `git commit -F -` was blocked, as was `git add -p`.\nMSG'
empty "$(guard_cmd "$heredoc_about_git_cmd")" \
  "guard: commit-message body describing git commands is not compound"
heredoc_written_file_cmd=$'cat > notes.txt <<\'EOF\'\ngit add . && git commit -m x\nEOF'
empty "$(guard_cmd "$heredoc_written_file_cmd")" \
  "guard: heredoc written to a file is data, not intent"
python_body_cmd=$'python3 <<\'EOF\'\ngit commit -am x\nEOF'
empty "$(guard_cmd "$python_body_cmd")" \
  "guard: a python heredoc body is a script in another language, not shell intent"
# Everything the three rules above do not name is classified, because an allowlist of shells cannot
# be trusted to be complete -- fish, `sh<<EOF` with no space, and `. /dev/stdin` all executed
# bodies the old interpreter allowlist would not have recognized.
for case_row in \
  "fish|fish shell not on the interpreter list" \
  "sh|no space between interpreter and operator"; do
  interpreter="${case_row%|*}"
  label="${case_row##*|}"
  if [ "$interpreter" = "sh" ]; then
    cmd=$'sh<<\'EOF\'\ngit commit -am x\nEOF'
  else
    cmd=$'fish <<\'EOF\'\ngit commit -am x\nEOF'
  fi
  has "$(guard_cmd "$cmd")" "separately staged plain commit" \
    "guard: unsafe commit in a heredoc is caught despite $label"
done
dot_source_cmd=$'. /dev/stdin <<\'EOF\'\ngit commit -am x\nEOF'
has "$(guard_cmd "$dot_source_cmd")" "separately staged plain commit" \
  "guard: unsafe commit sourced from a heredoc is caught"
# A body is judged by the command that owns the operator. Judging the whole line let a harmless
# commit prefix vouch for a body belonging to something else on the same line.
laundered_body_cmd=$'git commit -m x ; fish <<\'EOF\'\ngit commit -am y\nEOF'
has "$(guard_cmd "$laundered_body_cmd")" "separately staged plain commit" \
  "guard: a commit earlier on the line does not make another command's body prose"
owned_body_cmd=$'git commit -F - <<\'MSG\' ; echo done\nmentions git add . here\nMSG'
empty "$(guard_cmd "$owned_body_cmd")" \
  "guard: a commit message body stays prose when the line continues past it"
# Text is never hidden: a delimiter that never arrives must leave the following lines readable.
unterminated_cmd=$'cat <<EOF\nnot the delimiter\ngit commit -am x'
has "$(guard_cmd "$unterminated_cmd")" "separately staged plain commit" \
  "guard: an unterminated heredoc does not hide a later unsafe commit"
quoted_operator_cmd=$'git commit -m "shift << operator"\ngit add .'
has "$(guard_cmd "$quoted_operator_cmd")" "separate" \
  "guard: a << inside a quoted message does not swallow the next line"
here_string_cmd=$'grep foo <<<bar\ngit add .\ngit commit -m x'
has "$(guard_cmd "$here_string_cmd")" "separate" \
  "guard: a here-string is not a heredoc and swallows nothing"
here_string_unsafe_cmd=$'echo <<<"hello"\ngit commit -am x'
has "$(guard_cmd "$here_string_unsafe_cmd")" "separately staged plain commit" \
  "guard: a here-string does not hide the next line's unsafe commit"
glued_operator_cmd=$'echo a<<b\ngit commit -am x'
has "$(guard_cmd "$glued_operator_cmd")" "separately staged plain commit" \
  "guard: an unterminated glued << hides nothing"
# Bash reads `file<<'EOF'` as a heredoc, so a body written to a file stays data when glued.
glued_write_cmd=$'cat > /tmp/example.sh<<\'EOF\'\ngit add .\ngit commit -m saved\nEOF'
empty "$(guard_cmd "$glued_write_cmd")" \
  "guard: a heredoc glued to its redirection target is a file write, not intent"
# A heredoc delimiter is the whole word bash reads, quoted or not. Cut short, it let a later line end
# the body, and the commands between the two read as data; an empty one must not own the next word.
for case_row in 'EOF.1|EOF.1|a dotted delimiter' 'EOF-2|EOF-2|a hyphenated delimiter' 'E"O"F|EOF|a partly quoted delimiter' \
                '\EOF|EOF|a backslash-quoted delimiter' "'E F'|E F|a delimiter holding a space" "''||an empty delimiter"; do
  word="${case_row%%|*}"; rest="${case_row#*|}"; last="${rest%%|*}"; label="${case_row##*|}"
  has "$(guard_cmd "cat > /tmp/x <<$word"$'\nnotes\n'"$last"$'\ngit commit -am x\nEOF\nE\n')" \
    "separately staged plain commit" "guard: the command after a body under $label is seen"
  empty "$(guard_cmd "git commit -F - <<$word"$'\nnotes: git add . and git commit -a\n'"$last"$'\n')" \
    "guard: a message body under $label stays prose"
done
has "$(guard_cmd $'git commit -F - <<\'\' -a\nx\n')" "separately staged plain commit" \
  "guard: an empty heredoc delimiter does not own the option after it"
has "$(guard_cmd $'cat > /tmp/x <<\'EOF\'\nx \\\nEOF\ngit commit -am x\nEOF')" "separately staged plain commit" \
  "guard: a quoted heredoc body does not join its last line to the delimiter"
has "$(guard_cmd $'cat <<$(x)\ngit commit -m x\n')" "cannot tell which repository" \
  "guard: a computed heredoc delimiter beside a commit is refused"
empty "$(guard_cmd $'cat <<$(x)\nls\n')" "guard: a computed heredoc delimiter without git passes through"
# A comment ends at its newline whatever precedes it, and bash opens none inside arithmetic or a
# subscript, where `<<` is a shift: what follows runs, so it must be seen.
for cmd in $': # note \\\ngit commit -qam sneaky' $'#\\\ngit commit -am x' $'(# note \\\ngit commit -am x)' \
           $'echo a\\\\\ngit commit -am x' $'bash -c \': # note \\\ngit commit -am x\'' $'echo ${x#y} # z \\\ngit commit -am x' \
           '(( 0 # )) ; git commit -am x' 'a[ # ]=1 ; git commit -am x' ': $[ 1 # ] ; git commit -am x' \
           $'(( 1<<EOF ))\ngit commit -am x\nEOF' $'a[1<<EOF]=1\ngit commit -am x\nEOF' $': $((1<<EOF\n))\ngit commit -am x\nEOF' \
           $'((echo a # )) ; git commit -am x\n) )' $'echo a[ # ]\'\ngit commit -am x\n: \''; do
  has "$(guard_cmd "$cmd")" "separately staged plain commit" "guard: the commit in $cmd is seen"
  eq "$(guard_rc "$cmd")" "2" "guard: $cmd exits 2"
done
for cmd in "git commit -m x # note" "git commit -m x # don't push yet" $'# it\'s ready\ngit commit -m x' \
           $'git commit -m x \\\n  -m body # note' $'echo $((1 << 2)) $((16#ff)) # shift\ngit commit -m x' \
           $'(( n << 2 )) && git commit -m x' $'git commit -m x # see a\\\nls'; do
  empty "$(guard_cmd "$cmd")" "guard: $cmd is still a plain commit"
done
# Text dropped as a comment is still scanned as a body of its own, so a wrong guess only adds intent.
has "$(guard_cmd "git commit -m x # then git add .")" "separate" "guard: a comment that names git is scanned"
# A `<<` whose operand no heredoc could read is a shift inside arithmetic, and refuses nothing there.
for cmd in 'BITS=4; echo $(( 1 << ${BITS} )); git status --short' 'echo $(( 1 << $(nproc) )); git log -1' \
           '(( flags |= 1 << ${bit} )); git status' $'(( 1 << ${a}\n)); (( 2 << ${b} ))\ngit commit -m x' \
           'mask[1 << ${n}]=1; git status' ': $[1 << ${n}]; git status' 'x=$( (( 1 << ${n} )) && echo y ); git commit -m x' \
           $'ssh host <<\'EOF\'\n(( x = 1 << ${n} ))\ngit status\nEOF' '(( flags |= 1 << ${bit} ))'; do
  empty "$(guard_cmd "$cmd")" "guard: the shift in $cmd refuses nothing"
  eq "$(guard_rc "$cmd")" "0" "guard: $cmd exits 0"
done
for cmd in '(( 1 << ${n} )); git commit -am x' $'(( 1 << ${n} ))\ngit commit -am x' 'echo $(( 1 << $(git commit -am x) ))' \
           '(( 1 << ${n:-$(git commit -am x)} ))' 'x=$( (( 1 << ${n} )); git commit -am x )' \
           $'x=$( (( 1<<EOF ))\ngit commit -am x\nEOF\n)' $'bash <<\'EOF\'\n(( x = 1 << ${n} ))\ngit commit -am x\nEOF'; do
  has "$(guard_cmd "$cmd")" "separately staged plain commit" "guard: the commit beside the shift in $cmd is seen"
done
# After a command's words `a[` is an argument, so the `<<` in it is a heredoc, refused when unread.
for cmd in $'cat a[ <<$\'E\' ]\nit\'s\nE\ngit commit -am x # \'' $'cat a[ <<$\'E\' ]=x\nit\'s\nE\ngit commit -am x # \''; do
  has "$(guard_cmd "$cmd")" "cannot tell which repository" "guard: the unread heredoc in $cmd is refused"
done
# An arithmetic is matched however long it is, and what follows a `((` nothing closes is still read.
rows_cmd(){ # $1=what closes the tuple
  "$PYTHON3" -c 'import sys; print("uv run python - <<\x27PY\x27\nROWS = ((\n" + "".join(f"    (\x27svc{i}\x27, \x27team{i}\x27, {i}, \x27https://example.com/{i}\x27),\n" for i in range(60)) + sys.argv[1] + "\n# see .github/services.yml\nprint(len(ROWS))\nPY")' "$1"
}
for case_row in "a long tuple in a script|))" "a tuple nothing closes|"; do
  label="${case_row%%|*}"; cmd="$(rows_cmd "${case_row#*|}")"
  empty "$(guard_cmd "$cmd")" "guard: $label passes through"
  empty "$(guard_cmd "$cmd"$'\ngit commit -m x')" "guard: a plain commit after $label is allowed"
  has "$(guard_cmd "$cmd"$'\ngit commit -am x')" "separately staged plain commit" "guard: an unsafe commit after $label is seen"
done
wide="$(printf '%3000s' '')"
for case_row in "a # in a long arithmetic|(( 0 $wide # )) ; git commit -am x" "a << in a long arithmetic|(( cat > 1 <<EOF $wide ))"$'\ngit commit -am x\nEOF' \
                "two long subshells|((echo a $wide # x"$'\n) ) ; git commit -am x'; do
  has "$(guard_cmd "${case_row#*|}")" "separately staged plain commit" "guard: the commit after ${case_row%%|*} is seen"
done
# Text the classifier cannot read refuses only a command that names git as a word bash could run.
unread=$'x=$(: # )\n:); '
wide_script="$("$PYTHON3" -c 'print("echo $(date)\n" * 250)')"$'\n'
for word in 'cat .github/ci.yml' 'echo digit' 'echo legitimate' 'git-lfs env' 'ls repo.git' 'ls .git/hooks'; do
  empty "$(guard_cmd "$unread$word")" "guard: $word beside unread text names no git"
  empty "$(guard_cmd "$wide_script$word")" "guard: $word beside more substitutions than are read names no git"
done
for word in 'git commit -m x' '/usr/bin/git commit -m x' '"git" commit -m x' "g''it commit -m x" '\git commit -m x' \
            '$(which git) commit -m x' "\$'\\x67it' commit -m x" '$none"g"it commit -m x' 'g=git; $g commit -m x' \
            "bash -c 'git commit -m x'" "printf 'x\\ngit commit -m x\\n' | bash"; do
  has "$(guard_cmd "$unread$word")" "cannot tell which repository" "guard: $word beside unread text is refused"
done
has "$(guard_cmd "$wide_script"'git commit -m x')" "cannot tell which repository" \
  "guard: a commit beside more substitutions than are read is refused"
# Redirection operators carrying shlex punctuation must not strand later arguments.
for case_row in \
  "git commit 2>&1 -a -m x|file-descriptor duplication" \
  "git commit >| f -a -m x|forced write" \
  "git commit &>out -a -m x|both-streams redirect"; do
  cmd="${case_row%|*}"
  label="${case_row##*|}"
  has "$(guard_cmd "$cmd")" "separately staged plain commit" \
    "guard: unsafe flag after $label is still reached"
done
empty "$(guard_cmd "git commit -m x >")" \
  "guard: a dangling redirection operator names no pathspec"
has "$(guard_cmd "git commit -F <(echo x) -a")" "separately staged plain commit" \
  "guard: process substitution in a commit is refused rather than parsed"
empty "$(guard_cmd "git commit -m 'use <(cmd) for input'")" \
  "guard: a quoted mention of process substitution is not syntax"
# Text a shell runs is scanned as shell when it reaches the shell through a substitution, a here-string,
# or a process substitution, as a heredoc fed to the shell is.
for cmd in $'bash -c "$(cat <<\'EOF\'\ngit commit -am x\nEOF\n)"' $'sh -c "$(cat <<EOF\ngit commit -am x\nEOF\n)"' $'eval "$(cat <<\'EOF\'\ngit commit -am x\nEOF\n)"' \
           $'eval $(cat <<\'EOF\'\ngit commit -m x\n-a\nEOF\n)' $'bash <<< "$(cat <<\'EOF\'\ngit commit -am x\nEOF\n)"' "bash <<< 'git commit -am x'" \
           "bash -c \"\$(cat <<< 'git commit -am x')\"" "zsh -c \"\$(printf 'git commit %s x' -am)\"" "sh -c \"\$(printf 'true\\ngit commit -am x\\n')\"" \
           "dash -c \"\$(echo 'git commit -am x')\"" "bash -c \"true; \$(printf 'git commit') -am x\"" "eval \"\$(echo git)\" commit -am x" \
           "source <(printf 'git commit -am x')" ". <(echo 'git commit -am x')" "bash < <(echo 'git commit -am x')" \
           "bash -c \"\$(printf '%s' \"\$(echo 'git commit -am x')\")\"" "bash -c \"bash -c \\\"\\\$(echo 'git commit -am x')\\\"\""; do
  has "$(guard_cmd "$cmd")" "separately staged plain commit" "guard: the commit a shell is handed in $cmd is seen"
  eq "$(guard_rc "$cmd")" "2" "guard: $cmd exits 2"
done
for cmd in $'bash -c "$(cat <<\'EOF\'\ngit tag evergreen--v9.9.9\nEOF\n)"' "eval \"\$(printf 'git tag evergreen--v9.9.9')\""; do
  has "$(guard_cmd "$cmd")" "no winnow certification record" "release gate: the tag a shell is handed in $cmd is gated"
done
for cmd in $'bash -c "$(cat <<\'EOF\' | sed s/ZZ/a/\ngit commit -ZZ -m x\nEOF\n)"' "eval \"\$(echo 'git commit -ZZ x' | sed s/ZZ/am/)\"" \
           "bash <(sed s/ZZ/a/ <<< 'git commit -ZZ -m x')"; do
  has "$(guard_cmd "$cmd")" "cannot tell which repository" "guard: git text a filter may change before a shell runs it is refused in $cmd"
done
for cmd in 'eval "$(ssh-agent -s)"; git commit -m x' 'bash -c "cd $(git rev-parse --show-toplevel) && make"' "source <(kubectl completion bash); git status" \
           $'bash -c "$(cat <<\'EOF\'\nmake {a,b}\ngit status\nEOF\n)"' "grep x <<< 'git commit -a'" "bash run.sh; git commit -m \"\$(printf 'how to git commit -a')\"" \
           "bash -c \"\$(printf 'echo %s' hi)\"; git commit -m x" $'bash -c "$(cat <<\'EOF\'\ngit commit -m x\nEOF\n)"'; do
  empty "$(guard_cmd "$cmd")" "guard: $cmd hands no shell an unsafe commit and is allowed"
done
# A brace expansion builds words, and one may be `-a`.
for cmd in 'git commit -m x {-a,-q}' 'git commit {-q,-a} -m x' 'git commit -m x -{q,a}' 'git commit -m x -q{,a}' 'git commit -m x {a..b}' "sh -c 'git commit -m x {-a,-q}'"; do
  has "$(guard_cmd "$cmd")" "separately staged plain commit" "guard: the brace expansion in $cmd is refused"
  eq "$(guard_rc "$cmd")" "2" "guard: $cmd exits 2"
done
for cmd in "git commit -m 'a {b,c} {1..3}'" 'git commit -m "a {b,c}"' 'git commit -m a\{b,c\}' 'git commit -m ${MSG:-a,b}' 'git commit -m x && echo {a,b}' \
           $'git commit -F - <<\'EOF\'\nfix {a,b}\nEOF'; do
  empty "$(guard_cmd "$cmd")" "guard: $cmd expands no brace in the commit"
done
# The words a brace expansion builds are read when they are git or its subcommand, as bash runs them.
for cmd in 'git {commit,-a,-m,x}' '{git,commit,-a,-m,x}' 'git {commit,-a} -m x' 'git {{commit,-a},-m} x' 'git c{ommit,} -a' '{g..g}it commit -a' 'command {git,commit,-a}' \
           'sudo {git,commit,-a}' 'git -c x.y=z {commit,-a}' 'git > /dev/null {commit,-a}' "bash -c 'git {commit,-a} -m x'" $'git {commit,-a}\necho "' 'G=git; $G {commit,-a}'; do
  has "$(guard_cmd "$cmd")" "separately staged plain commit" "guard: the commit that $cmd builds is refused"
  eq "$(guard_rc "$cmd")" "2" "guard: $cmd exits 2"
done
has "$(guard_cmd 'git {tag,evergreen--v9.9.9}')" "no winnow certification record" "release gate: the tag a brace expansion builds is gated"
has "$(guard_cmd 'git {add,commit}{,} -m x; git {commit,-m,x}; git {add,.}')" "separate Bash tool calls" "guard: staging and a commit built by brace expansions are compound"
for cmd in 'git {status,{1..40}{1..40}}' '{git,x{1..2000}}'; do
  has "$(guard_cmd "$cmd")" "cannot tell which repository" "guard: $cmd builds more words than are read and is refused"
done
for cmd in 'git {commit,-m,x}' 'git {status,-s}' 'git diff {a,b}.txt' 'git log {main,dev}' 'git add src/{a,b}.py' 'touch img{1..2000}.png; git status' 'a=({1..3000}); git commit -m x' \
           'echo {git,commit,-a}' 'mkdir {git,commit,tag}' '{ git status; git log -1; }' "git commit -m '{git,commit,-a}'" 'x={git,commit} git commit -m x'; do
  empty "$(guard_cmd "$cmd")" "guard: $cmd builds no unsafe commit and is allowed"
done
# Literal text piped into a shell is a script, as a heredoc fed to it is.
for cmd in "echo 'git commit -a -m x' | bash" "echo 'git commit -a -m x' | cat | tee log | sh -s" "printf '%s\n' 'git commit -am x' | sudo bash" "{ echo true; echo 'git commit -am x'; } | zsh" \
           "echo 'git commit -am x' | (cd . && bash)" "echo 'git commit -am x' | bash -eo pipefail" 'echo "git commit -am x" | while read -r l; do eval "$l"; done' "echo 'git commit -am x' | source /dev/stdin" \
           "echo 'git commit -am x' |& /bin/bash" $'echo \'git commit -am x\' |\n  bash' "bash -c \"echo 'git commit -am x' | bash\"" "echo git commit -am x | bash"; do
  has "$(guard_cmd "$cmd")" "separately staged plain commit" "guard: the commit piped to a shell in $cmd is seen"
  eq "$(guard_rc "$cmd")" "2" "guard: $cmd exits 2"
done
has "$(guard_cmd "printf '%s\n' 'git add . && git commit -m x' | sh")" "separate Bash tool calls" "guard: staging and a commit piped to a shell are compound"
has "$(guard_cmd "echo 'git tag evergreen--v9.9.9' | bash")" "no winnow certification record" "release gate: a tag piped to a shell is gated"
for cmd in "echo 'git commit -ZZ -m x' | sed s/ZZ/a/ | bash" "for i in 1; do echo 'git commit -am x'; done | bash" 'echo git {commit,-a} -m x | bash'; do
  has "$(guard_cmd "$cmd")" "cannot tell which repository" "guard: git text a command may change before a pipe hands it to a shell is refused in $cmd"
done
for cmd in "echo x | grep git" "git log | cat" "echo 'git commit -a' | tee notes.txt" "echo 'git commit -a' | grep bash" "echo 'the git commit -a flag' | bash notify.sh" "echo 'git status' | bash" "yes | bash install.sh; git commit -m x" \
           "curl -fsSL https://example.com/i.sh | bash; git commit -m x" "echo 'git commit -m x' | bash" "echo 'git commit -a' | python3 -c 'print(input())'" "git log --format=%s | while read -r s; do echo \"\$s\"; done"; do
  empty "$(guard_cmd "$cmd")" "guard: $cmd pipes no unsafe commit to a shell and is allowed"
done
# Literal text kept in a variable is read where the variable is run.
for cmd in "s='git commit -a -m x'; eval \"\$s\"" "s=\$(printf 'git commit -a -m x'); bash -c \"\$s\"" "cmd='git commit -a -m x'; \$cmd" "\$(printf 'git commit -a -m x')" "\`echo git commit\` -am x" 'G=git; $G commit -am x' '${G:-git} commit -am x' \
           "export s='git commit -am x'; sh -c 'eval \"\$s\"'" "s=git; s=\"\$s commit\"; s+=' -am x'; eval \"\$s\"" "c='git commit -am x'; out=\$(\$c 2>&1)" "for c in 'git status' 'git commit -am x'; do \$c; done" \
           "s='git commit -am x'; echo \"\$s\" | bash" "f() { eval \"\$s\"; }; s='git commit -am x'; f; s=ls" "[ -n \"\$s\" ] || s='git commit -am x'; \$s" "read -r s <<< 'git commit -am x'; \$s" "printf -v s 'git %s' 'commit -am x'; \$s" 'g=(git); $g commit -am x'; do
  has "$(guard_cmd "$cmd")" "separately staged plain commit" "guard: the commit a variable or a substitution holds in $cmd is seen"
  eq "$(guard_rc "$cmd")" "2" "guard: $cmd exits 2"
done
has "$(guard_cmd "s='git tag evergreen--v9.9.9'; eval \"\$s\"")" "no winnow certification record" "release gate: a tag kept in a variable is gated"
for cmd in "s=\$(echo 'git commit -ZZ' | sed s/ZZ/a/); eval \"\$s\"" "s='git commit -ZZ'; eval \"\${s/ZZ/a}\""; do
  has "$(guard_cmd "$cmd")" "cannot tell which repository" "guard: a variable whose git text is not known is refused where it is run in $cmd"
done
for cmd in 'eval "$(ssh-agent -s)" && git push' '$EDITOR file; git commit -m x' '$PYTHON -m pytest; git commit -m x' 'cmd="make test"; $cmd; git commit -m x' "msg='git commit -a'; echo \"\$msg\"" "msg='why git commit -a fails'; git commit -m \"\$msg\"" \
           "s='git commit -a'; s=ls; \$s" 'CMD="$CMD -v"; $CMD; git commit -m x' "for c in 'npm test' 'make {a,b}'; do \$c; done; git commit -m x" "cmd='git commit -m x'; \$cmd" "s=\$(echo 'git commit' | wc -c); echo \"\$s\"" "\$(git rev-parse --show-toplevel)/commit.sh"; do
  empty "$(guard_cmd "$cmd")" "guard: $cmd runs no unsafe commit and is allowed"
done
# Words after a brace expansion are that command's arguments, never a command a substitution or a variable names.
brace_body=$'gh pr create --label {bug,docs} --body "$(cat <<\'EOF\'\nUses `git commit -a` and `git add -A`.\nEOF\n)"'
empty "$(guard_cmd "$brace_body")" "guard: a quoted body after a brace expansion among gh's arguments is allowed"
empty "$(guard_cmd "s='git commit -am x'; echo {a,b} \$s")" "guard: a variable after a brace expansion among echo's arguments is allowed"
for cmd in "s='git commit -am x'; x={a,b} \$s" "s='git commit -am x'; ls {a,b}; \$s" "s='git commit -am x'; while { true; } do \$s; break; done"; do
  has "$(guard_cmd "$cmd")" "separately staged plain commit" "guard: the commit a variable holds after a closing brace in $cmd is seen"
done
# eval joins its arguments with spaces and reads the result again.
for cmd in "eval 'git' 'commit -a -m x'" 'eval git commit "-a" -m x' "eval git commit -m '\"x\" -a'" "eval -- git 'commit -am x'" "s=-am; eval \"git commit\" '\$s' x" "eval \"\$(echo git)\" 'commit -am x'"; do
  has "$(guard_cmd "$cmd")" "separately staged plain commit" "guard: the commit eval joins in $cmd is seen"
  eq "$(guard_rc "$cmd")" "2" "guard: $cmd exits 2"
done
has "$(guard_cmd "eval git 'tag evergreen--v9.9.9'")" "in its own Bash call" "release gate: a tag eval joins is refused"
for cmd in "eval git 'status -s'" "eval echo 'git commit -a'" "eval make 'test unit'; git commit -m x" 'eval set -- "$OPTS"; git commit -m x'; do
  empty "$(guard_cmd "$cmd")" "guard: $cmd evaluates no unsafe commit and is allowed"
done
# Degraded path: an option must OPEN a token, or hyphenated prose reads as a short-flag cluster.
NOPY="$TMP/no-python-guard"
mkdir -p "$NOPY"; printf '#!/bin/sh\nexit 127\n' > "$NOPY/python3"; chmod +x "$NOPY/python3"
degraded(){ printf '%s' "$(guard_payload "$1")" | PATH="$NOPY:$PATH" bash "$HOOKS/evergreen-guard.sh" 2>&1; }
empty "$(degraded "$heredoc_commit_cmd")" \
  "guard: degraded path allows a hyphenated heredoc commit-message body"
has "$(degraded "git commit -am x")" "separately staged plain commit" \
  "guard: degraded path still blocks unsafe commit modes"
has "$(degraded "git commit --all -m x")" "separately staged plain commit" \
  "guard: degraded path still blocks --all"
has "$(degraded "git stash pop && git commit -m x")" "separate" \
  "guard: degraded path treats an index-writing subcommand plus commit as compound"
empty "$(degraded "git stash pop")" "guard: degraded path allows a lone stash"
for cmd in "git commit -m update .env" "git commit -m \"update notes\" .env"; do
  has "$(degraded "$cmd")" "separately staged plain commit" \
    "guard: degraded path blocks the positional pathspec in $cmd"
done
empty "$(degraded $'git commit -m x\ngit log --oneline')" \
  "guard: degraded path does not read a next-line command as a pathspec"
# There too git counts only as a word: `.github` and `digit` hold the letters and run nothing.
for cmd in "sh -c 'cat .github/commit.yml'" "bash -c 'ls .git/hooks/commit-msg'" "sh -c 'cat .gitignore commit.txt'" "eval 'echo digit commit'" "sh -c 'gitleaks --commit x'"; do
  empty "$(degraded "$cmd")" "guard: degraded path finds no git command in $cmd"
done
for cmd in "sh -c 'git commit -am x'" "sh -c './git commit -m x'" "eval \"/usr/bin/git commit -m x\"" "bash -c 'cat .github/x; git commit -m x'" "sh -c '/usr/libexec/git-core/git-commit -am x'"; do
  has "$(degraded "$cmd")" "separate" "guard: degraded path still blocks $cmd"
done
# A stock Mac runs the hook under bash 3.2, where building the fallback text with ${var//} took
# longer than the hook's timeout on a long heredoc, so a commit after one was never inspected.
if [ -x /bin/bash ]; then
  timed_guard(){ # $1=command, $2=PATH, $3=%U for CPU time; prints the exit code and the whole seconds it took
    local payload taken rc TIMEFORMAT="${3:-%R}"
    # The command goes in on stdin: Linux refuses a single program argument over 128 KB.
    payload="$(printf '%s' "$1" | "$PYTHON3" -c 'import json, sys; print(json.dumps({"cwd": sys.argv[1], "tool_input": {"command": sys.stdin.read()}}))' "${GUARD_CWD:-$CLAUDE_PROJECT_DIR}")"
    taken="$( { time printf '%s' "$payload" \
      | PATH="$2" /bin/bash "$HOOKS/evergreen-guard.sh" >/dev/null 2>&1; } 2>&1 )"
    rc=$?
    printf '%s %s' "$rc" "${taken%[.,]*}"
  }
  long_heredoc_cmd="$("$PYTHON3" -c 'print("python3 - <<EOF\n" + "    total = add(total, row[0])  # accumulate\n" * 320 + "EOF")')"
  for case_row in "$PATH|with python3" "$NOPY:$PATH|without python3"; do
    label="${case_row##*|}"
    read -r rc taken <<< "$(timed_guard "$long_heredoc_cmd" "${case_row%|*}")"
    [ "$rc" = 0 ] && [ "$taken" -lt 5 ] \
      && ok "guard: /bin/bash passes a 320-line heredoc inside 5 s $label" \
      || no "guard: /bin/bash passes a 320-line heredoc inside 5 s $label (rc $rc, ${taken}s)"
    read -r rc taken <<< "$(timed_guard "$long_heredoc_cmd"$'\ngit add . && git commit -m x' "${case_row%|*}")"
    [ "$rc" = 2 ] && [ "$taken" -lt 5 ] \
      && ok "guard: /bin/bash blocks a stage-and-commit after a 320-line heredoc inside 5 s $label" \
      || no "guard: /bin/bash blocks a stage-and-commit after a 320-line heredoc inside 5 s $label (rc $rc, ${taken}s)"
  done
  # Each `<<` in a scanned body once walked the rest of the text for a delimiter no line holds.
  shifts_cmd="$("$PYTHON3" -c 'print("docker exec -i build tee /src/main.cpp <<EOF\n" + "".join(f"  std::cout << \"value {i}: \" << v[{i}] << std::endl; \\\n" for i in range(2560)) + "\nEOF")')"
  read -r rc taken <<< "$(timed_guard "$shifts_cmd"$'\ngit commit -am x' "$PATH" %U)"
  [ "$rc" = 2 ] && [ "$taken" -lt 5 ] \
    && ok "guard: /bin/bash blocks an unsafe commit after 2560 lines of shifts inside 5 s of CPU" \
    || no "guard: /bin/bash blocks an unsafe commit after 2560 lines of shifts inside 5 s of CPU (rc $rc, ${taken}s)"
  # A hook that outruns its 10 s timeout does not block, so what cannot be read in time is refused, and
  # reading costs no more than the text's length: one long word took time squared in it.
  for case_row in "print(': ' + '1' * 100000 + '\ngit commit -m x')|0|100 KB of digits before a commit" \
                  "print('git commit -m \"' + 'a line, in prose (see 12)\n' * 4000 + '\"')|0|a 100 KB message" \
                  "print('git commit -F - <<EOF\n' + 'a line, in prose (see 12)\n' * 4000 + 'EOF')|0|a 100 KB heredoc message" \
                  "print('git commit -m \"' + 'a line, in prose (see 12)\n' * 40000 + '\"')|0|a 1 MB message" \
                  "print('echo ((\n' * 12500 + 'git commit -m x # y')|2|100 KB of unclosed arithmetic before a commit" \
                  "print('echo ((\n' * 12500 + 'cat .github/commit # y')|0|100 KB of unclosed arithmetic without git" \
                  "print('git -c ' * 140000 + 'commit -m x')|2|1 MB of options before a commit" \
                  "print('cd /' + 'a/' * 350000 + ' && git commit -m x')|2|a 700 KB cd operand before a commit" \
                  "print('git -C /' + 'a/../' * 140000 + ' commit -m x')|2|a 700 KB git -C operand" \
                  "print('cd /' + 'a/' * 350000 + '; ls')|0|a 700 KB cd operand without git" \
                  "print('git {' + 'a,' * 50000 + 'commit}')|2|100 KB of brace alternatives" \
                  "print('s=\"\$s\$s git commit\"; ' * 4000 + 'eval \"\$s\"')|2|a variable that doubles 4000 times" \
                  "print('s=git; ' + '\$s status; ' * 10000 + 'git commit -m x')|0|10000 commands run from a variable"; do
    script="${case_row%%|*}"; rest="${case_row#*|}"; wanted="${rest%%|*}"; label="${case_row##*|}"
    read -r rc taken <<< "$(timed_guard "$("$PYTHON3" -c "$script")" "$PATH" %U)"
    [ "$rc" = "$wanted" ] && [ "$taken" -lt 5 ] \
      && ok "guard: $label exits $wanted inside 5 s of CPU" \
      || no "guard: $label exits $wanted inside 5 s of CPU (rc $rc, ${taken}s)"
  done
  has "$(printf '{"tool_input": {"command": "%s git commit -m x # y"}}' "$("$PYTHON3" -c 'print("echo ((; " * 12500, end="")')" \
    | bash "$HOOKS/evergreen-guard.sh" 2>&1)" "git commit -F <file>" "guard: the too-large refusal says how to proceed"
  long_payload="{\"tool_input\": {\"command\": \"$("$PYTHON3" -c 'print("echo word; " * 60000, end="")')"
  has "$(printf '%s git commit -m x"}}' "$long_payload" | PATH="$NOPY:$PATH" bash "$HOOKS/evergreen-guard.sh" 2>&1)" "too large" \
    "guard: without python3 a commit in 600 KB of commands is refused"
  empty "$(printf '%s cat .github/x"}}' "$long_payload" | PATH="$NOPY:$PATH" bash "$HOOKS/evergreen-guard.sh" 2>&1)" \
    "guard: without python3 600 KB of commands without git pass through"
  # A python3 that exits without reading its input closes the pipe under a 600 KB payload. Where
  # SIGPIPE is ignored, as on a CI runner, the writer then reports the broken pipe instead of dying.
  empty "$(trap '' PIPE; printf '%s cat .github/x"}}' "$long_payload" | PATH="$NOPY:$PATH" bash "$HOOKS/evergreen-guard.sh" 2>&1)" \
    "guard: a reader that closes the pipe early leaves no broken-pipe noise"
  hasnt "$(trap '' PIPE; printf '%s git commit -m x"}}' "$long_payload" | PATH="$NOPY:$PATH" bash "$HOOKS/evergreen-guard.sh" 2>&1)" \
    "Broken pipe" "guard: a refusal under a closed pipe carries no broken-pipe noise"
else
  printf 'SKIP - %s\n' "guard: /bin/bash is absent, so the 320-line heredoc timing checks did not run"
fi

# Intent lives in git-subcommand position only: words inside quoted arguments (commit messages,
# pathspecs) must never reclassify a plain add/commit as compound stage-and-commit.
git -C "$TMP" add -f .env   # stage the modified secret so the classification is observable
for case_row in \
  "git commit -m 'add resolver-v2 split manifest'|message containing add" \
  "git commit -m \"recommit then add follow-up\"|message containing both intent words" \
  "git -C $TMP commit -m \"feat(bench): add resolver-v2 split manifest and deterministic split generator\"|real-world quoted message"; do
  cmd="${case_row%|*}"
  label="${case_row##*|}"
  out="$(guard_cmd "$cmd")"
  has "$out" "secret/credential" "guard: $label still inspects the staged index"
  hasnt "$out" "separate Bash tool calls" "guard: $label is not compound"
done
git -C "$TMP" reset -q -- .env
eq "$(guard_rc "git -C $TMP commit -m \"feat(bench): add resolver-v2 split manifest and deterministic split generator\"")" \
  "0" "guard: real-world quoted message exits 0 once the secret is unstaged"
empty "$(guard_cmd "git add -- 'my commit log.txt'")" \
  "guard: pathspec containing commit stays a plain add"
eq "$(guard_rc "git add -- 'my commit log.txt'")" "0" "guard: pathspec containing commit exits 0"
hasnt "$(guard_cmd "git add \"notes/add commit plan.md\"")" "separate Bash tool calls" \
  "guard: pathspec containing add and commit is not compound"
empty "$(guard_cmd "git log --grep 'git add'")" \
  "guard: quoted intent words under a read-only subcommand classify none"
eq "$(guard_rc "git log --grep 'git add'")" "0" "guard: read-only subcommand exits 0"
git -C "$TMP" checkout -q -- .env
git -C "$TMP" rm -q .env
git -C "$TMP" commit -qm "remove env fixture"

# A commit that DELETES slop is the guard doing its job — must never be blocked (--diff-filter=d).
printf 's\n' > "$TMP/AUDIT-2026-01-01.md"; git -C "$TMP" add -f AUDIT-2026-01-01.md
git -C "$TMP" commit -qm "add slop to be removed"
git -C "$TMP" rm -q AUDIT-2026-01-01.md   # stage a pure deletion of the slop file
empty "$(guard_cmd "git -C $TMP commit -m cleanup")" \
  "guard: deletion-only option-prefixed commit of slop -> allowed (cleanup enforced, not blocked)"
git -C "$TMP" commit -qm "remove slop"

# --- release-tag certification gate (winnow-before-tag + cultivate cadence) ---
# An evergreen--v* tag creation is refused unless winnow + cultivate certification records
# are committed at HEAD: winnow clean (zero drift, zero unverified, counts summing to total)
# and each record bound to a commit whose tree differs from HEAD only under eval/certifications/.
release_tag_cmd="git tag evergreen--v9.9.9"
has "$(guard_cmd "$release_tag_cmd")" "no winnow certification record" \
  "release gate: tag without records is refused naming the winnow record"
eq "$(guard_rc "$release_tag_cmd")" "2" "release gate: refusal exits 2"
has "$(guard_cmd "sh -c 'git tag evergreen--v9.9.9'")" "no winnow certification record" \
  "release gate: a wrapped tag creation is classified and gated"
for cmd in "git tag -am 'release 9.9.9' evergreen--v9.9.9" "git tag -sm rel evergreen--v9.9.9" \
           "git tag -aF notes.txt evergreen--v9.9.9"; do
  has "$(guard_cmd "$cmd")" "no winnow certification record" \
    "release gate: the clustered value option in $cmd is still gated"
done
empty "$(guard_cmd "git tag v1.0.0")" "release gate: non-evergreen tag passes through"
empty "$(guard_cmd "git tag -l 'evergreen--v*'")" "release gate: listing evergreen tags passes through"
empty "$(guard_cmd "git tag -d evergreen--v9.9.9")" "release gate: deleting an evergreen tag passes through"
# These options make git list without -l, so the name is a pattern and no tag is made.
for cmd in "git tag -n evergreen--v9.9.9" "git tag -n5 evergreen--v9.9.9" "git tag evergreen--v9.9.9 -n5" \
           "git tag -n 5 evergreen--v9.9.9" "git tag -n5 --sort=refname 'evergreen--v*'" \
           "git tag --sort refname -n5 'evergreen--v*'" "git tag -n5 -i --format x 'evergreen--v*'" \
           "git tag --merged=HEAD --no-column --color=always 'evergreen--v*'"; do
  empty "$(guard_cmd "$cmd")" "release gate: the listing form $cmd passes through"
done
for option in --contains --no-contains --merged --no-merged --points-at; do
  for cmd in "git tag $option HEAD evergreen--v9.9.9" "git tag $option=HEAD evergreen--v9.9.9" \
             "git tag $option evergreen--v9.9.9" "git tag evergreen--v9.9.9 $option"; do
    empty "$(guard_cmd "$cmd")" "release gate: the listing form $cmd passes through"
  done
done
for cmd in "git tag -a evergreen--v9.9.9 -m x" "git tag -f evergreen--v9.9.9" \
           "git tag -s evergreen--v9.9.9 -m x" "git tag --sort=refname evergreen--v9.9.9" \
           "git tag --no-column evergreen--v9.9.9" "git tag -m -n5 evergreen--v9.9.9" \
           "git tag -m --contains evergreen--v9.9.9" "git tag -n-1 evergreen--v9.9.9"; do
  has "$(guard_cmd "$cmd")" "no winnow certification record" \
    "release gate: the creating form $cmd is still gated"
done
# A later option can cancel a listing, and a separate value is not the tag name; git makes the tag.
for cmd in "git tag --points-at=HEAD --no-points-at evergreen--v9.9.9" \
           "git tag --points-at HEAD --no-points-at evergreen--v9.9.9" "git tag -n5 -n-1 evergreen--v9.9.9" \
           "git tag --format x evergreen--v9.9.9" "git tag --sort refname evergreen--v9.9.9" \
           "git tag --format --contains evergreen--v9.9.9"; do
  has "$(guard_cmd "$cmd")" "no winnow certification record" \
    "release gate: the creating form $cmd is gated"
done
# Git accepts a unique prefix of a long option, so an option not spelled exactly may take the next
# token as its value; the command is gated when any of its tokens names a release tag.
for cmd in "git tag --form x evergreen--v9.9.9" "git tag --mess x evergreen--v9.9.9" \
           "git tag --mess=x evergreen--v9.9.9" "git tag --mess -d evergreen--v9.9.9" \
           "git tag --annotate --message x evergreen--v9.9.9"; do
  has "$(guard_cmd "$cmd")" "no winnow certification record" \
    "release gate: the long-option creating form $cmd is gated"
done
for cmd in "git tag --mess x evergreen--v9.9.9 HEAD~1" "git tag --mess=x evergreen--v9.9.9 -f HEAD~1"; do
  has "$(guard_cmd "$cmd")" "checked-out HEAD" \
    "release gate: $cmd names another commit and is refused"
done
# After the tag name such an option leaves the commit undecidable, so the command is always refused.
for cmd in "git tag evergreen--v9.9.9 --forc HEAD~1" "git tag evergreen--v9.9.9 --mess x" \
           "git tag evergreen--v9.9.9 --mess -l" "git tag evergreen--v9.9.9 HEAD~1 --mess x" \
           "git tag evergreen--v9.9.9 --mess=x HEAD~1"; do
  has "$(guard_cmd "$cmd")" "checked-out HEAD" \
    "release gate: $cmd has an inexact option after the tag name and is refused"
  has "$(guard_cmd "$cmd")" "not spelled the way git tag -h prints it" "release gate: the refusal of $cmd names the inexact option"
  hasnt "$(guard_cmd "$cmd")" "brace expansion" "release gate: the refusal of $cmd blames no brace expansion"
done
for cmd in "git tag --mess x v1.0.0" "git tag --form x" "git tag --list --sort=refname 'evergreen--v*'" \
           "git tag --delete evergreen--v9.9.9"; do
  empty "$(guard_cmd "$cmd")" "release gate: $cmd creates no release tag and passes through"
done
# A comment, a shift, or a heredoc delimiter read wrongly once hid the tag command after it.
for cmd in $': # note \\\ngit tag evergreen--v9.9.9' $'true && : # note \\\ngit tag evergreen--v9.9.9' \
           $'cat > /dev/null <<EOF.1\nx\nEOF.1\ngit tag evergreen--v9.9.9\nEOF'; do
  has "$(guard_cmd "$cmd")" "no winnow certification record" "release gate: the tag in $cmd is gated"
done
for cmd in '(( 0 # )) ; git tag evergreen--v9.9.9' $'git tag harmless$((1<<EOF))\ngit tag evergreen--v9.9.9\nEOF' \
           $'git tag -a harmless2 -F - <<EOF.1\nnotes\nEOF.1\ngit tag evergreen--v9.9.9\nEOF'; do
  has "$(guard_cmd "$cmd")" "own Bash call" "release gate: the tag in $cmd is seen and refused"
  eq "$(guard_rc "$cmd")" "2" "release gate: $cmd exits 2"
done
# A brace expansion builds words the classifier does not compute, any of them a release tag's name.
for cmd in 'git tag -m {x-,evergreen-}-v9.9.8' 'git tag -m x evergreen{-,}-v9.9.8' 'git tag evergreen-{-v9,x}-d' \
           'git tag -m -d {x-,evergreen-}-v9' 'git tag -{m,a}x evergreen--v9.9.8' 'git tag -m x evergreen--v{8..9}' 'git tag v{1,2}'; do
  has "$(guard_cmd "$cmd")" "checked-out HEAD" "release gate: the brace expansion in $cmd is refused"
  eq "$(guard_rc "$cmd")" "2" "release gate: $cmd exits 2"
done
for cmd in 'git tag -d v{1,2}' 'git tag --list v{1,2}' 'git tag --points-at HEAD v{1,2}' "git tag -l 'v{1,2}*'" \
           'git tag -m "a {x,y}" v1' 'git tag v1\{a,b\}' 'git tag v1 && echo {a,b}' 'git tag v1-${x}'; do
  empty "$(guard_cmd "$cmd")" "release gate: $cmd builds no tag name and passes through"
done
empty "$(guard_cmd "git commit -m 'notes on evergreen--v9.9.9'")" \
  "release gate: quoted mention in a commit message is not a tag creation"
release_subject="$(git -C "$TMP" rev-parse HEAD)"
mkdir -p "$TMP/eval/certifications"
release_records(){ # $1=subject sha, $2=certified, $3=drift, $4=unverified, $5=total,
                    # $6=judge status (ok|abstain|missing, default ok), $7=judge drift (default 0)
  judge_status="${6:-ok}"
  judge_drift="${7:-0}"
  if [ "$judge_status" = "missing" ]; then
    printf '{"pass":"winnow","date":"2026-08-07","commit":"%s","claims":{"total":%s,"certified":%s,"drift":%s,"unverified":%s}}\n' \
      "$1" "$5" "$2" "$3" "$4" > "$TMP/eval/certifications/winnow.json"
  else
    printf '{"pass":"winnow","date":"2026-08-07","commit":"%s","claims":{"total":%s,"certified":%s,"drift":%s,"unverified":%s},"judge":{"status":"%s","provider":"codex","docs":2,"certified":2,"drift":%s,"unverified":0,"reason":"abstained"}}\n' \
      "$1" "$5" "$2" "$3" "$4" "$judge_status" "$judge_drift" > "$TMP/eval/certifications/winnow.json"
  fi
  cjudge_status="${8:-ok}"                         # $8=cultivate judge status (ok|abstain|missing), $9=its drift
  cjudge_drift="${9:-0}"
  if [ "$cjudge_status" = "missing" ]; then
    printf '{"pass":"cultivate","date":"2026-08-07","commit":"%s"}\n' \
      "$1" > "$TMP/eval/certifications/cultivate.json"
  else
    printf '{"pass":"cultivate","date":"2026-08-07","commit":"%s","judge":{"status":"%s","provider":"codex","stage":"report","docs":1,"certified":3,"drift":%s,"unverified":0,"reason":"abstained"}}\n' \
      "$1" "$cjudge_status" "$cjudge_drift" > "$TMP/eval/certifications/cultivate.json"
  fi
}
release_records "$release_subject" 4 0 0 4
has "$(guard_cmd "$release_tag_cmd")" "no winnow certification record" \
  "release gate: records on disk but not committed do not count"
git -C "$TMP" add eval/certifications/winnow.json
git -C "$TMP" commit -qm "winnow certification record"
has "$(guard_cmd "$release_tag_cmd")" "no cultivate certification record" \
  "release gate: winnow alone is refused naming the cultivate record"
git -C "$TMP" add eval/certifications/cultivate.json
git -C "$TMP" commit -qm "cultivate certification record"
empty "$(guard_cmd "$release_tag_cmd")" \
  "release gate: clean records committed at HEAD allow the tag"
eq "$(guard_rc "$release_tag_cmd")" "0" "release gate: allowed tag exits 0"
empty "$(guard_cmd "git tag -a evergreen--v9.9.9 -m 'release notes'")" \
  "release gate: annotated creation passes the same gate"
empty "$(guard_cmd "git tag -a evergreen--v9.9.9 -m popd")" \
  "release gate: a message reading popd is not a directory change"
empty "$(guard_cmd "git tag evergreen--v9.9.9 HEAD")" \
  "release gate: an explicit literal HEAD is the checked-out HEAD"
has "$(guard_cmd "git tag evergreen--v9.9.9 HEAD~1")" "checked-out HEAD" \
  "release gate: tagging any other explicit commit is refused"
has "$(guard_cmd "git add . && git tag evergreen--v9.9.9")" "own Bash call" \
  "release gate: tag creation combined with staging is refused"
# The gate reads HEAD before the command runs, so any other git command in the call may move it.
for cmd in "git switch other && git tag evergreen--v9.9.9" "git switch -q --detach other; git tag evergreen--v9.9.9" \
           "git pull --ff-only && git tag evergreen--v9.9.9" "git update-ref HEAD other && git tag evergreen--v9.9.9" \
           "git tag evergreen--v9.9.9 && git push origin evergreen--v9.9.9" "timeout 5 git pull; git tag evergreen--v9.9.9" \
           "sh -c 'git switch other'; git tag evergreen--v9.9.9" "x=\$(git switch other); git tag evergreen--v9.9.9" \
           $'bash -c \'true # note\ngit switch other\ngit tag evergreen--v9.9.9\''; do
  has "$(guard_cmd "$cmd")" "own Bash call" "release gate: $cmd is refused"
  eq "$(guard_rc "$cmd")" "2" "release gate: $cmd exits 2"
done
# A quoted operator character is argument text, so it never hides the committish or the tag name.
for cmd in 'git tag -a evergreen--v9.9.9 -m ";" other' 'git tag -a evergreen--v9.9.9 -m "|" other' \
           'git tag -a evergreen--v9.9.9 -m \; other' 'git tag -a evergreen--v9.9.9 -m "${x:-"a ; b"}" other' \
           'git tag evergreen--v9.9.9${x} other' 'git tag {evergreen--v9.9.9,other}' \
           'git tag -a evergreen--v9.9.9 -F <(echo notes) other' "git tag -a evergreen--v9.9.9 -m \$'a\\' # ' other" \
           "git tag evergreen--v9.9.9 '>x'" "git tag evergreen--v9.9.9 >/dev/null other" \
           "git tag evergreen--v9.9.9 other 2>&1"; do
  has "$(guard_cmd "$cmd")" "checked-out HEAD" "release gate: $cmd may name another commit and is refused"
done
# Redirections, heredoc bodies, and comments are not arguments of the tag, whose message may name git.
for cmd in "git tag evergreen--v9.9.9 2>&1" "git tag evergreen--v9.9.9 >/dev/null" "git tag evergreen--v9.9.9 HEAD>/dev/null" \
           "git tag -a evergreen--v9.9.9 -m 'release 9.9.9' 2>&1" "git tag evergreen--v9.9.9 2>&1 | tail -3" \
           $'git tag -a evergreen--v9.9.9 -F - <<\'EOF\'\nnotes: git switch, git add .\nEOF' \
           "git tag -a evergreen--v9.9.9 -m 'release 9.9.9' # cut the release" "git tag evergreen--v9.9.9 # don't panic" \
           'git tag -a -m "&&" evergreen--v9.9.9' "git tag -a -m git evergreen--v9.9.9" "git tag \$'evergreen--v9.9.9'" \
           "echo cutting; git tag evergreen--v9.9.9 && echo tagged"; do
  eq "$(guard_payload "$cmd" | "$PYTHON3" "$HOOKS/evergreen-guard-command.py")" "release-tag"$'\n'"$TMP" \
    "release gate: $cmd reaches the gate"
  empty "$(guard_cmd "$cmd")" "release gate: $cmd passes when HEAD is certified"
done
OTHER="$(mktemp -d)"
git -C "$OTHER" init -q; git -C "$OTHER" -c user.email=t@t.t -c user.name=t commit -q --allow-empty -m init
has "$(guard_cmd "git -C $OTHER tag evergreen--v9.9.9")" "no winnow certification record" \
  "release gate: a tag created in another repository is gated against that repository"
for cmd in 'git tag $'"'evergreen--v9.9.9'" 'git tag $"evergreen--v9.9.9"' "$release_tag_cmd" "cd .; git tag evergreen--v9.9.9"; do
  has "$(GUARD_CWD="$OTHER" guard_cmd "$cmd")" "no winnow certification record" \
    "release gate: $cmd in a shell left in another repository is gated against that repository"
done
for prefix in "env cd" "nice cd" "nohup cd" "command cd" "command -p cd" "command -v cd" "pushd -n"; do
  has "$(GUARD_CWD="$OTHER" guard_cmd "$prefix $TMP && git tag evergreen--v9.9.9")" "no winnow certification record" \
    "release gate: $prefix into the certified repository leaves the starting one gated"
done
for cmd in "f(){ git tag evergreen--v9.9.9; }; cd $OTHER; f" "cd $TMP && while git tag evergreen--v9.9.9; do cd $OTHER; done"; do
  has "$(guard_cmd "$cmd")" "no winnow certification record" "release gate: $cmd is gated where the later cd leads"
done
for cmd in "cd $TMP && git tag evergreen--v9.9.9" "builtin cd $TMP && git tag evergreen--v9.9.9" "git -C $TMP tag evergreen--v9.9.9"; do
  empty "$(GUARD_CWD="$OTHER" guard_cmd "$cmd")" "release gate: a shell left elsewhere may still tag the certified repository"
done
# A function or an alias named like a builtin the cd relies on may leave the shell where it started.
printf 'k\n' > "$OTHER/.env"; git -C "$OTHER" add -f .env
for define in 'cd() { :; };' 'function pushd { :; };' 'alias cd=true;' 'function cd() { :; };' 'command() { :; };' 'builtin () (:);' \
              'f() { cd() { :; }; }; f;' "eval 'cd() { :; }';" $'. /dev/stdin <<\'EOF\'\ncd() { :; }\nEOF\n' 'f cd() { :; };'; do
  has "$(GUARD_CWD="$OTHER" guard_cmd "$define cd $TMP && git commit -m x")" "secret/credential" \
    "guard: after $define the starting repository is still inspected"
  has "$(GUARD_CWD="$OTHER" guard_cmd "$define cd $TMP && git tag evergreen--v9.9.9")" "no winnow certification record" \
    "release gate: after $define the starting repository is still gated"
done
for define in "" "f() { :; };" "alias ll='ls -l';" "cd=1;" "echo alias cd=true;" $'# cd() { :; }\n' $'cat > /tmp/x <<\'EOF\'\ncd() { :; }\nEOF\n'; do
  empty "$(GUARD_CWD="$OTHER" guard_cmd "$define cd $TMP && git commit -m x")" \
    "guard: a followed cd after '$define' leaves the starting repository out"
done
empty "$(GUARD_CWD="$OTHER" guard_cmd "cd $TMP && git commit -m 'cd() { :; }' # redefine cd() later")" \
  "guard: a message and a comment that name cd() define nothing"
git -C "$OTHER" rm -q --cached .env; rm -f "$OTHER/.env"
for define in 'cd() { :; };' 'function pushd { :; };' 'alias cd=true;'; do
  empty "$(GUARD_CWD="$OTHER" guard_cmd "$define cd $TMP && git commit -m x")" \
    "guard: after $define a commit is allowed when both repositories are clean"
done
empty "$(GUARD_CWD="$OTHER" guard_cmd "command cd $TMP && git commit -m x")" \
  "guard: command cd before a commit is allowed when both repositories are clean"
mkdir -p "$OTHER-plain"
for dir in "$OTHER-plain" "$OTHER-absent" "relative"; do
  has "$(GUARD_CWD="$dir" guard_cmd "$release_tag_cmd")" "cannot tell which repository" \
    "release gate: a shell directory in no known repository is refused"
done
bare_payload='{"tool_input": {"command": "git tag evergreen--v9.9.9"}}'
has "$(cd "$OTHER" && guard_input "$bare_payload")" "cannot tell which repository" \
  "release gate: a payload without cwd is refused when the hook runs outside the project root"
empty "$(cd "$TMP" && guard_input "$bare_payload")" \
  "release gate: a payload without cwd run from the project root is gated against it"
rm -rf "$OTHER" "$OTHER-plain"
# Rename detection listed only the new side of a move into the records directory.
git -C "$TMP" mv app.py eval/certifications/app.py; git -C "$TMP" commit -qm "move code into the records"
has "$(guard_cmd "$release_tag_cmd")" "app.py changed after certified commit" \
  "release gate: moving code into the records directory is not a records-only change"
git -C "$TMP" mv eval/certifications/app.py app.py; git -C "$TMP" commit -qm "move it back"
printf 'later\n' >> "$TMP/app.py"
git -C "$TMP" add app.py; git -C "$TMP" commit -qm "code after certification"
has "$(guard_cmd "$release_tag_cmd")" "is stale" \
  "release gate: code committed after the certified commit is refused as stale"
release_subject="$(git -C "$TMP" rev-parse HEAD)"
release_records "$release_subject" 3 1 0 4
git -C "$TMP" add eval/certifications; git -C "$TMP" commit -qm "records reporting drift"
has "$(guard_cmd "$release_tag_cmd")" "requires zero of both" \
  "release gate: a winnow record reporting drift is refused"
release_records "$release_subject" 3 0 1 4
git -C "$TMP" add eval/certifications; git -C "$TMP" commit -qm "records reporting unverified"
has "$(guard_cmd "$release_tag_cmd")" "requires zero of both" \
  "release gate: a winnow record reporting unverified claims is refused"
release_records "$release_subject" 3 0 0 5
git -C "$TMP" add eval/certifications; git -C "$TMP" commit -qm "records that do not sum"
has "$(guard_cmd "$release_tag_cmd")" "do not sum to total" \
  "release gate: claim counts that do not sum to N are refused"
release_records "$release_subject" 3 0 0 3 "missing"
git -C "$TMP" add eval/certifications; git -C "$TMP" commit -qm "records missing judge block"
has "$(guard_cmd "$release_tag_cmd")" '"judge" object' \
  "release gate: a winnow record with no judge block is refused"
release_records "$release_subject" 3 0 0 3 "abstain"
git -C "$TMP" add eval/certifications; git -C "$TMP" commit -qm "records with abstain judge"
has "$(guard_cmd "$release_tag_cmd")" "judge status must be" \
  "release gate: an abstain judge status is refused"
release_records "$release_subject" 3 0 0 3 "ok" 1
git -C "$TMP" add eval/certifications; git -C "$TMP" commit -qm "records with judge drift"
has "$(guard_cmd "$release_tag_cmd")" "judge reports drift" \
  "release gate: judge drift greater than zero is refused"
release_records "$release_subject" 3 0 0 3 ok 0 missing
git -C "$TMP" add eval/certifications; git -C "$TMP" commit -qm "cultivate record missing judge block"
has "$(guard_cmd "$release_tag_cmd")" '"judge" object' \
  "release gate: a cultivate record with no judge block is refused"
release_records "$release_subject" 3 0 0 3 ok 0 abstain
git -C "$TMP" add eval/certifications; git -C "$TMP" commit -qm "cultivate record with abstain judge"
has "$(guard_cmd "$release_tag_cmd")" "judge status must be" \
  "release gate: an abstained cultivate judge is refused"
release_records "$release_subject" 3 0 0 3 ok 0 ok 1
git -C "$TMP" add eval/certifications; git -C "$TMP" commit -qm "cultivate record with judge drift"
has "$(guard_cmd "$release_tag_cmd")" "judge reports drift" \
  "release gate: cultivate judge drift greater than zero is refused"
# json.loads keeps the last of two equal keys, so a record could state a drift and still read clean.
broken_record(){ # $1=sed expression over a clean winnow record, $2=expected check, $3=label
  release_records "$release_subject" 3 0 0 3
  LC_ALL=C sed "$1" "$TMP/eval/certifications/winnow.json" > "$TMP/winnow.tmp"
  mv "$TMP/winnow.tmp" "$TMP/eval/certifications/winnow.json"
  git -C "$TMP" add eval/certifications; git -C "$TMP" commit -qm "$3"
  has "$(guard_cmd "$release_tag_cmd")" "$2" "release gate: $3 is refused by name"
  "$PYTHON3" "$HOOKS/evergreen-release-gate.py" --repo "$TMP" >/dev/null 2>&1
  eq "$?" "2" "release gate: $3 exits 2"
}
broken_record 's/"claims":{/"claims":{"drift":3,/' "repeats the JSON key 'drift'" "a repeated claim count"
broken_record 's/"judge":{/"judge":{"status":"abstain"},"judge":{/' "repeats the JSON key 'judge'" "a repeated judge block"
broken_record 's/"date"/"note":{"a":1,"a":2},"date"/' "repeats the JSON key 'a'" "a repeated key in a nested note"
broken_record "s/2026-08-07/$(printf '\351')/" "is not UTF-8" "a record that is not UTF-8"
deep_note="$(printf '%1000000s' '' | tr ' ' '[')"
release_records "$release_subject" 3 0 0 3
printf '%s' "$deep_note" > "$TMP/eval/certifications/winnow.json"
git -C "$TMP" add eval/certifications; git -C "$TMP" commit -qm "a record nested too deeply"
has "$(guard_cmd "$release_tag_cmd")" "nested too deeply" "release gate: a record nested too deeply is refused by name"
empty "$(EVERGREEN_GUARD=off guard_cmd "$release_tag_cmd")" \
  "release gate: EVERGREEN_GUARD=off bypasses deliberately"
degraded_tag_out="$(printf '%s' "$(guard_payload "$release_tag_cmd")" | PATH="$NOPY:$PATH" bash "$HOOKS/evergreen-guard.sh" 2>&1)"
has "$degraded_tag_out" "certification records committed at HEAD" \
  "release gate: unavailable python3 refuses rather than tags unverified"
has "$(printf '%s' "$(guard_payload "sh -c 'git tag evergreen--v9.9.9'")" | PATH="$NOPY:$PATH" bash "$HOOKS/evergreen-guard.sh" 2>&1)" \
  "certification records committed at HEAD" \
  "release gate: degraded path catches a wrapped tag creation"

# Release CI must gate the complete trust and host surface on Linux; macOS runs by hand.
workflow="$(cat "$ROOT/.github/workflows/test.yml")"
for token in \
  "ubuntu-latest" \
  "macos-latest" \
  "python-version: \"3.10\"" \
  "python3 -m unittest discover" \
  "bash tests/hooks.sh" \
  "bash tests/action.sh" \
  "eval/bench/run_bench.py --selftest"; do
  has "$workflow" "$token" "CI gates release surface: $token"
done
macos_lines="$(printf '%s\n' "$workflow" | grep -F 'macos-latest')"
[ -z "$(printf '%s\n' "$macos_lines" | grep -vF "github.event_name == 'workflow_dispatch' &&")" ] \
  && ok "CI uses GitHub's Macs only when started by hand" \
  || no "CI uses GitHub's Macs only when started by hand"

# --- companion python selftests (comment renderer + benchmark scorer) ---
python3 "$ROOT/ci/pr_comment.py" --selftest >/dev/null 2>&1 && ok "ci/pr_comment.py --selftest" || no "ci/pr_comment.py --selftest"
python3 "$ROOT/eval/bench/run_bench.py" --selftest >/dev/null 2>&1 && ok "eval/bench/run_bench.py --selftest" || no "eval/bench/run_bench.py --selftest"

# --- registration ---
hooks_json="$(cat "$ROOT/hooks/hooks.json")"
has "$hooks_json" "SessionStart" "hooks.json registers SessionStart"
has "$hooks_json" "UserPromptSubmit" "hooks.json registers UserPromptSubmit"
has "$hooks_json" "Stop" "hooks.json registers Stop"

echo
if [ "$fails" -eq 0 ]; then echo "all passed"; exit 0; else echo "$fails failed"; exit 1; fi
