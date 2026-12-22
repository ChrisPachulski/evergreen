import hashlib
import json
import os
from pathlib import Path
import signal
import sys
import tempfile
import time
import unittest
from unittest import mock


ROOT = Path(__file__).resolve().parents[1]
MANIFEST = ROOT / "eval" / "peers-v1.json"


def canonical_bytes(value):
    return json.dumps(
        value, sort_keys=True, separators=(",", ":"), ensure_ascii=True,
        allow_nan=False,
    ).encode("ascii")


def request(rows):
    document = {
        "schema_version": 1,
        "kind": "evergreen-peer-input",
        "id_set_sha256": "a" * 64,
        "rows": rows,
    }
    document["input_sha256"] = hashlib.sha256(canonical_bytes(document)).hexdigest()
    return document


def row(index, language="typescript", documentation="current documentation"):
    return {
        "opaque_id": f"{index:064x}",
        "language": language,
        "code": "export function current(): number { return 1; }",
        "documentation": documentation,
    }


def write_drift_guardian_fixture(checkout):
    module = checkout / "src" / "detectors" / "docsDrift.js"
    module.parent.mkdir(parents=True)
    module.write_text(
        """
const fs = require('fs');
const path = require('path');
exports.detectDocsDrift = async function(options) {
  if (options.llm !== null || options.changedFiles.length !== 1) {
    throw new Error('adapter did not use the pinned API contract');
  }
  const docs = fs.readFileSync(path.join(options.repoRoot, 'README.md'), 'utf8');
  return docs.includes('current') ? [] : [{kind: 'docs-drift'}];
};
""".strip()
        + "\n"
    )


class PeerAdapterTests(unittest.TestCase):
    def test_bounded_runner_retries_temporarily_full_stdin(self: unittest.TestCase) -> None:
        from eval.peer_adapters import common

        payload = b"preserve every byte\n" * 8192
        original_write = os.write
        attempts = iter((True,))

        def write_after_block(fd: int, data: bytes) -> int:
            if next(attempts, False):
                raise BlockingIOError("pipe temporarily full")
            return original_write(fd, data[:4096])

        command = [sys.executable, "-c",
                   "import sys; sys.stdout.buffer.write(sys.stdin.buffer.read())"]
        with mock.patch.object(common.os, "write", side_effect=write_after_block):
            output = common._run_bounded(command, payload, timeout=10)

        self.assertEqual(output, payload)

    def descendant_pidfile(self):
        """A path for a descendant's pid; a pid still recorded there at cleanup is killed."""
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        pidfile = Path(directory.name) / "descendant.pid"

        def kill_recorded():
            if pidfile.exists():
                try:
                    os.kill(int(pidfile.read_text()), signal.SIGKILL)
                except ProcessLookupError:
                    pass

        self.addCleanup(kill_recorded)
        return pidfile

    def assert_descendant_gone(self, pidfile):
        pid = int(pidfile.read_text())
        deadline = time.monotonic() + 2
        while time.monotonic() < deadline:
            try:
                os.kill(pid, 0)
            except ProcessLookupError:
                pidfile.unlink()
                return
            time.sleep(0.02)
        self.fail("a descendant in the peer's process group survived the launcher")

    def test_timeout_kills_group_descendant_after_the_peer_has_exited(self):
        from eval import peers
        from eval.peer_adapters import common

        pidfile = self.descendant_pidfile()
        command = ["/bin/sh", "-c", 'sleep 9 & echo $! > "$1"', "peer", str(pidfile)]
        with self.assertRaisesRegex(peers.PeerError, "timed out"):
            common._run_bounded(command, b"x", timeout=0.6)
        self.assert_descendant_gone(pidfile)

    def test_successful_peer_leaves_no_background_descendant(self):
        from eval.peer_adapters import common

        pidfile = self.descendant_pidfile()
        command = ["/bin/sh", "-c",
                   'sleep 9 </dev/null >/dev/null 2>&1 & echo $! > "$1"; echo ok',
                   "peer", str(pidfile)]
        self.assertEqual(common._run_bounded(command, b"x", timeout=10), b"ok\n")
        self.assert_descendant_gone(pidfile)

    def test_timeout_covers_a_peer_that_closed_its_stdio(self):
        from eval import peers
        from eval.peer_adapters import common

        command = ["/bin/sh", "-c", "exec 0<&- 1>&- 2>&-; exec sleep 5"]
        started = time.monotonic()
        with self.assertRaisesRegex(peers.PeerError, "timed out"):
            common._run_bounded(command, b"x", timeout=0.5)
        self.assertLess(time.monotonic() - started, 2)

    def test_drift_guardian_invokes_pinned_api_and_emits_exact_bound_decisions(self):
        from eval import peers
        from eval.peer_adapters import drift_guardian

        with tempfile.TemporaryDirectory() as directory:
            checkout = Path(directory) / "checkout"
            write_drift_guardian_fixture(checkout)
            frozen = request([
                row(1, "go"),
                row(2, "java", "stale documentation"),
                row(3, "python"),
                row(4, "typescript", "stale documentation"),
            ])
            with mock.patch.object(peers, "verify_git_source", return_value=True) as verify:
                output = json.loads(drift_guardian.run_bytes(
                    canonical_bytes(frozen), checkout=checkout, timeout=10,
                ))

        peers.validate_output(output, frozen)
        self.assertEqual(
            output,
            {
                "schema_version": 1,
                "kind": "evergreen-peer-decisions",
                "input_sha256": frozen["input_sha256"],
                "rows": [
                    {"opaque_id": row(1)["opaque_id"], "decision": "consistent"},
                    {"opaque_id": row(2)["opaque_id"], "decision": "inconsistent"},
                    {"opaque_id": row(3)["opaque_id"], "decision": "consistent"},
                    {"opaque_id": row(4)["opaque_id"], "decision": "inconsistent"},
                ],
            },
        )
        source = next(
            item["source"] for item in peers.load_manifest(MANIFEST)["peers"]
            if item["id"] == "drift-guardian"
        )
        verify.assert_called_once_with(source, checkout)

    def test_adapter_rejects_private_fields_and_unsupported_languages_before_execution(self):
        from eval import peers
        from eval.peer_adapters import drift_guardian

        with tempfile.TemporaryDirectory() as directory:
            checkout = Path(directory)
            private = request([row(1)])
            private["rows"][0]["label"] = "consistent"
            private["input_sha256"] = hashlib.sha256(
                canonical_bytes({key: value for key, value in private.items()
                                 if key != "input_sha256"})
            ).hexdigest()
            rust = request([row(2, "rust")])
            with mock.patch.object(peers, "verify_git_source") as verify:
                with self.assertRaisesRegex(peers.PeerError, "fields"):
                    drift_guardian.run_bytes(canonical_bytes(private), checkout=checkout)
                with self.assertRaisesRegex(peers.PeerError, "not applicable"):
                    drift_guardian.run_bytes(canonical_bytes(rust), checkout=checkout)
                verify.assert_not_called()

if __name__ == "__main__":
    unittest.main()
