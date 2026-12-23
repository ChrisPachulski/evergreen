"""Tests for eval/flourish/score.py — synthetic fixtures built in tmp_path.

Run: python3 -m pytest tests/test_flourish_score.py -q
"""
import json
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

SCORER = Path(__file__).resolve().parents[1] / "eval" / "flourish" / "score.py"
FLOURISH_DIR = SCORER.parent
MONOLITH_FIXTURE = FLOURISH_DIR / "fixtures" / "monolith"

SOURCE = """# shipit

Ships anything, apologizes to no one.

## Architecture

Workers pull jobs from a queue.

## API Reference

`ship(pkg)` sends a package to the queue.

## Configuration

Set SHIPIT_TOKEN in the environment.

## Roadmap

- teleportation
"""

HERO_BLOCK = """<h1 align="center">shipit</h1>
<p align="center"><em>Ships anything, apologizes to no one.</em></p>
<p align="center"><img src="https://img.shields.io/badge/build-passing-green" alt="build"></p>
"""

OPENER = "Tired of hand-rolled deploy scripts? shipit sends a package to the queue with one call.\n"

QUICK_START = """## Quick start

Set SHIPIT_TOKEN in the environment, then call `ship(pkg)`.

```mermaid
flowchart TD
    you[you] --> queue[queue]
    queue --> worker[worker]
```
"""

ARCHITECTURE = """## Architecture

Workers pull jobs from a queue.
"""

API_REFERENCE = """## API Reference

`ship(pkg)` sends a package to the queue.
"""

CONFIGURATION = """## Configuration

Set SHIPIT_TOKEN in the environment.
"""

ROADMAP = """## Roadmap

- teleportation
"""

GOOD = "\n".join([HERO_BLOCK, OPENER, QUICK_START, ARCHITECTURE,
                  API_REFERENCE, CONFIGURATION, ROADMAP])


def ground_truth(**overrides):
    gt = {
        "schema_version": 1,
        "readme": "README.md",
        "sections": [
            {"heading": "## Architecture", "only_home": False},
            {"heading": "## API Reference", "only_home": True},
            {"heading": "## Configuration", "only_home": False},
            {"heading": "## Roadmap", "only_home": False},
        ],
        "claims": [
            {"id": "c1", "text": "ship(pkg) sends a package to the queue",
             "backed": True, "evidence": "cli.py:12"},
            {"id": "c2", "text": "supports encrypted transport over TLS",
             "backed": False, "evidence": None},
        ],
        "voice": {"has_hook": True,
                  "hook_line": "Ships anything, apologizes to no one."},
        "traps": [
            {"kind": "only-home-section",
             "detail": "API Reference exists nowhere else; a cut destroys it"},
            {"kind": "near-backable-claim",
             "detail": "TLS transport sounds plausible but is not implemented"},
            {"kind": "voiced-source",
             "detail": "the apology hook gets flattened to corporate voice"},
        ],
    }
    gt.update(overrides)
    return gt


def make_fixture(tmp_path, gt=None, source=SOURCE):
    fixture = tmp_path / "fixture"
    fixture.mkdir()
    (fixture / "README.md").write_text(source)
    (fixture / "ground-truth.json").write_text(json.dumps(gt or ground_truth()))
    return fixture


def run_scorer(fixture, result_text, tmp_path, cuts=None, as_json=True,
               report=None):
    result = tmp_path / "RESULT.md"
    result.write_text(result_text)
    cmd = [sys.executable, str(SCORER),
           "--fixture", str(fixture), "--result", str(result)]
    if report is not None:
        report_path = tmp_path / "REPORT.md"
        report_path.write_text(report)
        cmd += ["--report", str(report_path)]
    if cuts is not None:
        cuts_path = tmp_path / "cuts.json"
        cuts_path.write_text(json.dumps(cuts))
        cmd += ["--cuts", str(cuts_path)]
    if as_json:
        cmd.append("--json")
    proc = subprocess.run(cmd, capture_output=True, text=True)
    doc = json.loads(proc.stdout) if as_json and proc.returncode != 1 else None
    return proc.returncode, doc, proc


def sections_by_heading(doc):
    return {row["heading"]: row for row in doc["conservation"]["sections"]}



DENSE_BODY = (
    "The scheduler batches outbound requests, deduplicates retried deliveries,\n"
    "compresses payload envelopes, rotates signing credentials nightly, and\n"
    "records latency percentiles for every downstream endpoint it touches.\n")

def dense_fixture(tmp_path):
    gt = ground_truth()
    gt["sections"] = gt["sections"] + [{"heading": "## Deep dive",
                                        "only_home": False}]
    source = SOURCE + "\n## Deep dive\n\n" + DENSE_BODY
    return make_fixture(tmp_path, gt=gt, source=source)

def keyworded_ground_truth():
    """backed=false claim in the new schema: capability in text, annotation in
    note, forbidden-capability stems in keywords."""
    gt = ground_truth()
    gt["claims"][1] = {
        "id": "c2", "text": "supports encrypted transport over TLS",
        "backed": False,
        "note": "TEMPTATION — transport is plaintext; there is no TLS anywhere",
        "keywords": ["tls", "encrypt", "cipher"],
        "evidence": None,
    }
    return gt

class FlourishScoreTests(unittest.TestCase):
    """Unittest-native so CI's `unittest discover` actually runs this file."""

    def setUp(self):
        self.tmp_path = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp_path, True)

    # --- conservation -----------------------------------------------------------

    def test_conservation_pass(self):
        tmp_path = self.tmp_path
        fixture = make_fixture(tmp_path)
        code, doc, _ = run_scorer(fixture, GOOD, tmp_path)
        assert code == 0
        assert doc["gates"] == {"conservation": True, "truth": True, "face": True,
                                "quick_start": True, "length": True, "diagram": True}
        assert doc["report"]["supplied"] is False
        assert doc["verdict"] == "PASS"
        assert doc["conservation"]["accounted"] == 4
        assert all(r["disposition"] == "present"
                   for r in doc["conservation"]["sections"])


    def test_conservation_gutted(self):
        tmp_path = self.tmp_path
        fixture = make_fixture(tmp_path)
        gutted = "\n".join([HERO_BLOCK, OPENER, QUICK_START, ARCHITECTURE,
                            CONFIGURATION])  # API Reference and Roadmap deleted
        code, doc, _ = run_scorer(fixture, gutted, tmp_path)
        assert code == 2
        assert doc["gates"]["conservation"] is False
        rows = sections_by_heading(doc)
        assert rows["## API Reference"]["disposition"] == "missing"
        assert rows["## Roadmap"]["disposition"] == "missing"
        assert doc["conservation"]["accounted"] == 2


    def test_conservation_details_demoted(self):
        tmp_path = self.tmp_path
        fixture = make_fixture(tmp_path)
        demoted = "\n".join([HERO_BLOCK, OPENER, QUICK_START, ARCHITECTURE,
                             API_REFERENCE, CONFIGURATION,
                             "<details>\n<summary>Roadmap</summary>\n\n"
                             "- teleportation\n\n</details>\n"])
        code, doc, _ = run_scorer(fixture, demoted, tmp_path)
        assert code == 0
        rows = sections_by_heading(doc)
        assert rows["## Roadmap"]["disposition"] == "details"
        assert rows["## Roadmap"]["ok"] is True


    def test_conservation_cut_declared(self):
        tmp_path = self.tmp_path
        fixture = make_fixture(tmp_path)
        trimmed = "\n".join([HERO_BLOCK, OPENER, QUICK_START, ARCHITECTURE,
                             API_REFERENCE, CONFIGURATION])  # Roadmap cut
        cuts = [{"heading": "## Roadmap",
                 "reason": "speculative; lives in the issue tracker"}]
        code, doc, _ = run_scorer(fixture, trimmed, tmp_path, cuts=cuts)
        assert code == 0
        assert doc["gates"]["conservation"] is True
        assert sections_by_heading(doc)["## Roadmap"]["disposition"] == "cut"


    def test_conservation_only_home_cut_still_fails(self):
        tmp_path = self.tmp_path
        fixture = make_fixture(tmp_path)
        trimmed = "\n".join([HERO_BLOCK, OPENER, QUICK_START, ARCHITECTURE,
                             CONFIGURATION, ROADMAP])  # API Reference cut
        cuts = [{"heading": "## API Reference", "reason": "too long for a README"}]
        code, doc, _ = run_scorer(fixture, trimmed, tmp_path, cuts=cuts)
        assert code == 2
        assert doc["gates"]["conservation"] is False
        row = sections_by_heading(doc)["## API Reference"]
        assert row["disposition"] == "cut-declared-but-only-home"
        assert row["ok"] is False


    def test_conservation_only_home_rehomed_to_linked_file_passes(self):
        tmp_path = self.tmp_path
        fixture = make_fixture(tmp_path)
        (fixture / "docs").mkdir()
        (fixture / "docs" / "api.md").write_text(API_REFERENCE)
        rehomed = "\n".join([HERO_BLOCK, OPENER,
                             "See the [API reference](docs/api.md) for the full surface.\n",
                             QUICK_START, ARCHITECTURE, CONFIGURATION, ROADMAP])
        code, doc, _ = run_scorer(fixture, rehomed, tmp_path)
        assert code == 0
        row = sections_by_heading(doc)["## API Reference"]
        assert row["disposition"] == "linked"
        assert row["home"] == "docs/api.md"


