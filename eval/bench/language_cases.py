"""Exercise the shipped prose judge on code/documentation pairs or score peer decisions."""

import hashlib
import json
from pathlib import Path
import subprocess
import sys
import tempfile
from typing import Any

if not __package__:
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from eval.bench.metrics import score
from eval.bench.runner import load_dataset, require_single_language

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


def judge_case(row: Case, provider: str) -> str:
    # Each call gets one description and its source. The answer key stays outside the repo.
    with tempfile.TemporaryDirectory() as folder:
        repo = Path(folder)
        source = "Sample." + EXTENSIONS[row["language"]]
        (repo / source).write_text(row["code"] + "\n", encoding="utf-8")
        (repo / "README.md").write_text(row["doc"] + "\n", encoding="utf-8")
        command = [sys.executable, str(ROOT / "cli" / "evergreen"), "judge",
                   "--repo", ".", "--doc", "README.md", "--source", source,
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
