import copy
import hashlib
import json
import tempfile
from contextlib import redirect_stderr, redirect_stdout
from io import StringIO
from pathlib import Path
import unittest
from unittest import mock


from eval.bench import trial
from eval.bench.replay import replay_rows, select_split


def ok(value):
    return {"status": "ok", "value": value}


def screen_verdict(value, proof="direct", category=None, uncertain=False,
                    uncertainty_reason=None):
    return {
        "verdict": value, "proof": proof, "category": category,
        "claim": "the documentation claim", "evidence": "return 1",
        "uncertain": uncertain, "uncertainty_reason": uncertainty_reason,
    }


def stages(verdict="consistent"):
    category = "direct-mismatch" if verdict == "inconsistent" else None
    return {
        "snap": ok({"verdict": verdict, "category": category, "why": "evidence"}),
        "challenge": ok({"cracks": False, "why": "no crack"}),
        "prongs": [ok({"role": role, "verdict": verdict, "why": "evidence"})
                   for role in ("defend", "prove-wrong", "hardest-broken")],
        "blindspot": ok({"missed_angle": None}),
    }


def source_row(pair_id, language="Python"):
    return {"id": pair_id, "func": "f", "code": "return 1", "doc": "returns one",
            "label": "consistent", "category": None, "language": language}


