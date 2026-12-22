"""Deterministic, read-only repository and benchmark receipts."""

import json
import os
import re
import selectors
import signal
import shutil
import stat
import subprocess
import sys
import tempfile
import time
from contextlib import contextmanager
from pathlib import Path, PurePosixPath
from urllib.parse import urlsplit, urlunsplit


GIT_TIMEOUT_SECONDS = 5
MAX_GIT_OUTPUT_BYTES = 1_048_576
MAX_MANIFEST_BYTES = 1_048_576
MAX_PARTS = 99
MAX_PARTS_MANIFEST_BYTES = 65_536
PARTS_KIND = "evergreen-file-parts"
PUBLICATION_KIND = "evergreen-benchmark-decision-publication"
RECEIPT_ATTEMPTS = 2

_GIT_EXECUTABLE = str(Path(shutil.which("git") or "git").resolve())
_REMOTE_SCHEMES = {"file", "git", "http", "https", "ssh"}


class ReceiptError(ValueError):
    pass


class ReceiptOperationalError(ReceiptError):
    pass


def build_receipt(repo: Path, benchmark_manifest: Path | None = None) -> dict:
    if os.name != "posix" or not (
        sys.platform == "darwin" or sys.platform.startswith("linux")
    ):
        raise ReceiptOperationalError(
            "receipt requires a macOS or Linux host"
        )
    root = _repository_root(repo)
    for _attempt in range(RECEIPT_ATTEMPTS):
        before = _repository_snapshot(root)
        head = before["status"]["head"]
        benchmark_before = (
            None
            if benchmark_manifest is None
            else _benchmark_identity(root, benchmark_manifest, head)
        )
        benchmark_after = (
            None
            if benchmark_manifest is None
            else _benchmark_identity(root, benchmark_manifest, head)
        )
        after = _repository_snapshot(root)
        if before != after or benchmark_before != benchmark_after:
            continue
        status = after["status"]
        origin = after["origin"]
        return {
            "schema_version": 1,
            "repository": {
                "root": str(root),
                "name": _repository_name(root, origin),
                "origin": origin,
                **status,
            },
            "release": {
                "local_tags": after["local_tags"],
                "external_state": "unverified",
            },
            "benchmark": benchmark_after,
        }
    raise ReceiptOperationalError("repository changed while receipt was collected")


def _git(
    root,
    *args,
    missing_codes=(),
    input_error=False,
    pinned_index=None,
    environment_overrides=None,
    decode_output=True,
):
    environment = {
        "GIT_CONFIG_NOSYSTEM": "1",
        "GIT_LITERAL_PATHSPECS": "1",
        "GIT_NO_LAZY_FETCH": "1",
        "GIT_OPTIONAL_LOCKS": "0",
        "LC_ALL": "C",
    }
    inherited_descriptors = ()
    if pinned_index is not None:
        environment["GIT_INDEX_FILE"] = f"/dev/fd/{pinned_index}"
        inherited_descriptors = (pinned_index,)
    if environment_overrides:
        environment.update(environment_overrides)
    try:
        process = subprocess.Popen(
            [
                _GIT_EXECUTABLE,
                "--no-optional-locks",
                "--no-replace-objects",
                "-c",
                "core.fsmonitor=false",
                "-c",
                "status.renames=true",
                "-c",
                "status.renameLimit=0",
                "-c",
                "diff.renameLimit=0",
                "-c",
                "core.fileMode=true",
                "-c",
                "core.symlinks=true",
                "-c",
                "core.ignoreStat=false",
                "-c",
                "core.trustctime=true",
                "-c",
                "core.checkStat=default",
                "-c",
                "maintenance.auto=false",
                "-c",
                "gc.auto=0",
                "-C",
                str(root),
                *args,
            ],
            env=environment,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            start_new_session=True,
            pass_fds=inherited_descriptors,
        )
    except OSError:
        raise ReceiptOperationalError("Git command could not be executed") from None
    try:
        output = _bounded_process_output(process)
    except ReceiptOperationalError:
        _terminate_process_group(process)
        raise
    except Exception:
        _terminate_process_group(process)
        raise ReceiptOperationalError(
            "Git command output could not be read"
        ) from None
    if process.returncode:
        if process.returncode in missing_codes:
            return None
        error = ReceiptError if input_error else ReceiptOperationalError
        raise error("Git command failed")
    if not decode_output:
        return output
    try:
        return output.decode("utf-8")
    except UnicodeDecodeError:
        raise ReceiptOperationalError("Git output is not valid UTF-8") from None