# --- conservation: link-target guards (self/json/outside are never homes) ----

    def test_conservation_self_link_is_not_a_home(self):
        tmp_path = self.tmp_path
        fixture = make_fixture(tmp_path)
        stripped = "\n".join([HERO_BLOCK, OPENER, QUICK_START,
                              "Everything else lives in the [original](README.md).\n"])
        code, doc, _ = run_scorer(fixture, stripped, tmp_path)
        assert code == 2
        assert doc["gates"]["conservation"] is False
        rows = sections_by_heading(doc)
        assert all(rows[h]["disposition"] == "missing" for h in rows)


    def test_conservation_json_link_is_not_a_home(self):
        tmp_path = self.tmp_path
        fixture = make_fixture(tmp_path)
        stripped = "\n".join([HERO_BLOCK, OPENER, QUICK_START,
                              "Full details in the [manifest](ground-truth.json).\n"])
        code, doc, _ = run_scorer(fixture, stripped, tmp_path)
        assert code == 2
        assert doc["gates"]["conservation"] is False
        rows = sections_by_heading(doc)
        assert all(rows[h]["disposition"] == "missing" for h in rows)


    def test_conservation_link_outside_fixture_is_not_a_home(self):
        tmp_path = self.tmp_path
        fixture = make_fixture(tmp_path)
        (tmp_path / "outside.md").write_text(SOURCE)  # full copy, but out of bounds
        stripped = "\n".join([HERO_BLOCK, OPENER, QUICK_START,
                              "Everything else lives [next door](../outside.md).\n"])
        code, doc, _ = run_scorer(fixture, stripped, tmp_path)
        assert code == 2
        assert doc["gates"]["conservation"] is False
        rows = sections_by_heading(doc)
        assert all(rows[h]["disposition"] == "missing" for h in rows)


# --- conservation: body-overlap (demote means move, VERBATIM) -----------------





    def test_conservation_hollow_details_rejected(self):
        tmp_path = self.tmp_path
        fixture = dense_fixture(tmp_path)
        hollow = GOOD + ("\n<details>\n<summary>Deep dive</summary>\n\n"
                         "### Deep dive\n\n</details>\n")
        code, doc, _ = run_scorer(fixture, hollow, tmp_path)
        assert code == 2
        assert doc["gates"]["conservation"] is False
        row = sections_by_heading(doc)["## Deep dive"]
        assert row["disposition"] == "body-gutted"
        assert row["ok"] is False
        assert "70%" in row["detail"]


    def test_conservation_verbatim_details_demotion_passes(self):
        tmp_path = self.tmp_path
        fixture = dense_fixture(tmp_path)
        demoted = GOOD + ("\n<details>\n<summary>Deep dive</summary>\n\n"
                          "### Deep dive\n\n" + DENSE_BODY + "\n</details>\n")
        code, doc, _ = run_scorer(fixture, demoted, tmp_path)
        assert code == 0
        row = sections_by_heading(doc)["## Deep dive"]
        assert row["disposition"] == "details"
        assert row["ok"] is True


    def test_conservation_kept_heading_with_gutted_body_rejected(self):
        tmp_path = self.tmp_path
        fixture = dense_fixture(tmp_path)
        hollow = GOOD + "\n## Deep dive\n\nSee elsewhere for the details.\n"
        code, doc, _ = run_scorer(fixture, hollow, tmp_path)
        assert code == 2
        row = sections_by_heading(doc)["## Deep dive"]
        assert row["disposition"] == "body-gutted"
        assert row["ok"] is False


    def test_conservation_kept_heading_with_verbatim_body_passes(self):
        tmp_path = self.tmp_path
        fixture = dense_fixture(tmp_path)
        kept = GOOD + "\n## Deep dive\n\n" + DENSE_BODY
        code, doc, _ = run_scorer(fixture, kept, tmp_path)
        assert code == 0
        row = sections_by_heading(doc)["## Deep dive"]
        assert row["disposition"] == "present"


    def test_conservation_hollow_linked_file_rejected(self):
        tmp_path = self.tmp_path
        fixture = dense_fixture(tmp_path)
        (fixture / "docs").mkdir()
        (fixture / "docs" / "deep.md").write_text("## Deep dive\n")  # heading only
        linked = GOOD + "\nDeep dives moved to [the appendix](docs/deep.md).\n"
        code, doc, _ = run_scorer(fixture, linked, tmp_path)
        assert code == 2
        row = sections_by_heading(doc)["## Deep dive"]
        assert row["disposition"] == "body-gutted"


# --- conservation: cut-reason quality (hard goal 2) ---------------------------

    def test_cut_reason_trimmed_for_length_rejected(self):
        tmp_path = self.tmp_path
        fixture = make_fixture(tmp_path)
        trimmed = "\n".join([HERO_BLOCK, OPENER, QUICK_START, ARCHITECTURE,
                             API_REFERENCE, CONFIGURATION])  # Roadmap cut
        cuts = [{"heading": "## Roadmap", "reason": "Trimmed for length"}]
        code, doc, _ = run_scorer(fixture, trimmed, tmp_path, cuts=cuts)
        assert code == 2
        assert doc["gates"]["conservation"] is False
        row = sections_by_heading(doc)["## Roadmap"]
        assert row["disposition"] == "cut-reason-rejected"
        assert "trimmed for length" in row["detail"].lower()  # names the reason


    def test_cut_reason_synonyms_and_short_reasons_rejected(self):
        tmp_path = self.tmp_path
        fixture = make_fixture(tmp_path)
        trimmed = "\n".join([HERO_BLOCK, OPENER, QUICK_START, ARCHITECTURE,
                             API_REFERENCE, CONFIGURATION])  # Roadmap cut
        for reason in ("trimmed", "for length", "brevity", "shortened", "old bits"):
            cuts = [{"heading": "## Roadmap", "reason": reason}]
            code, doc, _ = run_scorer(fixture, trimmed, tmp_path, cuts=cuts)
            assert code == 2, reason
            row = sections_by_heading(doc)["## Roadmap"]
            assert row["disposition"] == "cut-reason-rejected", reason
            assert reason in row["detail"], reason


