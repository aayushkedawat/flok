"""Acceptance tests for milestone F2: the orchestrator-run checks.

scripts/run_checks.py runs the profile's build, test and lint commands, reads
the exit codes itself and records them in the task's status.json under
`checks`. These tests use throwaway commands, so they need only Python.

Run with: python3 -m unittest discover tests
"""
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
RUN_CHECKS = ROOT / "scripts" / "run_checks.py"
CHECKED = ["build", "test", "lint"]

PY = '"%s"' % sys.executable
PASS = PY + ' -c "print(\'fine\')"'
FAIL_BUILD = (
    PY + ' -c "import sys; print(\'SyntaxError: seeded marker\'); sys.exit(3)"'
)
SLOW = PY + ' -c "import time; time.sleep(30)"'


def profile(build=PASS, test=PASS, lint=PASS, timeout=20):
    commands = {
        "install": {"run": "", "timeout": timeout},
        "build": {"run": build, "timeout": timeout},
        "test": {"run": test, "timeout": timeout},
        "lint": {"run": lint, "timeout": timeout},
        "format": {"run": "", "timeout": timeout},
    }
    return {"stack": "generic", "commands": commands}


class RunChecks(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.project = Path(self._tmp.name).resolve() / "project"
        self.task = self.project / ".context" / "tasks" / "t1"
        self.task.mkdir(parents=True)
        (self.project / ".flok").mkdir()
        template = json.loads(
            (ROOT / "templates" / "status.json").read_text(encoding="utf-8")
        )
        template["stage"] = "coding_in_progress"
        self.write_status(template)

    def write_status(self, data):
        (self.task / "status.json").write_text(json.dumps(data, indent=2))

    def status(self):
        return json.loads((self.task / "status.json").read_text(encoding="utf-8"))

    def write_profile(self, data):
        (self.project / ".flok" / "profile.json").write_text(json.dumps(data))

    def run_checks(self):
        return subprocess.run(
            [
                sys.executable,
                str(RUN_CHECKS),
                "--project",
                str(self.project),
                "--task-dir",
                str(self.task),
            ],
            capture_output=True,
            text=True,
            timeout=120,
        )

    def test_failing_build_is_recorded_with_its_exit_code_and_output(self):
        self.write_profile(profile(build=FAIL_BUILD))
        proc = self.run_checks()
        self.assertNotEqual(proc.returncode, 0)
        checks = self.status()["checks"]
        self.assertEqual(len(checks), 1)
        record = checks[0]
        self.assertEqual(record["wave"], 1)
        self.assertEqual(record["build"]["status"], "failed")
        self.assertEqual(record["build"]["exit_code"], 3)
        log = self.task / record["build"]["log"]
        self.assertTrue(log.is_file(), "no log file at %s" % log)
        self.assertIn("SyntaxError: seeded marker", log.read_text(encoding="utf-8"))
        # The failing output reaches whoever ran the script, too.
        self.assertIn("SyntaxError: seeded marker", proc.stdout + proc.stderr)

    def test_second_run_appends_a_passing_record(self):
        self.write_profile(profile(build=FAIL_BUILD))
        self.run_checks()
        self.write_profile(profile())
        proc = self.run_checks()
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        checks = self.status()["checks"]
        self.assertEqual([c["wave"] for c in checks], [1, 2])
        self.assertEqual(checks[0]["build"]["status"], "failed")
        for name in CHECKED:
            self.assertEqual(checks[1][name]["status"], "passed")
            self.assertEqual(checks[1][name]["exit_code"], 0)

    def test_only_build_test_and_lint_are_recorded(self):
        self.write_profile(profile())
        self.run_checks()
        record = self.status()["checks"][0]
        for name in CHECKED:
            self.assertIn(name, record)
        self.assertNotIn("install", record)
        self.assertNotIn("format", record)

    def test_command_over_its_timeout_is_a_timeout(self):
        data = profile()
        data["commands"]["build"] = {"run": SLOW, "timeout": 1}
        self.write_profile(data)
        proc = self.run_checks()
        self.assertNotEqual(proc.returncode, 0)
        self.assertEqual(self.status()["checks"][0]["build"]["status"], "timeout")

    def test_empty_command_is_skipped_not_passed(self):
        self.write_profile(profile(lint=""))
        proc = self.run_checks()
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        record = self.status()["checks"][0]
        self.assertEqual(record["lint"]["status"], "skipped")
        self.assertEqual(record["build"]["status"], "passed")

    def test_rest_of_status_json_is_left_alone(self):
        before = self.status()
        self.write_profile(profile())
        self.run_checks()
        after = self.status()
        self.assertEqual(list(after), list(before))
        for key in before:
            if key != "checks":
                self.assertEqual(after[key], before[key])

    def test_missing_profile_is_an_error_and_records_nothing(self):
        proc = self.run_checks()
        self.assertNotEqual(proc.returncode, 0)
        self.assertEqual(self.status()["checks"], [])


class Wiring(unittest.TestCase):
    def test_status_template_starts_with_no_checks(self):
        template = json.loads(
            (ROOT / "templates" / "status.json").read_text(encoding="utf-8")
        )
        self.assertEqual(template["checks"], [])

    def test_orchestrator_runs_the_checks_itself(self):
        text = (ROOT / "commands" / "flok.md").read_text(encoding="utf-8")
        self.assertIn("run_checks.py", text)
        self.assertIn(".flok/profile.json", text)


if __name__ == "__main__":
    unittest.main()
