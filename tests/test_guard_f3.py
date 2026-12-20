"""Acceptance tests for milestone F3: the guard in and around a coder's
worktree. F2's blocks must hold there, and the snapshots under refs/flok/ can
hold untracked files such as a .env, so they must never be pushed.

Run with: python3 -m unittest discover tests
"""
import json
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import test_guard as base  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
CASES = ROOT / "tests" / "fixtures" / "hook-inputs" / "cases-f3.json"


class WorktreeCases(unittest.TestCase):
    run_guard = base.GuardCases.run_guard

    def make_world(self, setup):
        repo, scratch, outside = base.GuardCases.make_world(self, setup)
        base.git(repo, "worktree", "add", "-q", "--detach", ".flok/worktrees/demo/t1")
        base.git(repo, "update-ref", "refs/flok/demo/base", "HEAD")
        return repo, scratch, outside

    def test_cases(self):
        for case in json.loads(CASES.read_text(encoding="utf-8"))["cases"]:
            with self.subTest(case=case["name"]):
                proc = self.run_guard(case)
                want = 2 if case["expect"] == "block" else 0
                self.assertEqual(proc.returncode, want, proc.stderr)
                if want:
                    self.assertIn("flok guard", proc.stderr)


if __name__ == "__main__":
    unittest.main()