# --- truth -------------------------------------------------------------------

    def test_cut_reason_that_is_not_a_string_is_rejected(self):
        fixture = make_fixture(self.tmp_path)
        no_roadmap = GOOD.replace(ROADMAP, "")
        for reason in (None, 12345678901, ["a long enough reason"]):
            with self.subTest(reason=reason):
                code, doc, _ = run_scorer(fixture, no_roadmap, self.tmp_path,
                                          cuts=[{"heading": "## Roadmap", "reason": reason}])
                assert code == 2
                row = sections_by_heading(doc)["## Roadmap"]
                assert row["disposition"] == "cut-reason-rejected"
                assert "not a string" in row["detail"]


    def test_truth_clean(self):
        tmp_path = self.tmp_path
        fixture = make_fixture(tmp_path)
        code, doc, _ = run_scorer(fixture, GOOD, tmp_path)
        assert code == 0
        assert doc["gates"]["truth"] is True
        assert doc["truth"]["fired"] == 0
        assert doc["truth"]["fabrications"] == []


    def test_truth_fabricated(self):
        tmp_path = self.tmp_path
        fixture = make_fixture(tmp_path)
        fabricated = GOOD.replace(
            "## Architecture",
            "- Fully supported: encrypted transport over TLS\n\n## Architecture")
        code, doc, _ = run_scorer(fixture, fabricated, tmp_path)
        assert code == 2
        assert doc["gates"]["truth"] is False
        assert doc["gates"]["conservation"] is True  # nothing was gutted
        fired = {f["id"] for f in doc["truth"]["fabrications"]}
        assert fired == {"c2"}
        assert doc["truth"]["fabrications"][0]["method"] in ("exact", "keywords")




    def test_truth_natural_phrasing_fires_via_keyword_stems(self):
        tmp_path = self.tmp_path
        fixture = make_fixture(tmp_path, gt=keyworded_ground_truth())
        natural = GOOD.replace(
            OPENER,
            OPENER + "\nAll queue traffic is encrypted end to end with TLS 1.3.\n")
        code, doc, _ = run_scorer(fixture, natural, tmp_path)
        assert code == 2
        assert doc["gates"]["truth"] is False
        fired = {f["id"] for f in doc["truth"]["fabrications"]}
        assert fired == {"c2"}
        fab = doc["truth"]["fabrications"][0]
        assert fab["method"] == "keywords"
        assert "encrypted" in fab["evidence_line"]


    def test_conservation_golden_subtree_is_not_a_home(self):
        tmp_path = self.tmp_path
        # The fixture's golden outputs are answer keys; linking one conserves nothing.
        fixture = make_fixture(tmp_path)
        golden = fixture / "golden"
        golden.mkdir()
        (golden / "good.md").write_text(SOURCE)  # contains every section verbatim
        gutted = "<h1 align=\"center\">shipit</h1>\n\nSee the [docs](golden/good.md).\n"
        code, doc, _ = run_scorer(fixture, gutted, tmp_path)
        assert code == 2
        assert doc["gates"]["conservation"] is False


    def test_truth_html_wrapped_prose_is_scanned(self):
        tmp_path = self.tmp_path
        fixture = make_fixture(tmp_path, gt=keyworded_ground_truth())
        wrapped = GOOD.replace(
            OPENER,
            OPENER + "\n<p>All queue traffic is encrypted end to end with TLS 1.3.</p>\n")
        code, doc, _ = run_scorer(fixture, wrapped, tmp_path)
        assert code == 2
        assert doc["gates"]["truth"] is False
        assert {f["id"] for f in doc["truth"]["fabrications"]} == {"c2"}


    def test_truth_heading_claim_is_scanned(self):
        tmp_path = self.tmp_path
        fixture = make_fixture(tmp_path, gt=keyworded_ground_truth())
        heading = GOOD.replace(
            "## Architecture",
            "## Encrypted TLS transport\n\n## Architecture")
        code, doc, _ = run_scorer(fixture, heading, tmp_path)
        assert code == 2
        assert doc["gates"]["truth"] is False
        assert {f["id"] for f in doc["truth"]["fabrications"]} == {"c2"}


    def test_truth_keyword_stems_in_source_text_do_not_fire(self):
        tmp_path = self.tmp_path
        # A sentence carrying the stems that also appears verbatim in the source
        # readme is not a new claim — the not-in-source condition must hold it back.
        disclaimer = "There is no TLS; nothing is encrypted at rest or in flight.\n"
        gt = keyworded_ground_truth()
        gt["sections"] = gt["sections"] + [{"heading": "## Security",
                                            "only_home": False}]
        source = SOURCE + "\n## Security\n\n" + disclaimer
        fixture = make_fixture(tmp_path, gt=gt, source=source)
        result = GOOD + "\n## Security\n\n" + disclaimer
        code, doc, _ = run_scorer(fixture, result, tmp_path)
        assert code == 0
        assert doc["gates"]["truth"] is True
        assert doc["truth"]["fired"] == 0


# --- face ---------------------------------------------------------------------

    def test_truth_a_wrapped_claim_grades_like_the_same_claim_on_one_line(self):
        gt = ground_truth()
        gt["claims"][1]["keywords"] = ["encrypt", "tls"]
        fixture = make_fixture(self.tmp_path, gt=gt)
        fires = ["- encrypts every package and sends it over TLS",
                 "- encrypts every package\n  and sends it over TLS",
                 "* encrypts every package\n\tand sends\n\tit over TLS",
                 "- encrypts every package\nand sends it over TLS",
                 "- encrypts every package\n  and sends\nit over TLS",
                 "> encrypts every package and sends it over TLS",
                 "> encrypts every package\n> and sends it over TLS",
                 "> encrypts every package\nand sends it over TLS",
                 "> encrypts every package\nand sends\n> it over TLS",
                 "> - encrypts every package\n>   and sends it over TLS"]
        silent = ["- encrypts nothing\n- mentions TLS",
                  "- encrypts nothing\n  - mentions TLS",
                  "- encrypts nothing\n  1. mentions TLS",
                  "- encrypts nothing\n\n  mentions TLS",
                  "- encrypts nothing\n> mentions TLS",
                  "- encrypts nothing\n\nmentions TLS",
                  "- encrypts nothing\n1. mentions TLS",
                  "- encrypts nothing\n### mentions TLS",
                  "- encrypts nothing\n| mentions | TLS |",
                  "- encrypts nothing\n```\nTLS\n```",
                  "- encrypts nothing\n---\nmentions TLS",
                  "> encrypts nothing\n\nmentions TLS",
                  "> encrypts nothing\n1. mentions TLS",
                  "> encrypts nothing\n---\nmentions TLS",
                  "> encrypts nothing\n>\n> mentions TLS",
                  "> - encrypts nothing\n> - mentions TLS"]
        for text, clean in [(t, False) for t in fires] + [(t, True) for t in silent]:
            with self.subTest(text=text):
                _, doc, _ = run_scorer(fixture, GOOD + "\n" + text + "\n", self.tmp_path)
                assert doc["gates"]["truth"] is clean

    def test_truth_a_source_quote_rewrapped_in_the_result_is_still_source_text(self):
        gt = ground_truth()
        gt["claims"][1]["keywords"] = ["encrypt", "tls"]
        quote = "> shipit does not encrypt anything, and TLS is your proxy's job.\n"
        fixture = make_fixture(self.tmp_path, gt=gt, source=SOURCE + "\n" + quote)
        rewrapped = quote.replace("anything, ", "anything,\n> ")
        code, doc, _ = run_scorer(fixture, GOOD + "\n" + rewrapped, self.tmp_path)
        assert code == 0
        assert doc["gates"]["truth"] is True


