"""Acceptance tests for milestone F2: gate events for flok's approval stops.

hooks/events.py appends to ~/.agentkit/events.jsonl when ~/.agentkit/ exists
and does nothing when it does not. Lines are checked with the shared
contracts checker. HOME is a temp folder in every test.

Run with: python3 -m unittest discover tests
"""
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
EVENTS = ROOT / "hooks" / "events.py"
CHECKER = ROOT / "contracts" / "check_contracts.py"

TASK = "2026-12-19-array-sum"
ARTIFACT = "01-prd.draft.md"
HASH = "9f86d081884c7d659a2feae0c55ad015a3bf4f1b2b0b822cd15d6c15b0f00a08"


class GateEvents(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.home = Path(self._tmp.name).resolve()
        self.state = self.home / ".agentkit"

    def emit(self, *args):
        env = dict(os.environ, HOME=str(self.home))
        proc = subprocess.run(
            [sys.executable, str(EVENTS)] + list(args),
            capture_output=True,
            text=True,
            env=env,
            timeout=30,
        )
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        return proc

    def opened(self):
        return self.emit(
            "opened", "--task", TASK, "--artifact", ARTIFACT, "--hash", HASH
        )

    def decided(self, decision="approved"):
        return self.emit(
            "decided",
            "--task", TASK,
            "--artifact", ARTIFACT,
            "--hash", HASH,
            "--decision", decision,
        )

    def lines(self):
        text = (self.state / "events.jsonl").read_text(encoding="utf-8")
        return [l for l in text.split("\n") if l]

    def check_contract(self):
        proc = subprocess.run(
            [sys.executable, str(CHECKER), "--state", str(self.state)],
            capture_output=True,
            text=True,
            timeout=30,
        )
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.assertIn("events.jsonl", proc.stdout)

    def test_approval_stop_writes_one_valid_line(self):
        self.state.mkdir()
        self.opened()
        lines = self.lines()
        self.assertEqual(len(lines), 1)
        self.check_contract()
        event = json.loads(lines[0])
        self.assertEqual(event["v"], 1)
        self.assertEqual(event["type"], "gate.opened")
        self.assertEqual(event["source"], "flok")
        self.assertEqual(event["system"], "flok")
        self.assertTrue(event["ref"])
        # contracts/README.md: write times with a timezone.
        self.assertRegex(event["ts"], r"T\d{2}:\d{2}(:\d{2}(\.\d+)?)?(Z|[+-]\d{2}:\d{2})$")

    def test_decision_adds_a_second_valid_line_for_the_same_gate(self):
        self.state.mkdir()
        self.opened()
        self.decided("approved")
        lines = self.lines()
        self.assertEqual(len(lines), 2)
        self.check_contract()
        first, second = json.loads(lines[0]), json.loads(lines[1])
        self.assertEqual(second["type"], "gate.decided")
        self.assertEqual(second["ref"], first["ref"])
        self.assertEqual(second["data"]["decision"], "approved")

    def test_changes_requested_is_recorded_as_rejected(self):
        self.state.mkdir()
        self.decided("rejected")
        self.check_contract()
        self.assertEqual(json.loads(self.lines()[0])["data"]["decision"], "rejected")

    def test_existing_lines_are_kept_and_the_file_ends_with_a_newline(self):
        self.state.mkdir()
        earlier = (
            '{"v": 1, "ts": "2026-12-19T08:12:04+05:30", "source": "hook:claude-code", '
            '"type": "session.state", "system": "flok", "ref": "cc-flok-flok-f2", '
            '"data": {"state": "waiting"}}'
        )
        (self.state / "events.jsonl").write_text(earlier + "\n", encoding="utf-8")
        self.opened()
        text = (self.state / "events.jsonl").read_text(encoding="utf-8")
        self.assertTrue(text.endswith("\n"))
        lines = self.lines()
        self.assertEqual(len(lines), 2)
        self.assertEqual(lines[0], earlier)
        self.check_contract()

    def test_lines_stay_under_4_kb_even_for_a_long_task_name(self):
        self.state.mkdir()
        self.emit(
            "opened",
            "--task", "2026-12-19-" + "very-long-task-name-" * 12,
            "--artifact", "02-architecture.draft.md",
            "--hash", HASH,
        )
        line = self.lines()[0]
        self.assertLess(len(line.encode("utf-8")), 4096)
        self.check_contract()
        # gate ids in the contracts are at most 81 characters.
        self.assertLessEqual(len(json.loads(line)["ref"]), 81)

    def test_without_the_agentkit_folder_nothing_is_written(self):
        self.opened()
        self.decided()
        self.assertFalse(self.state.exists())
        # Apple's /usr/bin/python3 creates ~/Library/Caches at start-up, before
        # any of events.py runs. Nothing else may appear.
        left = sorted(p.name for p in self.home.iterdir() if p.name != "Library")
        self.assertEqual(left, [])


class Wiring(unittest.TestCase):
    def test_orchestrator_emits_the_gate_events(self):
        text = (ROOT / "commands" / "flok.md").read_text(encoding="utf-8")
        self.assertIn("hooks/events.py", text)
        self.assertIn("opened", text)
        self.assertIn("decided", text)


if __name__ == "__main__":
    unittest.main()
