import base64
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import unittest
from unittest import mock


from ci import change_manifest


ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "ci" / "change_manifest.py"
CLI_BASE = (
    "const args = process.argv;\n"
    "const MAX_RETRIES = 3;\n"
    'if (args.includes("--dry-run")) { preview(); }\n'
    + "".join(f"step({number});\n" for number in range(12))
)
CLI_HEAD = "const args = process.argv;\n" + "".join(f"step({number});\n" for number in range(12))


def git_reads_attr_tree():
    version = subprocess.run(
        ["git", "version"], check=True, stdout=subprocess.PIPE, text=True
    ).stdout.split()[2]
    return tuple(int(part) for part in version.split(".")[:2]) >= (2, 43)


class ChangeManifestTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.repo = Path(self.temp_dir.name)
        self.git("init", "-q")
        self.git("config", "user.email", "test@example.com")
        self.git("config", "user.name", "Test")

    def tearDown(self):
        self.temp_dir.cleanup()

    def git(self, *args):
        return subprocess.run(
            ["git", "-c", f"core.hooksPath={os.devnull}", *args],
            cwd=self.repo,
            check=True,
            stdout=subprocess.PIPE,
            text=True,
        ).stdout.strip()

    def write(self, name, content):
        path = self.repo / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding="utf-8")

    def write_bytes(self, name, content):
        path = self.repo / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(content)

    def commit_cli_base(self):
        self.write("src/cli.js", CLI_BASE)
        return self.commit("base")

    def build_on_new_and_old_git(self, base, head):
        """Build with this Git, then as Git before 2.43 would: attr.tree is an unknown key to it."""
        run_bounded = change_manifest.run_bounded

        def old_git(command, **options):
            command = [
                "evergreen.unknown=1" if part.startswith("attr.tree=") else part
                for part in command
            ]
            return run_bounded(command, **options)

        with mock.patch.object(change_manifest, "run_bounded", side_effect=old_git):
            old = change_manifest.build_manifest(self.repo, base, head)
        return [change_manifest.build_manifest(self.repo, base, head), old]

    def assert_removal_is_visible(self, manifest, path="src/cli.js"):
        file = next(item for item in manifest["files"] if item["path"] == path)
        self.assertIn('-if (args.includes("--dry-run")) { preview(); }', "".join(file["hunks"]))
        self.assertIn("--dry-run", manifest["contract_seeds"])
        self.assertIn("MAX_RETRIES", manifest["contract_seeds"])
        self.assertEqual(manifest["errors"], [])
        self.assertFalse(manifest["truncated"])
        return file

    def assert_stays_binary(self, manifest, path):
        file = next(item for item in manifest["files"] if item["path"] == path)
        self.assertEqual(file["hunks"], [])
        self.assertEqual(manifest["errors"], [])
        self.assertFalse(manifest["truncated"])

    def commit(self, message):
        self.git("add", "-A")
        self.git("commit", "-qm", message)
        return self.git("rev-parse", "HEAD")

    def test_reports_statuses_seeds_unusual_names_and_stable_order(self):
        self.write("modify.py", "def old_name():\n    return 1\n")
        self.write("delete.py", "def removed():\n    return 1\n")
        self.write("before.py", "def moved():\n    return 1\n")
        base = self.commit("base")

        self.write(
            "modify.py",
            "def renamed_handler():\n"
            "    flag = '--workers'\n"
            "    env = 'SERVICE_TOKEN'\n"
            "    route = '/v1/items'\n"
            "    return flag, env, route\n",
        )
        (self.repo / "delete.py").unlink()
        self.git("mv", "before.py", "renamed.py")
        unusual = "odd name\twith newline\n.py"
        self.write(unusual, "def added_contract():\n    return True\n")
        head = self.commit("changes")

        first = change_manifest.build_manifest(self.repo, base, head)
        second = change_manifest.build_manifest(self.repo, base, head)

        self.assertEqual(first, second)
        self.assertEqual(first["schema_version"], 1)
        self.assertEqual(first["base"], base)
        self.assertEqual(first["head"], head)
        self.assertFalse(first["truncated"])
        self.assertTrue(any("not citable" in error for error in first["errors"]))
        self.assertEqual(
            [(item["status"], item.get("old_path"), item["path"]) for item in first["files"]],
            [
                ("D", None, "delete.py"),
                ("M", None, "modify.py"),
                ("A", None, unusual),
                ("R", "before.py", "renamed.py"),
            ],
        )
        self.assertTrue(all(item["hunks"] for item in first["files"] if item["status"] != "R"))
        self.assertEqual(first["contract_seeds"], sorted(first["contract_seeds"]))
        for seed in ("renamed_handler", "--workers", "SERVICE_TOKEN", "/v1/items"):
            self.assertIn(seed, first["contract_seeds"])

    def test_seeds_are_declared_names_not_every_word_on_a_changed_line(self):
        self.write("app.py", "x = 1\n")
        base = self.commit("base")
        self.write(
            "app.py",
            "class Worker:\n"
            "    async def run_batch(self, items):\n"
            "        for item in items:  # read the file for the caller\n"
            "            return item.value\n"
            "export function fetchItems() {}\n"
            "pub(crate) fn parse_args() {}\n"
            "func (s *Server) ServeHTTP() {}\n",
        )
        head = self.commit("changes")

        seeds = change_manifest.build_manifest(self.repo, base, head)["contract_seeds"]

        self.assertEqual(seeds, ["ServeHTTP", "Worker", "fetchItems", "parse_args", "run_batch"])

    def test_top_level_assignments_seed_and_indented_locals_do_not(self):
        self.write("app.py", "workers = 4\n")
        base = self.commit("base")
        self.write("app.py", "concurrency = 4\ndef run():\n    local_total = 0\n")
        head = self.commit("changes")

        seeds = change_manifest.build_manifest(self.repo, base, head)["contract_seeds"]

        self.assertEqual(seeds, ["concurrency", "run", "workers"])

    def test_a_hunk_of_blank_lines_scans_in_linear_time(self):
        changed = "\n" * 64_000
        start = time.monotonic()
        change_manifest._seeds(["@@ -1 +1 @@\n" + changed.replace("\n", "+\n")])
        self.assertLess(time.monotonic() - start, 1.0)

    def test_pathspec_magic_in_a_changed_filename_is_read_literally(self):
        self.write("demo.py", "def plain():\n")
        self.write(":(literal)demo.py", "def magic():\n")
        base = self.commit("base")
        self.write(":(literal)demo.py", "def magic_renamed():\n")
        head = self.commit("changes")

        manifest = change_manifest.build_manifest(self.repo, base, head)

        self.assertEqual([item["path"] for item in manifest["files"]], [":(literal)demo.py"])
        self.assertTrue(manifest["files"][0]["hunks"])
        self.assertIn("magic_renamed", manifest["contract_seeds"])

    def test_stops_before_a_hunk_that_exceeds_the_byte_budget(self):
        original = "".join(f"line {number}\n" for number in range(30))
        self.write("large.txt", original)
        base = self.commit("base")
        lines = original.splitlines(keepends=True)
        lines[1] = "first_changed_identifier\n"
        lines[25] = "second_changed_identifier\n"
        self.write("large.txt", "".join(lines))
        head = self.commit("changes")

        complete = change_manifest.build_manifest(self.repo, base, head)
        hunks = complete["files"][0]["hunks"]
        self.assertEqual(len(hunks), 2)
        first_hunk_bytes = len(hunks[0].encode("utf-8"))

        bounded = change_manifest.build_manifest(self.repo, base, head, max_bytes=first_hunk_bytes)
        self.assertEqual(bounded["files"][0]["hunks"], [hunks[0]])
        self.assertTrue(bounded["truncated"])

    def test_token_dense_omitted_hunks_do_not_create_unbounded_seeds(self):
        original = "".join(f"line {number}\n" for number in range(100))
        self.write("dense.txt", original)
        base = self.commit("base")
        lines = original.splitlines(keepends=True)
        lines[1] = "def small_contract_seed():\n"
        lines[80] = "".join(f"def dense_contract_{number}(): pass\n" for number in range(20_000))
        self.write("dense.txt", "".join(lines))
        head = self.commit("changes")

        complete = change_manifest.build_manifest(self.repo, base, head)
        first_hunk_bytes = len(complete["files"][0]["hunks"][0].encode("utf-8"))
        bounded = change_manifest.build_manifest(self.repo, base, head, max_bytes=first_hunk_bytes)
        serialized = json.dumps(bounded, ensure_ascii=False).encode("utf-8")
        hunk_bytes = sum(
            len(hunk.encode("utf-8")) for file in bounded["files"] for hunk in file["hunks"]
        )
        seed_bytes = len(json.dumps(bounded["contract_seeds"], ensure_ascii=False).encode("utf-8"))

        self.assertTrue(bounded["truncated"])
        self.assertLessEqual(hunk_bytes, first_hunk_bytes)
        self.assertLessEqual(seed_bytes, first_hunk_bytes)
        self.assertLessEqual(len(serialized), first_hunk_bytes * 3 + 4096)
        self.assertIn("small_contract_seed", bounded["contract_seeds"])
        self.assertNotIn("dense_contract_19999", bounded["contract_seeds"])

    @unittest.skipUnless(os.name == "posix", "Git byte-path identity is POSIX-specific")
    def test_invalid_utf8_paths_keep_lossless_identity_and_report_display_collision(self):
        self.write("base.txt", "base\n")
        base = self.commit("base")
        raw_paths = [b"invalid-\xfe.py", b"invalid-\xff.py"]
        blob = subprocess.run(
            [b"git", b"hash-object", b"-w", b"--stdin"],
            cwd=os.fsencode(self.repo),
            input=b"def byte_named_contract():\n    return True\n",
            check=True,
            stdout=subprocess.PIPE,
        ).stdout.strip()
        for raw_path in raw_paths:
            subprocess.run(
                [b"git", b"update-index", b"--add", b"--cacheinfo", b"100644", blob, raw_path],
                cwd=os.fsencode(self.repo),
                check=True,
            )
        self.git("commit", "-qm", "invalid byte paths")
        head = self.git("rev-parse", "HEAD")

        manifest = change_manifest.build_manifest(self.repo, base, head)

        self.assertEqual(len(manifest["files"]), 2)
        self.assertEqual(
            {item["path_bytes_b64"] for item in manifest["files"]},
            {base64.b64encode(path).decode("ascii") for path in raw_paths},
        )
        self.assertEqual(len({item["path"] for item in manifest["files"]}), 1)
        self.assertTrue(all(item["hunks"] for item in manifest["files"]))
        self.assertTrue(any("invalid UTF-8" in error for error in manifest["errors"]))
        self.assertTrue(any("display collision" in error for error in manifest["errors"]))

    def test_invalid_refs_are_reported_without_raising(self):
        self.write("file.py", "value = 1\n")
        head = self.commit("base")

        manifest = change_manifest.build_manifest(self.repo, "not-a-ref", head)

        self.assertEqual(manifest["files"], [])
        self.assertEqual(manifest["contract_seeds"], [])
        self.assertFalse(manifest["truncated"])
        self.assertEqual(len(manifest["errors"]), 1)
        self.assertIn("invalid base ref", manifest["errors"][0])

    def test_protocol_incompatible_changed_path_makes_manifest_incomplete(self):
        self.write("base.txt", "base\n")
        base = self.commit("base")
        self.write("line\nbreak.py", "value = 1\n")
        head = self.commit("unquotable path")

        manifest = change_manifest.build_manifest(self.repo, base, head)

        self.assertTrue(any("not citable" in error for error in manifest["errors"]))

    def test_git_deadline_failure_is_a_manifest_error(self):
        self.write("file.py", "value = 1\n")
        head = self.commit("base")

        with mock.patch.object(
            change_manifest, "run_bounded",
            return_value=(124, b"", "command timed out after 0.1 seconds"),
            create=True,
        ):
            manifest = change_manifest.build_manifest(
                self.repo, head, head, timeout_seconds=0.1
            )

        self.assertTrue(manifest["errors"])
        self.assertTrue(any("timed out" in error for error in manifest["errors"]))

    def test_cli_prints_one_json_object(self):
        self.write("file.py", "value = 1\n")
        base = self.commit("base")
        self.write("file.py", "value = 2\n")
        head = self.commit("change")

        result = subprocess.run(
            [
                sys.executable,
                str(SCRIPT),
                "--base",
                base,
                "--head",
                head,
                "--repo",
                str(self.repo),
            ],
            check=True,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        )

        self.assertEqual(len(result.stdout.strip().splitlines()), 1)
        self.assertEqual(json.loads(result.stdout)["files"][0]["path"], "file.py")
        self.assertEqual(result.stderr, "")

    def test_seeds_top_level_r_arrow_bindings_and_skips_private_dots(self):
        self.write("R/model.R", "fit.model <- function(x) x\n.hidden <- function(x) x\n")
        base = self.commit("base")
        self.write("R/model.R", "fit_v2 <- function(x) x\nDEFAULT_ALPHA <- 0.05\n")
        head = self.commit("update r")

        manifest = change_manifest.build_manifest(self.repo, base, head)
        self.assertIn("fit.model", manifest["contract_seeds"])
        self.assertIn("fit_v2", manifest["contract_seeds"])
        self.assertIn("DEFAULT_ALPHA", manifest["contract_seeds"])
        self.assertNotIn(".hidden", manifest["contract_seeds"])

    def test_changed_lines_that_start_with_two_dashes_seed(self):
        self.write("usage.txt", "Usage: tool\n--force-write   write files\n")
        base = self.commit("base")
        self.write("usage.txt", "Usage: tool\n--allow-write   write files\n++KEEP_GOING")
        head = self.commit("changes")

        manifest = change_manifest.build_manifest(self.repo, base, head)

        self.assertEqual(
            manifest["contract_seeds"], ["--allow-write", "--force-write", "KEEP_GOING"]
        )

    @unittest.skipUnless(os.name == "posix", "symlinks need no privilege only on POSIX")
    def test_a_type_change_does_not_seed_its_file_header_paths(self):
        self.write("src/cli.js", "--force-write\nstep(1);")
        base = self.commit("base")
        (self.repo / "src/cli.js").unlink()
        (self.repo / "src/cli.js").symlink_to("other.js")
        head = self.commit("changes")

        manifest = change_manifest.build_manifest(self.repo, base, head)

        file = manifest["files"][0]
        self.assertEqual((file["status"], len(file["hunks"])), ("T", 2))
        self.assertIn("+++ b/src/cli.js", file["hunks"][0])
        self.assertEqual(manifest["contract_seeds"], ["--force-write"])

    def test_a_hunk_without_a_readable_header_still_skips_file_headers(self):
        hunk = "@@ unreadable @@\n--- a/src/cli.js\n+++ b/src/cli.js\n-MAX_RETRIES\n"

        self.assertEqual(change_manifest._seeds([hunk]), {"MAX_RETRIES"})

    def test_attributes_added_by_the_head_cannot_hide_a_change(self):
        for rule in ("*.js -diff\n", "*.js binary\n"):
            for attributes in (".gitattributes", "src/.gitattributes"):
                with self.subTest(rule=rule, attributes=attributes):
                    base = self.commit_cli_base()
                    self.write("src/cli.js", CLI_HEAD)
                    self.write(attributes, rule)
                    head = self.commit("attack")

                    for manifest in self.build_on_new_and_old_git(base, head):
                        self.assert_removal_is_visible(manifest)
                    (self.repo / attributes).unlink()

    def test_attributes_added_by_the_head_cannot_hide_a_deletion(self):
        base = self.commit_cli_base()
        (self.repo / "src/cli.js").unlink()
        self.write(".gitattributes", "*.js -diff\n")
        head = self.commit("attack")

        for manifest in self.build_on_new_and_old_git(base, head):
            self.assertEqual(self.assert_removal_is_visible(manifest)["status"], "D")

    def test_a_nul_byte_added_to_a_text_file_cannot_hide_a_change(self):
        base = self.commit_cli_base()
        self.write_bytes("src/cli.js", CLI_HEAD.encode("utf-8") + b"// \0\n")
        head = self.commit("attack")

        manifest = change_manifest.build_manifest(self.repo, base, head)

        self.assert_removal_is_visible(manifest)

    def test_a_modified_binary_file_stays_without_hunks(self):
        self.write_bytes("logo.png", b"\x89PNG\0one\n")
        base = self.commit("base")
        self.write_bytes("logo.png", b"\x89PNG\0two\n")
        self.write(".gitattributes", "*.js -diff\n")
        head = self.commit("changes")

        manifest = change_manifest.build_manifest(self.repo, base, head)

        self.assert_stays_binary(manifest, "logo.png")

    def test_an_added_binary_file_stays_without_hunks(self):
        self.write("base.txt", "base\n")
        base = self.commit("base")
        self.write_bytes("logo.png", b"\x89PNG\0one\n")
        head = self.commit("changes")

        manifest = change_manifest.build_manifest(self.repo, base, head)

        self.assert_stays_binary(manifest, "logo.png")

    def test_attributes_already_at_base_are_honoured(self):
        self.write(".gitattributes", "*.js -diff\n")
        base = self.commit_cli_base()
        self.write("src/cli.js", CLI_HEAD)
        head = self.commit("changes")

        manifest = change_manifest.build_manifest(self.repo, base, head)

        self.assert_stays_binary(manifest, "src/cli.js")

    def test_a_rename_cannot_hide_a_change_behind_new_attributes(self):
        base = self.commit_cli_base()
        self.git("mv", "src/cli.js", "src/main.js")
        self.write("src/main.js", CLI_HEAD)
        self.write(".gitattributes", "*.js -diff\n")
        head = self.commit("attack")

        for manifest in self.build_on_new_and_old_git(base, head):
            file = self.assert_removal_is_visible(manifest, "src/main.js")
            self.assertEqual((file["status"], file["old_path"]), ("R", "src/cli.js"))

    @unittest.skipUnless(os.name == "posix", "symlinks need no privilege only on POSIX")
    def test_a_type_change_cannot_hide_a_removal_behind_the_other_section(self):
        self.write("src/other.js", "other();\n")
        base = self.commit_cli_base()
        (self.repo / "src/cli.js").unlink()
        (self.repo / "src/cli.js").symlink_to("other.js")
        self.write(".gitattributes", "*.js -diff\n")
        head = self.commit("attack")

        for manifest in self.build_on_new_and_old_git(base, head):
            file = self.assert_removal_is_visible(manifest)
            self.assertEqual(file["status"], "T")
            self.assertIn("+other.js", "".join(file["hunks"]))

    def test_a_rename_into_a_path_base_marks_no_diff_cannot_hide_a_change(self):
        self.write(".gitattributes", "vendor/* -diff\n")
        base = self.commit_cli_base()
        (self.repo / "vendor").mkdir()
        self.git("mv", "src/cli.js", "vendor/cli.js")
        self.write("vendor/cli.js", CLI_HEAD)
        head = self.commit("attack")

        manifest = change_manifest.build_manifest(self.repo, base, head)

        file = self.assert_removal_is_visible(manifest, "vendor/cli.js")
        self.assertEqual((file["status"], file["old_path"]), ("R", "src/cli.js"))

    def test_a_plain_change_beside_a_rename_still_honours_base_attributes(self):
        self.write(".gitattributes", "vendor/* -diff\n")
        self.write("vendor/lib.js", "library(1);\n")
        base = self.commit_cli_base()
        self.git("mv", "src/cli.js", "vendor/cli.js")
        self.write("vendor/cli.js", CLI_HEAD)
        self.write("vendor/lib.js", "library(2);\n")
        head = self.commit("changes")

        manifest = change_manifest.build_manifest(self.repo, base, head)

        self.assert_removal_is_visible(manifest, "vendor/cli.js")
        self.assert_stays_binary(manifest, "vendor/lib.js")

    def test_any_spelling_of_the_attributes_file_counts_as_an_attribute_change(self):
        for path in (b".gitattributes", b"src/.GitAttributes", b".GITATTRIBUTES"):
            with self.subTest(path=path):
                self.assertTrue(change_manifest._changes_attributes([{"_path": path}]))
                self.assertTrue(
                    change_manifest._changes_attributes([{"_path": b"a", "_old_path": path}])
                )
        for path in (b"src/x.gitattributes", b".gitattributes/cli.js", b"\xff.gitattributes"):
            with self.subTest(path=path):
                self.assertFalse(change_manifest._changes_attributes([{"_path": path}]))

    @unittest.skipUnless(git_reads_attr_tree(), "attr.tree needs Git 2.43 or later")
    def test_attributes_come_from_the_base_commit_not_the_head(self):
        base = self.commit_cli_base()
        self.write("src/cli.js", CLI_HEAD)
        self.write(".gitattributes", "*.js -diff\n")
        head = self.commit("attack")

        with mock.patch.object(
            change_manifest, "run_bounded", side_effect=change_manifest.run_bounded
        ) as run_bounded:
            manifest = change_manifest.build_manifest(self.repo, base, head)

        self.assert_removal_is_visible(manifest)
        commands = [call.args[0] for call in run_bounded.call_args_list]
        self.assertFalse([part for command in commands for part in command if part == "--text"])

    @unittest.skipUnless(git_reads_attr_tree(), "attr.tree needs Git 2.43 or later")
    @unittest.skipUnless(os.name == "posix", "symlinks need no privilege only on POSIX")
    def test_a_directory_replaced_by_a_symlink_cannot_borrow_attributes(self):
        self.write("vendor/.gitattributes", "* -diff\n")
        base = self.commit_cli_base()
        (self.repo / "src/cli.js").unlink()
        (self.repo / "src").rmdir()
        (self.repo / "src").symlink_to("vendor")
        head = self.commit("attack")

        manifest = change_manifest.build_manifest(self.repo, base, head)

        self.assertEqual(self.assert_removal_is_visible(manifest)["status"], "D")

    @unittest.skipUnless(git_reads_attr_tree(), "attr.tree needs Git 2.43 or later")
    def test_a_directory_replaced_by_a_submodule_cannot_bring_attributes(self):
        base = self.commit_cli_base()
        self.git("rm", "-q", "src/cli.js")
        self.git("init", "-q", "src")
        self.write("src/.gitattributes", "* -diff\n")
        self.git("-C", "src", "add", "-A")
        identity = ("-c", "user.email=test@example.com", "-c", "user.name=Test")
        self.git("-C", "src", *identity, "commit", "-qm", "submodule")
        self.git("config", "advice.addEmbeddedRepo", "false")
        head = self.commit("attack")

        manifest = change_manifest.build_manifest(self.repo, base, head)

        self.assertEqual(
            [(file["status"], file["path"]) for file in manifest["files"]],
            [("A", "src"), ("D", "src/cli.js")],
        )
        self.assertEqual(self.assert_removal_is_visible(manifest)["status"], "D")

    def test_a_submodule_ignore_added_by_the_head_cannot_hide_its_pointer(self):
        # A gitlink entry needs no clone, so this runs without a local submodule transport.
        old, new = "1" * 40, "2" * 40
        module = '[submodule "vendor"]\n\tpath = vendor\n\turl = ./vendor\n'
        self.write(".gitmodules", module)
        self.git("add", ".gitmodules")
        self.git("update-index", "--add", "--cacheinfo", f"160000,{old},vendor")
        self.git("commit", "-qm", "base")
        base = self.git("rev-parse", "HEAD")
        self.write(".gitmodules", module + "\tignore = all\n")
        self.git("add", ".gitmodules")
        self.git("update-index", "--cacheinfo", f"160000,{new},vendor")
        self.git("commit", "-qm", "attack")
        head = self.git("rev-parse", "HEAD")
        self.assertEqual(self.git("diff", "--name-only", base, head), ".gitmodules")

        manifest = change_manifest.build_manifest(self.repo, base, head)

        self.assertEqual(
            [(file["status"], file["path"]) for file in manifest["files"]],
            [("M", ".gitmodules"), ("M", "vendor")],
        )
        self.assertEqual(
            manifest["files"][1]["hunks"],
            [f"@@ -1 +1 @@\n-Subproject commit {old}\n+Subproject commit {new}\n"],
        )
        self.assertEqual(manifest["errors"], [])
        self.assertFalse(manifest["truncated"])

    def commit_as_submodule(self, path, message):
        """Commit the path as a gitlink; the entry needs no clone."""
        self.git("update-index", "--add", "--replace", "--cacheinfo", f"160000,{'1' * 40},{path}")
        self.git("commit", "-qm", message)
        return self.git("rev-parse", "HEAD")

    def test_a_binary_file_replaced_by_a_submodule_is_no_error(self):
        self.write_bytes("vendor", b"\x89PNG\0one\n")
        base = self.commit("base")
        head = self.commit_as_submodule("vendor", "to submodule")

        for start, end, sign in ((base, head, "+"), (head, base, "-")):
            with self.subTest(sign=sign):
                manifest = change_manifest.build_manifest(self.repo, start, end)

                self.assertEqual(manifest["errors"], [])
                [file] = manifest["files"]
                self.assertEqual((file["status"], file["path"]), ("T", "vendor"))
                [hunk] = file["hunks"]
                self.assertIn(f"\n{sign}Subproject commit {'1' * 40}\n", hunk)

    def test_a_text_file_replaced_by_a_submodule_cannot_hide_its_removal(self):
        base = self.commit_cli_base()
        self.write(".gitattributes", "*.js -diff\n")
        self.git("add", ".gitattributes")
        head = self.commit_as_submodule("src/cli.js", "attack")

        for manifest in self.build_on_new_and_old_git(base, head):
            file = self.assert_removal_is_visible(manifest)
            self.assertEqual(file["status"], "T")
            self.assertIn("+Subproject commit", "".join(file["hunks"]))

    def test_the_binary_check_runs_as_many_commands_for_many_files_as_for_one(self):
        counts = []
        for total in (1, 12):
            for number in range(total):
                self.write_bytes(f"{total}/{number}.png", b"\x89PNG\0one\n")
            base = self.commit("base")
            for number in range(total):
                self.write_bytes(f"{total}/{number}.png", b"\x89PNG\0two\n")
            head = self.commit("changes")
            with mock.patch.object(
                change_manifest, "run_bounded", side_effect=change_manifest.run_bounded
            ) as run_bounded:
                manifest = change_manifest.build_manifest(self.repo, base, head)

            self.assertEqual([file["hunks"] for file in manifest["files"]], [[]] * total)
            self.assertEqual(manifest["errors"], [])
            counts.append(run_bounded.call_count - total)  # every file has a patch of its own
        self.assertEqual(counts[0], counts[1])

    def listings(self, base, head, max_bytes=120000):
        """The manifest, checked against the whole-tree form, and the paths each listing named."""
        run_bounded = change_manifest.run_bounded
        named = []

        def recorded(command, **options):
            if "--numstat" in command or "--raw" in command:
                named.append(command[command.index("--") + 1 :])
            return run_bounded(command, **options)

        with mock.patch.object(change_manifest, "MAX_NAMED_BYTES", 0):
            whole = change_manifest.build_manifest(self.repo, base, head, max_bytes)
        with mock.patch.object(change_manifest, "run_bounded", side_effect=recorded):
            manifest = change_manifest.build_manifest(self.repo, base, head, max_bytes)
        self.assertEqual(manifest, whole)
        return manifest, named

    @unittest.skipUnless(os.name == "posix", "these names are legal only on POSIX")
    def test_the_binary_check_asks_git_only_about_files_without_hunks(self):
        names = ["star*.bin", "-dash.bin", ":(literal)x.bin", 'quo"te.bin', " lead.bin", "[a].bin"]
        for name in names:
            self.write_bytes(name, b"\x89PNG\0one\n")
        self.write_bytes("old.bin", b"\x89PNG\0" + b"moved\n" * 40)
        self.write("star-one.bin", "text\n")
        self.write("src/cli.js", CLI_BASE)
        base = self.commit("base")
        for name in names:
            self.write_bytes(name, b"\x89PNG\0two\n")
        self.git("mv", "old.bin", "new.bin")
        self.write_bytes("new.bin", b"\x89PNG\0" + b"moved\n" * 41)
        self.write("star-one.bin", "edited\n")
        self.write("src/cli.js", CLI_HEAD)
        head = self.commit("changes")

        manifest, named = self.listings(base, head)

        paths = sorted(f":(literal){name}" for name in [*names, "old.bin", "new.bin"])
        self.assertEqual([sorted(pathspecs) for pathspecs in named], [paths, paths])
        self.assert_stays_binary(manifest, "new.bin")
        self.assertEqual(sum(bool(file["hunks"]) for file in manifest["files"]), 2)

    def test_a_rename_git_pairs_only_among_the_named_files_is_read_from_the_whole_diff(self):
        self.git("config", "diff.renameLimit", "1")
        self.write(".gitattributes", "*.zz text\n")
        self.write_bytes("a.bin", b"\0" + b"moved\n" * 40)
        self.write("b.txt", "one\n" * 40)
        base = self.commit("base")
        for name in ("a.bin", "b.txt"):
            (self.repo / name).unlink()
        self.write(".gitattributes", "*.yy text\n")
        self.write_bytes("c.bin", b"\0" + b"moved\n" * 41)
        self.write("d.txt", "one\n" * 41)
        head = self.commit("changes")

        manifest, named = self.listings(base, head)

        self.assertEqual([file["status"] for file in manifest["files"]], ["M", "D", "D", "A", "A"])
        self.assertEqual([len(pathspecs) for pathspecs in named], [2, 0, 0])
        self.assert_stays_binary(manifest, "c.bin")

    def test_hidden_text_that_spends_the_budget_gives_the_same_manifest_as_reading_in_order(self):
        gap = "same\n" * 20
        sizes = {"0.js": (30_000,), "1.txt": (50_000,), "2.txt": (28_000, 40_000)}
        for name, hunks in sizes.items():
            self.write(name, gap + "".join("old\n" + gap for _ in hunks))
        self.write_bytes("3.bin", b"\0one\n")
        base = self.commit("base")
        for name, hunks in sizes.items():
            self.write(name, gap + "".join("n" * size + "\n" + gap for size in hunks))
        self.write_bytes("0.js", b"\0" + (self.repo / "0.js").read_bytes())
        self.write_bytes("3.bin", b"\0two\n")
        head = self.commit("changes")

        for max_bytes, listed in ((60_000, [2, 2]), (62_000, [1, 1, 0, 0])):
            with self.subTest(max_bytes=max_bytes):
                manifest, named = self.listings(base, head, max_bytes)

                # Read in order, the budget left after 0.js cuts 1.txt short and still fits 2.txt.
                self.assertEqual([len(file["hunks"]) for file in manifest["files"]], [2, 0, 1, 0])
                self.assertEqual([len(pathspecs) for pathspecs in named], listed)

    def test_the_whole_diff_is_listed_when_finding_the_files_takes_too_many_reads(self):
        for number in range(4):
            self.write_bytes(f"{number}.bin", b"\0one\n")
        base = self.commit("base")
        for number in range(4):
            self.write_bytes(f"{number}.bin", b"\0two\n")
        head = self.commit("changes")

        for reads, listed in ((3, 4), (2, 0)):
            with self.subTest(reads=reads):
                with mock.patch.object(change_manifest, "MAX_READ_AHEAD", reads):
                    _manifest, named = self.listings(base, head)
                self.assertEqual([len(pathspecs) for pathspecs in named], [listed, listed])

    def test_a_blob_longer_than_the_sniffed_prefix_does_not_shift_the_next_answer(self):
        tail = b"x" * (2 * change_manifest.BINARY_SNIFF_BYTES)
        for name in ("a.js", "b.js", "c.js"):
            self.write_bytes(name, CLI_BASE.encode("utf-8") + tail + b"\n")
        self.write_bytes("d.bin", b"\0" + tail)
        base = self.commit("base")
        for name in ("a.js", "b.js", "c.js"):
            self.write_bytes(name, b"\0" + CLI_HEAD.encode("utf-8") + tail + b"\n")
        self.write_bytes("d.bin", b"\0\0" + tail)
        head = self.commit("attack")

        manifest = change_manifest.build_manifest(self.repo, base, head)

        for name in ("a.js", "b.js", "c.js"):
            self.assert_removal_is_visible(manifest, name)
        self.assert_stays_binary(manifest, "d.bin")

    def test_a_failed_binary_check_is_a_manifest_error_naming_the_path(self):
        base = self.commit_cli_base()
        self.write_bytes("src/cli.js", CLI_HEAD.encode("utf-8") + b"// \0\n")
        head = self.commit("attack")
        run_bounded = change_manifest.run_bounded

        for argument in ("--numstat", "--raw", "cat-file", "--text"):
            for result in ((124, b"", "command timed out after 1 seconds"), (128, b"", None)):
                with self.subTest(argument=argument, status=result[0]):
                    with mock.patch.object(
                        change_manifest,
                        "run_bounded",
                        side_effect=lambda command, **options: (
                            result if argument in command else run_bounded(command, **options)
                        ),
                    ):
                        manifest = change_manifest.build_manifest(self.repo, base, head)

                    self.assertEqual(len(manifest["errors"]), 1)
                    self.assertIn("src/cli.js", manifest["errors"][0])


if __name__ == "__main__":
    unittest.main()