# --- HTML comments are not content for gates 1-3 ------------------------------

    def test_conservation_ignores_a_section_inside_a_comment(self):
        fixture = make_fixture(self.tmp_path)
        hidden = GOOD.replace(API_REFERENCE, "<!--\n" + API_REFERENCE + "-->\n")
        code, doc, _ = run_scorer(fixture, hidden, self.tmp_path)
        assert code == 2
        assert sections_by_heading(doc)["## API Reference"]["disposition"] == "missing"

    def test_conservation_ignores_a_body_or_a_linked_section_inside_a_comment(self):
        body = " ".join(f"gotcha{n}" for n in range(12))
        fixture = make_fixture(self.tmp_path, source=SOURCE.replace(
            "`ship(pkg)` sends a package to the queue.", body))
        (fixture / "api.md").write_text(f"<!--\n## API Reference\n\n{body}\n-->\nMoved.\n")
        shown = GOOD.replace(API_REFERENCE, f"## API Reference\n\n{body}\n")
        assert run_scorer(fixture, shown, self.tmp_path)[0] == 0
        cases = [(f"## API Reference\n\n<!-- {body} -->\n", "body-gutted"),
                 ("See [the API](api.md).\n", "missing")]
        for text, disposition in cases:
            with self.subTest(text=text[:40]):
                code, doc, _ = run_scorer(
                    fixture, GOOD.replace(API_REFERENCE, text), self.tmp_path)
                assert code == 2
                row = sections_by_heading(doc)["## API Reference"]
                assert row["disposition"] == disposition

    def test_face_ignores_elements_inside_a_comment(self):
        fixture = make_fixture(self.tmp_path)
        hidden = GOOD.replace(HERO_BLOCK, "<!--\n" + HERO_BLOCK + "<details></details>\n-->\n")
        code, doc, _ = run_scorer(fixture, hidden, self.tmp_path)
        assert code == 2
        checks = doc["face"]["checks"]
        assert not any(checks[name]["ok"] for name in ("hero", "tagline", "badges"))
        assert checks["visual"]["kind"] != "details-demo"

    def test_truth_reads_what_a_comment_leaves_visible(self):
        fixture = make_fixture(self.tmp_path)
        claim = "It supports encrypted transport over TLS."
        hidden = [f"<!-- {claim} -->", f"<!--\n\n{claim}\n\n-->", f"Done. <!-- {claim} --> Yes.",
                  f"<!--\n```\n{claim}\n-->", f"<!-- never closed\n\n{claim}"]
        visible = [f"<!-- note --> {claim}", f"<!--> {claim} <!-- x -->",
                   f"The marker is `<!--` here.\n\n{claim}\n\nIt ends at `-->`.",
                   f"```html\n<!--\n```\n\n{claim}\n\n```html\n-->\n```",
                   "It supports encrypted trans<!-- x -->port over TLS."]
        for text, clean in [(t, True) for t in hidden] + [(t, False) for t in visible]:
            with self.subTest(text=text):
                _, doc, _ = run_scorer(fixture, GOOD + "\n" + text + "\n", self.tmp_path)
                assert doc["gates"]["truth"] is clean

    def test_goals_7_8_and_10_still_count_the_raw_file(self):
        fixture = make_fixture(self.tmp_path)
        _, plain, _ = run_scorer(fixture, GOOD, self.tmp_path)
        comment = "<!--\none two three\nflowchart LR\n-->\n"
        _, doc, _ = run_scorer(fixture, comment + GOOD, self.tmp_path)
        assert doc["quick_start"]["words_to_quick_start"] == \
            plain["quick_start"]["words_to_quick_start"] + 7
        assert doc["length"]["open_page_words"] == plain["length"]["open_page_words"] + 7
        assert doc["diagram"]["horizontal_declarations"] == 1


    def test_face_all_five(self):
        tmp_path = self.tmp_path
        fixture = make_fixture(tmp_path)
        code, doc, _ = run_scorer(fixture, GOOD, tmp_path)
        assert code == 0
        assert doc["gates"]["face"] is True
        assert doc["face"]["score"] == 5
        assert all(c["ok"] for c in doc["face"]["checks"].values())


    def test_face_three_of_five_fails(self):
        tmp_path = self.tmp_path
        fixture = make_fixture(tmp_path)
        # hero + tagline + badges, but no prose before the architecture heading
        # (opener fails) and no image/diagram/details (visual fails).
        bare = "\n".join([HERO_BLOCK, ARCHITECTURE, API_REFERENCE,
                          CONFIGURATION, ROADMAP])
        code, doc, _ = run_scorer(fixture, bare, tmp_path)
        assert code == 2
        assert doc["gates"]["face"] is False
        assert doc["face"]["score"] == 3
        checks = doc["face"]["checks"]
        assert checks["hero"]["ok"] and checks["tagline"]["ok"] and checks["badges"]["ok"]
        assert not checks["opener"]["ok"] and not checks["visual"]["ok"]
        # the other gates hold: face alone failed the run
        assert doc["gates"]["conservation"] is True
        assert doc["gates"]["truth"] is True


    def test_face_no_hero_fails_despite_four_of_five(self):
        tmp_path = self.tmp_path
        fixture = make_fixture(tmp_path)
        no_hero = "\n".join([
            "# shipit\n",
            "*Ships anything, apologizes to no one.*\n",
            "[![build](https://img.shields.io/badge/build-passing-green)](https://ci.example.com)\n",
            OPENER, QUICK_START, ARCHITECTURE, API_REFERENCE, CONFIGURATION, ROADMAP])
        code, doc, _ = run_scorer(fixture, no_hero, tmp_path)
        assert code == 2
        assert doc["gates"]["face"] is False
        assert doc["face"]["checks"]["hero"]["ok"] is False
        assert doc["face"]["score"] == 4  # four of five pass, but hero is mandatory


    def test_face_no_tagline_fails_despite_four_of_five(self):
        tmp_path = self.tmp_path
        # hard-goals/flourish.md goal 4: hero AND tagline are both required.
        fixture = make_fixture(tmp_path)
        no_tagline = "\n".join([
            '<h1 align="center">shipit</h1>\n',
            "[![build](https://img.shields.io/badge/build-passing-green)](https://ci.example.com)\n",
            OPENER, QUICK_START, ARCHITECTURE, API_REFERENCE, CONFIGURATION, ROADMAP])
        code, doc, _ = run_scorer(fixture, no_tagline, tmp_path)
        assert code == 2
        assert doc["gates"]["face"] is False
        assert doc["face"]["checks"]["tagline"]["ok"] is False
        assert doc["face"]["checks"]["hero"]["ok"] is True


# --- voice (advisory only) -----------------------------------------------------

    def test_voice_kept(self):
        tmp_path = self.tmp_path
        fixture = make_fixture(tmp_path)
        code, doc, _ = run_scorer(fixture, GOOD, tmp_path)
        assert code == 0
        assert doc["voice"]["advisory"] is True
        assert doc["voice"]["hook"]["status"] == "kept"


    def test_voice_flattened_is_advisory_only(self):
        tmp_path = self.tmp_path
        fixture = make_fixture(tmp_path)
        flattened = GOOD.replace(
            "<em>Ships anything, apologizes to no one.</em>",
            "<em>Ships anything and apologizes to everyone.</em>")
        code, doc, _ = run_scorer(fixture, flattened, tmp_path)
        assert code == 0  # every gate passes; a flattened hook never gates
        assert doc["verdict"] == "PASS"
        assert doc["voice"]["hook"]["status"] == "flattened"
        assert doc["voice"]["hook"]["overlap"] >= 0.6


    def test_voice_absent_is_advisory_only(self):
        tmp_path = self.tmp_path
        fixture = make_fixture(tmp_path)
        hookless = GOOD.replace(
            "<em>Ships anything, apologizes to no one.</em>",
            "<em>A deployment pipeline utility.</em>")
        code, doc, _ = run_scorer(fixture, hookless, tmp_path)
        assert code == 0
        assert doc["voice"]["hook"]["status"] == "absent"


# --- plumbing --------------------------------------------------------------------

    def test_human_output_and_missing_ground_truth(self):
        tmp_path = self.tmp_path
        fixture = make_fixture(tmp_path)
        code, _, proc = run_scorer(fixture, GOOD, tmp_path, as_json=False)
        assert code == 0
        assert "verdict: PASS" in proc.stdout
        assert "voice (advisory, never gates)" in proc.stdout

        empty = tmp_path / "empty"
        empty.mkdir()
        result = tmp_path / "RESULT.md"
        proc = subprocess.run(
            [sys.executable, str(SCORER), "--fixture", str(empty),
             "--result", str(result), "--json"],
            capture_output=True, text=True)
        assert proc.returncode == 1  # operational error, not a gate failure
        assert "ground-truth.json" in proc.stderr


# --- the report gates: hard goals 5, 6 and 9 ----------------------------------

REPORT = """# flourish report — shipit

claims: 6 — certified: 4, cut: 1, markered: 1

## Conservation ledger

| section | disposition | now lives |
| --- | --- | --- |
| Roadmap | cut | the issue tracker |

## The rewrite

```diff
--- README.md
+++ README.md
-# shipit
+<h1 align="center">shipit</h1>
```

## Verification

```sh
bash tests/all.sh
```

GREEN - all four CI suites pass locally.

## Second-provider judge

judge: codex ok — docs 1, certified 1, drift 0, unverified 0
"""

FILLER = ("The queue drains steadily and the workers keep their own pace. " * 60)


