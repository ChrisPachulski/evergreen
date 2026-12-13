"""Reproducible benchmark artifact metadata and serialization."""

import hashlib
import json
import math
import os
import selectors
import stat
import subprocess
import tempfile
import time
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path

HASH_CHUNK_BYTES = 1024 * 1024
MAX_COMMAND_BYTES = 32 * 1024 * 1024
MAX_CLI_VERSION_BYTES = 64 * 1024
MAX_UNTRACKED_BYTES = 1024 * 1024 * 1024
MAX_UNTRACKED_FILES = 100_000
MAX_UNTRACKED_SECONDS = 30
MAX_ARTIFACT_BYTES = 64 * 1024 * 1024
MAX_DATASET_METADATA_BYTES = 64 * 1024 * 1024
MAX_SKILL_METADATA_BYTES = 1024 * 1024
MAX_JUDGE_METADATA_BYTES = 1024 * 1024
MAX_METADATA_HASH_SECONDS = 30
# Anthropic's plugin directory refuses any file over 256 KiB, so a larger tracked file is stored
# as numbered parts cut at line boundaries beside a parts manifest (see write_parts).
MAX_PART_BYTES = 240 * 1024
MAX_PARTS = 99
MAX_PARTS_MANIFEST_BYTES = 64 * 1024
PARTS_MANIFEST_SUFFIX = ".parts.json"
PARTS_KIND = "evergreen-file-parts"
VALID_CATEGORIES = {None, "direct-mismatch", "over-promise", "under-promise"}
JUDGE_MODULES = (
    "artifact.py", "frozen_run.py", "java_context.py", "metrics.py",
    "model-output.schema.json", "report.py", "resolver.py", "run_bench.py", "run_peer.py",
    "runner.py", "split_manifest.py", "trial.py", "../peer_adapters/common.py",
    "../peer_adapters/drift_guardian.py", "../peer_adapters/drift_guardian_runner.js",
    "../peers-v1.json", "../peers.py",
)


@contextmanager
def _regular_descriptor(path, max_bytes, label):
    path = Path(path)
    nonblocking = getattr(os, "O_NONBLOCK", None)
    if not isinstance(nonblocking, int) or not nonblocking:
        raise ValueError(f"{label} requires a nonblocking open")
    before = os.lstat(path)
    if not stat.S_ISREG(before.st_mode):
        raise ValueError(f"{label} must be a regular file")
    if max_bytes is not None and before.st_size > max_bytes:
        raise ValueError(f"{label} too large")
    flags = os.O_RDONLY | nonblocking
    for name in ("O_CLOEXEC", "O_NOFOLLOW"):
        flags |= getattr(os, name, 0)
    descriptor = os.open(path, flags)
    try:
        opened = os.fstat(descriptor)
        after = os.lstat(path)
        if (not stat.S_ISREG(opened.st_mode) or not stat.S_ISREG(after.st_mode) or
                opened.st_dev != before.st_dev or opened.st_ino != before.st_ino or
                after.st_dev != opened.st_dev or after.st_ino != opened.st_ino):
            raise ValueError(f"{label} must be a regular file")
        if max_bytes is not None and opened.st_size > max_bytes:
            raise ValueError(f"{label} too large")
        yield descriptor
    finally:
        os.close(descriptor)


def _regular_chunks(path, max_bytes, deadline, label):
    total = 0
    with _regular_descriptor(path, max_bytes, label) as descriptor:
        while True:
            if deadline is not None and time.monotonic() > deadline:
                raise ValueError(f"{label} read exceeded time limit")
            remaining = HASH_CHUNK_BYTES if max_bytes is None else max_bytes + 1 - total
            chunk = os.read(descriptor, min(HASH_CHUNK_BYTES, remaining))
            if not chunk:
                break
            total += len(chunk)
            if max_bytes is not None and total > max_bytes:
                raise ValueError(f"{label} too large")
            yield chunk


