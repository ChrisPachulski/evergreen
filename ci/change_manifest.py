#!/usr/bin/env python3
"""Build a deterministic, bounded manifest of changes between two Git refs."""

import argparse
import base64
import bisect
import json
import os
from pathlib import Path
import re
import sys
import time

try:
    from .bounded_process import OUTPUT_EXIT, TIMEOUT_EXIT, run_bounded
    from .path_policy import is_protocol_path
except ImportError:  # Direct script execution.
    from bounded_process import OUTPUT_EXIT, TIMEOUT_EXIT, run_bounded
    from path_policy import is_protocol_path


SCHEMA_VERSION = 1
MAX_FILES = 4096
DIFF_HEADER_ALLOWANCE = 16_384
DEFAULT_TIMEOUT_SECONDS = 15
BINARY_SNIFF_BYTES = 8000  # git's own heuristic: a NUL byte in this prefix means binary
GITLINK_MODE = b"160000"
# The binary check names the files it asks Git about while no more than this many patches have to be
# read ahead to find them, and their names stay well under the 128 KiB Linux takes in one argument.
MAX_READ_AHEAD = 128
MAX_NAMED_BYTES = 65_536
# run_bounded gives a command no standard input, so this child feeds `git cat-file --batch` itself:
# one answer a blob, "b" when its first bytes hold a NUL and "t" when not, "?" when Git has no such
# blob. The rest of a blob is read and dropped, which keeps a large asset out of memory.
SNIFF_SCRIPT = """
import subprocess, sys
limit, count = int(sys.argv[1]), int(sys.argv[2])
blobs, command = sys.argv[3:3 + count], sys.argv[3 + count:]
git = subprocess.Popen(command, stdin=subprocess.PIPE, stdout=subprocess.PIPE)
for blob in blobs:
    git.stdin.write(blob.encode() + b"\\n")
    git.stdin.flush()
    header = git.stdout.readline().split()
    if not header:
        sys.exit("git cat-file ended early")
    if len(header) != 3:
        sys.stdout.write("?")
        continue
    left = int(header[2]) + 1
    prefix = git.stdout.read(min(limit, left - 1))
    left -= len(prefix)
    while left:
        dropped = len(git.stdout.read(min(1 << 20, left)))
        if not dropped:
            sys.exit("git cat-file ended early")
        left -= dropped
    sys.stdout.write("?" if header[1] != b"blob" else "b" if b"\\0" in prefix else "t")
"""
HUNK_RE = re.compile(r"(?ms)^@@ .*?(?=^@@ |\Z)")
HUNK_HEADER_RE = re.compile(r"@@ -[0-9]+(?:,([0-9]+))? \+[0-9]+(?:,([0-9]+))? @@")
SEED_RES = (
    re.compile(r"--[A-Za-z0-9][A-Za-z0-9_-]*"),
    re.compile(r"\b[A-Z][A-Z0-9_]{2,}\b"),
    re.compile(r"/[A-Za-z0-9][A-Za-z0-9._~!$&()*+,;=:@%/-]*"),
    # ponytail: declaration heuristic, not every rung-2 contract; a symbol renamed only at call
    # sites seeds nothing (changed paths remain terms). Widen the keyword lists if recall matters.
    # Whitespace is [ \t], never \s: under re.M a \s* after ^ re-scans every following blank
    # line from each line start, which is quadratic on an untrusted hunk of empty lines.
    re.compile(
        r"^[ \t]*(?:(?:export|default|public|private|protected|static|async|abstract|final"
        r"|pub(?:\([\w ]*\))?)[ \t]+)*"
        r"(?:def|class|func|function|type|struct|interface|enum|trait|impl|const|var|let|fn)[ \t]+"
        r"(?:\([^)\n]*\)[ \t]*)?\*?([A-Za-z_][A-Za-z0-9_]*)",
        re.M,
    ),
    # A top-level assignment is a module constant or config key; indented locals stay out.
    re.compile(r"^([A-Za-z_][A-Za-z0-9_]{2,})[ \t]*=(?!=)", re.M),
    # Top-level R bindings (`name <- ...`); leading-dot private names stay excluded.
    re.compile(r"^([A-Za-z][A-Za-z0-9_.]{2,})[ \t]*<-(?!-)", re.M),
)