def _bounded_process_output(process):
    deadline = time.monotonic() + GIT_TIMEOUT_SECONDS
    output = bytearray()
    selector = selectors.DefaultSelector()
    try:
        selector.register(process.stdout, selectors.EVENT_READ)
        while True:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise ReceiptOperationalError("Git command timed out")
            events = selector.select(remaining)
            if not events:
                raise ReceiptOperationalError("Git command timed out")
            chunk = os.read(
                process.stdout.fileno(),
                min(65_536, MAX_GIT_OUTPUT_BYTES + 1 - len(output)),
            )
            if not chunk:
                break
            output.extend(chunk)
            if len(output) > MAX_GIT_OUTPUT_BYTES:
                raise ReceiptOperationalError("Git command produced too much output")
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise ReceiptOperationalError("Git command timed out")
        try:
            process.wait(timeout=remaining)
        except subprocess.TimeoutExpired:
            raise ReceiptOperationalError("Git command timed out") from None
        return bytes(output)
    finally:
        selector.close()
        process.stdout.close()


def _terminate_process_group(process):
    try:
        try:
            os.killpg(process.pid, signal.SIGKILL)
        except (OSError, ProcessLookupError):
            if process.poll() is None:
                process.kill()
        process.wait()
    finally:
        if process.stdout is not None:
            process.stdout.close()


def _repository_root(repo):
    root = _one_git_line(_git(
        Path(repo),
        "rev-parse",
        "--show-toplevel",
        input_error=True,
    ), "Git repository root")
    if not root:
        raise ReceiptError("Git repository root is missing")
    return Path(root).resolve()


def _origin(root):
    origin = _git(
        root,
        "remote",
        "get-url",
        "origin",
        missing_codes=(2,),
    )
    return None if origin is None else _redact_remote(
        _one_git_line(origin, "Git origin")
    )


def _one_git_line(output, name):
    if output.endswith("\n"):
        output = output[:-1]
        if output.endswith("\r"):
            output = output[:-1]
    if "\n" in output or "\r" in output:
        raise ReceiptOperationalError(f"{name} is not a single line")
    return output


def _repository_name(root, origin):
    path = None
    # A scheme has no slash before "://"; a filesystem path such as /srv/a://b/repo.git does.
    if origin and re.match(r"[^/]+://", origin):
        try:
            parsed = urlsplit(origin.replace("://[redacted]@", "://", 1))
        except ValueError:
            return root.name
        if parsed.scheme in _REMOTE_SCHEMES:
            path = parsed.path
    elif origin:
        scp = re.fullmatch(r"(?:[^/@:\s]+@)?[^/:\s]+:(.+)", origin)
        if scp:
            path = scp.group(1)
        elif origin != "[redacted]":
            path = origin
    if not path:
        return root.name
    name = PurePosixPath(path.rstrip("/")).name
    if name.endswith(".git"):
        name = name[:-4]
    return name if name not in ("", ".", "..") else root.name


def _redact_remote(remote):
    if re.match(r"[A-Za-z][A-Za-z0-9+.-]*::", remote):
        return "[redacted]"
    if remote.startswith(("/", "./", "../", "~/")):
        # "?" and "#" are ordinary characters in a filesystem path.
        return remote
    if "://" in remote:
        try:
            parsed = urlsplit(remote)
            if parsed.scheme not in _REMOTE_SCHEMES:
                return "[redacted]"
            remote = urlunsplit(parsed._replace(query="", fragment=""))
            if parsed.username is not None:
                host = parsed.hostname or ""
                if ":" in host:
                    host = f"[{host}]"
                port = f":{parsed.port}" if parsed.port is not None else ""
                return urlunsplit((
                    parsed.scheme,
                    f"[redacted]@{host}{port}",
                    parsed.path,
                    "",
                    "",
                ))
        except ValueError:
            return "[redacted]"
    scp = re.fullmatch(r"([^/@:\s]+)@([^:\s]+):(.+)", remote)
    if scp:
        return f"[redacted]@{scp.group(2)}:{scp.group(3)}"
    return "[redacted]" if "@" in remote else remote


