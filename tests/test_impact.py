import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from evergreen.evidence import Evidence


class ImpactTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.repo = Path(self.temporary.name) / "repo"
        self.repo.mkdir()

    def tearDown(self):
        self.temporary.cleanup()

    def write_map(self, maps, **root_changes):
        value = {"version": 1, "maps": maps}
        value.update(root_changes)
        (self.repo / ".evergreen-map.json").write_text(json.dumps(value))

    def mapping(self, sources=None, docs=None):
        return {
            "sources": sources or ["src/public-api/**"],
            "docs": docs or ["docs/api.md"],
        }

    def evidence(self, **changes):
        value = {
            "provider": "drift-shape", "version": "1.0", "type": "export-removed",
            "path": "src/public-api/client.py", "line": 8, "span": 1,
            "symbol": "Client", "old": "exported", "current": "missing",
            "confidence": "deterministic", "metadata": {},
        }
        value.update(changes)
        return Evidence(**value)

    def test_mapped_and_unmapped_changed_paths_are_additive_candidates(self):
        from evergreen.impact import impact

        self.write_map([self.mapping()])
        report = impact(self.repo, ["other.py", "src/public-api/client.py"], [])

        # The fixture is not a git repository, so the living-doc listing fails.
        self.assertEqual(report.warnings, (
            "living doc search failed (git unavailable, not a git repository, or a git "
            "error) — treating as zero living docs",
        ))
        self.assertEqual(
            [(candidate.path, candidate.rank) for candidate in report.candidates],
            [("docs/api.md", 100), ("other.py", 10), ("src/public-api/client.py", 10)],
        )
        self.assertIn("map src/public-api/** matched src/public-api/client.py",
                      report.candidates[0].reasons)
        self.assertTrue(all(not hasattr(candidate, "verdict") for candidate in report.candidates))

    def test_repo_argument_inside_the_worktree_is_rejected_not_silently_narrowed(self):
        from evergreen.impact import impact

        (self.repo / "src").mkdir()
        (self.repo / "docs").mkdir()
        (self.repo / "src/thing.py").write_text("def resolve():\n    pass\n", encoding="utf-8")
        (self.repo / "docs/api.md").write_text("Call `resolve` first.\n", encoding="utf-8")
        subprocess.run(["git", "init", "-q"], cwd=self.repo, check=True)
        subprocess.run(["git", "add", "."], cwd=self.repo, check=True)

        # From a subdirectory `git ls-files` narrows to it and docs/api.md vanishes silently.
        with self.assertRaises(ValueError):
            impact(self.repo / "src", ["src/thing.py"], [])
        result = subprocess.run(
            [sys.executable, str(Path(__file__).resolve().parents[1] / "cli" / "evergreen"),
             "impact", "src/thing.py"],
            cwd=self.repo / "src", capture_output=True, text=True,
        )
        self.assertEqual(result.returncode, 2)
        self.assertIn("repository root", result.stderr)

    def test_zero_config_discovers_tracked_living_docs_by_path_and_contract_symbol(self):
        from evergreen.impact import impact

        (self.repo / "src/public-api").mkdir(parents=True)
        (self.repo / "src/public-api/client.py").write_text(
            "class Client:\n    pass\n", encoding="utf-8"
        )
        (self.repo / "docs").mkdir()
        (self.repo / "docs/usage.md").write_text(
            "Implementation: `src/public-api/client.py`.\n", encoding="utf-8"
        )
        (self.repo / "docs/api.md").write_text(
            "Construct a `Client` for each service.\n", encoding="utf-8"
        )
        (self.repo / "docs/2026-07-12-audit.md").write_text(
            "Snapshot of Client in src/public-api/client.py.\n", encoding="utf-8"
        )
        (self.repo / "docs/superpowers/specs").mkdir(parents=True)
        (self.repo / "docs/superpowers/specs/history.md").write_text(
            "Historical Client plan for src/public-api/client.py.\n", encoding="utf-8"
        )
        subprocess.run(["git", "init", "-q"], cwd=self.repo, check=True)
        subprocess.run(["git", "add", "."], cwd=self.repo, check=True)

        report = impact(self.repo, ["src/public-api/client.py"], [])

        self.assertEqual(
            [(candidate.path, candidate.rank) for candidate in report.candidates],
            [
                ("docs/api.md", 80),
                ("docs/usage.md", 80),
                ("src/public-api/client.py", 10),
            ],
        )
        self.assertIn("contract symbol Client", report.candidates[0].reasons[0])
        self.assertIn("changed path src/public-api/client.py", report.candidates[1].reasons[0])

    def test_zero_config_doc_search_has_a_deterministic_file_bound(self):
        from evergreen import impact as module

        (self.repo / "src").mkdir()
        (self.repo / "src/client.py").write_text("class Client:\n    pass\n")
        (self.repo / "docs").mkdir()
        for name in ("a.md", "b.md"):
            (self.repo / "docs" / name).write_text("Client\n")
        subprocess.run(["git", "init", "-q"], cwd=self.repo, check=True)
        subprocess.run(["git", "add", "."], cwd=self.repo, check=True)

        with mock.patch.object(module, "MAX_DOC_SEARCH_FILES", 1):
            report = module.impact(self.repo, ["src/client.py"], [])

        self.assertEqual([item.path for item in report.candidates], [
            "docs/a.md", "src/client.py",
        ])
        self.assertTrue(any("living docs truncated" in item for item in report.warnings))
        self.assertFalse(any("living doc search failed" in item for item in report.warnings))

    def test_doc_listing_killed_by_the_deadline_warns_truncated_not_failed(self):
        from evergreen import impact as module

        (self.repo / "src").mkdir()
        (self.repo / "src/client.py").write_text("class Client:\n    pass\n")
        (self.repo / "docs").mkdir()
        (self.repo / "docs/api.md").write_text("Client\n")
        subprocess.run(["git", "init", "-q"], cwd=self.repo, check=True)
        subprocess.run(["git", "add", "."], cwd=self.repo, check=True)

        # A deadline already in the past kills git on the first loop check, so
        # the payload is None while truncation is genuine.
        with mock.patch.object(module, "DOC_SEARCH_TIMEOUT_SECONDS", -1):
            paths, status = module._tracked_living_docs(self.repo)
            report = module.impact(self.repo, ["src/client.py"], [])

        self.assertEqual((paths, status), ([], "truncated"))
        self.assertEqual([item.path for item in report.candidates], ["src/client.py"])
        self.assertTrue(any("living docs truncated" in item for item in report.warnings))
        self.assertFalse(any("living doc search failed" in item for item in report.warnings))

    def test_failed_doc_listing_warns_instead_of_reporting_zero_living_docs(self):
        from evergreen import impact as module

        # No `git init`: `git ls-files` exits non-zero, so the search failed
        # outright rather than returning an empty but trustworthy listing.
        (self.repo / "src").mkdir()
        (self.repo / "src/client.py").write_text("class Client:\n    pass\n")

        paths, status = module._tracked_living_docs(self.repo)
        report = module.impact(self.repo, ["src/client.py"], [])

        self.assertEqual((paths, status), ([], "failed"))
        self.assertEqual([item.path for item in report.candidates], ["src/client.py"])
        self.assertTrue(any("living doc search failed" in item for item in report.warnings))
        self.assertFalse(any("truncated" in item for item in report.warnings))

    def test_zero_config_doc_search_has_a_deterministic_byte_bound(self):
        from evergreen import impact as module

        (self.repo / "src").mkdir()
        (self.repo / "src/client.py").write_text("class Client:\n    pass\n")
        (self.repo / "docs").mkdir()
        (self.repo / "docs/api.md").write_text("Client\n")
        subprocess.run(["git", "init", "-q"], cwd=self.repo, check=True)
        subprocess.run(["git", "add", "."], cwd=self.repo, check=True)

        with mock.patch.object(module, "MAX_DOC_SEARCH_BYTES", 1):
            report = module.impact(self.repo, ["src/client.py"], [])

        self.assertEqual([item.path for item in report.candidates], ["src/client.py"])
        self.assertTrue(any("living doc search truncated" in item for item in report.warnings))

    def test_zero_config_source_scan_has_aggregate_byte_and_work_bounds(self):
        from evergreen import impact as module

        (self.repo / "src").mkdir()
        for name in ("a.py", "b.py", "c.py"):
            (self.repo / "src" / name).write_bytes(b"1234")
        with mock.patch.object(module, "MAX_SOURCE_SCAN_BYTES", 5), \
             mock.patch.object(module, "MAX_SOURCE_SCAN_WORK", 2):
            report = module.impact(self.repo, ["src/a.py", "src/b.py", "src/c.py"], [])

        self.assertEqual([item.path for item in report.candidates],
                         ["src/a.py", "src/b.py", "src/c.py"])
        self.assertTrue(any("source contract scan truncated" in item
                            for item in report.warnings))

    def test_files_past_the_per_file_bound_are_named_in_a_warning(self):
        from evergreen import impact as module

        (self.repo / "app.py").write_text("class Client:\n    pass\n")
        (self.repo / "exact.py").write_bytes(b"class Exact:\n    pass\n".ljust(64))
        (self.repo / "gen.py").write_bytes(b"class Generated:\n    pass\n".ljust(65))
        (self.repo / "BIG.md").write_bytes(b"`Client` in `app.py`\n".ljust(65))
        (self.repo / "SMALL.md").write_text("`Client` `Exact` `Generated`\n")
        (self.repo / "LINK.md").symlink_to("BIG.md")
        (self.repo / "GONE.md").write_text("gone\n")
        subprocess.run(["git", "init", "-q"], cwd=self.repo, check=True)
        subprocess.run(["git", "add", "."], cwd=self.repo, check=True)
        (self.repo / "GONE.md").unlink()

        with mock.patch.object(module, "MAX_FILE_BYTES", 64):
            report = module.impact(
                self.repo, ["app.py", "exact.py", "gen.py", "missing.py"], []
            )

        self.assertEqual(report.warnings, (
            "living doc too large to search: BIG.md (maximum 64 bytes)",
            "source file too large to scan: gen.py (maximum 64 bytes)",
        ))
        by_path = {item.path: item.reasons for item in report.candidates}
        self.assertEqual(by_path["SMALL.md"], (
            "living doc mentions contract symbol Client",
            "living doc mentions contract symbol Exact",
        ))
        self.assertNotIn("BIG.md", by_path)

    def test_r_files_past_the_per_file_bound_are_named_in_a_warning(self):
        from evergreen import impact as module
        from evergreen import till as till_module

        (self.repo / "R").mkdir()
        (self.repo / "man").mkdir()
        (self.repo / "R/config.R").write_text("load_cfg <- function(path) path\n")
        (self.repo / "NAMESPACE").write_bytes(b"export(load_cfg)\n".ljust(65))
        (self.repo / "man/load_cfg.Rd").write_bytes(b"\\alias{load_cfg}\n".ljust(65))
        (self.repo / "man/small.Rd").write_text("\\link{load_cfg}\n")
        subprocess.run(["git", "init", "-q"], cwd=self.repo, check=True)
        subprocess.run(["git", "add", "."], cwd=self.repo, check=True)

        with mock.patch.object(module, "MAX_FILE_BYTES", 64):
            report = module.impact(self.repo, ["R/config.R"], [])
            inventory = till_module.till(self.repo)

        namespace = "R namespace too large to read: NAMESPACE (maximum 64 bytes)"
        self.assertEqual(report.warnings, (
            namespace, "roxygen file too large to search: man/load_cfg.Rd (maximum 64 bytes)",
        ))
        self.assertEqual([item.path for item in report.candidates], ["man/small.Rd", "R/config.R"])
        self.assertIn(namespace, inventory.warnings)

    def make_roxygen_repo(self, extra=()):
        files = {
            "R/config.R": "load_cfg <- function(path) path\n",
            "man/a.Rd": "\\link{load_cfg}\n",
            "man/b.Rd": "\\link{load_cfg}\n".ljust(40),
            "man/c.Rd": "\\link{load_cfg}\n",
            **dict(extra),
        }
        for name, text in files.items():
            (self.repo / name).parent.mkdir(exist_ok=True)
            (self.repo / name).write_text(text)
        subprocess.run(["git", "init", "-q"], cwd=self.repo, check=True)
        subprocess.run(["git", "add", "."], cwd=self.repo, check=True)

    def test_the_roxygen_search_warns_when_its_share_of_the_byte_budget_runs_out(self):
        from evergreen import impact as module

        # a.Rd and c.Rd are 16 bytes each, b.Rd is 40, the living doc is 10.
        self.make_roxygen_repo({"README.md": "`nothing`\n"})
        cases = (
            (10, [], True),                                       # the living doc spent it all
            (26, ["man/a.Rd"], True),                             # a.Rd spends the rest
            (42, ["man/a.Rd", "man/c.Rd"], True),                 # b.Rd does not fit, c.Rd does
            (82, ["man/a.Rd", "man/b.Rd", "man/c.Rd"], False),    # an exact fit skips nothing
        )
        for limit, found, truncated in cases:
            with self.subTest(limit=limit), \
                 mock.patch.object(module, "MAX_DOC_SEARCH_BYTES", limit):
                report = module.impact(self.repo, ["R/config.R"], [])

                self.assertEqual(
                    [item.path for item in report.candidates], [*found, "R/config.R"]
                )
                self.assertEqual(report.warnings, (
                    f"roxygen search truncated (maximum {limit} bytes, shared with living docs)",
                ) if truncated else ())

    def test_a_spent_byte_budget_with_no_roxygen_file_left_to_read_is_not_a_warning(self):
        from evergreen import impact as module

        (self.repo / "R").mkdir()
        (self.repo / "R/config.R").write_text("load_cfg <- function(path) path\n")
        (self.repo / "README.md").write_text("`nothing`\n")
        subprocess.run(["git", "init", "-q"], cwd=self.repo, check=True)
        subprocess.run(["git", "add", "."], cwd=self.repo, check=True)

        with mock.patch.object(module, "MAX_DOC_SEARCH_BYTES", 10):
            report = module.impact(self.repo, ["R/config.R"], [])

        self.assertEqual(report.warnings, ())

    def test_a_truncated_roxygen_file_listing_is_a_warning(self):
        from evergreen import impact as module

        self.make_roxygen_repo()

        with mock.patch.object(module, "MAX_DOC_LIST_BYTES", 8):
            report = module.impact(self.repo, ["R/config.R"], [])

        self.assertEqual(report.warnings, (
            "roxygen file listing truncated (maximum 8 path bytes or 3 seconds)",
        ))

    def test_contract_symbol_scan_returns_truncation_metadata(self):
        from evergreen import impact as module

        (self.repo / "a.py").write_text("class A:\n    pass\n")
        with mock.patch.object(module, "MAX_SOURCE_SCAN_WORK", 0):
            symbols, truncated = module._contract_symbols(self.repo, ["a.py"])

        self.assertEqual(symbols, [])
        self.assertTrue(truncated)

    def test_contract_symbol_scan_obeys_deadline_before_reading(self):
        from evergreen import impact as module

        (self.repo / "a.py").write_text("class A:\n    pass\n")
        with mock.patch.object(module.time, "monotonic", side_effect=[0, 4]), \
             mock.patch.object(module, "SOURCE_SCAN_TIMEOUT_SECONDS", 3), \
             mock.patch.object(module, "_bounded_regular_bytes") as read:
            symbols, truncated = module._contract_symbols(self.repo, ["a.py"])

        self.assertEqual(symbols, [])
        self.assertTrue(truncated)
        read.assert_not_called()

    def test_contract_symbol_scan_reports_deadline_exceeded_during_read(self):
        from evergreen import impact as module

        (self.repo / "a.py").write_text("class A:\n    pass\n")

        def slow_read(*_args):
            import time
            time.sleep(0.05)
            return b"class A:\n    pass\n"

        with mock.patch.object(module, "SOURCE_SCAN_TIMEOUT_SECONDS", 0.01), \
             mock.patch.object(module, "_bounded_regular_bytes", side_effect=slow_read):
            symbols, truncated = module._contract_symbols(self.repo, ["a.py"])

        self.assertEqual(symbols, [])
        self.assertTrue(truncated)

    def test_contract_symbol_cap_reports_truthful_truncation(self):
        from evergreen import impact as module

        (self.repo / "many.py").write_text(
            "".join(f"class Symbol{index}:\n    pass\n" for index in range(101))
        )

        symbols, truncated = module._contract_symbols(self.repo, ["many.py"])

        self.assertEqual(len(symbols), module.MAX_CONTRACT_SYMBOLS)
        self.assertTrue(truncated)

    def test_multiple_maps_merge_reasons_dedupe_and_sort_deterministically(self):
        from evergreen.impact import impact, load_map

        maps = [
            self.mapping(["src/**"], ["README.md", "docs/api.md"]),
            self.mapping(["src/public-api/**"], ["docs/api.md"]),
        ]
        self.write_map(list(reversed(maps)) + [maps[0]])
        loaded, warnings = load_map(self.repo)
        first = impact(self.repo, ["src/public-api/client.py"], [])
        second = impact(self.repo, ["src/public-api/client.py"], [])

        self.assertEqual(len(loaded), 2)
        self.assertEqual(len(warnings), 1)
        self.assertIn("duplicate", warnings[0])
        self.assertEqual(first, second)
        self.assertEqual([candidate.path for candidate in first.candidates], [
            "docs/api.md", "README.md", "src/public-api/client.py",
        ])
        self.assertEqual(len(first.candidates[0].reasons), 2)

    def test_invalid_patterns_and_records_warn_while_valid_maps_survive(self):
        from evergreen.impact import load_map

        self.write_map([
            self.mapping(["../escape/**"]),
            self.mapping(["src/[broken"]),
            self.mapping(["src/**"], ["../outside.md"]),
            self.mapping(["src/**"], ["docs/source.md"]),
            {"sources": "src/**", "docs": []},
            self.mapping(["src/**", "src/**"], ["docs/duplicate.md"]),
        ])
        maps, warnings = load_map(self.repo)

        self.assertEqual(len(maps), 1)
        self.assertEqual(maps[0].docs, ("docs/source.md",))
        self.assertEqual(len(warnings), 5)

    def test_valid_fnmatch_character_classes_are_accepted(self):
        from evergreen.impact import load_map

        self.write_map([
            self.mapping(["src/[!a]*.py"], ["docs/not-a.md"]),
            self.mapping(["src/[[]generated.py"], ["docs/generated.md"]),
        ])
        maps, warnings = load_map(self.repo)

        self.assertEqual(len(maps), 2)
        self.assertEqual(warnings, [])

    def test_unbalanced_closing_bracket_rejects_only_its_map(self):
        from evergreen.impact import load_map

        self.write_map([
            self.mapping(["src/file].py"], ["docs/bad.md"]),
            self.mapping(["src/[a/file].py"], ["docs/cross-segment.md"]),
            self.mapping(["src/file.py"], ["docs/good.md"]),
        ])
        maps, warnings = load_map(self.repo)

        self.assertEqual([mapping.docs for mapping in maps], [("docs/good.md",)])
        self.assertEqual(warnings, [
            "map 1: source pattern has invalid brackets",
            "map 2: source pattern has invalid brackets",
        ])

    def test_segment_aware_globs_keep_star_shallow_and_globstar_recursive(self):
        from evergreen.impact import impact

        self.write_map([
            self.mapping(["src/*.py"], ["docs/shallow.md"]),
            self.mapping(["src/**"], ["docs/recursive.md"]),
            self.mapping(["src/**/client.py"], ["docs/client.md"]),
        ])
        nested = impact(self.repo, ["src/nested/api.py"], [])
        direct = impact(self.repo, ["src/client.py"], [])

        nested_paths = [candidate.path for candidate in nested.candidates]
        direct_paths = [candidate.path for candidate in direct.candidates]
        self.assertNotIn("docs/shallow.md", nested_paths)
        self.assertIn("docs/recursive.md", nested_paths)
        self.assertIn("docs/shallow.md", direct_paths)
        self.assertIn("docs/client.md", direct_paths)

    def test_over_segment_glob_is_rejected_before_matching_without_suppressing_baseline(self):
        from evergreen import impact as module

        hostile_pattern = "/".join(["**", "a"] * 800)
        self.write_map([self.mapping([hostile_pattern], ["docs/hostile.md"])])
        report = module.impact(self.repo, ["src/a.py"], [])

        self.assertEqual([candidate.path for candidate in report.candidates], ["src/a.py"])
        self.assertTrue(any("source pattern has too many segments" in warning
                            for warning in report.warnings))
        self.assertFalse(any("matching work truncated" in warning
                             for warning in report.warnings))

    def test_over_segment_changed_path_warns_while_valid_baseline_survives(self):
        from evergreen.impact import impact

        hostile_path = "/".join(["a"] * 65)
        boundary_path = "/".join(["b"] * 64)
        report = impact(self.repo, [hostile_path, boundary_path, "valid.py"], [])

        self.assertEqual({candidate.path for candidate in report.candidates}, {
            boundary_path, "valid.py",
        })
        self.assertTrue(any("changed path has too many segments" in warning
                            for warning in report.warnings))

    def test_deleted_source_and_missing_doc_targets_are_valid_candidates(self):
        from evergreen.impact import impact

        self.write_map([self.mapping(["deleted/**"], ["docs/deleted-api.md"])])
        report = impact(self.repo, ["deleted/old.py"], [])

        self.assertEqual([candidate.path for candidate in report.candidates], [
            "docs/deleted-api.md", "deleted/old.py",
        ])

    def test_provider_evidence_expands_source_and_mapped_doc_candidates_only(self):
        from evergreen.impact import impact

        self.write_map([self.mapping()])
        report = impact(self.repo, [], [self.evidence()])

        self.assertEqual([(candidate.path, candidate.rank) for candidate in report.candidates], [
            ("docs/api.md", 100), ("src/public-api/client.py", 50),
        ])
        self.assertIn("evidence drift-shape@1.0 export-removed (deterministic)",
                      report.candidates[1].reasons)
        self.assertFalse(any(word in reason.lower() for candidate in report.candidates
                             for reason in candidate.reasons for word in ("finding", "verdict")))

    def test_deterministic_fixture_remains_a_candidate_without_semantic_verdict(self):
        from evergreen.evidence import load_evidence
        from evergreen.impact import impact

        root = Path(__file__).resolve().parents[1]
        evidence, warnings = load_evidence(root / "examples/provider-evidence.json", root)
        timeout = next(item for item in evidence if item.type == "constant-value-changed")
        return_contract = next(item for item in evidence
                               if item.type == "return-contract-changed")

        self.assertEqual(warnings, [])
        self.assertEqual(return_contract.line, 11)
        report = impact(root, [], [timeout])
        paths = [candidate.path for candidate in report.candidates]
        source = next(item for item in report.candidates
                      if item.path == "eval/fixture/config.py")
        self.assertIn("(deterministic)", source.reasons[0])
        # Evidence with no changed path still reaches the living docs that name it.
        self.assertIn("README.md", paths)
        self.assertFalse(hasattr(source, "finding"))
        self.assertFalse(hasattr(source, "verdict"))

        boundary = (root / "examples/provider-boundary.md").read_text()
        self.assertIn("Expected: no finding", boundary)
        self.assertIn("per-project timeout override remains true", boundary)

    def test_evidence_alone_nominates_docs_by_path_and_by_symbol(self):
        from evergreen.evidence import load_evidence
        from evergreen.impact import impact

        root = Path(__file__).resolve().parents[1]
        (self.repo / "README.md").write_text(
            "Call `load_config()`; it lives in `eval/fixture/config.py`.\n", encoding="utf-8"
        )
        subprocess.run(["git", "init", "-q"], cwd=self.repo, check=True)
        subprocess.run(["git", "add", "."], cwd=self.repo, check=True)
        evidence, warnings = load_evidence(root / "examples/provider-evidence.json", self.repo)

        self.assertEqual(warnings, [])
        report = impact(self.repo, [], evidence)

        readme = next(item for item in report.candidates if item.path == "README.md")
        self.assertIn(
            "living doc mentions evidence path eval/fixture/config.py", readme.reasons
        )
        self.assertIn("evidence symbol load_config", readme.reasons)

    def test_path_mentions_need_a_token_boundary_and_a_bare_name_needs_a_path_token(self):
        from evergreen.impact import impact

        (self.repo / "docs").mkdir()
        (self.repo / "docs/near.md").write_text(
            "The file xsrc/thing.py belongs to another tree.\n", encoding="utf-8"
        )
        (self.repo / "docs/prose.md").write_text(
            "The evergreen approach keeps documentation alive.\n", encoding="utf-8"
        )
        (self.repo / "docs/real.md").write_text(
            "See src/thing.py and evergreen/impact.py.\n", encoding="utf-8"
        )
        subprocess.run(["git", "init", "-q"], cwd=self.repo, check=True)
        subprocess.run(["git", "add", "."], cwd=self.repo, check=True)

        report = impact(self.repo, ["src/thing.py", "evergreen"], [])
        paths = {candidate.path for candidate in report.candidates}

        self.assertIn("docs/real.md", paths)
        self.assertNotIn("docs/near.md", paths)
        self.assertNotIn("docs/prose.md", paths)

    def test_symbol_match_cap_warns_and_stops_counting_document_frequency(self):
        from evergreen import impact as module

        (self.repo / "src").mkdir()
        (self.repo / "src/client.py").write_text("class Client:\n    pass\n", encoding="utf-8")
        (self.repo / "docs").mkdir()
        (self.repo / "docs/api.md").write_text("Use `Client`.\n", encoding="utf-8")
        subprocess.run(["git", "init", "-q"], cwd=self.repo, check=True)
        subprocess.run(["git", "add", "."], cwd=self.repo, check=True)

        with mock.patch.object(module, "MAX_SYMBOL_MATCHES", 0):
            report = module.impact(self.repo, ["src/client.py"], [])

        self.assertIn("symbol matches truncated (maximum 0)", report.warnings)
        self.assertFalse(any(
            reason.startswith("living doc mentions contract symbol")
            for candidate in report.candidates for reason in candidate.reasons
        ))

    def test_fixture_golden_and_testdata_trees_are_exempt_docs(self):
        from evergreen.impact import impact

        for directory in ("fixtures", "__fixtures__", "golden", "testdata"):
            (self.repo / directory).mkdir()
            (self.repo / directory / "notes.md").write_text(
                "Mentions src/thing.py.\n", encoding="utf-8"
            )
        # Singular `fixture` stays live: it is where the repo's own worked example lives.
        (self.repo / "fixture").mkdir()
        (self.repo / "fixture/README.md").write_text(
            "Mentions src/thing.py.\n", encoding="utf-8"
        )
        (self.repo / "docs").mkdir()
        (self.repo / "docs/live.md").write_text(
            "Mentions src/thing.py.\n", encoding="utf-8"
        )
        subprocess.run(["git", "init", "-q"], cwd=self.repo, check=True)
        subprocess.run(["git", "add", "."], cwd=self.repo, check=True)

        report = impact(self.repo, ["src/thing.py"], [])

        self.assertEqual(
            sorted(candidate.path for candidate in report.candidates),
            ["docs/live.md", "fixture/README.md", "src/thing.py"],
        )

    def test_impact_revalidates_hostile_and_malformed_evidence_without_aborting(self):
        from evergreen.impact import impact

        hostile = [
            object(),
            self.evidence(provider="bad\nprovider"),
            self.evidence(confidence="certain"),
            self.evidence(line="8"),
            self.evidence(path="bad\npath.py"),
            self.evidence(provider="valid", path="valid.py"),
        ]
        report = impact(self.repo, [], hostile)

        self.assertEqual([candidate.path for candidate in report.candidates], ["valid.py"])
        self.assertEqual(
            len([warning for warning in report.warnings if "evidence" in warning]), 5
        )

    def test_input_and_evidence_order_do_not_change_report_order(self):
        from evergreen.impact import impact

        self.write_map([])
        evidence = [self.evidence(path="z.py"), self.evidence(path="a.py", provider="other")]
        first = impact(self.repo, ["m.py", "b.py"], evidence)
        second = impact(self.repo, ["b.py", "m.py"], list(reversed(evidence)))

        self.assertEqual(first, second)
        self.assertEqual([candidate.path for candidate in first.candidates], [
            "a.py", "z.py", "b.py", "m.py",
        ])

    def test_missing_or_hostile_config_never_suppresses_normal_candidates(self):
        from evergreen import impact as module

        missing = module.impact(self.repo, ["src/a.py"], [])
        self.assertEqual([candidate.path for candidate in missing.candidates], ["src/a.py"])
        self.assertFalse(any("config" in warning for warning in missing.warnings))

        config = self.repo / ".evergreen-map.json"
        config.write_text("not json")
        malformed = module.impact(self.repo, ["src/a.py"], [])
        self.assertEqual([candidate.path for candidate in malformed.candidates], ["src/a.py"])
        self.assertTrue(malformed.warnings)

        config.write_text("{}" + " " * 20)
        with mock.patch.object(module, "MAX_FILE_BYTES", 4):
            maps, warnings = module.load_map(self.repo)
        self.assertEqual(maps, [])
        self.assertTrue(any("too large" in warning for warning in warnings))

    def test_collection_work_output_and_reason_bounds_warn_deterministically(self):
        from evergreen import impact as module

        self.write_map([
            self.mapping(["src/**", "src/*.py"], ["docs/a.md", "docs/b.md", "docs/c.md"]),
        ])
        evidence = [self.evidence(path="z.py"), self.evidence(path="a.py", provider="other")]
        with mock.patch.object(module, "MAX_CHANGED_PATHS", 2), \
             mock.patch.object(module, "MAX_EVIDENCE_ITEMS", 1), \
             mock.patch.object(module, "MAX_CANDIDATES", 2), \
             mock.patch.object(module, "MAX_REASONS_PER_CANDIDATE", 1):
            first = module.impact(self.repo, ["src/z.py", "src/a.py", "src/m.py"], evidence)
            second = module.impact(
                self.repo, ["src/z.py", "src/a.py", "src/ignored.py"], evidence
            )

        self.assertEqual(first, second)
        self.assertLessEqual(len(first.candidates), 2)
        self.assertTrue(all(len(candidate.reasons) <= 1 for candidate in first.candidates))
        self.assertTrue(any("changed paths truncated" in warning for warning in first.warnings))
        self.assertTrue(any("evidence items truncated" in warning for warning in first.warnings))
        self.assertTrue(any("candidates truncated" in warning for warning in first.warnings))

        with mock.patch.object(module, "MAX_MATCH_WORK", 1):
            bounded = module.impact(self.repo, ["src/a.py", "src/b.py"], [])
        self.assertTrue(any("matching work truncated" in warning for warning in bounded.warnings))

    def test_candidate_cap_reserves_changed_path_before_additive_candidates(self):
        from evergreen import impact as module

        self.write_map([self.mapping(["src/**"], ["docs/a.md"])])
        with mock.patch.object(module, "MAX_CANDIDATES", 1):
            report = module.impact(
                self.repo, ["src/changed.py"], [self.evidence(path="src/evidence.py")]
            )

        self.assertEqual([candidate.path for candidate in report.candidates], [
            "src/changed.py",
        ])
        self.assertTrue(any("candidates truncated" in warning for warning in report.warnings))

    def test_impact_rejects_non_concrete_inputs_and_slices_before_validation(self):
        from evergreen import impact as module

        class HostileIterable:
            def __iter__(self):
                raise AssertionError("must not consume hostile iterable")

        class HostileList(list):
            def __len__(self):
                raise AssertionError("must not inspect hostile sequence subclass")

        rejected = module.impact(self.repo, HostileIterable(), HostileIterable())
        self.assertEqual(rejected.candidates, ())
        self.assertTrue(any("changed paths must be" in warning for warning in rejected.warnings))
        self.assertTrue(any("evidence must be" in warning for warning in rejected.warnings))

        subclassed = module.impact(self.repo, HostileList(), HostileList())
        self.assertEqual(subclassed.candidates, ())

        with mock.patch.object(module, "MAX_CHANGED_PATHS", 1), \
             mock.patch.object(module, "MAX_EVIDENCE_ITEMS", 1):
            bounded = module.impact(
                self.repo,
                ["kept.py", object()],
                [self.evidence(path="evidence.py"), object()],
            )
        self.assertEqual([candidate.path for candidate in bounded.candidates], [
            "evidence.py", "kept.py",
        ])
        self.assertFalse(any("invalid type" in warning for warning in bounded.warnings))
        self.assertTrue(any("changed paths truncated" in warning for warning in bounded.warnings))
        self.assertTrue(any("evidence items truncated" in warning for warning in bounded.warnings))

    def test_over_limit_inputs_retain_caller_order_prefix(self):
        from evergreen import impact as module

        self.assertIn("caller-order prefix", module.impact.__doc__)
        self.assertIn("never suppress", module.impact.__doc__)

        with mock.patch.object(module, "MAX_CHANGED_PATHS", 1), \
             mock.patch.object(module, "MAX_EVIDENCE_ITEMS", 1):
            first = module.impact(
                self.repo,
                ["first.py", "second.py"],
                [self.evidence(path="first-evidence.py"),
                 self.evidence(path="second-evidence.py")],
            )
            reversed_input = module.impact(
                self.repo,
                ["second.py", "first.py"],
                [self.evidence(path="second-evidence.py"),
                 self.evidence(path="first-evidence.py")],
            )

        self.assertEqual({candidate.path for candidate in first.candidates}, {
            "first.py", "first-evidence.py",
        })
        self.assertEqual({candidate.path for candidate in reversed_input.candidates}, {
            "second.py", "second-evidence.py",
        })

    def test_mapped_doc_additions_consume_matching_work_budget(self):
        from evergreen import impact as module

        self.write_map([self.mapping(["src/**"], ["docs/a.md", "docs/b.md", "docs/c.md"])])
        with mock.patch.object(module, "MAX_MATCH_WORK", 2):
            transition_bounded = module.impact(self.repo, ["src/a.py"], [])
        self.assertEqual([candidate.path for candidate in transition_bounded.candidates], [
            "src/a.py",
        ])
        self.assertTrue(any("matching work truncated" in warning
                            for warning in transition_bounded.warnings))

        with mock.patch.object(module, "MAX_MATCH_WORK", 4):
            report = module.impact(self.repo, ["src/a.py"], [])

        self.assertEqual([candidate.path for candidate in report.candidates], [
            "docs/a.md", "src/a.py",
        ])
        self.assertTrue(any("matching work truncated" in warning for warning in report.warnings))

    def test_total_reason_budget_gives_each_retained_candidate_one_first(self):
        from evergreen import impact as module

        self.write_map([
            self.mapping(["src/**", "src/*.py"], ["docs/a.md", "docs/b.md"]),
        ])
        with mock.patch.object(module, "MAX_CANDIDATES", 3), \
             mock.patch.object(module, "MAX_TOTAL_REASONS", 3):
            report = module.impact(self.repo, ["src/a.py"], [])

        self.assertEqual(len(report.candidates), 3)
        self.assertTrue(all(len(candidate.reasons) == 1 for candidate in report.candidates))
        self.assertTrue(any("reasons truncated" in warning for warning in report.warnings))

    def test_oversized_integer_literal_warns_instead_of_raising(self):
        from evergreen.impact import load_map

        (self.repo / ".evergreen-map.json").write_text(
            '{"version":' + "1" * 5000 + ',"maps":[]}'
        )
        maps, warnings = load_map(self.repo)

        self.assertEqual(maps, [])
        self.assertTrue(any("invalid JSON" in warning for warning in warnings))

    def test_duplicate_keys_reject_only_the_containing_map(self):
        from evergreen.impact import load_map

        valid = json.dumps(self.mapping(["src/valid/**"], ["docs/valid.md"]))
        duplicate = (
            '{"sources":["src/bad/**"],"sources":["src/other/**"],'
            '"docs":["docs/bad.md"]}'
        )
        (self.repo / ".evergreen-map.json").write_text(
            '{"version":1,"maps":[' + duplicate + "," + valid + "]}"
        )
        maps, warnings = load_map(self.repo)

        self.assertEqual(len(maps), 1)
        self.assertEqual(maps[0].docs, ("docs/valid.md",))
        self.assertEqual(warnings, ["map 1: duplicate JSON key: sources"])

    @unittest.skipUnless(hasattr(os, "mkfifo"), "FIFO test requires POSIX")
    def test_map_loader_rejects_non_regular_and_symlink_config_without_blocking(self):
        from evergreen.impact import load_map

        config = self.repo / ".evergreen-map.json"
        os.mkfifo(config)
        maps, warnings = load_map(self.repo)
        self.assertEqual(maps, [])
        self.assertEqual(warnings, ["map config must be a regular file"])

    def test_schema_and_example_match_candidate_only_map_contract(self):
        root = Path(__file__).parents[1]
        schema = json.loads((root / "schemas/evergreen-map-v1.schema.json").read_text())
        example = json.loads((root / "examples/evergreen-map.json").read_text())

        self.assertEqual(schema["properties"]["version"]["const"], 1)
        self.assertFalse(schema["additionalProperties"])
        self.assertEqual(example["version"], 1)
        self.assertTrue(example["maps"])
        self.assertIn("candidate", schema["description"].lower())
        self.assertNotIn("commands", schema["properties"])
        self.assertEqual(schema["x-duplicateKeyBehavior"], "reject-file")
        self.assertEqual(schema["x-impactInputBounds"], {
            "changedPaths": {
                "maxItems": 10000,
                "maxPathSegments": 64,
                "overLimit": "retain-caller-order-prefix",
            },
            "evidence": {
                "maxItems": 10000,
                "maxPathSegments": 64,
                "overLimit": "retain-caller-order-prefix",
            },
        })
        source = schema["properties"]["maps"]["items"]["properties"]["sources"]["items"]
        self.assertEqual(source["x-globSemantics"], "segment-aware")
        self.assertTrue(source["x-runtimeConstraints"]["balancedBracketClasses"])
        self.assertEqual(source["x-runtimeConstraints"]["maxSegments"], 64)
        self.assertIn("**", source["description"])
        self.assertIn("pattern", source)
        docs = schema["properties"]["maps"]["items"]["properties"]["docs"]["items"]
        self.assertEqual(docs["x-maxPathSegments"], 64)
        self.assertIn("pattern", docs)
        self.assertIn("repository-relative", docs["description"])
        self.assertEqual(
            schema["properties"]["maps"]["items"]["x-duplicateKeyBehavior"],
            "reject-containing-map",
        )

class SymbolContextRankTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.repo = Path(self.temporary.name) / "repo"
        self.repo.mkdir()
        (self.repo / "src").mkdir()
        (self.repo / "docs").mkdir()

    def tearDown(self):
        self.temporary.cleanup()

    def commit(self):
        subprocess.run(["git", "init", "-q"], cwd=self.repo, check=True)
        subprocess.run(["git", "add", "."], cwd=self.repo, check=True)

    def ranks(self, changed):
        from evergreen.impact import impact

        report = impact(self.repo, changed, [])
        return {candidate.path: candidate.rank for candidate in report.candidates}

    def test_prose_use_of_a_symbol_ranks_below_a_quoted_code_reference(self):
        (self.repo / "src/resolver.py").write_text("def resolve():\n    pass\n", encoding="utf-8")
        (self.repo / "docs/api.md").write_text(
            "Call `resolve` to pick a lane.\n", encoding="utf-8"
        )
        (self.repo / "docs/prose.md").write_text(
            "The path must resolve to a regular file.\n", encoding="utf-8"
        )
        self.commit()

        ranks = self.ranks(["src/resolver.py"])

        self.assertEqual(ranks["docs/api.md"], 80)
        self.assertEqual(ranks["docs/prose.md"], 20)

    def test_call_and_qualified_forms_count_as_code_context(self):
        (self.repo / "src/resolver.py").write_text("def resolve():\n    pass\n", encoding="utf-8")
        (self.repo / "docs/call.md").write_text("Invoke resolve() first.\n", encoding="utf-8")
        (self.repo / "docs/qualified.md").write_text(
            "Delegates to router.resolve for each row.\n", encoding="utf-8"
        )
        self.commit()

        ranks = self.ranks(["src/resolver.py"])

        self.assertEqual(ranks["docs/call.md"], 80)
        self.assertEqual(ranks["docs/qualified.md"], 80)

    def test_a_sentence_final_period_is_prose_not_a_qualified_name(self):
        (self.repo / "src/resolver.py").write_text("def resolve():\n    pass\n", encoding="utf-8")
        (self.repo / "docs/sentence.md").write_text("The path must resolve.\n", encoding="utf-8")
        (self.repo / "docs/attribute.md").write_text(
            "Read resolve.cache for the last lane.\n", encoding="utf-8"
        )
        self.commit()

        ranks = self.ranks(["src/resolver.py"])

        self.assertEqual(ranks["docs/sentence.md"], 20)
        self.assertEqual(ranks["docs/attribute.md"], 80)

    def test_fenced_blocks_are_code_context_and_survive_inline_backticks(self):
        (self.repo / "src/resolver.py").write_text("def resolve():\n    pass\n", encoding="utf-8")
        (self.repo / "docs/fenced.md").write_text(
            "Example:\n\n```python\nresolve\n```\n", encoding="utf-8"
        )
        self.commit()

        self.assertEqual(self.ranks(["src/resolver.py"])["docs/fenced.md"], 80)

    def test_a_stray_backtick_does_not_make_a_later_line_code_context(self):
        (self.repo / "src/resolver.py").write_text("def resolve():\n    pass\n", encoding="utf-8")
        (self.repo / "docs/stray.md").write_text(
            "A ` stray backtick opens nothing.\n\n"
            "The path must resolve to a regular file.\n\n"
            "Another ` sits here.\n",
            encoding="utf-8",
        )
        self.commit()

        self.assertEqual(self.ranks(["src/resolver.py"])["docs/stray.md"], 20)

    def test_an_unclosed_fence_does_not_claim_the_rest_of_the_document(self):
        (self.repo / "src/resolver.py").write_text("def resolve():\n    pass\n", encoding="utf-8")
        (self.repo / "docs/unclosed.md").write_text(
            "Example:\n\n```python\nprint(1)\n\n"
            "The path must resolve to a regular file.\n",
            encoding="utf-8",
        )
        (self.repo / "docs/mismatched.md").write_text(
            "Example:\n\n~~~python\nprint(1)\n```\n\n"
            "The path must resolve to a regular file.\n",
            encoding="utf-8",
        )
        self.commit()

        ranks = self.ranks(["src/resolver.py"])

        self.assertEqual(ranks["docs/unclosed.md"], 20)
        self.assertEqual(ranks["docs/mismatched.md"], 20)

    def test_carriage_returns_do_not_hide_a_fenced_block(self):
        (self.repo / "src/resolver.py").write_text("def resolve():\n    pass\n", encoding="utf-8")
        (self.repo / "docs/crlf.md").write_bytes(
            b"Example:\r\n\r\n```python\r\nresolve\r\n```\r\n"
        )
        self.commit()

        self.assertEqual(self.ranks(["src/resolver.py"])["docs/crlf.md"], 80)

    def test_identifier_shaped_bare_word_outranks_a_plain_english_bare_word(self):
        (self.repo / "src/resolver.py").write_text(
            "def resolve():\n    pass\n\n\ndef resolve_v3():\n    pass\n", encoding="utf-8"
        )
        (self.repo / "docs/distinct.md").write_text(
            "The resolve_v3 stage runs second.\n", encoding="utf-8"
        )
        (self.repo / "docs/plain.md").write_text(
            "We resolve the question later.\n", encoding="utf-8"
        )
        self.commit()

        ranks = self.ranks(["src/resolver.py"])

        self.assertEqual(ranks["docs/distinct.md"], 45)
        self.assertEqual(ranks["docs/plain.md"], 20)

    def build_frequency_corpus(self):
        """20 docs: `alpha` in 8 (40%), `bravo` in 5 (25%), `charlie` in 2 (10%)."""
        (self.repo / "src/runner.py").write_text(
            "def alpha():\n    pass\n\n\ndef bravo():\n    pass\n\n\ndef charlie():\n    pass\n",
            encoding="utf-8",
        )
        spread = ["alpha"] * 8 + ["bravo"] * 5 + ["charlie"] * 2 + [None] * 5
        for index, symbol in enumerate(spread):
            body = f"Use `{symbol}` to start.\n" if symbol else "Nothing here.\n"
            (self.repo / f"docs/page{index:02d}.md").write_text(body, encoding="utf-8")
        self.commit()
        return self.ranks(["src/runner.py"])

    def test_a_symbol_spread_across_the_corpus_drops_two_tiers(self):
        ranks = self.build_frequency_corpus()

        self.assertEqual(sorted({ranks[f"docs/page{index:02d}.md"] for index in range(8)}), [20])

    def test_a_moderately_frequent_symbol_drops_one_tier(self):
        ranks = self.build_frequency_corpus()

        self.assertEqual(sorted({ranks[f"docs/page{index:02d}.md"] for index in range(8, 13)}), [45])

    def test_a_rare_symbol_keeps_its_code_context_rank(self):
        ranks = self.build_frequency_corpus()

        self.assertEqual(sorted({ranks[f"docs/page{index:02d}.md"] for index in range(13, 15)}), [80])

    def test_frequency_demotion_never_suppresses_a_candidate(self):
        ranks = self.build_frequency_corpus()

        for index in range(15):
            self.assertIn(f"docs/page{index:02d}.md", ranks)
        for index in range(15, 20):
            self.assertNotIn(f"docs/page{index:02d}.md", ranks)


class ContractSymbolScopeTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.repo = Path(self.temporary.name) / "repo"
        self.repo.mkdir()
        (self.repo / "src").mkdir()
        (self.repo / "docs").mkdir()

    def tearDown(self):
        self.temporary.cleanup()

    def contracts(self, name, source, quoted):
        """Which of `quoted` the source file offers as a public contract symbol."""
        from evergreen.impact import impact

        (self.repo / "src" / name).write_text(source, encoding="utf-8")
        (self.repo / "docs/api.md").write_text(
            "".join(f"See `{symbol}`.\n" for symbol in quoted), encoding="utf-8"
        )
        subprocess.run(["git", "init", "-q"], cwd=self.repo, check=True)
        subprocess.run(["git", "add", "."], cwd=self.repo, check=True)
        report = impact(self.repo, [f"src/{name}"], [])
        prefix = "living doc mentions contract symbol "
        return {
            reason[len(prefix):]
            for candidate in report.candidates if candidate.path == "docs/api.md"
            for reason in candidate.reasons if reason.startswith(prefix)
        }

    def test_python_keeps_module_scope_and_methods_but_drops_closures_and_underscores(self):
        source = (
            "class Client:\n"
            "    def resolve(self):\n"
            "        def cached():\n"
            "            pass\n"
            "\n"
            "    def _reset(self):\n"
            "        pass\n"
            "\n"
            "\n"
            "class _Internal:\n"
            "    def result(self):\n"
            "        pass\n"
            "\n"
            "\n"
            "def load():\n"
            "    def helper():\n"
            "        pass\n"
            "\n"
            "\n"
            "def _bootstrap():\n"
            "    pass\n"
        )
        quoted = [
            "Client", "resolve", "cached", "_reset", "_Internal", "result",
            "load", "helper", "_bootstrap",
        ]

        self.assertEqual(
            self.contracts("client.py", source, quoted), {"Client", "resolve", "load"}
        )

    def test_java_public_members_indented_inside_a_class_stay_contracts(self):
        source = (
            "package registry;\n"
            "\n"
            "public class Registry {\n"
            "    public interface Listener {\n"
            "    }\n"
            "\n"
            "    public enum Mode {\n"
            "        ONCE\n"
            "    }\n"
            "}\n"
        )

        self.assertEqual(
            self.contracts("Registry.java", source, ["Registry", "Listener", "Mode"]),
            {"Registry", "Listener", "Mode"},
        )

    def test_java_stacked_modifier_types_are_contracts_and_commented_ones_are_not(self):
        source = (
            "/*\n"
            "class Ghost {}\n"
            "*/\n"
            "// interface Phantom {}\n"
            "public final class Registry {\n"
            "    public abstract static class Entry {\n"
            "    }\n"
            "    public int size() {\n"
            "        return 0;\n"
            "    }\n"
            "}\n"
        )

        self.assertEqual(
            self.contracts(
                "Registry.java", source, ["Ghost", "Phantom", "Registry", "Entry", "size"]
            ),
            {"Registry", "Entry", "size"},
        )

    def test_typescript_exports_survive_while_a_function_body_does_not(self):
        source = (
            "export class Widget {\n"
            "}\n"
            "\n"
            "export interface Options {\n"
            "}\n"
            "\n"
            "export function build() {\n"
            "  class Draft {\n"
            "  }\n"
            "}\n"
        )
        quoted = ["Widget", "Options", "build", "Draft"]

        self.assertEqual(
            self.contracts("widget.ts", source, quoted), {"Widget", "Options", "build"}
        )

    def test_go_visibility_follows_the_exported_initial(self):
        source = (
            "package store\n"
            "\n"
            "type Config struct {\n"
            "\tName string\n"
            "}\n"
            "\n"
            "func Open() {}\n"
            "\n"
            "func reopen() {}\n"
        )

        self.assertEqual(
            self.contracts("store.go", source, ["Config", "Open", "reopen"]), {"Config", "Open"}
        )

    def test_rust_requires_the_pub_marker_including_inside_an_impl_block(self):
        source = (
            "pub struct Config {\n"
            "    pub name: String,\n"
            "}\n"
            "\n"
            "impl Config {\n"
            "    pub fn open() {}\n"
            "\n"
            "    fn reopen() {}\n"
            "}\n"
            "\n"
            "fn helper() {}\n"
        )
        quoted = ["Config", "open", "reopen", "helper"]

        self.assertEqual(self.contracts("store.rs", source, quoted), {"Config", "open"})


