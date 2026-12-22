import sys
from types import SimpleNamespace
import unittest
from unittest import mock

from eval.bench import mine


class MineTests(unittest.TestCase):
    def test_only_a_trailing_git_suffix_is_removed(self):
        for url, expected in (
            ("https://github.com/acme/widgets.git", ["acme", "widgets"]),
            ("https://github.com/acme/widgets.git/", ["acme", "widgets"]),
            ("https://github.com/acme/widgets", ["acme", "widgets"]),
            ("https://github.com/acme/widgets.github.io", ["acme", "widgets.github.io"]),
            ("https://github.com/acme/widgets.github.io.git", ["acme", "widgets.github.io"]),
            ("https://gitlab.com/team.gitops/adder", ["team.gitops", "adder"]),
        ):
            with self.subTest(url=url):
                self.assertEqual(mine.owner_and_project(url), expected)

    def test_mined_rows_carry_the_parsed_owner_and_project(self):
        changed = SimpleNamespace(
            filename="add.go", new_path="pkg/add.go", source_code_before="", source_code="",
        )
        commit = SimpleNamespace(hash="c" * 40, modified_files=[changed])
        pydriller = SimpleNamespace(Repository=lambda url, **_options: SimpleNamespace(
            traverse_commits=lambda: [commit],
        ))
        change = ("Add", "// Old.", "func Add() { old() }", "// New.", "func Add() { new() }")
        with mock.patch.dict(sys.modules, {"pydriller": pydriller}), \
                mock.patch.object(mine, "coupled_changes", return_value=[change]):
            rows = mine.mine_repo("https://gitlab.com/team.gitops/widgets.github.io", "go", 10)
        self.assertEqual([(row["owner"], row["project"]) for row in rows],
                         [("team.gitops", "widgets.github.io")])


if __name__ == "__main__":
    unittest.main()