def _repository_snapshot(root):
    with _pinned_index(root) as pinned_index:
        gitlinks = _gitlinks(root, pinned_index)
        if gitlinks:
            raise ReceiptError("tracked submodules prevent a complete safe receipt")
        _assert_index_visibility(root, pinned_index)
        filters_before = _external_filter_configuration(root)
        if filters_before:
            raise ReceiptError("external Git filters prevent a safe receipt")
        status = _status(root, pinned_index)
        filters_after = _external_filter_configuration(root)
        if filters_after:
            raise ReceiptOperationalError(
                "Git filter configuration changed while receipt was collected"
            )
    head = status["head"]
    return {
        "status": status,
        "origin": _origin(root),
        "local_tags": sorted(filter(
            None, _git(root, "tag", "--points-at", head).splitlines()
        )),
        "filter_configuration": filters_after,
        "gitlinks": gitlinks,
    }


@contextmanager
def _pinned_index(root):
    index_name = _one_git_line(
        _git(root, "rev-parse", "--git-path", "index"),
        "Git index path",
    )
    index_path = Path(index_name)
    if not index_path.is_absolute():
        index_path = root / index_path
    flags = (
        os.O_RDONLY
        | getattr(os, "O_CLOEXEC", 0)
        | getattr(os, "O_NOFOLLOW", 0)
    )
    try:
        descriptor = os.open(index_path, flags)
    except FileNotFoundError:
        raise ReceiptError("Git repository has no index") from None
    except OSError:
        raise ReceiptOperationalError("Git index could not be pinned") from None
    try:
        if not stat.S_ISREG(os.fstat(descriptor).st_mode):
            raise ReceiptOperationalError("Git index is not a regular file")
        shared_index = _one_git_line(
            _git(
                root,
                "rev-parse",
                "--shared-index-path",
                pinned_index=descriptor,
            ),
            "Git shared index path",
        )
        if shared_index:
            raise ReceiptError("split Git indexes prevent a complete safe receipt")
        yield descriptor
    finally:
        os.close(descriptor)


def _gitlinks(root, pinned_index):
    output = _git(
        root,
        "ls-files",
        "--stage",
        "-z",
        pinned_index=pinned_index,
    )
    paths = []
    for record in output.split("\0"):
        if not record:
            continue
        try:
            metadata, path = record.split("\t", 1)
            mode = metadata.split(" ", 1)[0]
        except ValueError:
            raise ReceiptOperationalError("Git index entry is invalid") from None
        if mode == "160000":
            paths.append(path)
    return tuple(sorted(paths))


def _assert_index_visibility(root, pinned_index):
    records = _git(
        root,
        "ls-files",
        "-v",
        "-z",
        pinned_index=pinned_index,
    ).split("\0")
    for record in records:
        if not record:
            continue
        marker = record[0]
        if marker == "S" or marker.islower():
            raise ReceiptError(
                "Git index visibility flags prevent a complete receipt"
            )


def _external_filter_configuration(root):
    output = _git(
        root,
        "config",
        "--name-only",
        "-z",
        "--get-regexp",
        r"^filter\..*\.(clean|process)$",
        missing_codes=(1,),
    )
    return () if output is None else tuple(
        sorted(record for record in output.split("\0") if record)
    )


def _status(root, pinned_index):
    symbolic_branch = _git(
        root,
        "symbolic-ref",
        "--quiet",
        "--short",
        "HEAD",
        missing_codes=(1,),
    )
    head_output = _git(
        root,
        "rev-parse",
        "--verify",
        "HEAD",
        missing_codes=(128,),
    )
    if head_output is None:
        raise ReceiptError("Git repository has no HEAD commit")
    head = _one_git_line(head_output, "Git HEAD")
    branch = None if symbolic_branch is None else _one_git_line(
        symbolic_branch,
        "Git symbolic branch",
    )
    upstream = ahead = behind = None
    if branch is not None:
        upstream_output = _git(
            root,
            "rev-parse",
            "--abbrev-ref",
            "--symbolic-full-name",
            "@{upstream}",
            missing_codes=(128,),
        )
        if upstream_output is not None:
            upstream = _one_git_line(upstream_output, "Git upstream")
            upstream_commit = _one_git_line(
                _git(root, "rev-parse", "--verify", "@{upstream}^{commit}"),
                "Git upstream commit",
            )
            counts = _one_git_line(
                _git(
                    root,
                    "rev-list",
                    "--left-right",
                    "--count",
                    f"{head}...{upstream_commit}",
                ),
                "Git branch counts",
            )
            match = re.fullmatch(r"(\d+)\s+(\d+)", counts)
            if not match:
                raise ReceiptError("Git branch counts are invalid")
            ahead, behind = map(int, match.groups())
    with _synthetic_git_metadata(root, head) as environment:
        output = _git(
            root,
            "status",
            "--porcelain=v2",
            "-z",
            "--untracked-files=all",
            "--ignore-submodules=all",
            pinned_index=pinned_index,
            environment_overrides=environment,
        )
    records = output.split("\0")
    staged = unstaged = untracked = 0
    index = 0
    while index < len(records):
        record = records[index]
        index += 1
        if not record:
            continue
        if record.startswith(("1 ", "2 ", "u ")):
            x, y = record[2:4]
            staged += x != "."
            unstaged += y != "."
            if record.startswith("2 "):
                index += 1
        # The mode tracker hides its root `.evergreen-mode` only through info/exclude, which
        # the synthetic GIT_DIR deliberately drops; that one plugin-owned file is not evidence.
        elif record.startswith("? ") and record != "? .evergreen-mode":
            untracked += 1
    if not re.fullmatch(r"(?:[0-9a-f]{40}|[0-9a-f]{64})", head):
        raise ReceiptError("Git repository has no HEAD commit")
    return {
        "branch": branch,
        "detached": branch is None,
        "head": head,
        "upstream": upstream,
        "ahead": ahead,
        "behind": behind,
        "staged": staged,
        "unstaged": unstaged,
        "untracked": untracked,
        "clean": staged == unstaged == untracked == 0,
    }