def sha256_file(path, max_bytes=None, deadline=None):
    """Hash a regular file; deadlines are checked between uninterruptible filesystem calls."""
    digest = hashlib.sha256()
    try:
        for chunk in _regular_chunks(path, max_bytes, deadline, "file"):
            digest.update(chunk)
    except ValueError as error:
        if str(error) == "file read exceeded time limit":
            raise ValueError("file hashing exceeded time limit") from None
        if str(error) == "file too large" and max_bytes is not None:
            raise ValueError(f"file exceeds {max_bytes} bytes") from None
        raise
    return digest.hexdigest()


def parts_manifest_path(path):
    """Return the parts manifest that stands in for a file stored as numbered parts."""
    path = Path(path)
    return path.with_name(path.name + PARTS_MANIFEST_SUFFIX)


def part_name(name, index):
    """Return the file name of one numbered part of the file called name."""
    return f"{name}.part-{index:02d}"


def _stored_as_parts(path):
    return not os.path.lexists(path) and os.path.lexists(parts_manifest_path(path))


def _is_sha256(value):
    return (isinstance(value, str) and len(value) == 64 and
            all(character in "0123456789abcdef" for character in value))


def _parts_manifest(path, max_bytes, deadline, label):
    path = Path(path)
    raw = b"".join(_regular_chunks(
        parts_manifest_path(path), MAX_PARTS_MANIFEST_BYTES, deadline, f"{label} parts manifest"
    ))
    try:
        manifest = json.loads(raw)
    except (UnicodeDecodeError, json.JSONDecodeError):
        raise ValueError(f"{label} parts manifest is invalid") from None
    if (not isinstance(manifest, dict) or
            set(manifest) != {"kind", "schema_version", "name", "bytes", "sha256", "parts"} or
            manifest["kind"] != PARTS_KIND or type(manifest["schema_version"]) is not int or
            manifest["schema_version"] != 1 or manifest["name"] != path.name or
            type(manifest["bytes"]) is not int or manifest["bytes"] < 1 or
            not _is_sha256(manifest["sha256"]) or not isinstance(manifest["parts"], list) or
            not 1 <= len(manifest["parts"]) <= MAX_PARTS):
        raise ValueError(f"{label} parts manifest is invalid")
    if max_bytes is not None and manifest["bytes"] > max_bytes:
        raise ValueError(f"{label} too large")
    total = 0
    for index, part in enumerate(manifest["parts"], 1):
        if (not isinstance(part, dict) or set(part) != {"name", "bytes", "sha256"} or
                part["name"] != part_name(path.name, index) or
                type(part["bytes"]) is not int or part["bytes"] < 1 or
                not _is_sha256(part["sha256"])):
            raise ValueError(f"{label} parts manifest is invalid")
        total += part["bytes"]
    if total != manifest["bytes"]:
        raise ValueError(f"{label} parts manifest is invalid")
    return manifest


def _part_chunks(path, max_bytes, deadline, label):
    path = Path(path)
    manifest = _parts_manifest(path, max_bytes, deadline, label)
    whole = hashlib.sha256()
    for part in manifest["parts"]:
        digest = hashlib.sha256()
        size = 0
        for chunk in _regular_chunks(path.parent / part["name"], part["bytes"], deadline, label):
            digest.update(chunk)
            whole.update(chunk)
            size += len(chunk)
            yield chunk
        if size != part["bytes"] or digest.hexdigest() != part["sha256"]:
            raise ValueError(f"{label} part {part['name']} does not match its parts manifest")
    if whole.hexdigest() != manifest["sha256"]:
        raise ValueError(f"{label} reassembled bytes do not match its parts manifest")


def stored_size(path):
    """Return a file's size, or the reassembled size of a file stored as parts."""
    if _stored_as_parts(path):
        return _parts_manifest(path, None, None, "file")["bytes"]
    return Path(path).stat().st_size


