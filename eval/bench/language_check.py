"""Export benchmark cases, score peer responses, or invoke the shipped judge."""

import argparse
import json
from pathlib import Path
import sys

if not __package__:
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from eval.bench.language_cases import EXTENSIONS, evaluate, judge_case, load_cases

###############
# Command line
###############


def run_cli() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("language", choices=sorted(EXTENSIONS))
    parser.add_argument("--dataset", type=Path, help="single-language benchmark JSONL")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--provider", choices=["claude", "codex"], help="run live model calls")
    mode.add_argument("--decisions", type=Path, help="score JSONL rows with id and verdict")
    args = parser.parse_args(sys.argv[1:] or ["--help"])
    digest, rows = load_cases(args.language, args.dataset)
    if not args.provider and not args.decisions:
        for row in rows:
            print(json.dumps({key: row[key] for key in ("id", "language", "code", "doc")}))
        return
    decisions = {}
    if args.provider:
        for row in rows:
            decisions[row["id"]] = judge_case(row, args.provider)
    else:
        for line in args.decisions.read_text(encoding="utf-8").splitlines():
            item = json.loads(line)
            if item["id"] in decisions:
                parser.error("duplicate case ID")
            decisions[item["id"]] = item["verdict"]
    print(json.dumps({"language": args.language, "dataset_sha256": digest,
                      "provider": args.provider, "decisions": decisions,
                      "metrics": evaluate(rows, decisions)}, sort_keys=True))


run_cli()
