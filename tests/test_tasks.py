"""Acceptance tests for milestone F3 (docs/milestones/F3.md): scripts/tasks.py
reads the task table, checks file ownership and dependencies, and works out
the next wave.

Run with: python3 -m unittest discover tests
Needs git on PATH. Standard library only.
"""
import json
import os
import subprocess
import sys
import tempfile
import unicodedata
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
TASKS = ROOT / "scripts" / "tasks.py"
HEAD = "| # | Task | Files | Depends on | Status | Notes |\n|---|---|---|---|---|---|\n"
OLD_HEAD = "| # | Task | Depends on | Status | Notes |\n|---|---|---|---|---|\n"


def row(number, files, depends="—", status="todo", title="Do it"):
    return "| %s | %s | %s | %s | %s | |\n" % (number, title, files, depends, status)


def table(*rows):
    return "# Task breakdown\n\nSome text.\n\n" + HEAD + "".join(rows) + "\nMore text.\n"


class Base(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name).resolve()
        self.repo = self.base / "repo"
        self.repo.mkdir()
        subprocess.run(["git", "init", "-q", "-b", "main", str(self.repo)], check=True)
        self.file = self.repo / "tasks.md"

    def run_tasks(self, text, *extra):
        self.file.write_text(text, encoding="utf-8")
        return subprocess.run(
            [sys.executable, str(TASKS), "--project", str(self.repo),
             "--file", str(self.file)] + list(extra),
            capture_output=True, encoding="utf-8", timeout=60,
        )

    def good(self, text, *extra):
        proc = self.run_tasks(text, *extra)
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        return json.loads(proc.stdout)

    def wave(self, text):
        return [t["task"] for t in self.good(text)["wave"]]

    def profile(self, **keys):
        (self.repo / ".flok").mkdir(exist_ok=True)
        (self.repo / ".flok" / "profile.json").write_text(
            json.dumps(dict({"stack": "generic", "commands": {}}, **keys)))


class Waves(Base):
    def test_independent_tasks_first_then_the_one_that_needs_them(self):
        rows = [("1", "`lib/a.dart`", "—"), ("2", "`lib/b.dart`", "-"), ("3", "`lib/c.dart`", "1, 2")]
        self.assertEqual(self.wave(table(*[row(*r) for r in rows])), [1, 2])
        self.assertEqual(
            self.wave(table(row(*rows[0], status="done"), row(*rows[1]), row(*rows[2]))), [2])
        self.assertEqual(
            self.wave(table(row(*rows[0], status="done"), row(*rows[1], status="done"), row(*rows[2]))), [3])
        self.assertEqual(self.wave(table(*[row(*r, status="done") for r in rows])), [])

    def test_wave_carries_titles_and_files(self):
        out = self.good(table(row(1, "`lib/a b.dart`, `lib/ünï/`", title="Add `a`")))
        self.assertEqual(out["wave"][0]["files"], ["lib/a b.dart", "lib/ünï/"])
        self.assertEqual(out["wave"][0]["title"], "Add `a`")

    def test_at_most_three(self):
        rows = [row(n, "`f%d`" % n) for n in range(1, 6)]
        self.assertEqual(self.wave(table(*rows)), [1, 2, 3])

    def test_max_parallel_lowers_it_but_never_raises_it(self):
        rows = [row(n, "`f%d`" % n) for n in range(1, 6)]
        for value, want in ((1, [1]), (2, [1, 2]), (9, [1, 2, 3])):
            with self.subTest(value=value):
                self.profile(max_parallel=value)
                self.assertEqual(self.wave(table(*rows)), want)

    def test_bad_max_parallel_is_an_error(self):
        for value in (0, "two", True, 1.5):
            with self.subTest(value=value):
                self.profile(max_parallel=value)
                proc = self.run_tasks(table(row(1, "`a`")))
                self.assertNotEqual(proc.returncode, 0)
                self.assertIn("max_parallel", proc.stderr)

    def test_task_behind_a_blocked_one_is_reported_as_waiting(self):
        out = self.good(table(row(1, "`a`", status="blocked"), row(2, "`b`", "1")))
        self.assertEqual(out["wave"], [])
        self.assertEqual([w["task"] for w in out["waiting"]], [2])

    def test_f2_table_without_files_runs_one_at_a_time(self):
        out = self.good("# T\n\n" + OLD_HEAD + "| 1 | A | — | todo | |\n| 2 | B | — | todo | |\n")
        self.assertEqual([t["task"] for t in out["wave"]], [1])
        self.assertIs(out["ownership"], False)

    def test_sibling_names_that_share_a_prefix_do_not_overlap(self):
        self.assertEqual(
            self.wave(table(row(1, "`lib/a/`"), row(2, "`lib/ab.dart`"), row(3, "`lib/a.dart`"))), [1, 2, 3])

    def test_the_templates_table_is_found(self):
        for name in ("02-architecture.md", "03-tasks.md"):
            with self.subTest(template=name):
                text = (ROOT / "templates" / name).read_text(encoding="utf-8")
                self.assertIn("| # | Task | Files | Depends on | Status | Notes |", text)
                self.good(text)