class DeclarationScanTests(unittest.TestCase):
    def names(self, source, suffix):
        from evergreen.impact import _public_declarations

        return _public_declarations(source, suffix)

    def declared(self, source, suffix):
        """Every (kind, name) the scan emits, in source order and with duplicates kept."""
        from evergreen.impact import _masked_literals, _reachable_declarations

        masked = _masked_literals(source, suffix)
        return [(kind, name) for _line, _depth, kind, name in
                _reachable_declarations(masked, suffix)]

    def assert_declares(self, suffix, cases):
        for source, expected in cases:
            with self.subTest(source=source):
                self.assertEqual(self.declared(source, suffix), expected)

    def test_c_typedef_of_an_unnamed_body_is_listed_by_the_name_that_follows_it(self):
        self.assert_declares(".c", [
            (b"typedef struct { int a; } Point, *PointPtr;\nint f(void);\n",
             [("type", "Point"), ("type", "PointPtr"), ("function", "f")]),
            (b"typedef struct node { int a; } Node;\n", [("struct", "node"), ("type", "Node")]),
            (b"typedef struct {\n  struct { int b; } in;\n}\nDeep;\nint h(void);\n",
             [("type", "Deep"), ("function", "h")]),
            (b"typedef enum { A, B } Kind;\ntypedef int Id;\n", [("type", "Kind"), ("type", "Id")]),
            (b"struct S { int x; } inst;\n", [("struct", "S")]),
            (b"void g(void) { typedef struct { int a; } Local; }\n", [("function", "g")]),
        ])

    def test_rust_stacked_modifiers_keep_the_keyword_and_the_name(self):
        self.assert_declares(".rs", [
            (b"pub const fn new() -> Self {}\n", [("fn", "new")]),
            (b"pub unsafe fn raw() {}\n", [("fn", "raw")]),
            (b"pub const unsafe fn both() {}\n", [("fn", "both")]),
            (b"pub extern \"C\" fn ffi() {}\n", [("fn", "ffi")]),
            (b"pub unsafe extern \"C\" fn ffi2() {}\n", [("fn", "ffi2")]),
            (b"pub async unsafe fn job() {}\n", [("fn", "job")]),
            (b"pub const fn wrap<T>(value: T) -> T { value }\n", [("fn", "wrap")]),
            (b"pub unsafe trait Marker {}\n", [("trait", "Marker")]),
            (b"impl Config {\n    pub const fn new() -> Self {}\n}\n", [("fn", "new")]),
            # The modifiers never stand in for the marker.
            (b"const fn hidden() {}\nunsafe fn raw() {}\npub(crate) const fn inner() {}\n", []),
        ])

    def test_rust_const_and_static_items_are_not_read_as_modifiers(self):
        self.assert_declares(".rs", [
            (b"pub const MAX: u32 = 1;\n", [("const", "MAX")]),
            (b"pub static GLOBAL: u8 = 0;\n", [("static", "GLOBAL")]),
            (b"pub static mut COUNTER: u8 = 0;\n", []),
        ])

    def test_typescript_stacked_modifiers_and_generators_keep_the_keyword_and_the_name(self):
        cases = [
            (b"export const enum Level {\n  Low,\n}\n", [("enum", "Level")]),
            (b"export const enum Level\n{\n  Low,\n}\n", [("enum", "Level")]),
            (b"export declare const enum Flags { A }\n", [("enum", "Flags")]),
            (b"export abstract class Eta {\n  abstract go(): void;\n}\n",
             [("class", "Eta"), ("method", "go")]),
            (b"export default abstract class Base {}\n", [("class", "Base")]),
            (b"export function* gen() {}\n", [("function", "gen")]),
            (b"export function *gen() {}\n", [("function", "gen")]),
            (b"export async function* agen() {}\n", [("function", "agen")]),
        ]
        self.assert_declares(".ts", cases)
        self.assert_declares(".js", cases[5:])

    def test_names_that_spell_another_languages_keyword_stay_names(self):
        self.assert_declares(".js", [
            (b"export const fn = () => {}\n", [("const", "fn")]),
            (b"export const type = 1\n", [("const", "type")]),
            (b"export class func extends Base {}\n", [("class", "func")]),
        ])
        # Go names the type after the name, so `enum` here is an unexported constant.
        self.assert_declares(".go", [(b"const enum Color = 1\n", [])])

    def test_a_bare_static_member_outside_rust_yields_no_phantom(self):
        source = b"export class Box {\n  static count = 0;\n  static size: number;\n}\n"

        self.assert_declares(".ts", [(source, [("class", "Box")])])
        self.assert_declares(".js", [(source, [("class", "Box")])])

    def test_swift_stacked_modifiers_keep_the_keyword_and_the_name(self):
        source = (
            b"public final class Store {\n"
            b"    public static func shared() -> Store { Store() }\n"
            b"    public class func make() -> Store { Store() }\n"
            b"    public class var standard: Store { Store() }\n"
            b"    public static let instance = Store()\n"
            b"    public override func run() {}\n"
            b"    public mutating func bump() {}\n"
            b"    private static func hidden() {}\n"
            b"}\n"
            b"public indirect enum Tree {\n"
            b"}\n"
            b"private final class Vault {\n"
            b"    public static func open() {}\n"
            b"}\n"
        )

        self.assert_declares(".swift", [(source, [
            ("class", "Store"), ("func", "shared"), ("func", "make"), ("var", "standard"),
            ("let", "instance"), ("func", "run"), ("func", "bump"), ("enum", "Tree"),
        ])])

    def test_swift_modifiers_may_precede_or_follow_the_access_word(self):
        members = (
            b"    static public func shared() -> Store { Store() }\n"
            b"    public private(set) var count = 0\n"
            b"    private(set) public var total = 0\n"
            b"    public fileprivate(set) var size = 0\n"
            b"    public internal(set) var width = 0\n"
            b"    private(set) var unmarked = 0\n"
            b"    public lazy var cache: Int = {\n"
            b"        let seed = 1\n"
            b"        return seed\n"
            b"    }()\n"
            b"    public weak var delegate: Delegate?\n"
            b"    class public func build() -> Store { Store() }\n"
        )
        listed = [
            ("func", "shared"), ("var", "count"), ("var", "total"), ("var", "size"),
            ("var", "width"), ("var", "unmarked"), ("var", "cache"), ("var", "delegate"),
            ("func", "build"),
        ]

        self.assert_declares(".swift", [
            (b"final public class Store {\n" + members + b"}\n", [("class", "Store"), *listed]),
            (members, listed),
            # A private type hides its members however they are marked.
            (b"final private class Vault {\n" + members + b"}\n", []),
        ])

    def test_swift_access_is_read_from_the_access_word_alone(self):
        self.assert_declares(".swift", [
            (b"static private func hidden() {}\n", []),
            (b"lazy fileprivate var hidden = 1\n", []),
            (b"fileprivate private(set) var hidden = 1\n", []),
            # Neither a setter restriction nor `static` publishes an underscored name.
            (b"private(set) var _count = 0\nstatic var _shared = 0\n", []),
            (b"static public var _shared = 0\n", [("var", "_shared")]),
        ])

    def test_swift_operators_and_subscripts_never_name_a_keyword(self):
        self.assert_declares(".swift", [
            (b"static public func == (lhs: A, rhs: A) -> Bool { true }\n", []),
            (b"public class func + (lhs: A, rhs: A) -> A { lhs }\n", []),
            (b"public class subscript(index: Int) -> Int { index }\n", []),
            # Contextual keywords are legal names.
            (b"class open {\n}\nlet actor = 1\n", [("class", "open"), ("let", "actor")]),
        ])

    def test_swift_modifier_before_a_subscript_is_not_a_class_name(self):
        modifiers = (
            "public", "open", "package", "internal", "private", "fileprivate", "package(set)",
            "final", "static", "override", "mutating", "nonmutating", "borrowing", "consuming",
            "indirect", "lazy", "weak", "unowned", "unowned(safe)", "nonisolated",
            "nonisolated(unsafe)", "dynamic", "optional", "distributed", "async",
        )
        self.assert_declares(".swift", [
            *((f"class {word} subscript(index: Int) -> Int {{ index }}\n".encode(), [])
              for word in modifiers),
            (b"class final override subscript(index: Int) -> Int { index }\n", []),
            (b"class `final` {\n}\n", [("class", "final")]),
            # With no word after it, a contextual modifier is the name.
            (b"public func open() {}\nvar optional: Int = 1\n", [("func", "open"), ("var", "optional")]),
        ])

    def test_swift_package_is_an_access_level(self):
        self.assert_declares(".swift", [
            (b"package func helper() {}\n", [("func", "helper")]),
            (b"package struct Shared {\n    package let _id = 1\n    private let key = 1\n}\n",
             [("struct", "Shared"), ("let", "_id")]),
            (b"static package func make() {}\n", [("func", "make")]),
            (b"class package func build() {}\n", [("func", "build")]),
            (b"public package(set) var count = 0\n", [("var", "count")]),
            # A setter restriction says nothing about the getter.
            (b"package(set) var _count = 0\n", []),
            (b"private package(set) var count = 0\n", []),
            # The word is contextual, so it stays a legal name.
            (b"let package = Package(name: 1)\n", [("let", "package")]),
        ])

    def test_swift_attributes_on_the_declaration_line_are_skipped(self):
        self.assert_declares(".swift", [
            (b"@MainActor public final class Screen {\n    @objc public func refresh() {\n"
             b"        @Clamped var local = 1\n    }\n}\n",
             [("class", "Screen"), ("func", "refresh")]),
            (b"@available(iOS 17, *) public struct Gate {}\n", [("struct", "Gate")]),
            (b"@available(iOS 17, *) @MainActor struct Pair {}\n", [("struct", "Pair")]),
            (b'@Option(help: Help("a )"), min(1)) var size = 1\n', [("var", "size")]),
            (b"@SwiftUI.State var shown = 1\n", [("var", "shown")]),
            (b"@objc\npublic func after() {}\n", [("func", "after")]),
            # An attribute publishes nothing, and its argument is not an access word.
            (b"@objc private func hidden() {}\n@State fileprivate var hidden = 1\n", []),
            (b"@objc func _hidden() {}\n@Scope( public ) func _hidden() {}\n", []),
            (b"@Scope( private ) func shown() {}\n", [("func", "shown")]),
            (b"@MainActor private class Vault {\n    public func leak() {}\n}\n", []),
        ])

    def test_swift_backticks_make_a_reserved_word_a_name(self):
        self.assert_declares(".swift", [
            (b"public func `repeat`() {}\n", [("func", "repeat")]),
            (b"enum `class` {\n    static let `default` = 1\n}\n",
             [("enum", "class"), ("let", "default")]),
            (b"private func `repeat`() {}\nfunc `_hidden`() {}\n", []),
            # Without a closing backtick, or without any, a reserved word is still refused.
            (b"func `class\nclass func + (lhs: A, rhs: A) -> A { lhs }\n", []),
        ])

    def test_script_locals_inside_an_iife_or_a_callback_are_not_public(self):
        iife = (
            b"class Widget {\n"
            b"  draw() {}\n"
            b"}\n"
            b"(function () {\n"
            b"  var counter = 0;\n"
            b"  function handleClick() {}\n"
            b"  class Local {\n"
            b"    leak() {}\n"
            b"  }\n"
            b"})();\n"
            b"function publicHelper() {\n"
            b"  const local = 1;\n"
            b"}\n"
        )
        callback = (
            b"document.addEventListener('DOMContentLoaded', () => {\n"
            b"  const button = 1;\n"
            b"  function onSave() {}\n"
            b"});\n"
            b"var topLevel = 1;\n"
        )

        self.assert_declares(".js", [
            (iife, [("class", "Widget"), ("method", "draw"), ("function", "publicHelper")]),
            (callback, [("var", "topLevel")]),
        ])

    def test_a_column_zero_script_declaration_stays_public_whatever_the_brace_depth(self):
        # Regex literals are not masked, so this one leaves the brace depth at one for good.
        skewed = b"var re = /\\{/g;\nfunction after() {}\n"
        # Accepted limit: without indentation nothing tells these locals from the case above.
        unindented = b"(function () {\nvar counter = 0;\nfunction handleClick() {}\n})();\n"

        self.assert_declares(".js", [
            (skewed, [("var", "re"), ("function", "after")]),
            (unindented, [("var", "counter"), ("function", "handleClick")]),
        ])

    def test_brace_depth_hides_nothing_outside_javascript_scripts(self):
        ambient = b"declare namespace Api {\n  function call(): void;\n}\n"

        self.assert_declares(".ts", [(ambient, [("function", "call")])])
        self.assert_declares(
            ".rs", [(b"impl Config {\n    pub fn new() {}\n}\n", [("fn", "new")])]
        )
        self.assert_declares(
            ".cjs",
            [(b"{\n  function api() {}\n  module.exports = { api };\n}\n",
              [("function", "api")])],
        )

    def test_a_block_after_a_declaration_is_not_inside_it(self):
        members = b"extension Screen {\n  public func draw() {}\n  public var size: Int { 1 }\n}\n"
        drawn = [("func", "draw"), ("var", "size")]
        method = b"impl Foo {\n    pub fn method(&self) {}\n}\n"
        inside = b"export namespace NS {\n  export function inside() {}\n}\n"

        self.assert_declares(".swift", [
            (b"public struct Screen {}\n@MainActor public func boot() {\n  print(1)\n}\n" + members,
             [("struct", "Screen"), ("func", "boot"), *drawn]),
            (b"public func run() -> Int { 1 }\n" + members, [("func", "run"), *drawn]),
            (b"public let limit = 1\n" + members, [("let", "limit"), *drawn]),
            (b"func run() {\n  if on { stop() }\n}\n@available(iOS 13, *)\nextension A.Screen\n"
             b"  where Item: Drawable\n{\n  public struct Key {\n    public var id = 1\n  }\n}\n",
             [("func", "run"), ("struct", "Key"), ("var", "id")]),
        ])
        self.assert_declares(".rs", [
            (b"pub struct Foo;\npub unsafe fn free() {\n    let x = 1;\n}\n" + method,
             [("struct", "Foo"), ("fn", "free"), ("fn", "method")]),
            (b"pub struct Foo;\npub const fn free() -> usize {\n    1\n}\n" + method,
             [("struct", "Foo"), ("fn", "free"), ("fn", "method")]),
            (b"pub const MAX: u32 = 1;\n#[cfg(unix)]\npub mod sys {\n    unsafe impl<T> Foo<T> {\n"
             b"        pub fn raw() {}\n    }\n}\n", [("const", "MAX"), ("fn", "raw")]),
            (b"pub fn free() {}\ncfg_rt! {\n    pub fn spawn() {}\n}\n",
             [("fn", "free"), ("fn", "spawn")]),
            (b"pub fn free() {}\nextern \"C\" {\n    pub fn ffi();\n}\n",
             [("fn", "free"), ("fn", "ffi")]),
        ])
        self.assert_declares(".ts", [
            (b"export function* gen() {\n  yield 1;\n}\n" + inside +
             b"declare module \"x\" {\n  export function inMod(): void;\n}\n",
             [("function", "gen"), ("function", "inside"), ("function", "inMod")]),
            (b"export function plain() {\n  return 1;\n}\n" + inside,
             [("function", "plain"), ("function", "inside")]),
        ])

    def test_a_local_stays_hidden_after_an_earlier_declaration_ended(self):
        self.assert_declares(".swift", [
            # `init` and a trailing closure are not declarations the patterns read, so the only
            # sign that their contents are local is a brace that does not open an extension.
            (b"public func boot() {}\nextension Screen {\n  init() {\n    let local = 1\n  }\n"
             b"  public func draw(done: () -> Void = {}) {\n    let inner = 1\n  }\n}\n"
             b"setUp {\n  let captured = 1\n}\n",
             [("func", "boot"), ("func", "draw")]),
        ] + [
            # The access word may sit on a line above, with attributes on either side of it.
            (b"public func boot() {}\n" + header + b"extension Screen {\n  func helper() {}\n}\n",
             [("func", "boot")])
            for header in (b"private ", b"private\n", b"fileprivate\n\n", b"@objc private // note\n",
                           b"private\n@available(iOS 13,\n  *)\n", b"@objc\nfileprivate nonisolated\n")
        ] + [
            (b"public func boot() {}\n" + header + b"extension Screen {\n  func helper() {}\n}\n",
             [("func", "boot"), ("func", "helper")])
            for header in (b"public\n", b"internal\n@objc\n", b"setUp(.private)\n", b"use(\n  .private)\n")
        ])

    def test_a_private_swift_extension_hides_its_members_in_any_position(self):
        members = (b"extension Screen {\n  func helper() {\n    go()\n  }\n  struct Key {\n    var id = 1\n  }\n}\n"
                   b"extension Screen {\n  func draw() {}\n}\n")
        hidden = [("func", "draw")]
        shown = [("func", "helper"), ("struct", "Key"), ("var", "id"), *hidden]
        leads = [(b"", []), (b"import UIKit\n\n", []), (b"public struct Screen {}\n", [("struct", "Screen")]),
                 (b"public struct Screen {\n  var size = 1\n}\n", [("struct", "Screen"), ("var", "size")]),
                 (b"private extension Row {\n  func early() {}\n}\n", [])]
        self.assert_declares(".swift", [
            (lead + header + members, before + after)
            for lead, before in leads
            for headers, after in (((b"private ", b"fileprivate ", b"private\n@objc\n"), hidden),
                                   ((b"", b"internal ", b"public ", b"package\n"), shown))
            for header in headers
        ])
        self.assert_declares(".rs", [
            # A member of a private type is private with it, whatever stands between the two.
            (b"struct Hidden;\npub fn free() {}\nimpl Hidden {\n    pub fn method(&self) {}\n}\n",
             [("fn", "free")]),
        ])
        self.assert_declares(".ts", [
            (b"export class Pair extends mixin({ a: 1 }) {\n  sum({ a }: Row) {\n    log(a);\n  }\n}\n"
             b"function run({ b }: Row) {\n  const local = 1;\n}\n",
             [("class", "Pair"), ("method", "sum")]),
        ])

    def test_a_call_after_a_closed_type_is_not_its_method(self):
        calls = b"\ndescribe('x', () => {\n  it('y', () => {\n    go();\n  });\n});\ntry {\n  main();\n} catch (e) {\n  fail();\n}\n"
        members = b"{\n  run(): void {\n    go();\n  }\n  stop(): void {}\n}\n"
        both = [("method", "run"), ("method", "stop")]
        self.assert_declares(".js", [
            (b"export class A {}\n" + calls, [("class", "A")]),
            (b"export class A {\n  run() {}\n}\n" + calls, [("class", "A"), ("method", "run")]),
        ])
        self.assert_declares(".ts", [
            (header + members + calls, [(kind, "A"), *both])
            for kind, header in (("class", b"export class A "), ("interface", b"export interface A "), ("type", b"export type A = "),
                                 # A brace that closes inside the header does not end the type.
                                 ("class", b"export class A<T = {}> extends mix({ a: 1 }) "),
                                 ("type", b"export type A = {\n  a: 1;\n} & "))
        ] + [
            # The scan has no name for these types, so their members still ride the type before them.
            (b"export class A {}\n" + header + members + calls, [("class", "A"), *both])
            for header in (b"export interface $B ", b"export type $B = ", b"export default class ", b"export default ")
        ])

    def test_a_grouping_keyword_used_as_an_identifier_leaves_the_block_enclosing(self):
        members = [("type", "Service"), ("method", "Run"), ("method", "Stop")]
        self.assert_declares(".go", [
            (b"package p\n\n" + entry + b"\n\ntype Service interface {\n\tRun()\n\tStop()\n}\n",
             members)
            for entry in (b"var (\n\timpl Backend\n)", b"var (\n\tmod Backend\n)",
                          b"import (\n\textern \"example.com/impl\"\n)")
        ])
        facade = [("class", "Facade"), ("method", "start")]
        self.assert_declares(".ts", [
            (b"export class Facade {\n  " + field + b"\n  start(): void {\n    prepare();\n"
             b"    connect();\n  }\n}\n", facade)
            for field in (b"impl: Impl;", b"module: string;", b"namespace: Foo;", b"global = 1;",
                          b"extension: string", b"module")
        ] + [
            (b"export class Facade extends\n  " + base + b" {\n  start(): void {\n    prepare();\n"
             b"  }\n}\n", facade)
            for base in (b"global", b"module", b"namespace")
        ])
        body = b" {\n    let local = 1\n  }\n}\n"
        self.assert_declares(".swift", [
            (b"public struct Files {\n  public func open(\n    extension ext: String" + rest + body,
             [("struct", "Files"), ("func", "open")])
            for rest in (b"\n  )", b",\n    mode: Int\n  ) -> Bool",
                         b" = \"txt\", done: () -> Void = {}\n  )")
        ])
        self.assert_declares(".rs", [
            # A type wrapped onto its own line starts with the keyword but opens no impl block.
            (b"pub fn feed() -> Result<\n    impl Stream,\n    Error,\n> {\n    pub fn local() {}\n}\n",
             [("fn", "feed")]),
            (b"pub fn early() {}\npub trait Shape {\n    fn r#mod(&self);\n    fn area(&self) {\n"
             b"        pub fn local() {}\n    }\n}\n", [("fn", "early"), ("trait", "Shape")]),
        ])

    def test_a_grouping_header_is_recognised_in_its_own_language(self):
        self.assert_declares(".rs", [
            (b"pub fn free() {}\n" + header + b" {\n    pub fn inner() {}\n}\n",
             [("fn", "free"), ("fn", "inner")])
            for header in (b"impl<T: Into<[u8; 4]>> Trait for Foo<[T; 4]>\nwhere\n    T: Copy,\n",
                           b"use a::b;\n#[cfg(any(\n    unix,\n))]\n#[allow(x)]\nunsafe impl Foo",
                           b"pub(crate) mod r#type", b"unsafe extern \"C\"")
        ])
        self.assert_declares(".swift", [
            (b"public func free() {}\n" + header + b" {\n  public func inner() {}\n}\n",
             [("func", "free"), ("func", "inner")])
            for header in (b"extension Foo: @unchecked Sendable, Bar",
                           b"@MainActor extension A.Foo where Item == (Int, String), Key: Hashable",
                           b"import UIKit\n#if DEBUG\npublic extension Foo")
        ])
        self.assert_declares(".ts", [
            (b"export function free() {}\n" + header + b" {\n  export function inner(): void;\n}\n",
             [("function", "free"), ("function", "inner")])
            for header in (b"declare global", b"export declare namespace A.B", b"module Legacy",
                           b"import x from 'x'\nnamespace A")
        ] + [
            (b"export function free() {}\ndeclare module 'x' {\n  global {\n"
             b"    export function inner(): void;\n  }\n}\n",
             [("function", "free"), ("function", "inner")]),
        ])

    def test_triple_quotes_inside_ordinary_strings_do_not_open_a_mask(self):
        # A '''-bearing single-line string once paired with a later one and blanked every
        # real declaration between them.
        source = (
            b"PATTERN = \"'''\"\n"
            b"def real():\n"
            b"    pass\n"
            b"GUARD = \"'''\"\n"
            b"def also_real():\n"
            b"    pass\n"
        )

        self.assertEqual(
            self.names(source, ".py"), {"real", "also_real", "PATTERN", "GUARD"}
        )

    def test_module_constants_and_shell_functions_are_declarations(self):
        python = (
            "DEFAULT_TIMEOUT = 30\n"
            "_PRIVATE_TIMEOUT = 1\n"
            "class Config:\n"
            "    INDENTED = 2\n"
        )
        shell = (
            "#!/bin/sh\n"
            "# commented_out() { :; }\n"
            "build_all() {\n"
            "  echo build\n"
            "}\n"
            "function run_tests {\n"
            "  echo test\n"
            "}\n"
            "_private_helper() { :; }\n"
        )

        self.assertEqual(self.names(python.encode(), ".py"), {"DEFAULT_TIMEOUT", "Config"})
        self.assertEqual(self.names(shell.encode(), ".sh"), {"build_all", "run_tests"})

    def test_rust_crate_and_super_visibility_are_not_public(self):
        source = (
            b"pub fn open() {}\n"
            b"pub(crate) fn crate_only() {}\n"
            b"pub(super) fn parent_only() {}\n"
            b"fn helper() {}\n"
        )

        self.assertEqual(self.names(source, ".rs"), {"open"})

    def test_swift_access_levels_decide_reachability(self):
        source = (
            b"open func opened() {}\n"
            b"public func published() {}\n"
            b"internal func internalOnly() {}\n"
            b"func unmarked() {}\n"
            b"private func hidden() {}\n"
            b"fileprivate func alsoHidden() {}\n"
        )

        self.assertEqual(
            self.names(source, ".swift"),
            {"opened", "published", "internalOnly", "unmarked"},
        )

    def test_impact_module_scans_its_own_source_faithfully(self):
        payload = (Path(__file__).resolve().parents[1] / "evergreen" / "impact.py").read_bytes()

        names = self.names(payload, ".py")

        self.assertIn("impact", names)
        self.assertIn("load_map", names)
        # Helpers nested inside impact() must never surface as public declarations.
        self.assertNotIn("candidate_limit", names)
        self.assertNotIn("selection_key", names)
        self.assertNotIn("spend_work", names)

    def test_require_and_import_aliases_are_not_declarations(self):
        # Backtracking once revived the alias match one character short (fs -> f, path -> pat).
        source = (
            b"const fs = require('fs');\n"
            b"const os = require('os');\n"
            b"const path = import('path');\n"
            b"function real() {}\n"
        )

        self.assertEqual(self.names(source, ".js"), {"real"})

    def test_export_default_and_export_lists_are_public(self):
        self.assertEqual(self.names(b"export default function build() {}\n", ".js"), {"build"})
        self.assertEqual(
            self.names(b"function helper() {}\nexport { helper };\n", ".js"), {"helper"}
        )

    def test_block_comments_and_template_literals_are_not_declarations(self):
        source = (
            b"/*\nexport function phantom() {}\n*/\n"
            b"const text = `\nexport function phantom2() {}\n`;\n"
            b"export function real() {}\n"
        )

        self.assertEqual(self.names(source, ".js"), {"real"})

    def test_commonjs_files_only_export_module_exports_names(self):
        source = (
            b"function internalHelper() {}\n"
            b"function publicApi() {}\n"
            b"module.exports = { publicApi };\n"
        )

        self.assertEqual(self.names(source, ".cjs"), {"publicApi"})
        self.assertEqual(
            self.names(b"function internalHelper() {}\nmodule.exports = {};\n", ".cjs"), set()
        )

    def test_commonjs_object_keys_publish_the_value_under_the_key_name(self):
        source = (
            b"function internal() {}\n"
            b"function shared() {}\n"
            b"module.exports = { publicApi: internal, shared };\n"
        )

        self.assertEqual(self.names(source, ".cjs"), {"publicApi", "shared"})

    def test_r_declarations_mask_comments_and_strings_and_match_rmd_and_qmd_docs(self):
        from evergreen.impact import impact

        source = (
            b"# ghost_comment <- function(x) x\n"
            b"DEFAULT_ITER <- 100\n"
            b".private_fn <- function(x) x\n"
            b"MyModel <- R6Class('MyModel')\n"
            b"fit.model <- function(x) {\n"
            b"  msg <- \"\n"
            b"ghost_str <- function(y) y\n"
            b"\"\n"
            b"  raw <- R\"--(ghost_raw <- function(y) y)--\"\n"
            b"  x\n"
            b"}\n"
            b"short_fn <- \\(x) x\n"
        )

        self.assertEqual(
            self.names(source, ".r"),
            {"DEFAULT_ITER", "MyModel", "fit.model", "short_fn"},
        )

        with tempfile.TemporaryDirectory() as temporary:
            repo = Path(temporary)
            (repo / "R").mkdir()
            (repo / "vignettes").mkdir()
            (repo / "R" / "model.R").write_bytes(source)
            (repo / "README.Rmd").write_text("Call `fit.model(df)`.\n", encoding="utf-8")
            (repo / "vignettes" / "guide.qmd").write_text("Uses `MyModel`.\n", encoding="utf-8")
            subprocess.run(["git", "init", "-q"], cwd=repo, check=True)
            subprocess.run(["git", "add", "."], cwd=repo, check=True)

            report = impact(repo, ["R/model.R"], [])
            by_path = {item.path: item for item in report.candidates}

            self.assertIn("README.Rmd", by_path)
            self.assertIn("vignettes/guide.qmd", by_path)
            self.assertIn("living doc mentions contract symbol fit.model", by_path["README.Rmd"].reasons)
            self.assertIn("living doc mentions contract symbol MyModel", by_path["vignettes/guide.qmd"].reasons)

            # Adding a NAMESPACE restricts R/model.R contracts to exported symbols only.
            (repo / "NAMESPACE").write_text("export(fit.model)\n", encoding="utf-8")
            subprocess.run(["git", "add", "NAMESPACE"], cwd=repo, check=True)
            filtered = impact(repo, ["R/model.R"], [])
            filtered_by_path = {item.path: item for item in filtered.candidates}
            self.assertIn("README.Rmd", filtered_by_path)
            self.assertNotIn("vignettes/guide.qmd", filtered_by_path)

    def test_r_roxygen_tags_cross_file_references_rd_and_news_exemption(self):
        from evergreen.impact import impact

        with tempfile.TemporaryDirectory() as temporary:
            repo = Path(temporary)
            (repo / "R").mkdir()
            (repo / "man").mkdir()
            (repo / "R" / "config.R").write_text(
                "#' Load config\n#' @export\nload_cfg <- function(path) path\n\n"
                "#' Internal helper\n#' @keywords internal\nhelper_fn <- function(x) x\n",
                encoding="utf-8",
            )
            (repo / "R" / "client.R").write_text(
                "#' Run client\n#' @inheritParams load_cfg\n#' @export\n"
                "run_client <- function(path) load_cfg(path)\n",
                encoding="utf-8",
            )
            (repo / "man" / "load_cfg.Rd").write_text(
                "% Generated by roxygen2: do not edit by hand\n\\alias{load_cfg}\n",
                encoding="utf-8",
            )
            (repo / "NEWS.md").write_text("# 0.1.0\n- Added `load_cfg()`.\n", encoding="utf-8")
            (repo / "README.Rmd").write_text("See `helper_fn()`.\n", encoding="utf-8")
            subprocess.run(["git", "init", "-q"], cwd=repo, check=True)
            subprocess.run(["git", "add", "."], cwd=repo, check=True)

            report = impact(repo, ["R/config.R"], [])
            by_path = {item.path: item for item in report.candidates}

            # Without NAMESPACE, `@export` restricts contracts to `load_cfg`, excluding `helper_fn`.
            self.assertNotIn("README.Rmd", by_path)
            self.assertNotIn("NEWS.md", by_path)
            self.assertIn("man/load_cfg.Rd", by_path)
            self.assertIn("R/client.R", by_path)
            self.assertTrue(
                any("roxygen-generated Rd" in r for r in by_path["man/load_cfg.Rd"].reasons)
            )
            self.assertTrue(
                any("roxygen block mentions" in r for r in by_path["R/client.R"].reasons)
            )


if __name__ == "__main__":
    unittest.main()