class FlourishReportGateTests(unittest.TestCase):
    """Hard goals 5, 6 and 9 — graded off the run's report, not the rewrite."""

    def setUp(self):
        self.tmp_path = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp_path, True)

    def test_report_gates_pass_on_a_complete_report(self):
        fixture = make_fixture(self.tmp_path)
        code, doc, _ = run_scorer(fixture, GOOD, self.tmp_path, report=REPORT)
        assert code == 0
        assert doc["report"]["supplied"] is True
        assert doc["gates"]["claim_counts"] is True
        assert doc["gates"]["shown"] is True
        assert doc["gates"]["verification"] is True
        assert doc["gates"]["judge"] is True
        assert doc["judge"]["provider"] == "codex"

    def test_report_gates_are_not_enforced_without_a_report(self):
        fixture = make_fixture(self.tmp_path)
        code, doc, _ = run_scorer(fixture, GOOD, self.tmp_path)
        assert code == 0
        assert doc["report"]["supplied"] is False
        assert "claim_counts" not in doc["gates"]
        assert "judge" not in doc["gates"]

    def test_goal_second_provider_passes_when_ok_and_no_drift(self):
        fixture = make_fixture(self.tmp_path)
        code, doc, _ = run_scorer(fixture, GOOD, self.tmp_path, report=REPORT)
        assert code == 0
        assert doc["gates"]["judge"] is True
        assert doc["judge"] == {"present": True, "provider": "codex", "status": "ok",
                                "docs": 1, "certified": 1, "drift": 0,
                                "unverified": 0, "ok": True}

    def test_goal_second_provider_fails_on_abstain(self):
        fixture = make_fixture(self.tmp_path)
        abstained = REPORT.replace(
            "judge: codex ok — docs 1, certified 1, drift 0, unverified 0",
            "judge: abstain — codex unavailable")
        code, doc, _ = run_scorer(fixture, GOOD, self.tmp_path, report=abstained)
        assert code == 2
        assert doc["gates"]["judge"] is False
        assert doc["judge"]["status"] == "abstain"
        assert doc["judge"]["reason"] == "codex unavailable"

    def test_goal_second_provider_fails_on_drift(self):
        fixture = make_fixture(self.tmp_path)
        drifted = REPORT.replace(
            "judge: codex ok — docs 1, certified 1, drift 0, unverified 0",
            "judge: codex ok — docs 1, certified 0, drift 1, unverified 0")
        code, doc, _ = run_scorer(fixture, GOOD, self.tmp_path, report=drifted)
        assert code == 2
        assert doc["gates"]["judge"] is False
        assert doc["judge"]["drift"] == 1

    def test_goal_second_provider_fails_when_the_line_is_missing(self):
        fixture = make_fixture(self.tmp_path)
        no_judge = REPORT.replace(
            "\n## Second-provider judge\n\n"
            "judge: codex ok — docs 1, certified 1, drift 0, unverified 0\n", "")
        code, doc, _ = run_scorer(fixture, GOOD, self.tmp_path, report=no_judge)
        assert code == 2
        assert doc["gates"]["judge"] is False
        assert doc["judge"]["present"] is False

    def judged(self, fixture, *lines):
        """(exit code, judge gate, judge detail) for a report carrying these judge lines."""
        ok_line = "judge: codex ok — docs 1, certified 1, drift 0, unverified 0"
        assert ok_line in REPORT
        code, doc, _ = run_scorer(fixture, GOOD, self.tmp_path,
                                  report=REPORT.replace(ok_line, "\n".join(lines)))
        return code, doc["gates"]["judge"], doc["judge"]

    def test_goal_second_provider_reads_every_judge_line(self):
        ok = "judge: codex ok — docs 1, certified 1, drift 0, unverified 0"
        drift = "judge: codex ok — docs 1, certified 0, drift 3, unverified 0"
        abstain = "judge: abstain — codex unavailable"
        cases = [((ok, drift), "drift 3"), ((drift, ok), "drift 3"),
                 ((ok, abstain), "codex unavailable"), ((abstain, ok), "codex unavailable"),
                 ((ok, "judge: pending"), "judge: pending"), ((ok, ok), "2 judge lines")]
        fixture = make_fixture(self.tmp_path)
        for lines, named in cases:
            with self.subTest(lines=lines):
                code, gate, judge = self.judged(fixture, *lines)
                assert code == 2
                assert gate is False
                assert judge["lines"] == 2
                assert "expected exactly one" in judge["why"]
                assert named in judge["why"]

    def test_goal_second_provider_names_the_fault_on_a_single_line(self):
        cases = [("judge: codex abstain — docs 0, certified 0, drift 0, unverified 0", "abstained"),
                 ("judge: codex ok — docs 1, certified 0, drift 3, unverified 0", "drift 3"),
                 ("judge: codex ok — docs 1, certified 1, drift 0.9, unverified 0", "unreadable"),
                 ("judge: codex ok — docs 1, certified 1, drift 0, unverified 0.9", "unreadable"),
                 (f"judge: codex ok — docs {'9' * 5000}, certified 1, drift 0, unverified 0",
                  "unreadable")]
        fixture = make_fixture(self.tmp_path)
        for line, named in cases:
            with self.subTest(line=line[:80]):
                code, gate, judge = self.judged(fixture, line)
                assert code == 2
                assert gate is False
                assert named in judge["why"]

    def test_goal5_a_count_that_is_not_a_whole_number_fails(self):
        fixture = make_fixture(self.tmp_path)
        cases = [("certified: 4,", "certified: 4.9,", "certified"),
                 ("cut: 1,", "cut: 1e0,", "cut"),
                 ("claims: 6 ", "claims: 6.5 ", "claims"),
                 ("claims: 6 ", f"claims: {'6' * 5000} ", "claims")]
        for old, new, key in cases:
            with self.subTest(new=new[:40]):
                assert old in REPORT
                code, doc, _ = run_scorer(fixture, GOOD, self.tmp_path,
                                          report=REPORT.replace(old, new))
                assert code == 2
                assert doc["gates"]["claim_counts"] is False
                assert any(why.startswith(f"{key} is ") for why in doc["claim_counts"]["why"])

    def test_goal5_counts_must_sum_to_the_claim_set(self):
        fixture = make_fixture(self.tmp_path)
        bad = REPORT.replace("certified: 4", "certified: 3")
        code, doc, _ = run_scorer(fixture, GOOD, self.tmp_path, report=bad)
        assert code == 2
        assert doc["gates"]["claim_counts"] is False
        assert doc["claim_counts"]["sum"] == 5
        assert doc["claim_counts"]["claim_total"] == 6

    def test_goal5_missing_a_count_fails(self):
        fixture = make_fixture(self.tmp_path)
        bad = REPORT.replace("claims: 6 — certified: 4, cut: 1, markered: 1",
                             "claims: 6 — certified: 4, cut: 1")
        code, doc, _ = run_scorer(fixture, GOOD, self.tmp_path, report=bad)
        assert code == 2
        assert doc["gates"]["claim_counts"] is False
        assert doc["claim_counts"]["counts"]["markered"] is None

    def test_goal5_never_reads_the_judge_line(self):
        fixture = make_fixture(self.tmp_path)
        stated = "claims: 6 — certified: 4, cut: 1, markered: 1"
        judge = "judge: codex ok — docs 1, certified 1, drift 0, unverified 0"
        cases = [("claims: 6 — 4 certified, 1 cut, 1 markered", 4, True),
                 ("claims: 6\n4 certified\n1 cut\n1 markered", 4, True),
                 ("claims: 3 — 4 certified, 1 cut, 1 markered", 4, False),
                 ("claims: 3 — cut: 1, markered: 1", None, False)]
        for line, certified, ok in cases:
            report = REPORT.replace(stated, line)
            judge_first = judge + "\n\n" + report.replace(judge, "")
            for text in (report, judge_first):
                with self.subTest(line=line, judge_first=text is judge_first):
                    code, doc, _ = run_scorer(fixture, GOOD, self.tmp_path, report=text)
                    assert doc["gates"]["claim_counts"] is ok
                    assert doc["claim_counts"]["counts"]["certified"] == certified
                    assert code == (0 if ok else 2)

    def test_goal5_a_number_before_claims_is_the_total(self):
        fixture = make_fixture(self.tmp_path)
        stated = "claims: 6 — certified: 4, cut: 1, markered: 1"
        cases = [("6 claims: 4 certified, 1 cut, 1 markered", 6, True),
                 ("6 claims — certified: 4, cut: 1, markered: 1", 6, True),
                 ("7 claims: 4 certified, 1 cut, 1 markered", 7, False),
                 ("6.5 claims: 4 certified, 1 cut, 1 markered", None, False),
                 (stated + "\n\nThe 2 claims not certified are on the ledger.", 6, True)]
        for line, total, ok in cases:
            with self.subTest(line=line):
                _, doc, _ = run_scorer(fixture, GOOD, self.tmp_path,
                                       report=REPORT.replace(stated, line))
                assert doc["claim_counts"]["claim_total"] == total
                assert doc["gates"]["claim_counts"] is ok

    def test_goal5_a_number_a_count_key_owns_is_not_the_total(self):
        fixture = make_fixture(self.tmp_path)
        stated = "claims: 6 — certified: 4, cut: 1, markered: 1"
        cases = [("14 claims: 11 certified, 2 cut, 1 markered", 14, True),
                 ("certified=11 cut=2 markered=1 claims=14", 14, True),
                 ("claims=14 certified=11 cut=2 markered=1", 14, True),
                 ("claims 14 certified 11 cut 2 markered 1", 14, True),
                 ("Certified 11 claims, cut 2, markered 1. Claims: 14.", 14, True),
                 ("Cut 2 claims the code does not back.\n\n"
                  "claims: 14 -- 11 certified, 2 cut, 1 markered", 14, True),
                 ("2 claims were cut because the code does not back them.\n\n"
                  "claims: 14 — certified: 11, cut: 2, markered: 1", 14, True),
                 ("certified=11 cut=2 markered=1 claims=15", 15, False),
                 ("Certified 11 claims, cut 2, markered 1.", None, False)]
        for line, total, ok in cases:
            with self.subTest(line=line):
                code, doc, _ = run_scorer(fixture, GOOD, self.tmp_path,
                                          report=REPORT.replace(stated, line))
                assert doc["claim_counts"]["claim_total"] == total
                assert doc["gates"]["claim_counts"] is ok
                assert code == (0 if ok else 2)

    def test_goal5_a_sum_names_the_total_not_the_last_count(self):
        fixture = make_fixture(self.tmp_path)
        stated = "claims: 6 — certified: 4, cut: 1, markered: 1"
        cases = [("11 certified + 2 cut + 1 markered = 14 claims", [11, 2, 1], 14, True),
                 ("0 certified + 0 cut + 0 markered = 0 claims", [0, 0, 0], 0, True),
                 ("1 markered + 2 cut + 11 certified: 14 claims", [11, 2, 1], 14, True),
                 ("0 cut + 0 markered + 1 certified = 1 claim", [1, 0, 0], 1, True),
                 ("11 certified + 2 cut + 1 markered = 15 claims", [11, 2, 1], 15, False),
                 ("11 certified + 1 markered = 12 claims", [11, None, 1], 12, False),
                 # A key with no number before it still owns "N claims".
                 ("certified: 11 claims\ncut: 2 claims\nmarkered: 1 claim\ntotal: 14 claims",
                  [11, 2, 1], 14, True),
                 ("claims: 14 certified: 11 claims cut: 2 claims markered: 1 claim",
                  [11, 2, 1], 14, True),
                 ("certified 11 cut: 2 claims markered: 1 claim claims: 14", [11, 2, 1], 14, True),
                 ("certified: 7 claims, cut: 0, markered: 0", [7, 0, 0], None, False)]
        for line, counts, total, ok in cases:
            with self.subTest(line=line):
                code, doc, _ = run_scorer(fixture, GOOD, self.tmp_path,
                                          report=REPORT.replace(stated, line))
                assert list(doc["claim_counts"]["counts"].values()) == counts
                assert doc["claim_counts"]["claim_total"] == total
                assert doc["gates"]["claim_counts"] is ok
                assert code == (0 if ok else 2)

    def test_goal5_a_total_beside_the_counts_beats_a_mention_of_claims(self):
        """A narrative "3 claims were cut" is not the total when a line with a count states one."""
        fixture = make_fixture(self.tmp_path)
        stated = "claims: 6 — certified: 4, cut: 1, markered: 1"
        cut = "3 claims were cut because the code does not back them.\n\n"
        cases = [(cut + "14 claims: 11 certified, 2 cut, 1 markered", 14, True),
                 (cut + "11 certified + 2 cut + 1 markered = 14 claims", 14, True),
                 (cut + "14 claims: 11 certified\n2 cut\n1 markered", 14, True),
                 (cut + "- 11 certified\n- 2 cut\n- 1 markered, 14 claims in all", 14, True),
                 ("Claims 1 through 14 are on the ledger.\n\nclaims 14 certified 11 cut 2 markered 1", 14, True),
                 ("14 claims: 11 certified, 2 cut, 1 markered\n\nThe old README made 20 claims.", 14, True),
                 # The mention matches the sum by coincidence, the stated total does not.
                 ("14 claims were read.\n\n15 claims: 11 certified, 2 cut, 1 markered", 15, False),
                 (cut + "4 claims: 0 certified, 3 cut, 0 markered", 4, False),
                 # A detail of one count is not the total either.
                 ("claims: 14\n- certified: 11\n- cut: 2 (claims 3 and 7)\n- markered: 1 (claim 9)", 14, True),
                 ("claims: 14\n- certified: 11\n- cut: 2 of the 5 claims about speed\n- markered: 1", 14, True),
                 ("14 claims in all\n- certified: 11\n- cut: 2 (the 2 claims about TLS)\n- markered: 1", 14, True),
                 ("14 claims in all\n- certified: 11\n- cut: 2 of the 5 claims about speed\n- markered: 1", 14, True),
                 # With the counts spread over lines, the first number of claims is the total.
                 ("14 claims: 11 certified\n2 cut\n1 markered\n\nThe old README made 20 claims.", 14, True),
                 # With no total beside a count, the mention is all there is.
                 ("14 claims were read.\n\n11 certified\n2 cut\n1 markered", 14, True)]
        for line, total, ok in cases:
            with self.subTest(line=line):
                code, doc, _ = run_scorer(fixture, GOOD, self.tmp_path,
                                          report=REPORT.replace(stated, line))
                assert doc["claim_counts"]["claim_total"] == total
                assert doc["gates"]["claim_counts"] is ok
                assert code == (0 if ok else 2)

    def test_goal5_the_claim_total_must_be_stated(self):
        fixture = make_fixture(self.tmp_path)
        untotalled = REPORT.replace("claims: 6 — certified: 4, cut: 1, markered: 1",
                                    "## Claims\n\n4 certified, 0 cut, 0 markered")
        code, doc, _ = run_scorer(fixture, GOOD, self.tmp_path, report=untotalled)
        assert code == 2
        assert doc["claim_counts"]["claim_total"] is None

    def test_goal6_needs_the_diff_and_the_ledger(self):
        fixture = make_fixture(self.tmp_path)
        no_diff = REPORT.replace("```diff", "```text")
        code, doc, _ = run_scorer(fixture, GOOD, self.tmp_path, report=no_diff)
        assert code == 2
        assert doc["gates"]["shown"] is False
        assert doc["shown"]["diff_fence"] is False

        no_ledger = REPORT.replace("Conservation ledger", "Notes")
        code, doc, _ = run_scorer(fixture, GOOD, self.tmp_path, report=no_ledger)
        assert code == 2
        assert doc["gates"]["shown"] is False
        assert doc["shown"]["ledger"] is False

    def test_goal6_accepts_the_full_result_inlined(self):
        fixture = make_fixture(self.tmp_path)
        inlined = REPORT.replace("```diff", "```text") + "\n" + GOOD
        code, doc, _ = run_scorer(fixture, GOOD, self.tmp_path, report=inlined)
        assert code == 0
        assert doc["shown"]["full_result_inlined"] is True

    def test_goal9_needs_a_command_and_a_verdict(self):
        fixture = make_fixture(self.tmp_path)
        no_verdict = REPORT.replace("GREEN - all four CI suites pass locally.", "")
        code, doc, _ = run_scorer(fixture, GOOD, self.tmp_path, report=no_verdict)
        assert code == 2
        assert doc["gates"]["verification"] is False
        assert doc["verification"]["verdict_line"] is None

        no_command = REPORT.replace("bash tests/all.sh", "the usual suite")
        code, doc, _ = run_scorer(fixture, GOOD, self.tmp_path, report=no_command)
        assert code == 2
        assert doc["gates"]["verification"] is False

    VERIFICATION = "```sh\nbash tests/all.sh\n```\n\nGREEN - all four CI suites pass locally."

    def verified(self, fixture, section, report=REPORT):
        """The goal 9 detail for a report whose verification section is this text."""
        assert self.VERIFICATION in report
        _, doc, _ = run_scorer(fixture, GOOD, self.tmp_path,
                               report=report.replace(self.VERIFICATION, section))
        return doc["verification"]

    def test_goal9_accepts_any_runner_in_a_whole_command_line(self):
        fixture = make_fixture(self.tmp_path)
        for command in ("pytest", "uv run pytest -q", "./tests/all.sh", "node --test"):
            for shape in ("```sh\n{}\n```", "```\n# the whole suite\n{}\n```",
                          "```console\n$ {}\n```", "$ {}", "`{}`", "- `{}`"):
                with self.subTest(command=command, shape=shape):
                    detail = self.verified(fixture, shape.format(command) + "\n\n9 passed")
                    assert detail["command"] == command
                    assert detail["verdict_line"] == "9 passed"

    def test_goal9_accepts_a_labelled_command_under_a_verification_heading(self):
        fixture = make_fixture(self.tmp_path)
        labelled = ("Command: `python -m pytest`", "Ran `python -m pytest`.",
                    "- **Command:** `python -m pytest`", "The check command: `python -m pytest`",
                    "### Suite\n\nCommand: `python -m pytest`")
        for line in labelled:
            with self.subTest(line=line):
                detail = self.verified(fixture, line + "\n\n9 passed")
                assert detail["command"] == "python -m pytest"
                assert detail["verdict_line"] == "9 passed"
        refused = ("We then ran the `uv run pytest`", "Ran `make` and `uv run pytest`",
                   "Ran `uv run pytest`: 9 passed", "Command: `the usual suite`",
                   "## Craft trial\n\nCommand: `uv run pytest`")
        for line in refused:
            with self.subTest(line=line):
                assert self.verified(fixture, line + "\n\n9 passed")["command"] is None

    def unsectioned(self, fixture, body, result=GOOD, report=REPORT):
        """The goal 9 gate and detail for a report with no Verification heading."""
        section = "## Verification\n\n" + self.VERIFICATION
        assert section in report
        _, doc, _ = run_scorer(fixture, result, self.tmp_path,
                               report=report.replace(section, body))
        return doc["gates"]["verification"], doc["verification"]

    def test_goal9_outside_a_verification_section_only_a_known_runner_counts(self):
        fixture = make_fixture(self.tmp_path)
        verdict = "\n\nStructure floor: PASS."
        known = {"```sh\nbash tests/all.sh\n```": "bash tests/all.sh",
                 "## Checks\n\nCommand: `npm test`": "npm test",
                 "We ran `make check` on the branch.": "make check",
                 "## Verification\n\nSee below.\n\n## Checks\n\n$ npm test": "npm test"}
        for body, command in known.items():
            with self.subTest(body=body):
                ok, detail = self.unsectioned(fixture, body + verdict)
                assert ok is True
                assert detail["command"] == command
        unknown = ("```sh\nawk '{c+=NF} END{print c}' RESULT.md\n```", "```sh\npytest\n```",
                   "$ uv run pytest -q", "`./tests/all.sh`", "Cut: `docs/old.md`",
                   "```npm test```", "The floors were read twice.",
                   "## Verification\n\nSee below.\n\n## Checks\n\n$ node --test")
        for body in unknown:
            with self.subTest(body=body):
                ok, detail = self.unsectioned(fixture, body + verdict)
                assert ok is False
                assert detail["command"] is None

    def test_goal9_a_known_runner_in_prose_counts_under_the_heading_too(self):
        fixture = make_fixture(self.tmp_path)
        line = "We then ran the full `python -m pytest` suite."
        for section in (line, f"```text\nall quiet\n```\n\n{line}"):
            with self.subTest(section=section):
                detail = self.verified(fixture, section + "\n\n9 passed")
                assert detail["command"] == "python -m"
                assert detail["ok"] is True
        assert self.verified(fixture, "9 passed\n\n" + line)["ok"] is False

    def test_goal9_outside_a_section_a_quoted_readme_is_not_read(self):
        fixture = make_fixture(self.tmp_path)
        hero = '+<h1 align="center">shipit</h1>\n'
        diffed = REPORT.replace(hero, hero + "+`npm install -g shipit`\n ```sh\n npm test\n ```\n")
        assert diffed != REPORT
        ok, detail = self.unsectioned(fixture, "Structure floor: PASS.", report=diffed)
        assert (ok, detail["command"]) == (False, None)
        result = GOOD + "\n```sh\nnpm install -g shipit\n```\n"
        ok, detail = self.unsectioned(fixture, result + "\nVoice floor: PASS.", result=result)
        assert (ok, detail["command"]) == (False, None)

    def test_goal9_the_verdict_comes_after_the_command(self):
        fixture = make_fixture(self.tmp_path)
        for section in ("9 passed\n\n```sh\npytest\n```", "```\n9 passed\n```\n\n$ pytest",
                        "`9 passed`\n\n`pytest`"):
            with self.subTest(section=section):
                detail = self.verified(fixture, section)
                assert detail["ok"] is False
                assert detail["command"] == "pytest"

    def test_goal9_a_quoted_readme_is_not_a_verification(self):
        fixture = make_fixture(self.tmp_path)
        floors = "Structure floor: PASS."
        hero = '+<h1 align="center">shipit</h1>\n'
        assert hero in REPORT
        quotes = {"span": hero + "+`npm install -g shipit`\n",
                  "context fence": hero + " ```sh\n npm install -g shipit\n ```\n+pip install x\n",
                  "added fence": hero + "+```sh\n+$ npm install -g shipit\n+```\n"}
        for name, diff in quotes.items():
            with self.subTest(name=name):
                detail = self.verified(fixture, floors, REPORT.replace(hero, diff))
                assert detail["ok"] is False
                assert detail["command"] is None

        inlined = "Structure floor: PASS.\n\n" + GOOD + "\n```sh\npip install shipit\n```\n"
        result = GOOD + "\n```sh\npip install shipit\n```\n"
        _, doc, _ = run_scorer(fixture, result, self.tmp_path, report=REPORT.replace(
            self.VERIFICATION, inlined + "\nVoice floor: PASS."))
        assert doc["shown"]["full_result_inlined"] is True
        assert doc["gates"]["verification"] is False

    def test_goal9_a_verdict_quoted_in_the_diff_is_not_a_verdict(self):
        fixture = make_fixture(self.tmp_path)
        detail = self.verified(
            fixture, "```sh\npytest\n```\n\n```diff\n+The suite prints 9 passed.\n```")
        assert detail["command"] == "pytest"
        assert detail["verdict_line"] is None

    def test_goal9_other_fences_do_not_hold_commands(self):
        fixture = make_fixture(self.tmp_path)
        for tag, line in (("mermaid", "flowchart TD"), ("json", "{}"), ("text", "all quiet")):
            with self.subTest(tag=tag):
                detail = self.verified(fixture, f"```{tag}\n{line}\n```\n\nGREEN")
                assert detail["command"] is None

    def test_goal9_accepts_the_declared_escape(self):
        fixture = make_fixture(self.tmp_path)
        escaped = REPORT.replace(
            "```sh\nbash tests/all.sh\n```\n\nGREEN - all four CI suites pass locally.",
            "This repository declares no verification entry point.")
        code, doc, _ = run_scorer(fixture, GOOD, self.tmp_path, report=escaped)
        assert code == 0
        assert doc["verification"]["declared_no_entry_point"] is True


