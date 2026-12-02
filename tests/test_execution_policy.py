import ast
from pathlib import Path
import unittest

from evergreen.execution_policy import classify_command


ROOT = Path(__file__).resolve().parents[1]
POLICY = ROOT / "evergreen" / "execution_policy.py"
CONTRACT = (
    "Run only a repository-declared test command with a bounded timeout.",
    "Use a disposable scratch location and remove it only through the host's safe cleanup mechanism.",
    "Do not add, print, or forward secrets; declare any existing secret dependency before execution.",
    "Disable network access when the host can do so safely; otherwise declare the network requirement before execution.",
    "Refuse privileged, destructive, cleanup, deployment, upload, push, publication, and portal-mutation commands.",
    "If the command, isolation, timeout, dependencies, or test setup cannot be trusted, report inconclusive, never drift.",
    "Classifier output is advisory: allowed still requires the runtime safeguards above.",
)
# Prove-by-test's second condition: a failing scratch test blames the doc only when a
# doc-only implementation passes it. Checked verbatim on every surface that runs the rule.
OUTCOME = (
    "A failing scratch test proves drift only when an implementation written from the doc alone, without reading the code, passes the identical test in the same scratch boundary.",
    "If that doc-only implementation also fails, the test is suspect and proves nothing: the claim falls back to certified by reading or `unverified`, never dropped; if it cannot be written or run safely, the claim is `behavior-asserted — verify manually`.",
)


class ExecutionPolicyTests(unittest.TestCase):
    def test_safe_execution_contract_is_identical_across_agent_surfaces(self):
        surfaces = (
            ROOT / "skills" / "evergreen" / "SKILL.md",
            ROOT / "skills" / "evergreen" / "DIGEST.md",
            ROOT / "commands" / "winnow.md",
        )
        for sentence in CONTRACT:
            for surface in surfaces:
                with self.subTest(sentence=sentence, surface=surface.name):
                    self.assertIn(sentence, surface.read_text())

    def test_prove_by_test_outcome_rule_is_identical_across_agent_surfaces(self):
        """CASCADE's second condition: a failed scratch test blames the doc only when a
        doc-only implementation passes the same test; otherwise the test is suspect."""
        surfaces = (
            ROOT / "skills" / "evergreen" / "SKILL.md",
            ROOT / "skills" / "evergreen" / "DIGEST.md",
            ROOT / "commands" / "winnow.md",
        )
        for sentence in OUTCOME:
            for surface in surfaces:
                with self.subTest(sentence=sentence[:40], surface=surface.name):
                    self.assertIn(sentence, surface.read_text())
        readme = (ROOT / "README.md").read_text()
        row = next(line for line in readme.splitlines()
                   if line.startswith("| `/evergreen:winnow"))
        self.assertIn("doc alone", row)

    def test_agents_md_routes_codex_to_the_digest_instead_of_copying_the_contract(self):
        """AGENTS.md is Codex's every-response surface and a router since 2026-09-05: it names
        DIGEST.md as the binding text and carries no second copy, which would be drift."""
        agents = (ROOT / "AGENTS.md").read_text()
        self.assertIn("skills/evergreen/DIGEST.md", agents)
        self.assertIn("safe prove by test", agents.lower())
        for sentence in CONTRACT + OUTCOME:
            self.assertNotIn(sentence, agents)

    def test_no_module_level_private_helper_is_unreferenced(self):
        tree = ast.parse(POLICY.read_text())
        defined = {
            node.name for node in tree.body
            if isinstance(node, ast.FunctionDef) and node.name.startswith("_")
        }
        referenced = {node.id for node in ast.walk(tree) if isinstance(node, ast.Name)}
        self.assertEqual(sorted(defined - referenced), [])