class Against(Base):
    def test_copy_must_match_the_approved_table(self):
        approved = self.repo / "arch.md"
        approved.write_text(table(row(1, "`a`"), row(2, "`b`", "1")), encoding="utf-8")
        self.good(table(row(1, "`a`"), row(2, "`b`", "1")), "--against", str(approved))
        for label, text in {
            "files": table(row(1, "`a`"), row(2, "`c`", "1")),
            "depends": table(row(1, "`a`"), row(2, "`b`")),
            "missing": table(row(1, "`a`")),
        }.items():
            with self.subTest(label):
                proc = self.run_tasks(text, "--against", str(approved))
                self.assertNotEqual(proc.returncode, 0)
                self.assertIn("task 2", proc.stderr.lower())


class BadBreakdowns(Base):
    def refused(self, text, *needles):
        proc = self.run_tasks(text)
        self.assertEqual(proc.returncode, 1, proc.stdout + proc.stderr)
        self.assertNotIn("Traceback", proc.stderr)
        for needle in needles:
            self.assertIn(needle, proc.stderr)
        self.assertEqual(proc.stdout.strip(), "")

    def test_bad_ownership(self):
        nfc = unicodedata.normalize("NFC", "lib/é.dart")
        nfd = unicodedata.normalize("NFD", "lib/é.dart")
        cases = [
            ("same file twice", ["`lib/a.dart`", "`lib/a.dart`"], ["task 1", "task 2", "lib/a.dart"]),
            ("same file twice, other spelling", ["`lib/a.dart`", "`./lib//a.dart`"], ["task 2", "a.dart"]),
            ("folder over another task's file", ["`lib/`", "`lib/a.dart`"], ["task 1", "task 2", "lib/a.dart"]),
            ("folder over another task's folder", ["`lib/x/`", "`lib/`"], ["task 1", "task 2", "lib/x/"]),
            ("a file where another task has a folder", ["`lib/x`", "`lib/x/`"], ["task 1", "task 2", "lib/x"]),
            ("case-only difference", ["`lib/User.dart`", "`lib/user.dart`"], ["task 1", "task 2", "lib/user.dart"]),
            ("Unicode form", ["`%s`" % nfc, "`%s`" % nfd], ["task 1", "task 2"]),
            ("outside the repo", ["`../other/a.dart`", "`b`"], ["task 1", "../other/a.dart"]),
            ("dots inside the path", ["`lib/../../a.dart`", "`b`"], ["task 1", "lib/../../a.dart"]),
            ("absolute path", ["`/etc/hosts`", "`b`"], ["task 1", "/etc/hosts"]),
            (".context", ["`.context/x.md`", "`b`"], ["task 1", ".context/x.md"]),
            (".flok in another case", ["`.Flok/profile.json`", "`b`"], ["task 1", ".Flok/profile.json"]),
            (".git", ["`.git/config`", "`b`"], ["task 1", ".git/config"]),
            ("the whole repo", ["`./`", "`b`"], ["task 1"]),
            ("no files", ["", "`b`"], ["task 1", "no files"]),
            ("no backticks", ["lib/a.dart", "`b`"], ["task 1", "lib/a.dart"]),
            ("a pattern", ["`lib/*.dart`", "`b`"], ["task 1", "lib/*.dart"]),
        ]
        for label, files, needles in cases:
            with self.subTest(label):
                self.refused(table(*[row(n, f) for n, f in enumerate(files, 1)]), *needles)

    def test_bad_dependencies(self):
        self.refused(table(row(1, "`a`", "2"), row(2, "`b`", "1")), "task 1", "task 2", "circular")
        self.refused(table(row(1, "`a`", "1")), "task 1", "circular")
        self.refused(table(row(1, "`a`", "7")), "task 1", "7")
        self.refused(table(row(1, "`a`", "the first")), "task 1", "the first")

    def test_bad_rows(self):
        self.refused(table(row(1, "`a`"), row(1, "`b`")), "task 1", "twice")
        self.refused(table(row(1, "`a`", status="finished")), "task 1", "finished")
        self.refused("# nothing here\n", "table")

    def test_every_problem_is_reported_at_once(self):
        self.refused(table(row(1, "`../x`"), row(2, "", "9")), "../x", "no files", "9")

    def test_symlink_that_leads_out_of_the_repo(self):
        (self.base / "outside").mkdir()
        os.symlink(str(self.base / "outside"), str(self.repo / "link"))
        self.refused(table(row(1, "`link/a.dart`")), "task 1", "link/a.dart")

    def test_two_names_for_one_file_through_a_symlink(self):
        (self.repo / "real").mkdir()
        os.symlink("real", str(self.repo / "alias"))
        self.refused(table(row(1, "`alias/a`"), row(2, "`real/a`")), "task 1", "task 2", "real/a")

    def test_file_that_git_ignores(self):
        (self.repo / ".gitignore").write_text("*.g.dart\n")
        self.refused(table(row(1, "`lib/a.g.dart`")), "task 1", "lib/a.g.dart", "ignore")

    def test_missing_file_is_not_a_traceback(self):
        proc = subprocess.run(
            [sys.executable, str(TASKS), "--project", str(self.repo), "--file", str(self.repo / "nope.md")],
            capture_output=True, text=True, timeout=60)
        self.assertEqual(proc.returncode, 2)
        self.assertNotIn("Traceback", proc.stderr)


if __name__ == "__main__":
    unittest.main()