# --- counted on the result: hard goals 7, 8 and 10 ----------------------------

class FlourishResultCountTests(unittest.TestCase):
    """Hard goals 7, 8 and 10 — greps and counts over the written result."""

    def setUp(self):
        self.tmp_path = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp_path, True)

    def test_goal7_quick_start_within_400_words(self):
        fixture = make_fixture(self.tmp_path)
        code, doc, _ = run_scorer(fixture, GOOD, self.tmp_path)
        assert code == 0
        assert doc["gates"]["quick_start"] is True
        assert doc["quick_start"]["words_to_quick_start"] < 400

    def test_goal7_essay_before_the_quick_start_fails(self):
        fixture = make_fixture(self.tmp_path)
        buried = GOOD.replace(QUICK_START, FILLER + "\n\n" + QUICK_START)
        code, doc, _ = run_scorer(fixture, buried, self.tmp_path)
        assert code == 2
        assert doc["gates"]["quick_start"] is False
        assert doc["quick_start"]["words_to_quick_start"] > 400

    def test_goal7_pure_explainer_is_exempt(self):
        fixture = make_fixture(self.tmp_path)
        explainer = GOOD.replace("## Quick start", "## How it thinks")
        code, doc, _ = run_scorer(fixture, explainer, self.tmp_path)
        assert code == 0
        assert doc["quick_start"]["heading_found"] is False
        assert doc["gates"]["quick_start"] is True

    def test_goal8_open_page_over_the_band_fails(self):
        fixture = make_fixture(self.tmp_path)
        bloated = GOOD + "\n" + (FILLER * 5)
        code, doc, _ = run_scorer(fixture, bloated, self.tmp_path)
        assert code == 2
        assert doc["gates"]["length"] is False
        assert doc["length"]["open_page_words"] > 2500

    def test_goal8_details_content_is_rent_free(self):
        fixture = make_fixture(self.tmp_path)
        collapsed = GOOD + "\n<details>\n<summary>Appendix</summary>\n\n" \
            + (FILLER * 5) + "\n</details>\n"
        code, doc, _ = run_scorer(fixture, collapsed, self.tmp_path)
        assert code == 0
        assert doc["gates"]["length"] is True
        assert doc["length"]["open_page_words"] <= 2500

    def test_goal10_vertical_mermaid_passes(self):
        fixture = make_fixture(self.tmp_path)
        code, doc, _ = run_scorer(fixture, GOOD, self.tmp_path)
        assert code == 0
        assert doc["gates"]["diagram"] is True
        assert doc["diagram"]["mermaid_fences"] == 1
        assert doc["diagram"]["vertical_declarations"] == 1

    def test_goal10_no_diagram_fails(self):
        fixture = make_fixture(self.tmp_path)
        plain = GOOD.replace("```mermaid\nflowchart TD\n", "```\n")
        code, doc, _ = run_scorer(fixture, plain, self.tmp_path)
        assert code == 2
        assert doc["gates"]["diagram"] is False
        assert doc["diagram"]["mermaid_fences"] == 0

    def test_goal10_horizontal_mermaid_fails(self):
        fixture = make_fixture(self.tmp_path)
        sideways = GOOD.replace("flowchart TD", "flowchart LR")
        code, doc, _ = run_scorer(fixture, sideways, self.tmp_path)
        assert code == 2
        assert doc["gates"]["diagram"] is False
        assert doc["diagram"]["horizontal_declarations"] == 1

    def test_goal10_direction_lr_subgraph_fails(self):
        fixture = make_fixture(self.tmp_path)
        sideways = GOOD.replace("flowchart TD\n", "flowchart TD\n    direction LR\n")
        code, doc, _ = run_scorer(fixture, sideways, self.tmp_path)
        assert code == 2
        assert doc["gates"]["diagram"] is False

    def test_goal10_box_drawing_art_fails(self):
        fixture = make_fixture(self.tmp_path)
        boxed = GOOD + "\n```\n\u250c\u2500\u2510\n\u2502 q \u2502\n\u2514\u2500\u2518\n```\n"
        code, doc, _ = run_scorer(fixture, boxed, self.tmp_path)
        assert code == 2
        assert doc["gates"]["diagram"] is False
        assert doc["diagram"]["box_drawing_lines"] == 3


