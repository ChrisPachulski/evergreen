"""Exercise the shipped prose judge on code/documentation pairs or score peer decisions."""

import hashlib
import json
from pathlib import Path
import re
import subprocess
import sys
import tempfile
from typing import Any

if not __package__:
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from eval.bench.metrics import score
from eval.bench.runner import load_dataset, require_single_language
from evergreen.judge import (
    MAX_JUDGE_BYTES, MAX_JUDGE_FILES, normalized_relative_path, sensitive_basename,
)

Case = dict[str, Any]

###############
# Example datasets and verdicts
###############

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
EXTENSIONS = {
    "python": "py", "go": "go", "java": "java", "rust": "rs", "typescript": "ts",
    "c": "c", "cpp": "cpp", "csharp": "cs", "fortran": "f90", "elixir": "ex", "ruby": "rb",
}
VERDICTS = {"certified": "consistent", "drift": "inconsistent", "unverified": None}


def load_cases(language: str, dataset: Path | None = None) -> tuple[str, list[Case]]:
    payload, rows = load_dataset(dataset or HERE / "examples" / f"{language}.jsonl")
    if require_single_language(rows) != language:
        raise ValueError(f"wrong language in {language} examples")
    return hashlib.sha256(payload).hexdigest(), rows


def revision_sources(
    repo: Path, revision: str, implementations: list[str], helpers: list[str],
) -> list[tuple[str, str]]:
    """Pack entire pinned implementation units, including explicitly requested dependencies."""
    if not re.fullmatch(r"[0-9a-f]{40}|[0-9a-f]{64}", revision):
        raise ValueError("source evidence requires a full commit ID")
    paths = list(dict.fromkeys([*implementations, *helpers]))
    if not implementations or len(paths) > MAX_JUDGE_FILES:
        raise ValueError("expected implementation files within the judge file limit")

    def read_git(*args: str) -> bytes:
        return subprocess.check_output(
            ["git", "--no-replace-objects", "--literal-pathspecs", "-C", str(repo), *args],
            timeout=30,
        )

    sources = []
    remaining = MAX_JUDGE_BYTES
    for name in paths:
        if not _evidence_path(name):
            raise ValueError(f"invalid source path: {name!r}")
        entry = read_git("ls-tree", "-zl", "--full-tree", revision, "--", name)
        details, _, actual = entry.removesuffix(b"\0").partition(b"\t")
        if actual != name.encode() or not details.startswith((b"100644 blob ", b"100755 blob ")):
            raise ValueError(f"missing or non-regular source: {name}")
        _, _, blob, size = details.split()
        remaining -= int(size)
        if remaining < 0:
            raise ValueError(f"source evidence exceeds the judge byte limit at {name}")
        body = read_git("cat-file", "blob", blob.decode("ascii"))
        if len(body) != int(size) or b"\0" in body:
            raise ValueError(f"invalid source payload: {name}")
        sources.append((name, body.decode("utf-8")))
    return sources


def _evidence_path(name: str) -> bool:
    """Keep source arguments inside the fixture and separate from the document."""
    return (normalized_relative_path(name) is not None and not sensitive_basename(name)
            and name.casefold() != "readme.md" and not name.startswith("-")
            and not any(ord(c) < 32 for c in name))


def case_verdict(report: dict[str, Any]) -> str:
    """One contradicted assertion falsifies the description. Certification needs all of them."""
    if report["status"] != "ok":
        return "unverified"
    verdicts = {finding["verdict"] for finding in report["findings"]}
    if "drift" in verdicts:
        return "drift"
    if verdicts == {"certified"} and not report["warnings"]:
        return "certified"
    return "unverified"


def judge_case(
    row: Case, provider: str, *, sources: list[tuple[str, str]] | None = None,
) -> str:
    # Each call gets one description and its source. The answer key stays outside the repo.
    with tempfile.TemporaryDirectory() as folder:
        repo = Path(folder)
        if sources is None:
            sources = [("Sample." + EXTENSIONS[row["language"]], row["code"] + "\n")]
        if not sources or len(sources) > MAX_JUDGE_FILES:
            raise ValueError("invalid source count")
        if sum(len(text.encode()) for _, text in sources) > MAX_JUDGE_BYTES:
            raise ValueError("source evidence exceeds the judge byte limit")
        arguments = []
        for name, text in sources:
            if not _evidence_path(name):
                raise ValueError(f"invalid source path: {name!r}")
            path = repo / name
            path.parent.mkdir(parents=True, exist_ok=True)
            with path.open("x", encoding="utf-8", newline="") as handle:
                handle.write(text)
            arguments.extend(["--source", name])
        (repo / "README.md").write_text(row["doc"] + "\n", encoding="utf-8")
        command = [sys.executable, str(ROOT / "cli" / "evergreen"), "judge",
                   "--repo", ".", "--doc", "README.md", *arguments,
                   "--provider", provider, "--timeout", "90", "--json"]
        result = subprocess.run(command, cwd=repo, stdout=subprocess.PIPE, check=False)
        if result.returncode not in (0, 3):
            raise RuntimeError(f"judge failed for {row['id']} (exit {result.returncode})")
        report = json.loads(result.stdout)
        if report["status"] != "ok":
            raise RuntimeError(f"judge abstained for {row['id']}: {report['reason']}")
        return case_verdict(report)


def evaluate(rows: list[Case], decisions: dict[str, str]) -> dict[str, int | float | None]:
    if set(decisions) != {row["id"] for row in rows}:
        raise ValueError("expected exactly the supplied case IDs")
    scored = []
    for row in rows:
        decision = decisions[row["id"]]
        if decision not in VERDICTS:
            raise ValueError(f"invalid decision for {row['id']}")
        scored.append({**row, "final_status": "complete", "semantic_status": decision,
                       "final_verdict": VERDICTS[decision]})
    return score(scored)