@contextmanager
def _synthetic_git_metadata(root, head):
    object_directory = _one_git_line(
        _git(root, "rev-parse", "--path-format=absolute", "--git-path", "objects"),
        "Git object directory",
    )
    object_format = _one_git_line(
        _git(root, "rev-parse", "--show-object-format"),
        "Git object format",
    )
    if object_format not in {"sha1", "sha256"}:
        raise ReceiptOperationalError("Git object format is unsupported")
    temporary = None
    try:
        temporary = tempfile.TemporaryDirectory(
            prefix="evergreen-receipt-",
            dir=_safe_temporary_parent(root),
        )
        git_directory = Path(temporary.name)
        (git_directory / "objects").mkdir()
        (git_directory / "refs").mkdir()
        (git_directory / "HEAD").write_text(f"{head}\n", encoding="ascii")
        config = "[core]\n\trepositoryformatversion = 0\n"
        if object_format == "sha256":
            config = (
                "[core]\n\trepositoryformatversion = 1\n"
                "[extensions]\n\tobjectformat = sha256\n"
            )
        (git_directory / "config").write_text(config, encoding="ascii")
    except OSError:
        if temporary is not None:
            try:
                temporary.cleanup()
            except OSError:
                pass
        raise ReceiptOperationalError(
            "temporary Git metadata could not be created"
        ) from None
    try:
        yield {
            "GIT_CONFIG_GLOBAL": os.devnull,
            "GIT_CONFIG_SYSTEM": os.devnull,
            "GIT_DIR": str(git_directory),
            "GIT_OBJECT_DIRECTORY": object_directory,
            "GIT_WORK_TREE": str(root),
        }
    finally:
        try:
            temporary.cleanup()
        except OSError:
            raise ReceiptOperationalError(
                "temporary Git metadata could not be removed"
            ) from None


def _safe_temporary_parent(root):
    for name in ("/tmp", "/var/tmp"):
        try:
            candidate = Path(name).resolve(strict=True)
        except OSError:
            continue
        if not candidate.is_dir():
            continue
        if candidate == root or root in candidate.parents:
            continue
        return candidate
    raise ReceiptOperationalError(
        "no temporary directory exists outside the repository"
    )