def _git(repo: Path, deadline: float, limit: int, *args: str) -> tuple[int, bytes, str | None]:
    remaining = deadline - time.monotonic()
    if remaining <= 0:
        return TIMEOUT_EXIT, b"", "change manifest exceeded wall-clock limit"
    return run_bounded(
        ["git", "--no-replace-objects", "-C", str(repo), *args],
        timeout_seconds=remaining,
        max_output_bytes=limit,
        clean_env=True,
        keep_env=[],
    )


def _resolve(
    repo: Path, ref: str, label: str, errors: list[str], deadline: float
) -> str | None:
    status, output, error = _git(repo, deadline, 256, "rev-parse", "--verify", f"{ref}^{{commit}}")
    if status:
        errors.append(error or f"invalid {label} ref: {ref}")
        return None
    return output.decode("utf-8", errors="replace").strip()


def _git_limited(
    repo: Path, deadline: float, limit: int, *args: str
) -> tuple[bytes, int, bool, str | None]:
    remaining = deadline - time.monotonic()
    if remaining <= 0:
        return b"", TIMEOUT_EXIT, False, "change manifest exceeded wall-clock limit"
    status, output, error = run_bounded(
        ["git", "--no-replace-objects", "-C", str(repo), *args],
        timeout_seconds=remaining,
        max_output_bytes=limit + 1,
        clean_env=True,
        keep_env=[],
        preserve_partial=True,
    )
    truncated = status == OUTPUT_EXIT or len(output) > limit
    return output[:limit], status, truncated, error


def _raw_path(value: bytes) -> bytes:
    return value[2:] if value.startswith(b"./") else value


def _display_path(raw: bytes, errors: list[str], seen: dict[str, bytes]) -> dict:
    try:
        display = raw.decode("utf-8")
        result = {"path": display}
    except UnicodeDecodeError:
        display = raw.decode("utf-8", errors="replace")
        result = {"path": display, "path_bytes_b64": base64.b64encode(raw).decode("ascii")}
        errors.append(f"path contains invalid UTF-8; display uses replacement characters: {display}")
    previous = seen.get(display)
    if not is_protocol_path(display):
        errors.append(f"changed path is not citable by the result protocol: {display}")
    if previous is not None and previous != raw:
        errors.append(f"path display collision after UTF-8 replacement: {display}")
    seen[display] = raw
    return result


def _names_limit(max_bytes: int) -> int:
    return max(4096, min(1_000_000, max_bytes * 2))


def _changed_files(
    repo: Path,
    base: str,
    head: str,
    max_bytes: int,
    errors: list[str],
    deadline: float,
) -> tuple[list[dict], bool]:
    output, returncode, truncated, failure = _git_limited(
        repo,
        deadline,
        _names_limit(max_bytes),
        "diff",
        "--name-status",
        # The head's .gitmodules can say `ignore = all`, which drops that submodule from a diff.
        "--ignore-submodules=none",
        "-z",
        "--find-renames",
        base,
        head,
    )
    if returncode and not truncated:
        errors.append(failure or "git diff --name-status failed")
        return [], truncated

    fields = output.split(b"\0")
    if output.endswith(b"\0"):
        fields.pop()
    elif fields:
        fields.pop()
    files = []
    index = 0
    while index < len(fields) and len(files) < MAX_FILES:
        raw_status = fields[index].decode("utf-8", errors="replace")
        index += 1
        status = raw_status[:1]
        if status in {"R", "C"}:
            if index + 1 >= len(fields):
                errors.append("malformed git diff --name-status output")
                break
            old_path, path = _raw_path(fields[index]), _raw_path(fields[index + 1])
            index += 2
            files.append({"status": status, "_old_path": old_path, "_path": path, "hunks": []})
        else:
            if index >= len(fields):
                errors.append("malformed git diff --name-status output")
                break
            files.append({"status": status, "_path": _raw_path(fields[index]), "hunks": []})
            index += 1
    if index < len(fields):
        truncated = True
    return sorted(
        files,
        key=lambda item: (item["_path"], item.get("_old_path", b""), item["status"]),
    ), truncated