class ReplayTests(unittest.TestCase):
    def row(self, stored="consistent"):
        return {**source_row("org/repo/f#1"), "got": {
            "final_status": "complete", "final_verdict": stored, "verdict": stored,
            "category": None, "why": "evidence", "contested": False,
            "stages": stages("consistent"),
        }}

    def test_v1_replay_reproduces_stored_final_without_mutation(self):
        row = self.row()
        before = copy.deepcopy(row)
        replayed = replay_rows([row], "v1", expect_stored=True)
        self.assertEqual(replayed[0]["got"]["final_verdict"], "consistent")
        self.assertEqual(row, before)

    def test_expect_stored_reports_mismatch_by_id(self):
        with self.assertRaisesRegex(
                ValueError,
                "org/repo/f#1: final_verdict stored=inconsistent replayed=consistent"):
            replay_rows([self.row("inconsistent")], "v1", expect_stored=True)

    def test_expect_stored_compares_complete_declared_decision_shape(self):
        for field, value in (
            ("category", "over-promise"), ("why", "different"),
            ("contested", True), ("semantic_status", "decided"),
        ):
            row = self.row()
            row["got"][field] = value
            with self.subTest(field=field), self.assertRaisesRegex(ValueError, field):
                replay_rows([row], "v1", expect_stored=True)

    def test_v1_trial_abstentions_replay_with_their_stored_reason(self):
        timeout = {"status": "abstain", "reason": "timeout"}
        malformed = ok({"bogus": True})
        tied = stages()["prongs"]
        for prong in tied[1:]:
            prong["value"]["verdict"] = "inconsistent"
        cases = {
            "snap": {"snap": timeout},
            "snap-malformed": {"snap": malformed},
            "challenge": {"challenge": timeout},
            "prongs": {"prongs": [timeout, *stages()["prongs"][1:]]},
            "escalated": {"prongs": tied, "prongs_escalated": [malformed] * 3},
            "blindspot": {"blindspot": timeout},
            "synthesis": {"blindspot": ok({"missed_angle": "edge"}), "synthesis": timeout},
            "synthesis-malformed": {
                "blindspot": ok({"missed_angle": "edge"}), "synthesis": malformed,
            },
        }
        for name, overrides in cases.items():
            responses = {**stages(), **overrides}
            row = source_row("org/repo/f#1")
            row["got"] = trial.judge(
                row, {"strong": "s", "cheap": "c", "resolver": "v1"},
                run_test=lambda stage, *_args: responses[stage],
            )
            with self.subTest(name=name):
                self.assertEqual(row["got"]["final_status"], "abstain")
                self.assertEqual(replay_rows([row], "v1", expect_stored=True), [row])

    def test_v1_array_or_object_verdict_abstains_like_an_invalid_string(self):
        for stage, reason in (
            ("snap", "trial record is incomplete"),
            ("prongs", "one or more prong responses are missing required fields"),
            ("synthesis", "synthesis response is missing required fields"),
        ):
            for verdict in ("maybe", ["consistent"], {"is": "consistent"}):
                row = self.row()
                trail = row["got"]["stages"]
                trail["blindspot"] = ok({"missed_angle": "edge"})
                trail["synthesis"] = ok({"verdict": "consistent", "category": None, "why": "w"})
                record = trail[stage][1] if stage == "prongs" else trail[stage]
                record["value"]["verdict"] = verdict
                with self.subTest(stage=stage, verdict=verdict):
                    got = replay_rows([row], "v1")[0]["got"]
                    self.assertEqual(
                        (got["final_status"], got["final_verdict"], got["why"]),
                        ("abstain", None, reason),
                    )

    def replay_output(self, rows, *flags):
        from eval.bench import replay

        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "artifact.json"
            path.write_text(json.dumps({"schema_version": 1, "rows": rows}))
            output = StringIO()
            with redirect_stdout(output):
                self.assertEqual(replay.main([str(path), "--resolver", "v1", *flags]), 0)
            digest = hashlib.sha256(path.read_bytes()).hexdigest()
        self.assertIn(f"artifact sha256: {digest}", output.getvalue())
        return output.getvalue()

    def assert_refused(self, arguments, reason):
        """The command ends in one stderr line and exit status 2, with nothing on stdout."""
        from eval.bench import replay

        output, errors = StringIO(), StringIO()
        with redirect_stdout(output), redirect_stderr(errors):
            self.assertEqual(replay.main([str(argument) for argument in arguments]), 2)
        self.assertEqual(output.getvalue(), "")
        self.assertRegex(errors.getvalue(), rf"\Areplay error: [^\n]*{reason}[^\n]*\n\Z")

    def test_cli_claims_parity_only_when_stored_decisions_were_compared(self):
        compared = self.replay_output([self.row()], "--expect-stored")
        self.assertIn("v1 parity: 1 completed rows reproduced; 0 differences", compared)

        for stored in ("consistent", "inconsistent"):
            with self.subTest(stored=stored):
                replayed = self.replay_output([self.row(stored)])
                self.assertNotIn("parity", replayed)
                self.assertNotIn("differences", replayed)
                self.assertIn("1 row replayed", replayed)
                self.assertIn("not compared with the stored decisions", replayed)
                self.assertIn("--expect-stored", replayed)

    def test_cli_refuses_a_public_projection_before_resolving(self):
        from eval.bench import publication, replay

        projection = publication.project_row(self.row())
        self.assertIn("trial", projection)
        self.assertNotIn("stages", projection["got"])
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "artifact.json"
            path.write_text(json.dumps({"schema_version": 1, "rows": [projection]}))
            for flags in ((), ("--expect-stored",)):
                with self.subTest(flags=flags), \
                     mock.patch.object(replay, "resolve", side_effect=AssertionError("resolved")):
                    self.assert_refused([path, *flags], "public projection.*frozen trial artifact")

    def test_cli_still_abstains_on_an_ordinary_row_without_stages(self):
        for stored in ({"stages": {}}, {}):
            with self.subTest(stored=stored):
                output = self.replay_output([{**source_row("org/repo/f#1"), "got": stored}])
                self.assertIn("1 row replayed (0 completed, 1 abstained)", output)

    def test_cli_refuses_duplicate_pair_ids_across_artifacts(self):
        from eval.bench import replay

        other = {**self.row(), "id": "org/repo/g#1", "language": "Java"}
        with tempfile.TemporaryDirectory() as directory:
            first, second = Path(directory) / "first.json", Path(directory) / "second.json"
            first.write_text(json.dumps({"schema_version": 1, "rows": [self.row()]}))
            second.write_text(json.dumps({"schema_version": 1, "rows": [other]}))
            for flags in ((), ("--expect-stored",), ("--compare-snap",)):
                with self.subTest(flags=flags):
                    self.assert_refused([first, second, first, *flags],
                                        "duplicate pair ids, first: org/repo/f#1")
            output = StringIO()
            with redirect_stdout(output):
                self.assertEqual(replay.main([str(first), str(second), "--expect-stored"]), 0)
        self.assertIn("v1 parity: 2 completed rows reproduced", output.getvalue())

    def test_cli_reports_every_input_refusal_in_one_line(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            for name, text in (("prose.json", "not json"), ("shape.json", '{"rows": 1}'),
                               ("deep.json", "[" * 200_000), ("labels.jsonl", "")):
                (root / name).write_text(text)
            (root / "stored.json").write_text(json.dumps({"rows": [self.row("inconsistent")]}))
            select = ["select-split", "--manifest", root / "prose.json", "--split", "dev",
                      "--labels", root / "labels.jsonl", "--dataset", root / "labels.jsonl",
                      "--output-dir", root / "out"]
            cases = [([root / "missing.json"], "No such file"), ([root], "regular file"),
                     ([root / "prose.json"], "Expecting value"),
                     ([root / "shape.json"], "rows list"), ([root / "deep.json"], "JSON array"),
                     ([root / "stored.json", "--expect-stored"], "stored=inconsistent"),
                     (select, "split manifest"),
                     ([*select, "--context-dataset", "Java"], "LANGUAGE=PATH")]
            for arguments, reason in cases:
                with self.subTest(reason=reason):
                    self.assert_refused(arguments, reason)

    def test_cli_refuses_rows_of_the_wrong_shape(self):
        labelled = {"id": "a", "label": "consistent", "category": None}
        cases = [([1], (), "row 1 is not an object"), ([self.row(), None], (), "row 2 is not an object"),
                 (["x"], (), "not an object"), ([[]], (), "not an object"),
                 ([{"id": ["a"]}], (), "id that is not a scalar"),
                 ([{"id": "a", "got": 1}], (), "got or stages"),
                 ([{"id": "a", "got": {"stages": [1]}}], (), "got or stages"),
                 ([{"id": "a"}], ("--compare-snap",), "no label and category"),
                 ([{**labelled, "language": 3}], ("--compare-snap",), "language that is not text"),
                 ([{**labelled, "got": {"stages": {"snap": 1}}}], ("--compare-snap",), "snap stage")]
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "artifact.json"
            for rows, flags, reason in cases:
                for document in ({"schema_version": 1, "rows": rows}, rows):
                    with self.subTest(document=document):
                        path.write_text(json.dumps(document))
                        self.assert_refused([path, "--resolver", "v1", *flags], reason)

    def test_cli_lets_a_bug_surface(self):
        from eval.bench import replay

        for bug in (TypeError("bug"), KeyError("bug"), AssertionError("bug")):
            with self.subTest(bug=bug), mock.patch.object(replay, "resolve", side_effect=bug), \
                 self.assertRaises(type(bug)):
                self.replay_output([self.row()])

    def test_compare_snap_reports_unavailable_metrics_for_one_label_class(self):
        reason = "metrics unavailable: completed core rows must include both label classes"
        consistent = self.row()
        single = self.replay_output([consistent], "--compare-snap")
        self.assertIn(f"Python\tv1=unavailable\tsnap=unavailable\t{reason}\n", single)

        drifted = {**self.row("inconsistent"), "id": "org/repo/g#1", "label": "inconsistent",
                   "category": "direct-mismatch"}
        drifted["got"]["stages"] = stages("inconsistent")
        both = self.replay_output([consistent, drifted], "--compare-snap")
        self.assertIn("Python\tv1=1.000/1.000/1.000\tsnap=1.000/1.000/1.000\n", both)

        drifted["got"].update({"final_status": "abstain", "final_verdict": None})
        snap_only = self.replay_output([consistent, drifted], "--compare-snap")
        self.assertIn(f"Python\tv1=unavailable\tsnap=1.000/1.000/1.000\t{reason}\n", snap_only)

    def test_v2_expect_stored_preserves_early_snap_abstention(self):
        reason = "snap response is missing required fields"
        trial_stages = {
            "snap": {"status": "abstain", "reason": reason},
        }
        stored = {
            "final_status": "abstain",
            "semantic_status": "not-evaluated",
            "final_verdict": None,
            "verdict": None,
            "category": None,
            "why": reason,
            "contested": False,
            "stages": trial_stages,
        }
        row = {
            **source_row("rust-itertools/itertools/new#487-new", "rust"),
            "got": stored,
        }

        replayed = replay_rows([row], "v2", expect_stored=True)

        self.assertEqual(replayed[0]["got"], stored)

    def test_artifact_hash_uses_the_same_bounded_snapshot_that_is_parsed(self):
        from eval.bench import replay

        document = {"rows": [self.row()]}
        payload = json.dumps(document).encode()
        with mock.patch("eval.bench.replay.read_bytes", return_value=payload) as bounded, \
             mock.patch.object(Path, "read_bytes", side_effect=AssertionError("unbounded")):
            loaded, digest = replay.artifact_snapshot(Path("artifact.json"))

        self.assertEqual(loaded, document)
        self.assertEqual(digest, hashlib.sha256(payload).hexdigest())
        bounded.assert_called_once()

    def test_generated_split_hash_uses_bounded_snapshot(self):
        from eval.bench import replay

        path = Path("out/Python.jsonl")
        payload = b'{"id":"one"}\n'
        with mock.patch.object(replay, "select_split", return_value={"Python": path}), \
             mock.patch.object(replay, "read_bytes", return_value=payload) as bounded, \
             mock.patch.object(Path, "read_bytes", side_effect=AssertionError("unbounded")), \
             mock.patch("builtins.print") as printed:
            status = replay._select_main([
                "--manifest", "manifest.json", "--split", "dev",
                "--labels", "labels.jsonl", "--dataset", "data.jsonl",
                "--output-dir", "out",
            ])

        self.assertEqual(status, 0)
        bounded.assert_called_once_with(
            path, replay.MAX_DATASET_BYTES, label="generated split output"
        )
        printed.assert_called_once_with(
            f"Python\t{hashlib.sha256(payload).hexdigest()}\t{path}"
        )

    def test_replay_never_calls_model_boundary(self):
        with mock.patch("eval.bench.trial.model_json", side_effect=AssertionError("paid path")):
            self.assertEqual(replay_rows([self.row()], "v1")[0]["got"]["final_verdict"],
                             "consistent")


class V3ReplayTests(unittest.TestCase):
    """A real trial.judge(resolver="v3") decision, packaged the way runner.py persists it
    (source row + "got"), must replay cleanly — this is what the trial.py stages-persistence
    fix (see _judge_cascade_v3) buys: without it, a jury row's got["stages"] would be
    resolve_v2's inner trail alone, replay would find no "screen" key, misroute, and abstain."""

    def setUp(self):
        self.pair = {
            "id": "org/repo/f#1", "func": "f", "code": "def f(): return 1",
            "doc": "f returns 1", "language": "python",
        }
        self.models = {"strong": "strong", "cheap": "cheap", "resolver": "v3"}

    def persisted_row(self, run_test, label="consistent", category=None):
        decision = trial.judge(self.pair, self.models, run_test=run_test)
        return {**source_row(self.pair["id"], "python"), "label": label,
                "category": category, "got": decision}

    def clear_row(self):
        def stub(stage, *_args):
            if stage != "screen":
                raise AssertionError(f"jury stage invoked on a clear route: {stage}")
            return ok(screen_verdict("consistent"))
        return self.persisted_row(stub)

    def jury_row(self):
        jury_record = {
            "verdict": "inconsistent", "proof": "direct", "category": "direct-mismatch",
            "claim": "claim", "evidence": "does not return 1",
        }
        jury = {
            "snap": ok(jury_record),
            "challenge": ok({"cracks": False, "why": "held"}),
            "prongs": [ok({**jury_record, "role": role, "cleared_bar": True})
                       for role in ("defend", "prove-wrong", "evidence-auditor")],
            "blindspot": ok({"missed_angle": None}),
        }
        screen_result = ok(screen_verdict("inconsistent"))

        def stub(stage, *_args):
            return screen_result if stage == "screen" else jury[stage]

        return self.persisted_row(stub, label="inconsistent", category="direct-mismatch")

    def test_v3_replay_round_trips_a_persisted_clear_row(self):
        row = self.clear_row()

        with mock.patch("eval.bench.trial.model_json", side_effect=AssertionError("paid path")):
            replayed = replay_rows([row], "v3", expect_stored=True)

        self.assertEqual(replayed[0]["got"]["final_verdict"], "consistent")
        self.assertEqual(replayed[0]["got"]["execution"], row["got"]["execution"])

    def test_v3_replay_round_trips_a_persisted_jury_row(self):
        row = self.jury_row()
        # Prove the persistence fix actually took: the full cascade trail, not just the inner
        # v2 jury trail, is what got persisted.
        self.assertIn("screen", row["got"]["stages"])
        self.assertIn("route", row["got"]["stages"])
        self.assertIn("jury", row["got"]["stages"])

        with mock.patch("eval.bench.trial.model_json", side_effect=AssertionError("paid path")):
            replayed = replay_rows([row], "v3", expect_stored=True)

        self.assertEqual(replayed[0]["got"]["final_verdict"], "inconsistent")
        self.assertEqual(replayed[0]["got"]["category"], "direct-mismatch")
        self.assertEqual(replayed[0]["got"]["execution"], row["got"]["execution"])

    def test_v3_replay_detects_a_tampered_execution_ledger(self):
        row = self.clear_row()
        row["got"]["execution"]["provider_attempts"] += 1

        with self.assertRaisesRegex(ValueError, "execution"):
            replay_rows([row], "v3", expect_stored=True)

    def test_v3_replay_never_calls_model_boundary(self):
        row = self.jury_row()
        with mock.patch("eval.bench.trial.model_json", side_effect=AssertionError("paid path")):
            self.assertEqual(
                replay_rows([row], "v3")[0]["got"]["final_verdict"], "inconsistent"
            )


class SelectSplitTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.root = Path(self.directory.name)
        self.rows = [source_row("org/a/f#1"), source_row("org/b/g#1", "Java")]
        self.dataset = self.root / "data.jsonl"
        payload = "".join(json.dumps(row, sort_keys=True) + "\n" for row in self.rows)
        self.dataset.write_text(payload)
        self.manifest = self.root / "split.json"
        self.manifest.write_text(json.dumps({
            "schema_version": 1,
            "datasets": [
                # One-language datasets are required, so tests overwrite this combined fixture.
            ],
            "rows": [],
        }))
        self.python = self.write_dataset("python.jsonl", [self.rows[0]])
        self.java = self.write_dataset("java.jsonl", [self.rows[1]])
        declarations = []
        split_rows = []
        for path, row, split in ((self.python, self.rows[0], "dev"),
                                 (self.java, self.rows[1], "holdout")):
            sha = hashlib.sha256(path.read_bytes()).hexdigest()
            declarations.append({"sha256": sha, "language": row["language"]})
            split_rows.append({"id": row["id"], "dataset_sha256": sha,
                               "project": "/".join(row["id"].split("/")[:2]),
                               "split": split})
        self.manifest.write_text(json.dumps({"schema_version": 1,
                                             "datasets": declarations, "rows": split_rows}))

    def tearDown(self):
        self.directory.cleanup()

    def write_dataset(self, name, rows):
        path = self.root / name
        path.write_text("".join(json.dumps(row, sort_keys=True) + "\n" for row in rows))
        return path

    def write_labels(self, rows):
        path = self.root / "labels.jsonl"
        path.write_text("".join(json.dumps(row) + "\n" for row in rows))
        return path

    def test_selects_ids_before_joining_exact_private_labels(self):
        labels = self.write_labels([{"id": "org/a/f#1", "label": "inconsistent",
                                     "category": "direct-mismatch"}])
        output = self.root / "out"
        paths = select_split(self.manifest, "dev", labels, [self.python, self.java], output)
        self.assertEqual(set(paths), {"Python"})
        selected = json.loads(paths["Python"].read_text())
        self.assertEqual(selected["id"], "org/a/f#1")
        self.assertEqual(selected["label"], "inconsistent")
        self.assertNotIn("org/b/g#1", paths["Python"].read_text())

    def test_rejects_label_outside_selected_split_and_missing_label(self):
        outside = self.write_labels([{"id": "org/b/g#1", "label": "consistent",
                                      "category": None}])
        with self.assertRaisesRegex(ValueError, "labels do not exactly cover selected split"):
            select_split(self.manifest, "dev", outside, [self.python, self.java],
                         self.root / "outside")
        missing = self.write_labels([])
        with self.assertRaisesRegex(ValueError, "labels do not exactly cover selected split"):
            select_split(self.manifest, "dev", missing, [self.python, self.java],
                         self.root / "missing")

    def test_context_derivative_may_change_only_context(self):
        labels = self.write_labels([{"id": "org/b/g#1", "label": "consistent",
                                     "category": None}])
        contextual = [{**self.rows[1], "context": {"status": "available", "snippets": []}}]
        context_path = self.write_dataset("java-context.jsonl", contextual)
        paths = select_split(
            self.manifest, "holdout", labels, [self.python, self.java], self.root / "context-out",
            context_datasets={"Java": context_path},
        )
        selected = json.loads(paths["Java"].read_text())
        self.assertEqual(selected["context"]["status"], "available")

        bad = [{**contextual[0], "doc": "changed"}]
        bad_path = self.write_dataset("java-bad.jsonl", bad)
        with self.assertRaisesRegex(ValueError, "non-context fields"):
            select_split(
                self.manifest, "holdout", labels, [self.python, self.java], self.root / "bad-out",
                context_datasets={"Java": bad_path},
            )

    def test_invalid_manifest_is_checked_before_labels_are_opened(self):
        with self.assertRaisesRegex(ValueError, "dataset declarations"):
            select_split(self.manifest, "dev", self.root / "does-not-exist.labels",
                         [self.python], self.root / "out")


if __name__ == "__main__":
    unittest.main()
