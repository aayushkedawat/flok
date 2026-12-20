"""Tests for the recheck of F3: scripts/tasks.py on tables made before F3, and
the limits the README states.

Run with: python3 -m unittest discover tests
"""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import test_static_f3 as static  # noqa: E402
import test_tasks as first  # noqa: E402

HEAD, OLD_HEAD, row = first.HEAD, first.OLD_HEAD, first.row


class OldTables(first.Base):
    refused = first.BadBreakdowns.refused

    def test_columns_that_are_not_about_files(self):
        for name in ("Profile", "Profiles", "Defiled", "Pathology"):
            with self.subTest(name):
                self.assertEqual(self.wave(OLD_HEAD.replace("Notes", name) + "| 1 | A | — | todo | |\n"), [1])

    def test_headers_that_are(self):
        for name in ("file", "Filename", "File names", "filepath", "files_touched", "Path(s)", "Files/folders"):
            with self.subTest(name):
                self.refused(HEAD.replace("Files", name) + row(1, "`a`"), "`Files`", name)


class Procedure(static.Case):
    def test_a_repo_or_folder_is_never_deleted(self):
        check = static.read("commands", "flok.md").split("5. **Check", 1)[1].split("6. **Merge", 1)[0]
        self.has(check, "never delete a whole repo or folder", "not theirs", "themselves")


class Readme(static.Case):
    def test_limits_about_other_sessions(self):
        limits = static.read("README.md").split("**Limits.**", 1)[1].split("### The guard hook", 1)[0]
        self.has(limits, "another session's worktree", "tag", "fetch", "stash", "vscode-merge-base")


if __name__ == "__main__":
    unittest.main()
