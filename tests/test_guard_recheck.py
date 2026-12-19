"""Tests added after the recheck of the F2 review fixes: three more ways text
that is not a command could hide the commands after it from the guard.

`<<` inside `$(( ))` or `(( ))` read as a heredoc, a double quote inside a
command substitution that is itself in double quotes, and an escaped
apostrophe in `$'...'`. The cases are in
tests/fixtures/hook-inputs/cases-recheck.json and run in the same temp world
as tests/test_guard.py.

Run with: python3 -m unittest discover tests
"""
import json
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import test_guard as base  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
CASES = ROOT / "tests" / "fixtures" / "hook-inputs" / "cases-recheck.json"


def load_cases():
    return json.loads(CASES.read_text(encoding="utf-8"))["cases"]


class RecheckCases(unittest.TestCase):
    make_world = base.GuardCases.make_world
    run_guard = base.GuardCases.run_guard

    def test_the_three_gaps_from_the_recheck_are_here(self):
        commands = [c["input"]["tool_input"]["command"] for c in load_cases()]
        self.assertIn("echo $((1<<3))\ngit push origin main", commands)
        self.assertIn(
            "git commit -m \"$(cat <<'EOF'\nfix: support 27\" monitors\nEOF\n)\""
            " && git push --force origin feature",
            commands,
        )
        self.assertIn("git commit -m $'fix: don\\'t crash' && git push origin main", commands)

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


if __name__ == "__main__":
    unittest.main()
