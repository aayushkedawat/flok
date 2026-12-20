"""Static acceptance tests for milestone F3 (docs/milestones/F3.md): the
templates, agents, command and docs carry the ownership and wave rules.

Run with: python3 -m unittest discover tests
Standard library only.
"""
import json
import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
TABLE = "| # | Task | Files | Depends on | Status | Notes |"


def read(*parts):
    return ROOT.joinpath(*parts).read_text(encoding="utf-8")


class Case(unittest.TestCase):
    def has(self, text, *needles):
        missing = [n for n in needles if n.lower() not in text.lower()]
        self.assertEqual(missing, [])


class Templates(Case):
    def test_architecture_has_contracts_between_tasks_and_the_table(self):
        text = read("templates", "02-architecture.md")
        self.has(text, "## Contracts between tasks", "## API contracts", TABLE)

    def test_tasks_table_has_files(self):
        self.has(read("templates", "03-tasks.md"), TABLE)

    def test_status_json_keeps_the_f2_keys(self):
        self.assertEqual(list(json.loads(read("templates", "status.json"))), [
            "task", "title", "created", "stage", "pending_approval", "coder_progress",
            "last_review", "retry_count", "retry_limit", "checks", "history"])


class Agents(Case):
    def test_architect(self):
        self.has(read("agents", "flok-architect.md"), "Contracts between tasks", "Files",
                 "exactly one task", "lock file", "fewer, larger tasks", "letter case", ".context/")

    def test_coder(self):
        text = read("agents", "flok-coder.md")
        self.has(text, "NEEDS_CHANGE <path>: <reason>", "absolute path", "git -C",
                 "git stash", "03-tasks.md", "format only")


class Command(Case):
    def setUp(self):
        self.text = read("commands", "flok.md")

    def test_breakdown_is_checked_before_approval_and_the_copy_after(self):
        row = next(l for l in self.text.splitlines() if l.startswith("| `prd_approved`"))
        self.assertIn("tasks.py", row)
        self.has(self.text, "--against")

    def test_wave_runs_in_order(self):
        section = self.text.split("## 8.", 1)[1]
        places = [section.index("worktrees.py\" " + c) for c in ("start", "check", "merge", "clean")]
        self.assertEqual(places, sorted(places))
        self.assertGreater(section.index("run_checks", places[-1]), places[-1])

    def test_dispatches_in_one_message_and_waits_for_every_coder(self):
        section = self.text.split("## 8.", 1)[1]
        self.has(section, "in one message", "every coder", "failed", "stopped", "background")

    def test_needs_change_resume_and_mine(self):
        section = self.text.split("## 8.", 1)[1]
        self.has(section, "NEEDS_CHANGE", "--without", "--discard", "--mine", "worktrees.py\" status",
                 "absolute path", "max_parallel")

    def test_every_script_it_runs_exists(self):
        for name in set(re.findall(r"scripts/([a-z_]+\.py)", self.text)):
            self.assertTrue((ROOT / "scripts" / name).is_file(), name)


class Scripts(Case):
    def test_standard_library_only(self):
        allowed = {"argparse", "contextlib", "fcntl", "hashlib", "json", "os", "re", "shlex", "shutil",
                   "signal", "subprocess", "sys", "tempfile", "time", "unicodedata", "pathlib", "tasks"}
        for name in ("tasks.py", "worktrees.py"):
            found = set(re.findall(r"^\s*(?:import|from)\s+([a-z_]+)", read("scripts", name), re.M))
            self.assertEqual(found - allowed, set(), name)


class Docs(Case):
    def test_readme(self):
        text = read("README.md")
        self.has(text, "### File ownership and waves", "max_parallel", "NEEDS_CHANGE", ".flok/worktrees")
        section = text.split("### File ownership and waves", 1)[1].split("\n### ", 1)[0]
        self.has(section, "refs/flok/", ".env", "untracked", "push", "deleted", "git gc")

    def test_progress_file_has_the_f3_entry(self):
        self.assertIn("\n## F3", read("docs", "implementation-progress.md"))


if __name__ == "__main__":
    unittest.main()
