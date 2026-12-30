import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "cli" / "evergreen"


class GapsTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.repo = Path(self.temporary.name) / "repo"
        self.repo.mkdir()

    def tearDown(self):
        self.temporary.cleanup()

    def track(self, files):
        for path, content in files.items():
            target = self.repo / path
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(content, encoding="utf-8")
        subprocess.run(["git", "init", "-q"], cwd=self.repo, check=True)
        subprocess.run(["git", "add", "."], cwd=self.repo, check=True)

    def run_cli(self, *args):
        return subprocess.run(
            [sys.executable, str(SCRIPT), *args],
            cwd=self.repo,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
        )

    def test_reports_symbol_kind_path_line_and_rank_for_each_public_declaration(self):
        from evergreen.till import till

        self.track({"api.py": (
            "class Client:\n"
            "    def fetch(self):\n"
            "        pass\n"
            "def helper():\n"
            "    pass\n"
        )})

        report = till(self.repo)

        self.assertEqual(report.warnings, ())
        self.assertEqual(
            [(c.symbol, c.kind, c.path, c.line, c.rank) for c in report.candidates],
            [
                ("Client", "class", "api.py", 1, 1),
                ("helper", "def", "api.py", 4, 2),
                ("fetch", "def", "api.py", 2, 3),
            ],
        )

    def test_ranks_are_one_based_consecutive_and_gapless(self):
        from evergreen.till import till

        self.track({
            "a.py": "class A:\n    def one(self):\n        pass\n",
            "b.py": "def two():\n    pass\n\ndef three():\n    pass\n",
        })

        report = till(self.repo)

        self.assertGreater(len(report.candidates), 0)
        self.assertEqual(
            [c.rank for c in report.candidates],
            list(range(1, len(report.candidates) + 1)),
        )

    def test_run_twice_yields_an_identical_report(self):
        from evergreen.till import till

        self.track({
            "a.py": "class A:\n    def one(self):\n        pass\n",
            "b.go": "func Exported() {}\n",
        })

        self.assertEqual(till(self.repo), till(self.repo))

    def test_cli_json_output_is_byte_identical_across_runs(self):
        self.track({"api.py": "class Client:\n    pass\ndef helper():\n    pass\n"})

        first = self.run_cli("till", "--json")
        second = self.run_cli("till", "--json")

        self.assertEqual(first.returncode, 0)
        self.assertEqual(first.stdout, second.stdout)
        payload = json.loads(first.stdout)
        self.assertEqual(set(payload), {
            "schema_version", "candidates",
            "source_files_in_scope", "source_files_scanned", "warnings",
        })
        self.assertEqual(payload["schema_version"], 1)

    def test_module_scope_precedes_members_and_types_precede_callables(self):
        # Structural order is only the tie-break: nothing here is referenced outside its
        # file, so every candidate has zero usage signal and depth/tier decide.
        from evergreen.till import till

        self.track({"api.py": (
            "def alpha():\n"
            "    pass\n"
            "class Zeta:\n"
            "    def member(self):\n"
            "        pass\n"
        )})

        report = till(self.repo)

        self.assertEqual(
            [c.symbol for c in report.candidates],
            ["Zeta", "alpha", "member"],
        )

    def test_nested_and_private_declarations_are_excluded(self):
        from evergreen.till import till

        self.track({"api.py": (
            "def _hidden():\n"
            "    pass\n"
            "def outer():\n"
            "    def closure():\n"
            "        pass\n"
            "class _Private:\n"
            "    def member(self):\n"
            "        pass\n"
        )})

        report = till(self.repo)

        self.assertEqual([c.symbol for c in report.candidates], ["outer"])

    def test_go_uppercase_and_rust_pub_visibility_rules_apply(self):
        from evergreen.till import till

        self.track({
            "lib.go": "func hidden() {}\nfunc Shown() {}\n",
            "lib.rs": "fn hidden() {}\npub fn shown() {}\n",
        })

        report = till(self.repo)

        self.assertEqual(
            sorted((c.symbol, c.path) for c in report.candidates),
            [("Shown", "lib.go"), ("shown", "lib.rs")],
        )

    def test_untracked_source_files_are_outside_scope_but_surfaced(self):
        from evergreen.till import till

        self.track({"tracked.py": "def tracked():\n    pass\n"})
        (self.repo / "scratch.py").write_text("def scratch():\n    pass\n", encoding="utf-8")

        report = till(self.repo)

        self.assertEqual([c.symbol for c in report.candidates], ["tracked"])
        self.assertEqual(report.source_files_in_scope, 1)
        self.assertEqual(report.source_files_scanned, 1)
        # Deliberately excluded, but never silently: the report says so without failing closed.
        self.assertTrue(any("untracked" in item for item in report.warnings))
        self.assertFalse(any("truncated" in item for item in report.warnings))

    def test_extended_languages_share_public_names_with_impact(self: unittest.TestCase) -> None:
        from evergreen.impact import impact
        from evergreen.till import till

        sources = {
            "api.h": "#define MAX_COUNT 9\nint fetch_count(void);\n",
            "api.c": "static int hidden(void);\nint send_data(void) { return hidden(); }\n",
            "api.hpp": "class Box { int secret(); public: int get_size() const; };\n",
            "api.cpp": "namespace lib { int compute_sum(int x) { return x; } }\n",
            "Api.cs": "public class Store { private void Hide() {} public int Count { get; } }\n",
            "api.F90": ("module Stats\nprivate\npublic :: mean\ncontains\n"
                        "real function Mean(x)\nend function Mean\n"
                        "subroutine hidden()\nend subroutine\nend module\n"),
            "old.f": "C     SUBROUTINE FAKE\n      SUBROUTINE LEGACY(X)\n      END\n",
            "api.ex": ('defmodule Service do\n  @doc """\n  def fake(x)\n  """\n'
                       '  def ready?(x), do: x\n  defp hidden(x), do: x\nend\n'),
            "api.exs": "# def false_alarm()\ndefmacro wrap(x), do: x\n",
            "api.rb": ("class User\n  def save!\n  end\n  private\n  def hidden\n"
                       "  end\nend\n"),
        }
        expected = {"MAX_COUNT", "fetch_count", "send_data", "Box", "get_size",
                    "compute_sum", "Store", "Count", "Stats", "Mean", "LEGACY",
                    "Service", "ready?", "wrap", "User", "save!"}
        docs = {f"docs/{i}.md": f"Call `{name}`.\n" for i, name in enumerate(sorted(expected))}
        docs["docs/case.md"] = "Call `MEAN` for the average.\n"
        self.track({**sources, **docs})
        inventory = till(self.repo)
        self.assertEqual(inventory.warnings, ())
        self.assertEqual({c.symbol for c in inventory.candidates}, expected)
        self.assertEqual(next(c.line for c in inventory.candidates if c.symbol == "Mean"), 5)
        report = impact(self.repo, list(sources), [])
        self.assertEqual({c.path for c in report.candidates if c.path.startswith("docs/")}, set(docs))

    def test_unparsed_language_files_are_surfaced_by_name(self):
        from evergreen.till import till

        self.track({
            "api.py": "def real():\n    pass\n",
            "main.kt": "fun main() {}\n",
            "build.sh": "echo build\n",
            "LICENSE": "MIT\n",
        })

        report = till(self.repo)

        self.assertEqual([c.symbol for c in report.candidates], ["real"])
        # build.sh is parsed source with no function in it; only Kotlin stays unparsed.
        self.assertEqual(report.source_files_in_scope, 2)
        # The exclusion names its files: a bare count once hid what was dropped.
        self.assertTrue(any(
            "1 tracked source file(s) outside inventory" in item and "main.kt" in item
            for item in report.warnings
        ))
        self.assertFalse(any("truncated" in item for item in report.warnings))

    def test_shebang_scripts_join_the_inventory(self):
        from evergreen.till import till

        self.track({
            "api.py": "def real():\n    pass\n",
            "bin/tool": "#!/usr/bin/env python3\ndef cli():\n    pass\n",
            "bin/check": "#!/usr/bin/env ruby\nclass Check\nend\n",
            "bin/build": "#!/usr/bin/env elixir\ndefmodule Build do\nend\n",
            "hook": "#!/bin/sh\npre_commit() {\n  echo hi\n}\n",
            "notes": "plain data\n",
        })

        report = till(self.repo)

        # CLI entry points are public surface; a file with no shebang is data.
        self.assertEqual(
            sorted((c.symbol, c.path) for c in report.candidates),
            [("Build", "bin/build"), ("Check", "bin/check"), ("cli", "bin/tool"),
             ("pre_commit", "hook"), ("real", "api.py")],
        )
        self.assertEqual(report.source_files_in_scope, 5)
        self.assertEqual(report.source_files_scanned, 5)
        self.assertFalse(any("outside inventory" in item for item in report.warnings))
        self.assertFalse(any("truncated" in item for item in report.warnings))

    def test_test_and_vendor_paths_are_outside_scope(self):
        from evergreen.till import till

        self.track({
            "api.py": "def real():\n    pass\n",
            "tests/test_x.py": "def test_real():\n    pass\n",
            "conftest.py": "def fixture():\n    pass\n",
            "vendor/lib.go": "func Vendored() {}\n",
            "a_test.go": "func TestReal() {}\n",
            "test.py": "def bare_test_helper():\n    pass\n",
        })

        report = till(self.repo)

        self.assertEqual([c.symbol for c in report.candidates], ["real"])
        self.assertEqual(report.source_files_in_scope, 1)
        self.assertEqual(report.source_files_scanned, 1)

    def test_scanned_count_equals_in_scope_count_when_nothing_truncates(self):
        from evergreen.till import till

        self.track({
            "a.py": "def one():\n    pass\n",
            "b.py": "def two():\n    pass\n",
        })

        report = till(self.repo)

        self.assertEqual(report.source_files_scanned, report.source_files_in_scope)
        self.assertEqual(report.source_files_in_scope, 2)
        self.assertEqual(report.warnings, ())

    def test_source_file_bound_emits_truncated_warning(self):
        from evergreen import till as module

        self.track({
            "a.py": "def one():\n    pass\n",
            "b.py": "def two():\n    pass\n",
            "c.py": "def three():\n    pass\n",
        })

        with mock.patch.object(module, "MAX_GAP_SOURCE_FILES", 1):
            report = module.till(self.repo)

        self.assertTrue(any("truncated" in item for item in report.warnings))
        self.assertLess(report.source_files_scanned, report.source_files_in_scope)
        self.assertEqual([c.symbol for c in report.candidates], ["one"])

    def test_scan_byte_budget_emits_truncated_warning(self):
        from evergreen import till as module

        self.track({
            "a.py": "def one():\n    pass\n",
            "b.py": "def two():\n    pass\n",
        })

        with mock.patch.object(module, "MAX_GAP_SCAN_BYTES", 1):
            report = module.till(self.repo)

        self.assertTrue(any("truncated" in item for item in report.warnings))
        self.assertLess(report.source_files_scanned, report.source_files_in_scope)
        self.assertEqual([c.symbol for c in report.candidates], ["one"])

    def test_unreadable_tracked_file_emits_truncated_warning(self):
        from evergreen.till import till

        self.track({
            "a.py": "def one():\n    pass\n",
            "b.py": "def two():\n    pass\n",
        })
        (self.repo / "a.py").unlink()

        report = till(self.repo)

        self.assertTrue(any("truncated" in item for item in report.warnings))
        self.assertLess(report.source_files_scanned, report.source_files_in_scope)
        self.assertEqual([c.symbol for c in report.candidates], ["two"])

    def test_candidate_cap_keeps_rank_prefix_and_warns(self):
        from evergreen import till as module

        self.track({"api.py": (
            "class Client:\n"
            "    def fetch(self):\n"
            "        pass\n"
            "def helper():\n"
            "    pass\n"
        )})

        with mock.patch.object(module, "MAX_GAP_CANDIDATES", 2):
            report = module.till(self.repo)

        self.assertTrue(any("truncated" in item for item in report.warnings))
        self.assertEqual(
            [(c.symbol, c.rank) for c in report.candidates],
            [("Client", 1), ("helper", 2)],
        )

    def test_kind_is_the_declaration_keyword_verbatim(self):
        from evergreen.till import till

        self.track({
            "shapes.go": "type Point struct {}\n",
            "colors.rs": "pub enum Color {}\n",
            "props.ts": "export interface Props {}\n",
        })

        report = till(self.repo)

        self.assertEqual(
            sorted((c.symbol, c.kind) for c in report.candidates),
            [("Color", "enum"), ("Point", "type"), ("Props", "interface")],
        )

    def test_scanned_shortfall_always_pairs_with_truncated_warning(self):
        from evergreen import till as module

        self.track({
            "a.py": "def one():\n    pass\n",
            "b.py": "def two():\n    pass\n",
            "c.py": "def three():\n    pass\n",
        })
        (self.repo / "c.py").unlink()

        for patched in (
            mock.patch.object(module, "MAX_GAP_SOURCE_FILES", 1),
            mock.patch.object(module, "MAX_GAP_SCAN_BYTES", 1),
            mock.patch.object(module, "GAP_SCAN_TIMEOUT_SECONDS", 0),
        ):
            with patched:
                report = module.till(self.repo)
            if report.source_files_scanned < report.source_files_in_scope:
                self.assertTrue(any("truncated" in item for item in report.warnings))

    def test_non_repository_directory_fails_closed_with_truncated_warning(self):
        from evergreen.till import till

        report = till(self.repo)

        self.assertEqual(report.candidates, ())
        self.assertEqual(report.source_files_in_scope, 0)
        self.assertEqual(report.source_files_scanned, 0)
        self.assertTrue(any("truncated" in item for item in report.warnings))

    def test_scope_paths_narrow_inventory_and_keep_ranks_gapless(self):
        from evergreen.till import till

        self.track({
            "src/a.py": "class A:\n    pass\ndef helper():\n    pass\n",
            "lib/b.py": "def other():\n    pass\n",
        })

        report = till(self.repo, ("src",))

        self.assertEqual([c.path for c in report.candidates], ["src/a.py", "src/a.py"])
        self.assertEqual(report.source_files_in_scope, 1)
        self.assertEqual(
            [c.rank for c in report.candidates],
            list(range(1, len(report.candidates) + 1)),
        )

    def test_scope_matching_only_exempt_paths_warns_instead_of_reporting_clean(self):
        from evergreen.till import till

        self.track({
            "api.py": "def real():\n    pass\n",
            "tests/test_x.py": "def test_real():\n    pass\n",
        })

        report = till(self.repo, ("tests",))

        self.assertEqual(report.candidates, ())
        self.assertEqual(report.source_files_in_scope, 0)
        self.assertTrue(any("scope matched" in item for item in report.warnings))

    def test_scope_matching_no_tracked_file_raises_value_error_and_cli_exits_2(self):
        from evergreen.till import till

        self.track({"a.py": "def one():\n    pass\n"})

        with self.assertRaises(ValueError):
            till(self.repo, ("evergren",))
        result = self.run_cli("till", "does/not/exist")
        self.assertEqual(result.returncode, 2)
        self.assertIn("matches no tracked file", result.stderr.decode())

    def test_undecodable_tracked_path_fails_closed_with_truncated_warning(self):
        from evergreen import till as module

        self.track({"ok.py": "def one():\n    pass\n"})

        real = module._bounded_git_output

        def listing(repo, arguments):
            if arguments[0] != "ls-files" or "--others" in arguments:
                return real(repo, arguments)
            return (b"ok.py\x00\xff.py\x00", False)

        with mock.patch.object(module, "_bounded_git_output", side_effect=listing):
            report = module.till(self.repo)

        self.assertEqual([c.symbol for c in report.candidates], ["one"])
        self.assertEqual(report.source_files_in_scope, 1)
        self.assertTrue(any("truncated" in item for item in report.warnings))

    def test_tracked_symlink_escaping_the_repo_fails_closed_with_truncated_warning(self):
        import os

        from evergreen.till import till

        outside = Path(self.temporary.name) / "outside.py"
        outside.write_text("def outside():\n    pass\n", encoding="utf-8")
        self.track({"real.py": "def real():\n    pass\n"})
        os.symlink(outside, self.repo / "escaped.py")
        subprocess.run(["git", "add", "."], cwd=self.repo, check=True)

        report = till(self.repo)

        self.assertEqual([c.symbol for c in report.candidates], ["real"])
        self.assertTrue(any(
            "truncated" in item and "escaped.py" in item for item in report.warnings
        ))

    def test_cross_file_references_outrank_structural_order(self):
        from evergreen.till import till

        self.track({
            "a.py": "class Zeta:\n    pass\ndef omega():\n    pass\n",
            "b.py": "from a import omega\n\nresult = [omega(), omega()]\n",
        })

        report = till(self.repo)

        # omega is named three times outside its file; Zeta never. Usage beats the
        # type-before-callable tier and declaration order.
        self.assertEqual([c.symbol for c in report.candidates][:2], ["omega", "Zeta"])

    def test_candidate_cap_bounds_accumulation_not_just_output(self):
        from evergreen import till as module

        self.track({
            "a.py": "def one():\n    pass\ndef two():\n    pass\n",
            "b.py": "def three():\n    pass\n",
        })

        with mock.patch.object(module, "MAX_GAP_CANDIDATES", 1):
            report = module.till(self.repo)

        self.assertTrue(any("candidates truncated" in item for item in report.warnings))
        # The scan stops once the cap is exceeded instead of accumulating every match.
        self.assertEqual(report.source_files_scanned, 1)
        self.assertEqual(len(report.candidates), 1)

    def test_go_receiver_methods_follow_receiver_and_name_visibility(self):
        from evergreen.till import till

        self.track({"lib.go": (
            "type Receiver struct{}\n"
            "func (r *Receiver) Method() {}\n"
            "func (r *Receiver) hidden() {}\n"
            "type secret struct{}\n"
            "func (s *secret) Loud() {}\n"
        )})

        report = till(self.repo)

        self.assertEqual(
            sorted(c.symbol for c in report.candidates), ["Method", "Receiver"]
        )

    def test_typescript_modules_hide_unexported_functions_and_surface_class_methods(self):
        from evergreen.till import till

        self.track({"api.ts": (
            "export class Bar {\n"
            "  method() {}\n"
            "  private secret() {}\n"
            "  _internal() {}\n"
            "}\n"
            "export const rate = 3;\n"
            "const hidden = 4;\n"
            "function privateHelper() {}\n"
        )})

        report = till(self.repo)

        self.assertEqual(
            sorted((c.symbol, c.kind) for c in report.candidates),
            [("Bar", "class"), ("method", "method"), ("rate", "const")],
        )

    def test_code_inside_a_string_literal_is_not_a_declaration(self):
        from evergreen.till import till

        self.track({"api.py": (
            'DOC = """\n'
            "def phantom():\n"
            "    pass\n"
            '"""\n'
            "def real():\n"
            "    pass\n"
        )})

        report = till(self.repo)

        # DOC is a real module constant; the string body it holds declares nothing.
        self.assertEqual(
            [(c.symbol, c.line) for c in report.candidates], [("DOC", 1), ("real", 5)]
        )

    def test_import_alias_lines_produce_no_candidates(self):
        from evergreen.till import till

        self.track({"runner.js": (
            "const fs = require('fs');\n"
            "const path = require('path');\n"
            "function real() {}\n"
        )})

        report = till(self.repo)

        # Regex backtracking once fabricated partial names (`f`, `pat`) from import aliases.
        self.assertEqual([c.symbol for c in report.candidates], ["real"])

    @unittest.skipUnless(hasattr(os, "mkfifo"), "requires FIFO support")
    def test_fifo_swapped_onto_tracked_extensionless_path_does_not_block(self):
        import signal

        from evergreen.till import till

        self.track({"api.py": "def real():\n    pass\n", "tool": "#!/bin/sh\n"})
        (self.repo / "tool").unlink()
        os.mkfifo(self.repo / "tool")

        def timed_out(signum, frame):
            raise AssertionError("till blocked opening a FIFO with no writer")

        previous = signal.signal(signal.SIGALRM, timed_out)
        signal.alarm(10)
        try:
            report = till(self.repo)
        finally:
            signal.alarm(0)
            signal.signal(signal.SIGALRM, previous)

        self.assertEqual([c.symbol for c in report.candidates], ["real"])

    def test_extensionless_tracked_symlink_is_surfaced_not_dropped(self):
        from evergreen.till import till

        self.track({
            "api.py": "def real():\n    pass\n",
            "script.txt": "#!/usr/bin/env python3\n",
        })
        os.symlink(self.repo / "script.txt", self.repo / "tool")
        subprocess.run(["git", "add", "."], cwd=self.repo, check=True)

        report = till(self.repo)

        self.assertEqual([c.symbol for c in report.candidates], ["real"])
        self.assertTrue(any(
            "1 tracked source file(s) outside inventory" in item for item in report.warnings
        ))

    def test_scope_list_beyond_cap_raises_value_error(self):
        from evergreen import till as module

        self.track({"a.py": "def one():\n    pass\n"})

        scope = tuple(f"p{index}" for index in range(module.MAX_GAP_SCOPE_PATHS + 1))
        with self.assertRaises(ValueError):
            module.till(self.repo, scope)

    def test_comment_and_string_mentions_do_not_count_as_references(self):
        from evergreen.till import till

        self.track({
            "a.py": "def alpha():\n    pass\ndef beta():\n    pass\n",
            "b.py": (
                "from a import beta\n"
                "beta()\n"
                "# alpha alpha alpha alpha alpha\n"
                "note = 'alpha alpha alpha alpha'\n"
            ),
        })

        report = till(self.repo)

        symbols = [c.symbol for c in report.candidates]
        self.assertLess(symbols.index("beta"), symbols.index("alpha"))

    def test_fstring_prefixes_are_not_identifier_references(self):
        from evergreen.till import till

        self.track({
            "a.py": "def f():\n    pass\ndef real():\n    pass\n",
            "b.py": (
                "from a import real\n"
                "real()\n"
                "x = f'one'\n"
                "y = f'two'\n"
                "z = f'three'\n"
            ),
        })

        report = till(self.repo)

        symbols = [c.symbol for c in report.candidates]
        self.assertLess(symbols.index("real"), symbols.index("f"))

    def test_repo_argument_inside_the_worktree_is_rejected_not_silently_narrowed(self):
        from evergreen.till import till

        self.track({
            "pkg/a.py": "def one():\n    pass\n",
            "b.py": "def two():\n    pass\n",
        })

        with self.assertRaises(ValueError):
            till(self.repo / "pkg")
        result = self.run_cli("till", "--repo", "pkg", "--json")
        self.assertEqual(result.returncode, 2)
        self.assertIn("repository root", result.stderr.decode())

    def test_go_rust_swift_comments_and_strings_are_not_declarations(self):
        from evergreen.till import till

        self.track({
            "lib.go": "/*\nfunc Phantom() {}\n*/\nfunc Real() {}\n",
            "lib.rs": "// pub fn phantom() {}\npub fn shown() {}\n",
            "lib.swift": (
                '/*\nfunc phantomTwo() {}\n*/\n'
                'let doc = "func phantomThree() {}"\nfunc real() {}\n'
            ),
        })

        report = till(self.repo)

        # `doc` is a real declaration; the masked string body around it is not.
        self.assertEqual(
            sorted((c.symbol, c.path) for c in report.candidates),
            [("Real", "lib.go"), ("doc", "lib.swift"),
             ("real", "lib.swift"), ("shown", "lib.rs")],
        )

    def test_rust_traits_and_statics_are_inventoried(self):
        from evergreen.till import till

        self.track({"shapes.rs": (
            "pub trait Shape {\n"
            "    fn area(&self) -> f64;\n"
            "}\n"
            "pub static MAX: i32 = 10;\n"
            "static hidden: i32 = 3;\n"
        )})

        report = till(self.repo)

        self.assertEqual(
            sorted((c.symbol, c.kind) for c in report.candidates),
            [("MAX", "static"), ("Shape", "trait")],
        )

    def test_swift_actors_are_inventoried(self):
        from evergreen.till import till

        self.track({"counter.swift": "actor Counter {\n}\n"})

        report = till(self.repo)

        self.assertEqual(
            [(c.symbol, c.kind) for c in report.candidates], [("Counter", "actor")]
        )

    def test_go_grouped_declarations_and_interface_methods_are_inventoried(self):
        from evergreen.till import till

        self.track({"lib.go": (
            "type Fooer interface {\n"
            "\tArea() float64\n"
            "\tsecret() int\n"
            "}\n"
            "const (\n"
            "\tMaxSize = 10\n"
            "\tminSize = 1\n"
            ")\n"
            "var (\n"
            "\tDefault = MaxSize\n"
            ")\n"
        )})

        report = till(self.repo)

        self.assertEqual(
            sorted((c.symbol, c.kind) for c in report.candidates),
            [("Area", "method"), ("Default", "var"), ("Fooer", "type"), ("MaxSize", "const")],
        )

    def test_code_after_a_closed_single_line_class_is_not_its_method(self):
        from evergreen.till import till

        self.track({"api.ts": "export class Client { fetch() {} }\n\n  phantom()\n"})

        report = till(self.repo)

        self.assertEqual([c.symbol for c in report.candidates], ["Client"])

    def test_export_aliases_report_the_published_name(self):
        from evergreen.till import till

        self.track({
            "esm.mjs": "function internal() {}\nexport { internal as publicApi };\n",
            "cjs.cjs": "function helper() {}\nexports.renamedApi = helper;\n",
        })

        report = till(self.repo)

        self.assertEqual(
            sorted((c.symbol, c.path) for c in report.candidates),
            [("publicApi", "esm.mjs"), ("renamedApi", "cjs.cjs")],
        )

    def test_java_types_enter_the_inventory(self):
        from evergreen.till import till

        self.track({"src/Registry.java": (
            "package registry;\n"
            "\n"
            "/* class Ghost {} */\n"
            "public final class Registry {\n"
            "    public static class Entry {\n"
            "    }\n"
            "    public sealed interface Listener permits Entry {\n"
            "    }\n"
            "    private static final class Hidden {\n"
            "    }\n"
            "}\n"
            "abstract class Base {\n"
            "}\n"
            "enum Mode {\n"
            "    ONCE\n"
            "}\n"
            "public record Point(int x, int y) {\n"
            "}\n"
        )})

        report = till(self.repo)

        self.assertEqual(report.warnings, ())
        self.assertEqual(report.source_files_in_scope, 1)
        self.assertEqual(
            sorted((c.symbol, c.kind) for c in report.candidates),
            [("Base", "class"), ("Entry", "class"), ("Listener", "interface"),
             ("Mode", "enum"), ("Point", "record"), ("Registry", "class")],
        )

    def test_java_public_methods_enter_the_inventory_and_bodies_do_not(self):
        from evergreen.till import till

        self.track({"Client.java": (
            "public class Client {\n"
            "    public Client(String host) {\n"
            "        connect(host);\n"
            "    }\n"
            "    public int value() {\n"
            "        return compute(1);\n"
            "    }\n"
            "    public static <T> List<T> wrap(T item) {\n"
            "        return null;\n"
            "    }\n"
            "    public <T extends Comparable<T>> T max(T[] items) {\n"
            "        return items[0];\n"
            "    }\n"
            "    private void connect(String host) {\n"
            "    }\n"
            "    private Client() {\n"
            "    }\n"
            "}\n"
            "interface Sink {\n"
            "    void accept(String line);\n"
            "}\n"
        )})

        report = till(self.repo)

        self.assertEqual(report.warnings, ())
        self.assertEqual(
            sorted(c.symbol for c in report.candidates),
            ["Client", "Client", "Sink", "accept", "max", "value", "wrap"],
        )

    def test_java_annotations_initializers_and_lambdas_invent_no_members(self):
        from evergreen.till import till

        self.track({"src/Registry.java": (
            "@Deprecated public class Registry {\n"
            "    static {\n"
            "        register(DEFAULTS);\n"
            "    }\n"
            "    {\n"
            "        warm(cache);\n"
            "    }\n"
            "    private final Runnable task = () -> {\n"
            "        process(queue);\n"
            "    };\n"
            "    private static final int LIMIT =\n"
            "        compute(8);\n"
            "    @Nullable public Entry find(String key) {\n"
            "        return lookup(key);\n"
            "    }\n"
            "    public @Nullable String name() {\n"
            "        return compute(1);\n"
            "    }\n"
            "    @Deprecated public void run() { class Local { public void leak() {} } }\n"
            "    @SuppressWarnings(\"unchecked\") @Override public int size() {\n"
            "        throw new IllegalStateException(size());\n"
            "    }\n"
            "}\n"
        )})

        report = till(self.repo)

        self.assertEqual(report.warnings, ())
        self.assertEqual(
            sorted((c.symbol, c.kind, c.line) for c in report.candidates),
            [("Registry", "class", 1), ("find", "method", 13), ("name", "method", 16),
             ("run", "method", 19), ("size", "method", 20)],
        )

    def test_untracked_unparsed_uppercase_and_script_files_are_counted(self):
        from evergreen.till import till

        self.track({"api.py": "def real():\n    pass\n"})
        (self.repo / "Main.java").write_text("public class Main {}\n", encoding="utf-8")
        (self.repo / "LOUD.PY").write_text("def loud():\n    pass\n", encoding="utf-8")
        (self.repo / "script").write_text("#!/bin/sh\n", encoding="utf-8")
        (self.repo / "notes").write_text("plain data\n", encoding="utf-8")

        report = till(self.repo)

        self.assertEqual([c.symbol for c in report.candidates], ["real"])
        self.assertTrue(any(
            "3 untracked source file(s) outside inventory" in item for item in report.warnings
        ))

    def test_import_line_mentions_outrank_local_variable_noise(self):
        from evergreen.till import till

        self.track({
            "a.py": "def key():\n    pass\ndef entry():\n    pass\n",
            "b.py": (
                "from a import entry\n"
                "entry()\n"
                "for key in range(3):\n"
                "    items.sort(key=len)\n"
                "    print(key)\n"
            ),
        })

        report = till(self.repo)

        # b.py's `key` locals and kwargs are name collisions, not references to a.key;
        # only the import line vouches for `entry`.
        symbols = [c.symbol for c in report.candidates]
        self.assertLess(symbols.index("entry"), symbols.index("key"))

    def test_names_on_import_continuation_lines_count_as_references(self):
        from evergreen.till import till

        self.track({
            "a.py": "def alpha():\n    pass\ndef beta():\n    pass\n",
            "b.py": "from a import (\n    beta,\n)\n",
            "a.js": "export function gamma() {}\nexport function delta() {}\n",
            "b.js": "import {\n  delta,\n} from './a.js';\n",
            "a.rs": "pub fn epsilon() {}\npub fn zeta() {}\n",
            "b.rs": "use a::{\n    zeta,\n};\n",
        })

        report = till(self.repo)
        symbols = [c.symbol for c in report.candidates]

        # Each pair declares its two names in the same file, in the same order; only the
        # continuation-line import separates them.
        for referenced, unreferenced in (
            ("beta", "alpha"), ("delta", "gamma"), ("zeta", "epsilon"),
        ):
            self.assertLess(symbols.index(referenced), symbols.index(unreferenced))

    def test_candidate_cap_warning_names_the_candidate_cap(self):
        from evergreen import till as module

        self.track({"api.py": "def one():\n    pass\ndef two():\n    pass\n"})

        with mock.patch.object(module, "MAX_GAP_CANDIDATES", 1):
            report = module.till(self.repo)

        self.assertIn("candidates truncated (maximum 1 candidates)", report.warnings)
        # The candidate cap, not the file cap, was the practical ceiling on this repo.
        self.assertEqual(module.MAX_GAP_CANDIDATES, 50_000)

    def test_test_and_vendor_exclusions_are_counted_in_a_warning(self):
        from evergreen.till import till

        self.track({
            "api.py": "def real():\n    pass\n",
            "tests/helper.sh": "helper() {\n  echo hi\n}\n",
            "tests/test_x.py": "def test_real():\n    pass\n",
            "vendor/lib.go": "func Vendored() {}\n",
            "node_modules/pkg/index.js": "export function vendored() {}\n",
            "third_party/Main.java": "public class Main {}\n",
            "tests/notes.md": "not source\n",
        })

        report = till(self.repo)

        self.assertEqual([c.symbol for c in report.candidates], ["real"])
        # The shell script under tests/ was absent from the inventory and from the
        # accounting alike, so nothing in the report said it existed.
        self.assertIn(
            "5 tracked source file(s) excluded by the "
            "tests/vendor/node_modules/third_party rule",
            report.warnings,
        )

    def test_shell_functions_and_python_constants_join_the_inventory(self):
        from evergreen.till import till

        self.track({
            "config.py": "DEFAULT_TIMEOUT = 30\n_HIDDEN = 1\n",
            "build.sh": "build_all() {\n  echo build\n}\n_private() {\n  :\n}\n",
        })

        report = till(self.repo)

        self.assertEqual(
            sorted((c.symbol, c.kind, c.path) for c in report.candidates),
            [("DEFAULT_TIMEOUT", "const", "config.py"), ("build_all", "func", "build.sh")],
        )

    def test_escaping_scope_path_raises_value_error_and_cli_exits_2(self):
        from evergreen.till import till

        self.track({"a.py": "def one():\n    pass\n"})

        with self.assertRaises(ValueError):
            till(self.repo, ("../outside",))
        result = self.run_cli("till", "../outside")
        self.assertEqual(result.returncode, 2)
        self.assertTrue(result.stderr.decode().startswith("evergreen:"))

    def test_trailing_slash_scope_directory_is_normalized(self):
        from evergreen.till import till

        self.track({
            "pkg/api.py": "def exposed():\n    pass\n",
            "other/mod.py": "def skipped():\n    pass\n",
        })

        report = till(self.repo, ("pkg/",))
        self.assertEqual([c.symbol for c in report.candidates], ["exposed"])
        with self.assertRaises(ValueError):
            till(self.repo, ("pkg//",))

    def test_r_declarations_masking_shebangs_tests_and_cross_file_ranking(self):
        from evergreen.till import till

        self.track({
            "R/model.R": (
                "#' @examples\n"
                "#' phantom_doc <- function(x) x\n"
                "# phantom_comment <- function(x) x\n"
                "DEFAULT_ALPHA <- 0.05\n"
                ".hidden_helper <- function(x) x + 1\n"
                "ModelClass <- R6::R6Class('ModelClass', public = list(\n"
                "  run = function(x) x\n"
                "))\n"
                "fit.model <- function(df) {\n"
                "inner <- function(y) y\n"
                "  x <<- function(z) z\n"
                "  txt <- \"\n"
                "phantom_str <- function(w) w\n"
                "\"\n"
                "  raw_txt <- r\"(phantom_raw <- function(w) w)\"\n"
                "  inner(df)\n"
                "}\n"
                "quick_scale = \\(x) x * 2\n"
                "scratch_df <- data.frame(x = 1)\n"
            ),
            "R/caller.R": (
                "library(stats)\n"
                "run_pipeline <- function(df) {\n"
                "  mypkg::fit.model(df)\n"
                "}\n"
            ),
            "bin/run_analysis": (
                "#!/usr/bin/env Rscript\n"
                "cli_entry <- function() invisible(NULL)\n"
            ),
            "tests/testthat/test-model.R": "test_helper <- function() TRUE\n",
            "test-top.R": "top_test <- function() TRUE\n",
        })

        report = till(self.repo)

        self.assertEqual(
            sorted((c.symbol, c.kind, c.path) for c in report.candidates),
            [
                ("DEFAULT_ALPHA", "const", "R/model.R"),
                ("ModelClass", "class", "R/model.R"),
                ("cli_entry", "function", "bin/run_analysis"),
                ("fit.model", "function", "R/model.R"),
                ("quick_scale", "function", "R/model.R"),
                ("run_pipeline", "function", "R/caller.R"),
            ],
        )
        # Cross-file `mypkg::fit.model` boosts `fit.model` to rank 1 ahead of unreferenced symbols.
        self.assertEqual(report.candidates[0].symbol, "fit.model")
        self.assertEqual(report.source_files_in_scope, 3)
        self.assertEqual(report.source_files_scanned, 3)
        self.assertFalse(any("outside inventory" in w for w in report.warnings))
        self.assertTrue(any("2 tracked source file(s) excluded" in w for w in report.warnings))

    def test_r_package_namespace_filters_exports_and_respects_export_pattern(self):
        from evergreen.till import till

        self.track({
            "NAMESPACE": (
                "# export(commented_out)\n"
                "export(fit.model, 'quick_scale')\n"
                "exportClasses(ModelClass)\n"
                "S3method(print, ModelClass)\n"
                "S3method(summary, ModelClass, custom_summary)\n"
            ),
            "R/pkg.R": (
                "fit.model <- function(x) x\n"
                "quick_scale <- \\(x) x\n"
                "ModelClass <- R6Class('ModelClass')\n"
                "print.ModelClass <- function(x, ...) x\n"
                "custom_summary <- function(object, ...) object\n"
                "internal_unexported <- function(x) x\n"
                "commented_out <- function(x) x\n"
            ),
            "scripts/standalone.R": "standalone_fn <- function(x) x\n",
            "packages/wild/NAMESPACE": 'exportPattern("^[[:alpha:]]+")\n',
            "packages/wild/R/all.R": (
                "exported_by_pattern <- function(x) x\n"
                ".hidden_by_dot <- function(x) x\n"
            ),
        })

        report = till(self.repo)
        self.assertEqual(
            sorted((c.symbol, c.path) for c in report.candidates),
            [
                ("ModelClass", "R/pkg.R"),
                ("custom_summary", "R/pkg.R"),
                ("exported_by_pattern", "packages/wild/R/all.R"),
                ("fit.model", "R/pkg.R"),
                ("print.ModelClass", "R/pkg.R"),
                ("quick_scale", "R/pkg.R"),
                ("standalone_fn", "scripts/standalone.R"),
            ],
        )

    def test_r_roxygen_export_visibility_and_namespace_drift_warning(self):
        from evergreen.till import till

        self.track({
            "NAMESPACE": "export(good_api)\n",
            "R/api.R": (
                "#' Good API\n#' @export\ngood_api <- function(x) x\n\n"
                "#' Stale export missing from NAMESPACE\n#' @export\nstale_api <- function(x) x\n\n"
                "#' Internal helper\n#' @keywords internal\ninternal_api <- function(x) x\n"
            ),
            "pkg_no_ns/R/roxy.R": (
                "#' Exported by roxygen\n#' @export\nroxy_public <- function(x) x\n\n"
                "#' Unexported helper\nroxy_private <- function(x) x\n"
            ),
            "pkg_internal_only/R/util.R": (
                "#' Plain public\nplain_public <- function(x) x\n\n"
                "#' Marked internal\n#' @keywords internal\nmarked_internal <- function(x) x\n"
            ),
        })

        report = till(self.repo)
        self.assertEqual(
            sorted((c.symbol, c.path) for c in report.candidates),
            [
                ("good_api", "R/api.R"),
                ("plain_public", "pkg_internal_only/R/util.R"),
                ("roxy_public", "pkg_no_ns/R/roxy.R"),
            ],
        )
        self.assertTrue(
            any("roxygen @export out of sync with NAMESPACE in R/api.R: stale_api" in w
                for w in report.warnings),
            report.warnings,
        )


if __name__ == "__main__":
    unittest.main()
