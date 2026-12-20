"""Tests for the findings of the F3 review: scripts/tasks.py never drops a task
or turns the ownership check off in silence.

Run with: python3 -m unittest discover tests
"""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import test_tasks as first  # noqa: E402

HEAD, OLD_HEAD, row, table = first.HEAD, first.OLD_HEAD, first.row, first.table


class NothingInSilence(first.Base):
    refused = first.BadBreakdowns.refused

    def test_rows_cut_off_from_the_table(self):
        one, two = row(1, "`a`"), row(2, "`b`")
        for label, text in {
            "blank line": HEAD + one + "\n" + two,
            "comment": HEAD + one + "<!-- later -->\n" + two,
            "no leading pipe": HEAD + one + two[2:],
            "further down": HEAD + one + "\nSome text.\n\n" + two,
            "blank line after the header": HEAD + "\n" + one + two,
            "second task table": HEAD + one + "\n" + HEAD + two,
        }.items():
            with self.subTest(label):
                self.refused(text, "line ", "one table")
        self.refused(OLD_HEAD + "| 1 | A | — | todo | |\n\n| 2 | B | — | todo | |\n", "line ")

    def test_other_tables_in_the_file_are_fine(self):
        other = "\n## Risks\n\n| # | Risk |\n|---|---|\n| 1 | None |\n| 2 | Some |\n"
        code = "\n```\n| 1 | not a row |\n3 | nor this |\n```\n"
        self.assertEqual(self.wave(HEAD + row(1, "`a`") + other + code), [1])

    def test_header_close_to_files(self):
        for name in ("File", "Files touched", "Files (owned)", "**Files**", "File paths", "Paths", "Fiels",
                     "Owned files", "Flies"):
            with self.subTest(name):
                self.refused(HEAD.replace("Files", name) + row(1, "`a`") + row(2, "`a`"), "`Files`", name)
        self.refused(HEAD.replace("Notes", "Files") + row(1, "`a`"), "Files", "twice")

    def test_folder_without_its_slash(self):
        (self.repo / "lib").mkdir()
        self.refused(table(row(1, "`lib`"), row(2, "`b`")), "task 1", "folder", "`lib/`")
        # A task may turn a folder into a file: it then owns both.
        self.assertEqual(self.wave(table(row(1, "`lib`, `lib/`"), row(2, "`b`"))), [1, 2])

    def test_file_with_a_slash(self):
        (self.repo / "a.txt").write_text("x")
        self.refused(table(row(1, "`a.txt/`")), "task 1", "file", "`a.txt`")

    def test_row_with_more_cells_than_the_header(self):
        self.refused(table("| 1 | int | null | `a` | — | todo | |\n"), "task 1", "\\|")


if __name__ == "__main__":
    unittest.main()