def read_bytes(path, max_bytes, timeout=30, label="artifact"):
    """Read a regular file with limits checked between filesystem calls.

    A path that does not exist but has a parts manifest beside it (see write_parts) reads as the
    reassembled original; every part and the whole must match the manifest's sizes and SHA-256s.
    The elapsed-time deadline cannot preempt a blocking filesystem syscall.
    """
    deadline = time.monotonic() + timeout
    payload = bytearray()
    chunks = _part_chunks if _stored_as_parts(path) else _regular_chunks
    for chunk in chunks(path, max_bytes, deadline, label):
        payload.extend(chunk)
    return bytes(payload)


def write_parts(path, max_part_bytes=MAX_PART_BYTES):
    """Store a file as numbered parts cut at line boundaries, plus a parts manifest.

    The parts and manifest are created beside the file and never overwrite anything; the original
    stays in place (read_bytes prefers it) until the caller removes it. Returns the manifest path.
    """
    path = Path(path)
    raw = read_bytes(path, MAX_ARTIFACT_BYTES, label="file to split")
    if not raw:
        raise ValueError("an empty file cannot be stored as parts")
    parts = []
    current = bytearray()
    for line in raw.splitlines(keepends=True):
        if len(line) > max_part_bytes:
            raise ValueError("a line exceeds the part size")
        if current and len(current) + len(line) > max_part_bytes:
            parts.append(bytes(current))
            current = bytearray()
        current.extend(line)
    parts.append(bytes(current))
    if len(parts) > MAX_PARTS or b"".join(parts) != raw:
        raise ValueError("file cannot be stored as parts")
    entries = []
    for index, data in enumerate(parts, 1):
        name = part_name(path.name, index)
        with open(path.parent / name, "xb") as handle:
            handle.write(data)
        entries.append({
            "name": name, "bytes": len(data), "sha256": hashlib.sha256(data).hexdigest(),
        })
    manifest = {
        "kind": PARTS_KIND,
        "schema_version": 1,
        "name": path.name,
        "bytes": len(raw),
        "sha256": hashlib.sha256(raw).hexdigest(),
        "parts": entries,
    }
    manifest_path = parts_manifest_path(path)
    with open(manifest_path, "xb") as handle:
        handle.write(dumps(manifest).encode())
    return manifest_path


def _display_path(path, repo):
    try:
        return path.resolve().relative_to(repo.resolve()).as_posix()
    except ValueError:
        return str(path.resolve())