def _benchmark_identity(root, benchmark_manifest, head):
    manifest_name = _normalized_path(benchmark_manifest)
    try:
        raw = _read_repo_file(root, manifest_name, max_bytes=MAX_MANIFEST_BYTES)
    except ReceiptError:
        raise
    try:
        document = json.loads(
            raw.decode("utf-8"), parse_constant=_reject_json_constant
        )
    except UnicodeDecodeError:
        raise ReceiptError("benchmark manifest is not valid UTF-8") from None
    except (RecursionError, ValueError):
        raise ReceiptError("benchmark manifest is not valid JSON") from None
    if not isinstance(document, dict):
        raise ReceiptError("benchmark manifest must be an object")
    if type(document.get("schema_version")) is not int or document["schema_version"] != 1:
        raise ReceiptError("benchmark manifest schema is invalid")
    if document.get("kind") != PUBLICATION_KIND:
        raise ReceiptError("benchmark manifest kind is invalid")

    evaluated_release = _nonempty_text(
        document.get("evaluated_release"), "evaluated release"
    )
    provenance = document.get("provenance")
    if not isinstance(provenance, dict):
        raise ReceiptError("benchmark provenance is invalid")
    provider = _nonempty_text(provenance.get("provider"), "benchmark provider")
    commit = provenance.get("commit")
    if not isinstance(commit, str) or not re.fullmatch(
        r"(?:[0-9a-f]{40}|[0-9a-f]{64})", commit
    ):
        raise ReceiptError("benchmark provenance commit is invalid")
    judge_sha256 = provenance.get("judge_sha256")
    if not isinstance(judge_sha256, str) or not re.fullmatch(
        r"[0-9a-f]{64}", judge_sha256
    ):
        raise ReceiptError("benchmark judge SHA-256 is invalid")
    resolver = _optional_identity(provenance, "resolver")
    protocol = _optional_identity(provenance, "protocol")

    publication = document.get("publication")
    if not isinstance(publication, dict):
        raise ReceiptError("benchmark publication is invalid")
    required = publication.get("required_languages")
    if not isinstance(required, list) or not required:
        raise ReceiptError("benchmark required languages are invalid")
    required_languages = [
        _nonempty_text(language, "benchmark language") for language in required
    ]
    if len(set(required_languages)) != len(required_languages):
        raise ReceiptError("benchmark required languages are duplicated")

    artifacts = document.get("artifacts")
    if not isinstance(artifacts, list) or not artifacts:
        raise ReceiptError("benchmark artifacts are invalid")
    artifact_languages = []
    dataset_names = []
    for artifact in artifacts:
        if not isinstance(artifact, dict):
            raise ReceiptError("benchmark artifact is invalid")
        artifact_languages.append(
            _nonempty_text(artifact.get("language"), "benchmark artifact language")
        )
        _safe_artifact(root, _manifest_path(artifact, "path"))
        dataset = artifact.get("dataset")
        if not isinstance(dataset, dict):
            raise ReceiptError("benchmark artifact dataset is invalid")
        dataset_names.append(_manifest_path(dataset, "path"))
    if len(set(artifact_languages)) != len(artifact_languages):
        raise ReceiptError("benchmark artifact languages are duplicated")
    if set(artifact_languages) != set(required_languages):
        raise ReceiptError("benchmark artifact languages do not match publication")

    report = document.get("report")
    if not isinstance(report, dict):
        raise ReceiptError("benchmark report is invalid")
    report_name = _manifest_path(report, "path")
    _safe_repo_file(root, report_name)
    present_datasets = 0
    for dataset_name in dataset_names:
        try:
            _safe_repo_file(root, dataset_name)
        except ReceiptError:
            continue                               # datasets are local and gitignored; absence is data
        present_datasets += 1
    committed = _head_regular_blob(root, head, manifest_name)
    if committed != raw:
        raise ReceiptError(
            "benchmark manifest must be Git-tracked and match captured HEAD"
        )
    return {
        "artifact_count": len(artifacts),
        "evaluated_release": evaluated_release,
        "evidence_state": "declared_publication",
        "judge_sha256": judge_sha256,
        "languages": sorted(required_languages),
        "local_datasets": {
            "absent": len(dataset_names) - present_datasets,
            "present": present_datasets,
        },
        "manifest": manifest_name,
        "protocol": protocol,
        "provenance_commit": commit,
        "provider": provider,
        "report": report_name,
        "resolver": resolver,
    }


def _safe_artifact(root, artifact_name):
    if os.path.lexists(root / artifact_name):
        _safe_repo_file(root, artifact_name)
        return
    raw = _read_repo_file(
        root, f"{artifact_name}.parts.json", max_bytes=MAX_PARTS_MANIFEST_BYTES
    )
    try:
        document = json.loads(
            raw.decode("utf-8"), parse_constant=_reject_json_constant
        )
    except (RecursionError, ValueError):
        raise ReceiptError("benchmark parts manifest is not valid JSON") from None
    if (
        not isinstance(document, dict)
        or document.get("kind") != PARTS_KIND
        or type(document.get("schema_version")) is not int
        or document["schema_version"] != 1
        or document.get("name") != PurePosixPath(artifact_name).name
        or not isinstance(document.get("parts"), list)
        or not 1 <= len(document["parts"]) <= MAX_PARTS
    ):
        raise ReceiptError("benchmark parts manifest is invalid")
    for index, part in enumerate(document["parts"], 1):
        suffix = f".part-{index:02d}"
        if not isinstance(part, dict) or part.get("name") != document["name"] + suffix:
            raise ReceiptError("benchmark parts manifest is invalid")
        _safe_repo_file(root, artifact_name + suffix)