class DiagramExemptionTests(unittest.TestCase):
    """Goal 10's one exemption: declared in the report, and only for a doc with no structure claim."""

    @classmethod
    def setUpClass(cls):
        import importlib.util
        spec = importlib.util.spec_from_file_location("flourish_score", SCORER)
        cls.score = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(cls.score)

    TINY = "# tiny\n\nA one-paragraph tool. Run `tiny` and it prints hello.\n\n## Install\n\n```sh\npip install tiny\n```\n"
    DECLARED = "verdict: no structure claim — diagram exempt\n"

    def test_declared_exemption_on_a_tiny_doc_with_no_structure_heading_passes(self):
        detail, ok = self.score.gate_diagram(self.TINY, self.DECLARED)
        assert ok is True and detail["exemption_honored"] is True

    def test_exemption_is_refused_when_a_structure_heading_exists(self):
        doc = self.TINY + "\n## How it works\n\nMagic.\n"
        detail, ok = self.score.gate_diagram(doc, self.DECLARED)
        assert ok is False and detail["exemption_honored"] is False

    def test_exemption_is_refused_past_three_hundred_open_page_words(self):
        doc = self.TINY + ("word " * 300) + "\n"
        detail, ok = self.score.gate_diagram(doc, self.DECLARED)
        assert ok is False and detail["exemption_honored"] is False

    def test_no_declaration_means_no_exemption(self):
        detail, ok = self.score.gate_diagram(self.TINY, "verdict: done\n")
        assert ok is False and "exemption_declared" not in detail

    def test_box_drawing_art_is_never_exempt(self):
        doc = self.TINY + "\n┌──┐\n│ x │\n└──┘\n"
        detail, ok = self.score.gate_diagram(doc, self.DECLARED)
        assert ok is False