def _pathspecs(file: dict) -> list[str]:
    paths = [os.fsdecode(file["_path"])]
    if "_old_path" in file:
        paths.insert(0, os.fsdecode(file["_old_path"]))
    return [f":(literal){path}" for path in paths]


def _attributes_from(base: str) -> list[str]:
    # Git before 2.43 ignores attr.tree and reads the head's own .gitattributes, so the content
    # rules in _unhidden_patch remain the floor.
    return ["-c", f"attr.tree={base}"]


def _read_patch(
    repo: Path, base: str, head: str, file: dict, limit: int, deadline: float, *options: str
) -> tuple[bytes, bool, str | None]:
    """At most limit bytes of one file's diff, whether that cut it short, and any failure."""
    output, returncode, truncated, failure = _git_limited(
        repo,
        deadline,
        limit,
        *_attributes_from(base),
        "diff",
        "--unified=3",
        "--ignore-submodules=none",
        "--no-ext-diff",
        "--no-color",
        *options,
        base,
        head,
        "--",
        *_pathspecs(file),
    )
    if returncode and not truncated:
        display = file["_path"].decode("utf-8", errors="replace")
        return b"", truncated, failure or f"git diff failed for {display}"
    return output, truncated, None


def _fitting(patch: str, truncated: bool, remaining: int) -> tuple[list[str], int, bool]:
    """The patch's leading hunks that fit in remaining bytes, what they leave, whether one did not."""
    hunks = HUNK_RE.findall(patch)
    if truncated and hunks:
        hunks.pop()  # the final captured hunk may be partial
    for index, hunk in enumerate(hunks):
        size = len(hunk.encode("utf-8"))
        if size > remaining:
            return hunks[:index], remaining, True
        remaining -= size
    return hunks, remaining, False


def _may_hide_text(file: dict, patch: str, truncated: bool) -> bool:
    # A type change has two sections; one can be binary while the other carries a hunk.
    return bool(patch) and not truncated and (file["status"] == "T" or not HUNK_RE.search(patch))


def _changes_attributes(files: list[dict]) -> bool:
    # A case-insensitive disk lets git honour any spelling of the name.
    return any(
        os.fsdecode(path).rsplit("/", 1)[-1].casefold() == ".gitattributes"
        for file in files
        for path in (file["_path"], file.get("_old_path", b""))
    )


def _listing(
    repo: Path, base: str, head: str, limit: int, deadline: float, option: str, pathspecs: list[str]
) -> tuple[list[bytes], bool, str | None]:
    """Fields of one -z listing of the named files, or of every changed file when none is named,
    whether it was cut short, and any failure."""
    output, returncode, truncated, failure = _git_limited(
        repo,
        deadline,
        limit,
        *_attributes_from(base),
        "diff",
        option,
        "--no-abbrev",
        "--ignore-submodules=none",
        "-z",
        "--no-ext-diff",
        "--find-renames",
        base,
        head,
        "--",
        *pathspecs,
    )
    if returncode and not truncated:
        return [], truncated, failure or f"git diff {option} failed"
    return output.split(b"\0")[:-1], truncated, None


def _numstat_paths(fields: list[bytes]) -> tuple[list[list[bytes]], list[bytes]]:
    """The paths of each numstat entry, and the sorted paths of the files it calls binary."""
    listed, binary = [], []
    index = 0
    while index < len(fields):
        counts = fields[index].split(b"\t", 2)
        paths = [counts[-1]]
        index += 1
        if not counts[-1]:  # a rename: an empty name, then the old path and the new one
            paths = fields[index : index + 2]
            index += 2
        listed.append(paths)
        # The "Binary files differ" message is translated; numstat's "-\t-\t" is not.
        if counts[:2] == [b"-", b"-"]:
            binary.extend(paths)
    return listed, sorted(binary)


def _raw_sides(fields: list[bytes]) -> dict[bytes, list[str]]:
    """The blobs of each changed path, base side first; a submodule or a missing side has none."""
    sides = {}
    index = 0
    while index < len(fields):
        old_mode, new_mode, old_blob, new_blob, status = fields[index].lstrip(b":").split(b" ")
        index += 2 if status[:1] in {b"R", b"C"} else 1
        if index >= len(fields):  # the listing was cut inside this entry
            break
        sides[_raw_path(fields[index])] = [
            blob.decode("ascii")
            for mode, blob in ((old_mode, old_blob), (new_mode, new_blob))
            if mode not in {b"000000", GITLINK_MODE}
        ]
        index += 1
    return sides