def _head_regular_blob(root, head, path):
    listing = _git(root, "ls-tree", "-z", head, "--", path)
    records = [record for record in listing.split("\0") if record]
    if not records:
        raise ReceiptError(
            "benchmark manifest must be Git-tracked and match captured HEAD"
        )
    if len(records) != 1:
        raise ReceiptOperationalError("benchmark HEAD entry is ambiguous")
    try:
        metadata, listed_path = records[0].split("\t", 1)
        mode, kind, object_id = metadata.split(" ")
    except ValueError:
        raise ReceiptOperationalError("benchmark HEAD entry is invalid") from None
    if (
        listed_path != path
        or mode not in {"100644", "100755"}
        or kind != "blob"
        or not re.fullmatch(r"(?:[0-9a-f]{40}|[0-9a-f]{64})", object_id)
    ):
        raise ReceiptError("benchmark manifest must be a regular file at captured HEAD")
    return _git(root, "cat-file", "blob", object_id, decode_output=False)


def _manifest_path(container, field):
    value = container.get(field)
    if not isinstance(value, str):
        raise ReceiptError("benchmark path is invalid")
    return _normalized_path(value)


def _reject_json_constant(_value):
    raise ValueError


def _nonempty_text(value, name):
    if not isinstance(value, str) or not value or not value.strip():
        raise ReceiptError(f"{name} is invalid")
    return value


def _optional_identity(container, field):
    value = container.get(field)
    if value is None:
        return "unverified"
    return _nonempty_text(value, f"benchmark {field}")


def _normalized_path(supplied):
    value = str(supplied)
    pure = PurePosixPath(value)
    if (
        not value
        or value == "."
        or "\\" in value
        or "//" in value
        or pure.is_absolute()
        or value != pure.as_posix()
        or any(part in ("", ".", "..") for part in value.split("/"))
        or any(ord(character) < 32 or ord(character) == 127 for character in value)
    ):
        raise ReceiptError("benchmark path must be normalized and repository-relative")
    return value


def _open_repo_file(root, supplied, *, max_bytes=None):
    relative = _normalized_path(supplied)
    directory_flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
    file_flags = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK
    if hasattr(os, "O_CLOEXEC"):
        directory_flags |= os.O_CLOEXEC
        file_flags |= os.O_CLOEXEC
    directory = None
    descriptor = None
    try:
        directory = os.open(str(root), directory_flags)
        parts = PurePosixPath(relative).parts
        for part in parts[:-1]:
            next_directory = os.open(part, directory_flags, dir_fd=directory)
            os.close(directory)
            directory = next_directory
        descriptor = os.open(parts[-1], file_flags, dir_fd=directory)
        metadata = os.fstat(descriptor)
    except OSError:
        if descriptor is not None:
            os.close(descriptor)
        raise ReceiptError("benchmark path must be a regular file") from None
    finally:
        if directory is not None:
            os.close(directory)
    if not stat.S_ISREG(metadata.st_mode):
        os.close(descriptor)
        raise ReceiptError("benchmark path must be a regular file")
    if max_bytes is not None and metadata.st_size > max_bytes:
        os.close(descriptor)
        raise ReceiptError("benchmark manifest is too large")
    return descriptor


def _read_repo_file(root, supplied, *, max_bytes):
    descriptor = _open_repo_file(root, supplied, max_bytes=max_bytes)
    output = bytearray()
    try:
        while len(output) <= max_bytes:
            chunk = os.read(
                descriptor,
                min(65_536, max_bytes + 1 - len(output)),
            )
            if not chunk:
                break
            output.extend(chunk)
    except OSError:
        raise ReceiptError("benchmark manifest could not be read") from None
    finally:
        os.close(descriptor)
    if len(output) > max_bytes:
        raise ReceiptError("benchmark manifest is too large")
    return bytes(output)


def _safe_repo_file(root, supplied, *, max_bytes=None):
    descriptor = _open_repo_file(root, supplied, max_bytes=max_bytes)
    os.close(descriptor)