def _process_bytes(command, max_bytes, timeout=10):
    process = subprocess.Popen(command, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
    output = bytearray()
    selector = selectors.DefaultSelector()
    selector.register(process.stdout, selectors.EVENT_READ)
    deadline = time.monotonic() + timeout
    try:
        while True:
            remaining = deadline - time.monotonic()
            if remaining <= 0 or not selector.select(remaining):
                raise subprocess.TimeoutExpired(command, timeout)
            chunk = os.read(
                process.stdout.fileno(), min(HASH_CHUNK_BYTES, max_bytes + 1 - len(output))
            )
            if not chunk:
                break
            output.extend(chunk)
            if len(output) > max_bytes:
                raise ValueError(f"command output exceeds {max_bytes} bytes")
        return_code = process.wait(timeout=max(0, deadline - time.monotonic()))
    except Exception:
        if process.poll() is None:
            process.kill()
        process.wait()
        raise
    finally:
        selector.close()
        process.stdout.close()
    if return_code:
        raise OSError(f"command exited {return_code}")
    return bytes(output)


def _command_output(command, fallback="unavailable"):
    try:
        output = _process_bytes(command, MAX_CLI_VERSION_BYTES).decode("utf-8", "replace").strip()
    except (OSError, subprocess.TimeoutExpired, ValueError):
        return fallback
    return output or fallback


def _git_bytes(repo, *args):
    return _process_bytes(["git", "-C", str(repo), *args], MAX_COMMAND_BYTES)


def _untracked_hash(
    repo, payload, max_bytes=MAX_UNTRACKED_BYTES, timeout=MAX_UNTRACKED_SECONDS
):
    digest = hashlib.sha256()
    root = repo.resolve()
    raw_paths = sorted(item for item in payload.split(b"\0") if item)
    if len(raw_paths) > MAX_UNTRACKED_FILES:
        raise ValueError("too many untracked files")
    deadline = time.monotonic() + timeout
    remaining = max_bytes
    for raw_path in raw_paths:
        if time.monotonic() > deadline:
            raise ValueError("untracked hashing exceeded time limit")
        path = repo / os.fsdecode(raw_path)
        resolved_parent = path.parent.resolve()
        if resolved_parent != root and root not in resolved_parent.parents:
            raise ValueError("untracked path escapes repository")
        digest.update(len(raw_path).to_bytes(8, "big"))
        digest.update(raw_path)
        if path.is_symlink():
            target = os.fsencode(os.readlink(path))
            remaining -= len(target)
            if remaining < 0:
                raise ValueError("untracked files exceed byte limit")
            digest.update(b"symlink\0")
            digest.update(target)
        elif path.is_file():
            size = path.stat().st_size
            if size > remaining:
                raise ValueError("untracked files exceed byte limit")
            digest.update(b"file\0")
            digest.update(bytes.fromhex(sha256_file(path, remaining, deadline)))
            remaining -= size
        else:
            digest.update(b"other\0")
    return digest.hexdigest()


def git_identity(repo):
    """Capture a deterministic identity for both HEAD and dirty working-tree state."""
    try:
        commit = _git_bytes(repo, "rev-parse", "HEAD").decode().strip()
        tree = _git_bytes(repo, "rev-parse", "HEAD^{tree}").decode().strip()
        status = _git_bytes(
            repo, "status", "--porcelain=v1", "-z", "--untracked-files=all"
        )
        diff = _git_bytes(repo, "diff", "--no-ext-diff", "--binary", "HEAD", "--")
        untracked = _git_bytes(repo, "ls-files", "--others", "--exclude-standard", "-z")
        untracked_sha256 = _untracked_hash(repo, untracked)
    except (OSError, UnicodeError, subprocess.TimeoutExpired, ValueError):
        return {
            "commit": "unavailable", "tree": "unavailable", "dirty": None,
            "status_sha256": "unavailable", "diff_sha256": "unavailable",
            "untracked_sha256": "unavailable",
        }
    return {
        "commit": commit,
        "tree": tree,
        "dirty": bool(status),
        "status_sha256": hashlib.sha256(status).hexdigest(),
        "diff_sha256": hashlib.sha256(diff).hexdigest(),
        "untracked_sha256": untracked_sha256,
    }


def _canonical(value):
    """Return a detached value with recursively deterministic dictionary order."""
    if isinstance(value, dict):
        return {key: _canonical(value[key]) for key in sorted(value)}
    if isinstance(value, list):
        return [_canonical(item) for item in value]
    return value


def judge_identity(repo, deadline=None):
    """Hash every module that can change benchmark verdicts or artifact semantics."""
    repo = Path(repo)
    deadline = deadline or time.monotonic() + MAX_METADATA_HASH_SECONDS
    files = []
    total_bytes = 0
    for name in JUDGE_MODULES:
        path = repo / "eval" / "bench" / name
        try:
            total_bytes += path.lstat().st_size
        except OSError as error:
            raise ValueError(f"judge module unavailable: {path}") from error
        if total_bytes > MAX_JUDGE_METADATA_BYTES:
            raise ValueError("judge modules exceed metadata byte limit")
        files.append({
            "path": _display_path(path, repo),
            "sha256": sha256_file(path, MAX_JUDGE_METADATA_BYTES, deadline),
        })
    encoded = json.dumps(files, sort_keys=True, separators=(",", ":")).encode()
    return {
        "path": "eval/bench/run_bench.py",
        "sha256": hashlib.sha256(encoded).hexdigest(),
        "files": files,
    }


def artifact_metadata(dataset: Path, repo: Path, settings: dict) -> dict:
    """Capture the immutable inputs needed to reproduce a benchmark run."""
    dataset = Path(dataset)
    repo = Path(repo)
    skill = repo / "skills" / "evergreen" / "SKILL.md"
    deadline = time.monotonic() + MAX_METADATA_HASH_SECONDS
    provider = settings.get("provider", "claude")
    return {
        "dataset": {"path": _display_path(dataset, repo), "sha256": sha256_file(
            dataset, MAX_DATASET_METADATA_BYTES, deadline
        )},
        "provider": provider,
        "skill": {"path": _display_path(skill, repo), "sha256": sha256_file(
            skill, MAX_SKILL_METADATA_BYTES, deadline
        )},
        "judge": judge_identity(repo, deadline),
        "git": git_identity(repo),
        "cli_version": _command_output([provider, "--version"]),
        "settings": _canonical(settings),
    }


VALID_EXECUTION_ROUTES = {"clear", "jury"}
VALID_EXECUTION_TIERS = {"cheap", "strong"}
VALID_EXECUTION_STAGES = {"screen", "snap", "challenge", "prongs", "blindspot", "synthesis"}


def _non_negative_int(value):
    return isinstance(value, int) and not isinstance(value, bool) and value >= 0


def _validate_execution(got):
    """Validate the got.execution provider-attempt ledger a v3 row carries.

    Historical rows never reach this — the caller only invokes it when "execution" is present,
    so v1/v2 artifacts (and any v3 row predating the ledger) stay valid without it.
    """
    execution = got["execution"]
    if not isinstance(execution, dict):
        raise ValueError("benchmark row execution ledger must be an object")
    if execution.get("strategy") != "cascade-v1":
        raise ValueError("benchmark row execution ledger strategy is invalid")
    route = execution.get("route")
    if route not in VALID_EXECUTION_ROUTES:
        raise ValueError("benchmark row execution ledger route is invalid")
    if not _non_negative_int(execution.get("logical_calls")):
        raise ValueError("benchmark row execution ledger logical_calls is invalid")
    provider_attempts = execution.get("provider_attempts")
    if not _non_negative_int(provider_attempts):
        raise ValueError("benchmark row execution ledger provider_attempts is invalid")
    by_tier = execution.get("attempts_by_tier")
    if (not isinstance(by_tier, dict) or set(by_tier) != VALID_EXECUTION_TIERS or
            not all(_non_negative_int(value) for value in by_tier.values())):
        raise ValueError("benchmark row execution ledger attempts_by_tier is invalid")
    by_stage = execution.get("attempts_by_stage")
    if (not isinstance(by_stage, dict) or not by_stage or
            not set(by_stage) <= VALID_EXECUTION_STAGES or
            not all(_non_negative_int(value) for value in by_stage.values())):
        raise ValueError("benchmark row execution ledger attempts_by_stage is invalid")
    if sum(by_tier.values()) != provider_attempts or sum(by_stage.values()) != provider_attempts:
        raise ValueError("benchmark row execution ledger counts do not sum to provider_attempts")
    if route == "clear":
        if (execution["logical_calls"] != 1 or set(by_stage) != {"screen"} or
                by_tier["strong"] != 0):
            raise ValueError("benchmark row execution ledger is inconsistent with its route")
        if got.get("final_verdict") != "consistent" or got.get("category") is not None:
            raise ValueError("benchmark row execution ledger route does not match its decision")
    elif not {"screen", "snap"} <= set(by_stage):
        raise ValueError("benchmark row execution ledger is missing the jury's own snap stage")


def validate_benchmark_row(row, require_result):
    if not isinstance(row, dict):
        raise ValueError("benchmark row must be an object")
    if not isinstance(row.get("id"), str) or not row["id"]:
        raise ValueError("benchmark row id must be a non-empty string")
    if row.get("label") not in ("consistent", "inconsistent"):
        raise ValueError("benchmark row label is invalid")
    if "category" not in row:
        raise ValueError("benchmark row category is missing")
    category = row["category"]
    if category is not None and (not isinstance(category, str) or category not in VALID_CATEGORIES):
        raise ValueError("benchmark row category is invalid")
    language = row.get("language", "unknown")
    if not isinstance(language, str) or not language:
        raise ValueError("benchmark row language must be a non-empty string")
    if require_result:
        got = row.get("got")
        if not isinstance(got, dict):
            raise ValueError("benchmark row result must be an object")
        status = got.get("final_status")
        semantic = got.get("semantic_status")
        verdict = got.get("final_verdict")
        if semantic is None:
            valid = ((status == "complete" and verdict in ("consistent", "inconsistent")) or
                     (status == "abstain" and verdict is None))
        else:
            valid = (
                (status == "complete" and semantic == "decided" and
                 verdict in ("consistent", "inconsistent")) or
                (status == "complete" and semantic == "unverified" and verdict is None) or
                (status == "abstain" and semantic == "not-evaluated" and verdict is None)
            )
        if not valid:
            raise ValueError("benchmark row result status combination is invalid")
        if "execution" in got:
            _validate_execution(got)


def validate_input_hashes(
    metadata, dataset, skill, dataset_max_bytes=64 * 1024 * 1024,
    skill_max_bytes=1024 * 1024, timeout=30,
):
    deadline = time.monotonic() + timeout
    try:
        dataset_hash = sha256_file(Path(dataset), dataset_max_bytes, deadline)
    except ValueError:
        raise ValueError("dataset changed after provenance capture") from None
    if dataset_hash != metadata["dataset"]["sha256"]:
        raise ValueError("dataset changed after provenance capture")
    try:
        skill_hash = sha256_file(Path(skill), skill_max_bytes, deadline)
    except ValueError:
        raise ValueError("skill changed after provenance capture") from None
    if skill_hash != metadata["skill"]["sha256"]:
        raise ValueError("skill changed after provenance capture")


def valid_iso_time(value):
    if not isinstance(value, str) or not value:
        return False
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return False
    return parsed.tzinfo is not None


def validate_usage(value):
    if not isinstance(value, dict):
        raise ValueError("provider usage must be an object")
    for key, item in value.items():
        if not isinstance(key, str) or not key:
            raise ValueError("provider usage keys must be non-empty strings")
        if isinstance(item, dict):
            validate_usage(item)
        elif (not isinstance(item, (int, float)) or isinstance(item, bool) or
              not math.isfinite(item) or item < 0):
            raise ValueError("provider usage values must be finite non-negative numeric counts")


def artifact_document(
    rows, metadata, *, started_at, elapsed_seconds, provider_usage=None
):
    """Build the versioned benchmark artifact envelope."""
    document = {
        "schema_version": 1,
        "metadata": _canonical(metadata),
        "timing": {
            "started_at": started_at,
            "elapsed_seconds": elapsed_seconds,
        },
        "rows": rows,
    }
    if provider_usage is not None:
        document["provider_usage"] = _canonical(provider_usage)
    return document


def dumps(document):
    """Serialize with stable key order and a trailing newline."""
    return json.dumps(document, indent=2, sort_keys=True) + "\n"


def load_json(path, max_bytes):
    """Load JSON with a hard byte ceiling."""
    return json.loads(read_bytes(path, max_bytes, label="artifact"))


def resume_state(document, expected_metadata, dataset_rows=None, provider_attempt_ceiling=None):
    """Validate a resumable envelope and return its accumulated accounting.

    provider_attempt_ceiling, when given, is the hard per-run provider-attempt budget: resumed
    rows' own got.execution.provider_attempts ledgers are summed (rows lacking a ledger, i.e.
    every v1/v2 row, contribute 0 — never the top-level provider_usage token counts, which do not
    measure provider-process attempts) into "prior_provider_attempts". An artifact whose stored
    attempts already exceed the ceiling is rejected outright: resuming can only spend the budget
    down, never reset it.
    """
    if isinstance(document, list):
        raise ValueError("legacy artifacts have unknown provenance and cannot be resumed")
    if (not isinstance(document, dict) or type(document.get("schema_version")) is not int or
            document["schema_version"] != 1):
        raise ValueError("unsupported benchmark artifact schema")
    if document.get("metadata") != expected_metadata:
        raise ValueError("benchmark artifact provenance does not match this run")
    rows = document.get("rows")
    timing = document.get("timing")
    if not isinstance(rows, list) or not isinstance(timing, dict):
        raise ValueError("benchmark artifact is missing rows or timing")
    started_at = timing.get("started_at")
    elapsed = timing.get("elapsed_seconds")
    if (not valid_iso_time(started_at) or not isinstance(elapsed, (int, float)) or
            isinstance(elapsed, bool) or not math.isfinite(elapsed) or elapsed < 0):
        raise ValueError("benchmark artifact has invalid timing")
    usage = document.get("provider_usage")
    if usage is not None and not isinstance(usage, dict):
        raise ValueError("benchmark artifact has invalid provider usage")
    if usage is not None:
        validate_usage(usage)
    for row in rows:
        validate_benchmark_row(row, require_result=True)
    if dataset_rows is not None:
        expected = {}
        for row in dataset_rows:
            validate_benchmark_row(row, require_result=False)
            if row["id"] in expected:
                raise ValueError("dataset contains duplicate pair ids")
            expected[row["id"]] = row
        seen = set()
        for row in rows:
            if row["id"] in seen:
                raise ValueError("resumed rows contain duplicate pair ids")
            seen.add(row["id"])
            source = {key: value for key, value in row.items() if key != "got"}
            if expected.get(row["id"]) != source:
                raise ValueError("resumed row does not match hashed dataset")
    prior_provider_attempts = sum(
        row["got"]["execution"]["provider_attempts"] for row in rows
        if isinstance(row.get("got"), dict) and isinstance(row["got"].get("execution"), dict)
    )
    if (provider_attempt_ceiling is not None and
            prior_provider_attempts > provider_attempt_ceiling):
        raise ValueError(
            "resumed provider attempts already exceed the configured provider-attempt ceiling"
        )
    return {
        "rows": rows, "started_at": started_at, "elapsed_seconds": elapsed,
        "provider_usage": usage, "prior_provider_attempts": prior_provider_attempts,
    }


def merge_usage(previous, current):
    """Accumulate numeric provider accounting without discarding prior values."""
    if previous is None:
        return _canonical(current) if current is not None else None
    if current is None:
        return _canonical(previous)
    if isinstance(previous, dict) and isinstance(current, dict):
        return {
            key: merge_usage(previous.get(key), current.get(key))
            for key in sorted(previous.keys() | current.keys())
        }
    if (isinstance(previous, (int, float)) and not isinstance(previous, bool) and
            isinstance(current, (int, float)) and not isinstance(current, bool)):
        return previous + current
    if previous == current:
        return _canonical(previous)
    raise ValueError("provider usage fields changed type or value while resuming")


def atomic_write_json(path, document, max_bytes=MAX_ARTIFACT_BYTES):
    """Stream bounded canonical JSON and atomically expose only the complete artifact."""
    path = Path(path)
    descriptor, temporary = tempfile.mkstemp(prefix=f".{path.name}.", dir=path.parent)
    total = 0
    encoder = json.JSONEncoder(indent=2, sort_keys=True, allow_nan=False)
    try:
        with os.fdopen(descriptor, "wb") as output:
            for text in encoder.iterencode(document):
                chunk = text.encode("utf-8")
                total += len(chunk)
                if total > max_bytes:
                    raise ValueError(f"generated artifact exceeds {max_bytes} bytes")
                output.write(chunk)
            if total + 1 > max_bytes:
                raise ValueError(f"generated artifact exceeds {max_bytes} bytes")
            output.write(b"\n")
            output.flush()
            os.fsync(output.fileno())
        os.replace(temporary, path)
        directory = os.open(path.parent, os.O_RDONLY)
        try:
            os.fsync(directory)
        finally:
            os.close(directory)
    except Exception:
        try:
            os.unlink(temporary)
        except FileNotFoundError:
            pass
        raise