def _holds_binary(path: bytes, binary: list[bytes]) -> bool:
    """Whether a pathspec for this path reaches a binary file: itself, or one below a directory."""
    for start, matches in ((path, bytes.__eq__), (path + b"/", bytes.startswith)):
        index = bisect.bisect_left(binary, start)
        if index < len(binary) and matches(binary[index], start):
            return True
    return False


def _sniffed(repo: Path, blobs: list[str], deadline: float) -> tuple[dict[str, str], str | None]:
    """SNIFF_SCRIPT's answer for each blob, or a failure."""
    remaining = deadline - time.monotonic()
    if not blobs or remaining <= 0:
        return {}, "change manifest exceeded wall-clock limit" if blobs else None
    status, output, failure = run_bounded(
        [
            sys.executable, "-I", "-c", SNIFF_SCRIPT, str(BINARY_SNIFF_BYTES), str(len(blobs)),
            *blobs,
            "git", "--no-replace-objects", "-C", str(repo), "cat-file", "--batch",
        ],
        timeout_seconds=remaining,
        max_output_bytes=len(blobs),
        clean_env=True,
        keep_env=[],
    )
    if status:
        return {}, failure or "git cat-file failed"
    return dict(zip(blobs, output.decode("ascii"))), None


def _binary_checks(
    repo: Path,
    base: str,
    head: str,
    hunkless: list[dict],
    files: list[dict],
    max_bytes: int,
    deadline: float,
) -> dict[bytes, list[bool] | str | None]:
    """What the binary check needs, in three commands however many files there are.

    A file Git calls binary maps to whether each blob it has is text by content, or to the reason
    that could not be read; any other file maps to None. Only the hunkless files are listed and
    answered for, unless there are none, too many to name, or Git pairs a rename differently when
    it sees nothing else (which costs a fourth command); then all files are.
    """
    # The listings keep the order of --name-status, and these allowances cover what an entry adds to
    # its paths there, so a cut listing still holds every file the cut --name-status named.
    limit = _names_limit(max_bytes)
    pathspecs = [pathspec for file in hunkless for pathspec in _pathspecs(file)]
    named_bytes = sum(len(os.fsencode(pathspec)) + 1 for pathspec in pathspecs)
    nameable = 0 < named_bytes <= MAX_NAMED_BYTES
    for asked, pathspecs in [(hunkless, pathspecs)] * nameable + [(files, [])]:
        fields, truncated, failure = _listing(
            repo, base, head, limit + 32 * MAX_FILES, deadline, "--numstat", pathspecs
        )
        if failure:
            return {file["_path"]: failure for file in asked}
        listed, binary = _numstat_paths(fields)
        # The same pairs mean the same blobs under the same attributes, so the same answers.
        if sorted(listed) == sorted(
            [file[side] for side in ("_old_path", "_path") if side in file] for file in asked
        ):
            break
    named = {path for paths in listed for path in paths}
    checks: dict[bytes, list[bool] | str | None] = {
        file["_path"]: "git diff --numstat was cut short"
        if truncated and file["_path"] not in named
        else None
        for file in asked
    }
    suspects = [
        file["_path"]
        for file in asked
        if _holds_binary(file["_path"], binary)
        or _holds_binary(file.get("_old_path", file["_path"]), binary)
    ]
    if not suspects:
        return checks
    fields, _truncated, failure = _listing(
        repo, base, head, limit + 160 * MAX_FILES, deadline, "--raw", pathspecs
    )
    sides = _raw_sides(fields)
    wanted = sorted({blob for path in suspects for blob in sides.get(path, ())})
    answers, sniff_failure = _sniffed(repo, wanted, deadline)
    for path in suspects:
        found = [answers.get(blob, "?") for blob in sides.get(path, ())]
        if failure or path not in sides:
            checks[path] = failure or "git diff --raw failed"
        elif "?" in found:
            checks[path] = sniff_failure or "git cat-file failed"
        else:
            checks[path] = [answer == "t" for answer in found]
    return checks