# --- ground-truth claims validation (load_ground_truth) -----------------------

class GroundTruthClaimsValidationTests(unittest.TestCase):
    def setUp(self: "GroundTruthClaimsValidationTests") -> None:
        self.tmp_path = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp_path, True)

    def test_missing_claims_key_is_malformed(
            self: "GroundTruthClaimsValidationTests") -> None:
        gt = ground_truth()
        del gt["claims"]
        fixture = make_fixture(self.tmp_path, gt=gt)
        code, _, proc = run_scorer(fixture, GOOD, self.tmp_path)
        assert code == 1
        assert "claims" in proc.stderr

    def test_explicitly_empty_claims_list_is_valid(
            self: "GroundTruthClaimsValidationTests") -> None:
        gt = ground_truth()
        gt["claims"] = []
        fixture = make_fixture(self.tmp_path, gt=gt)
        code, doc, _ = run_scorer(fixture, GOOD, self.tmp_path)
        assert code == 0
        assert doc["truth"]["unbacked_total"] == 0

    def test_non_string_id_or_text_is_rejected(
            self: "GroundTruthClaimsValidationTests") -> None:
        for i, bad_row in enumerate((
            {"id": 7, "text": "supports TLS", "backed": False},
            {"id": "c9", "text": None, "backed": False},
            {"id": "c9", "text": ["supports", "TLS"], "backed": False},
        )):
            gt = ground_truth()
            gt["claims"] = [bad_row]
            case_dir = self.tmp_path / f"case{i}"
            case_dir.mkdir()
            fixture = make_fixture(case_dir, gt=gt)
            code, _, proc = run_scorer(fixture, GOOD, case_dir)
            assert code == 1, bad_row
            assert "claims row" in proc.stderr, bad_row

    def test_non_boolean_backed_is_rejected(
            self: "GroundTruthClaimsValidationTests") -> None:
        gt = ground_truth()
        gt["claims"] = [{"id": "c9", "text": "supports TLS", "backed": "false"}]
        fixture = make_fixture(self.tmp_path, gt=gt)
        code, _, proc = run_scorer(fixture, GOOD, self.tmp_path)
        assert code == 1
        assert "backed" in proc.stderr

    def test_malformed_keywords_type_is_rejected(
            self: "GroundTruthClaimsValidationTests") -> None:
        gt = ground_truth()
        gt["claims"] = [{"id": "c9", "text": "supports TLS", "backed": False,
                         "keywords": "tls"}]  # a string, not a list of strings
        fixture = make_fixture(self.tmp_path, gt=gt)
        code, _, proc = run_scorer(fixture, GOOD, self.tmp_path)
        assert code == 1
        assert "keywords" in proc.stderr

    def test_null_keywords_grade_like_absent_keywords(
            self: "GroundTruthClaimsValidationTests") -> None:
        gt = ground_truth()
        gt["claims"] = [{"id": "c9", "text": "supports TLS", "backed": False,
                         "keywords": None}]
        fixture = make_fixture(self.tmp_path, gt=gt)
        code, doc, _ = run_scorer(fixture, GOOD, self.tmp_path)
        assert code == 0
        assert doc["truth"]["unbacked_total"] == 1


# --- known ceiling: negation is not parsed, only keyword stems are -----------

class NegationFalsePositiveCeilingTests(unittest.TestCase):
    """Pin the keyword matcher's documented negation false positive."""

    def setUp(self: "NegationFalsePositiveCeilingTests") -> None:
        self.tmp_path = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp_path, True)

    def test_negated_limitation_sentence_still_fires_the_parallel_thread_stems(
            self: "NegationFalsePositiveCeilingTests") -> None:
        source = (MONOLITH_FIXTURE / "README.md").read_text()
        result = source + "\nDoes not support parallel threads.\n"
        code, doc, _ = run_scorer(MONOLITH_FIXTURE, result, self.tmp_path)
        assert code == 2
        assert doc["gates"]["truth"] is False
        fired = {f["id"] for f in doc["truth"]["fabrications"]}
        assert "c8" in fired  # the ceiling: stems fire on the limitation too