class ClassifyCommandTests(unittest.TestCase):
    """The classifier is a documented public helper with no in-repo caller."""

    def assertClassifies(self, cases):
        for argv, expected in cases:
            with self.subTest(argv=argv):
                self.assertEqual(classify_command(argv), expected)

    def test_recognized_test_drivers_are_allowed(self):
        self.assertClassifies((
            (["pytest", "-q"], "allowed"),
            (["python3", "-m", "pytest"], "allowed"),
            (["python", "-m", "unittest"], "allowed"),
            (["npm", "test"], "allowed"),
            (["npm", "run", "test:unit"], "allowed"),
            (["cargo", "test"], "allowed"),
            (["bundle", "exec", "rspec"], "allowed"),
            (["timeout", "60", "pytest"], "allowed"),
        ))

    def test_privileged_destructive_and_operation_commands_are_refused(self):
        self.assertClassifies((
            (["sudo", "pytest"], "refused"),
            (["rm", "-rf", "build"], "refused"),
            (["git", "push"], "refused"),
            (["git", "clean", "-fd"], "refused"),
            (["npm", "publish"], "refused"),
            (["twine", "upload", "dist"], "refused"),
            (["kubectl", "apply", "-f", "svc.yaml"], "refused"),
            (["fastlane", "beta"], "refused"),
            (["xcrun", "altool", "--upload-app"], "refused"),
            (["./scripts/deploy.sh", "--all"], "refused"),
            (["pytest", "--testflight-lane"], "refused"),
        ))

    def test_shell_syntax_is_refused_without_interpretation(self):
        self.assertClassifies((
            (["pytest; rm -rf /"], "refused"),
            (["pytest", "&&", "npm", "publish"], "refused"),
            (["pytest", "-k", "a|b"], "refused"),
            (["pytest", "$(id)"], "refused"),
            (["pytest", "> out.txt"], "refused"),
            (["pytest", "a\nb"], "refused"),
        ))

    def test_untrusted_shapes_are_inconclusive_never_allowed(self):
        self.assertClassifies((
            ([], "inconclusive"),
            ("pytest", "inconclusive"),
            (["pytest", ""], "inconclusive"),
            (["pytest"] * 129, "inconclusive"),
            (["./run-tests"], "inconclusive"),
            (["docker", "run", "pytest"], "inconclusive"),
            (["env", "pytest"], "inconclusive"),
            (["pytest", "--network"], "inconclusive"),
            (["pytest", "--token=abc123"], "inconclusive"),
            (["pytest", "https://example.test/suite"], "inconclusive"),
            (["timeout", "5000", "pytest"], "inconclusive"),
            (["timeout", "0", "pytest"], "inconclusive"),
            (["timeout", "60"], "inconclusive"),
            (["timeout", "sixty", "pytest"], "inconclusive"),
        ))

    def test_source_paths_named_after_operations_stay_allowed(self):
        """Component screening must not refuse a test file called `deploy`."""
        self.assertClassifies((
            (["pytest", "tests/test_deploy.py"], "allowed"),
            (["pytest", "tests/test_release.py::test_upload"], "allowed"),
            (["pytest", "docs/publish.md"], "allowed"),
        ))

    def test_r_test_commands_are_conservatively_classified(self):
        self.assertClassifies((
            (["Rscript", "tests/testthat.R"], "allowed"),
            (["Rscript", "test-model.R"], "allowed"),
            (["Rscript", "-e", "testthat::test_local()"], "allowed"),
            (["Rscript", "-e", "testthat::test_dir('tests/testthat')"], "allowed"),
            (["Rscript", "-e", "devtools::test()"], "allowed"),
            (["Rscript", "-e", "tinytest::test_all()"], "allowed"),
            (["Rscript", "analysis.R"], "inconclusive"),
            (["Rscript", "scripts/deploy.R"], "inconclusive"),
            (["Rscript", "-e", "system('id')"], "inconclusive"),
            (["Rscript", "-e", "testthat::test_local(); rm -rf /"], "refused"),
            (["Rscript", "--deploy", "test-model.R"], "refused"),
        ))


if __name__ == "__main__":
    unittest.main()
