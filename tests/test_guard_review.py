"""Tests added after the F2 review: things that used to switch the guard off.

An apostrophe in a `#` comment or a heredoc body, a wrapper such as `timeout`
or `sudo` in front of the command, backticks, and a redirection attached to
the last word. The cases are in tests/fixtures/hook-inputs/cases-review.json
and run in the same temp world as tests/test_guard.py.

Run with: python3 -m unittest discover tests
"""
import json
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import test_guard as base  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
CASES = ROOT / "tests" / "fixtures" / "hook-inputs" / "cases-review.json"


def load_cases():
    return json.loads(CASES.read_text(encoding="utf-8"))["cases"]


class ReviewCases(unittest.TestCase):
    make_world = base.GuardCases.make_world
    run_guard = base.GuardCases.run_guard

    def test_the_three_examples_from_the_review_are_here(self):
        commands = [c["input"]["tool_input"]["command"] for c in load_cases()]
        self.assertIn(
            "git add -A   # stage everything, don't skip\ngit push --force origin feature",
            commands,
        )
        self.assertIn(
            "git commit -F - <<'EOF'\nfix: don't crash\nEOF\ngit push origin main",
            commands,
        )
        self.assertIn("rm -rf build # we don't need it\nrm -rf /tmp/x", commands)

    def test_cases(self):
        for case in load_cases():
            with self.subTest(case=case["name"]):
                proc = self.run_guard(case)
                if case["expect"] == "block":
                    self.assertEqual(
                        proc.returncode, 2,
                        "expected a block (exit 2), got %d; stderr: %s"
                        % (proc.returncode, proc.stderr),
                    )
                    self.assertIn("flok guard", proc.stderr)
                else:
                    self.assertEqual(
                        proc.returncode, 0,
                        "expected the call to be allowed, got exit %d; stderr: %s"
                        % (proc.returncode, proc.stderr),
                    )


class Readme(unittest.TestCase):
    def test_readme_says_an_agent_can_end_the_task_to_turn_the_guard_off(self):
        text = (ROOT / "README.md").read_text(encoding="utf-8")
        section = text.split("### The guard hook", 1)[1].split("\n### ", 1)[0]
        self.assertIn("status.json", section)
        self.assertIn("active-task.txt", section)
        self.assertIn("turn the guard off", section)


if __name__ == "__main__":
    unittest.main()