def _unhidden_patch(
    repo: Path,
    base: str,
    head: str,
    file: dict,
    limit: int,
    errors: list[str],
    deadline: float,
    attrs_changed: bool,
    is_text: list[bool] | str | None,
) -> tuple[str, bool] | None:
    """Re-read as text a file git calls binary because of the head; None keeps the first patch.

    is_text is the file's entry from _binary_checks.
    """
    display = file["_path"].decode("utf-8", errors="replace")
    if isinstance(is_text, str):
        errors.append(f"binary check failed for {display}: {is_text}")
        return None
    if not is_text:  # not binary, or a submodule on every side it has
        return None
    gained_nul = is_text == [True, False]
    # The head chose the path of a moved or retyped file, so base attributes cannot vouch for it.
    head_chose_rule = attrs_changed or file["status"] in {"R", "C", "T"}
    if not gained_nul and not (head_chose_rule and all(is_text)):
        return None

    output, truncated, failure = _read_patch(repo, base, head, file, limit, deadline, "--text")
    if failure:
        errors.append(f"text diff failed for {display}: {failure}")
    return output.decode("utf-8", errors="replace"), truncated


def _read_ahead(
    repo: Path,
    base: str,
    head: str,
    files: list[dict],
    remaining: int,
    deadline: float,
) -> tuple[list[dict] | None, dict[bytes, tuple[int, bytes, bool, str | None]]]:
    """The files whose patch may hide text, None when finding them all would take too many reads,
    and every patch read with its limit, spending the budget as if none did."""
    hunkless, patches = [], {}
    for file in files:
        if len(patches) == MAX_READ_AHEAD:
            return None, patches
        limit = remaining + DIFF_HEADER_ALLOWANCE
        output, truncated, failure = _read_patch(repo, base, head, file, limit, deadline)
        if truncated:  # its last hunk is dropped, so the start of that hunk is all that is kept
            output = output[: output.rfind(b"\n@@ ") + 4]
        patches[file["_path"]] = limit, output, truncated, failure
        patch = output.decode("utf-8", errors="replace")
        if _may_hide_text(file, patch, truncated):
            hunkless.append(file)
        _hunks, remaining, exhausted = _fitting(patch, truncated, remaining)
        if exhausted:
            break
    return hunkless, patches


def _changed_lines(hunk: str) -> list[str]:
    """Return a hunk's removed and added lines without the file headers of a later section."""
    header = HUNK_HEADER_RE.match(hunk)
    if header is None:
        return [
            line[1:]
            for line in hunk.splitlines()
            if line[:1] in {"+", "-"} and not line.startswith(("+++", "---"))
        ]
    # The header's counts, not a line's first characters, tell "-" + "--flag" from a "---" header.
    old, new = (1 if count is None else int(count) for count in header.groups())
    changed = []
    for line in hunk.split("\n")[1:]:
        if old <= 0 and new <= 0:
            break
        marker = line[:1]
        if marker == "\\":  # "\ No newline at end of file" is on neither side
            continue
        if marker != "+":
            old -= 1
        if marker != "-":
            new -= 1
        if marker in {"+", "-"}:
            changed.append(line[1:])
    return changed


def _seeds(hunks: list[str]) -> set[str]:
    seeds = set()
    for hunk in hunks:
        changed = "\n".join(_changed_lines(hunk))
        for pattern in SEED_RES:
            seeds.update(pattern.findall(changed))
    return seeds


def _bounded_seeds(candidates: set[str], max_bytes: int) -> tuple[list[str], bool]:
    seeds = []
    used = 2  # JSON list brackets
    for seed in sorted(candidates):
        encoded = json.dumps(seed, ensure_ascii=False).encode("utf-8")
        cost = len(encoded) + (1 if seeds else 0)
        if used + cost > max(2, max_bytes):
            return seeds, True
        seeds.append(seed)
        used += cost
    return seeds, False


def build_manifest(
    repo: Path,
    base: str,
    head: str = "HEAD",
    max_bytes: int = 120000,
    timeout_seconds: float = DEFAULT_TIMEOUT_SECONDS,
) -> dict:
    """Return changed files, bounded unified hunks, and deterministic contract seeds."""
    repo = Path(repo).resolve()
    errors: list[str] = []
    manifest = {
        "schema_version": SCHEMA_VERSION,
        "base": base,
        "head": head,
        "files": [],
        "contract_seeds": [],
        "truncated": False,
        "errors": errors,
    }
    deadline = time.monotonic() + timeout_seconds
    base_sha = _resolve(repo, base, "base", errors, deadline)
    head_sha = _resolve(repo, head, "head", errors, deadline)
    if not base_sha or not head_sha:
        return manifest

    files, names_truncated = _changed_files(
        repo, base_sha, head_sha, max_bytes, errors, deadline
    )
    manifest["truncated"] = names_truncated
    seed_candidates: set[str] = set()
    remaining = max(0, max_bytes)
    exhausted = False
    attrs_changed = _changes_attributes(files)
    # A file added or deleted while the attributes stayed the same is a real asset, new or old.
    checkable = [file for file in files if attrs_changed or file["status"] not in {"A", "D"}]
    checkable_paths = {file["_path"] for file in checkable}
    binary_checks: dict[bytes, list[bool] | str | None] = {}
    ahead: dict[bytes, tuple[int, bytes, bool, str | None]] = {}
    for index, file in enumerate(files):
        if exhausted:
            manifest["truncated"] = True
            continue
        path = file["_path"]
        limit = remaining + DIFF_HEADER_ALLOWANCE
        read_limit, output, capture_truncated, failure = ahead.pop(path, (0, b"", True, None))
        if capture_truncated and read_limit < limit:
            output, capture_truncated, failure = _read_patch(
                repo, base_sha, head_sha, file, limit, deadline
            )
        if failure:
            errors.append(failure)
        capture_truncated = capture_truncated or len(output) > limit
        patch = output[:limit].decode("utf-8", errors="replace")
        if path in checkable_paths and _may_hide_text(file, patch, capture_truncated):
            if path not in binary_checks:
                hunkless = []
                # A second gap means the budget moved in a way reading ahead did not foresee.
                if not binary_checks:
                    _hunks, left, full = _fitting(patch, capture_truncated, remaining)
                    later, ahead = _read_ahead(
                        repo, base_sha, head_sha, [] if full else files[index + 1 :], left, deadline
                    )
                    if later is not None:
                        hunkless = [
                            item for item in [file, *later] if item["_path"] in checkable_paths
                        ]
                binary_checks.update(
                    _binary_checks(
                        repo, base_sha, head_sha, hunkless, checkable, max_bytes, deadline
                    )
                )
            unhidden = _unhidden_patch(
                repo,
                base_sha,
                head_sha,
                file,
                limit,
                errors,
                deadline,
                attrs_changed,
                binary_checks[path],
            )
            if unhidden is not None:
                patch, capture_truncated = unhidden
        file["hunks"], remaining, exhausted = _fitting(patch, capture_truncated, remaining)
        manifest["truncated"] = manifest["truncated"] or capture_truncated or exhausted
        seed_candidates.update(_seeds(file["hunks"]))

    seen_paths: dict[str, bytes] = {}
    for file in files:
        file.update(_display_path(file.pop("_path"), errors, seen_paths))
        if "_old_path" in file:
            old = _display_path(file.pop("_old_path"), errors, seen_paths)
            file["old_path"] = old.pop("path")
            if "path_bytes_b64" in old:
                file["old_path_bytes_b64"] = old["path_bytes_b64"]
    seeds, seeds_truncated = _bounded_seeds(seed_candidates, max_bytes)
    manifest["files"] = files
    manifest["contract_seeds"] = seeds
    manifest["truncated"] = manifest["truncated"] or seeds_truncated
    return manifest


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base", required=True)
    parser.add_argument("--head", default="HEAD")
    parser.add_argument("--repo", type=Path, default=Path.cwd())
    parser.add_argument("--max-bytes", type=int, default=120000)
    parser.add_argument("--timeout-seconds", type=float, default=DEFAULT_TIMEOUT_SECONDS)
    args = parser.parse_args()
    manifest = build_manifest(
        args.repo, args.base, args.head, args.max_bytes, args.timeout_seconds
    )
    print(json.dumps(manifest, ensure_ascii=False, separators=(",", ":")))


if __name__ == "__main__":
    main()
