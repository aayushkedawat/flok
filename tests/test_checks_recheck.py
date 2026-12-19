"""Tests added after the recheck of the F2 review fixes, for run_checks.py.

A `running` record must not be taken as still running just because its pid is
in use: after a reboot or a killed runner the number can belong to any
process. And a record that lacks its build, test or lint entry is malformed
(exit code 4), never a traceback with exit code 1, which the orchestrator
reads as a failed check.

Run with: python3 -m unittest discover tests
"""
import subprocess
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import test_checks_review as review  # noqa: E402

ENTRY = {"exit_code": None, "command": "x"}


def stale_record(pid):
    return {
        "wave": 1, "state": "running", "pid": pid, "stack": "generic",
        "build": dict(ENTRY, status="passed", exit_code=0),
        "test": dict(ENTRY, status="running"),
        "lint": dict(ENTRY, status="pending"),
    }


class StaleRunningRecord(review.Base):
    """The record's pid is alive, but it is not this wave's runner."""

    def setUp(self):
        review.Base.setUp(self)
        self.other = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])
        self.started.append(self.other)
        self.write_status({"stage": "coding_in_progress", "checks": [stale_record(self.other.pid)]})
        self.write_profile(review.profile())

    def test_wait_reports_it_as_interrupted_not_as_running(self):
        proc = self.run_checks("--wait", "--max-wait", "1")
        self.assertEqual(proc.returncode, 5, proc.stdout + proc.stderr)
        record = self.status()["checks"][0]
        self.assertEqual(record["state"], "interrupted")
        self.assertEqual(record["test"]["status"], "interrupted")
        self.assertEqual(record["lint"]["status"], "not_run")
        self.assertIsNone(self.other.poll(), "the unrelated process was stopped")

    def test_new_run_starts_a_new_wave(self):
        proc = self.run_checks("--max-wait", "20")
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        checks = self.status()["checks"]
        self.assertEqual([c["wave"] for c in checks], [1, 2])
        self.assertEqual([c["state"] for c in checks], ["interrupted", "finished"])
        self.assertIsNone(self.other.poll(), "the unrelated process was stopped")


class LiveRunner(review.Base):
    def test_handed_back_run_is_still_seen_as_running_by_both_calls(self):
        self.write_profile(review.profile(build=review.sleeper(4)))
        self.assertEqual(self.run_checks("--max-wait", "1").returncode, 3)
        proc = self.run_checks("--wait", "--max-wait", "0.5")
        self.assertEqual(proc.returncode, 3, proc.stdout + proc.stderr)
        proc = self.run_checks("--max-wait", "0.5")
        self.assertEqual(proc.returncode, 3, proc.stdout + proc.stderr)
        self.assertEqual(len(self.status()["checks"]), 1)
        self.assertEqual(self.run_checks("--wait").returncode, 0)


class RecordWithoutItsChecks(review.Base):
    def refused(self, checks, *extra):
        self.write_status({"stage": "coding_in_progress", "checks": checks})
        before = (self.task / "status.json").read_text()
        self.write_profile(review.profile())
        proc = self.run_checks(*extra)
        self.assertNotIn("Traceback", proc.stderr)
        self.assertEqual(proc.returncode, 4, proc.stdout + proc.stderr)
        self.assertIn("checks[0]", proc.stderr)
        self.assertEqual((self.task / "status.json").read_text(), before)

    def test_wait_on_a_finished_record_with_no_checks(self):
        self.refused([{"wave": 1, "state": "finished"}], "--wait")

    def test_new_run_after_a_record_with_no_checks(self):
        self.refused([{"wave": 1, "state": "finished"}])

    def test_check_that_is_not_an_object(self):
        self.refused([{
            "wave": 1, "state": "finished",
            "build": "passed",
            "test": dict(ENTRY, status="passed"),
            "lint": dict(ENTRY, status="passed"),
        }], "--wait")

    def test_check_without_a_status(self):
        self.refused([{
            "wave": 1, "state": "finished",
            "build": dict(ENTRY),
            "test": dict(ENTRY, status="passed"),
            "lint": dict(ENTRY, status="passed"),
        }], "--wait")

    def test_failed_check_with_no_log_is_reported_without_a_traceback(self):
        self.write_status({"stage": "coding_in_progress", "checks": [{
            "wave": 1, "state": "finished",
            "build": {"status": "failed"},
            "test": {"status": "not_run"},
            "lint": {"status": "not_run"},
        }]})
        self.write_profile(review.profile())
        proc = self.run_checks("--wait")
        self.assertNotIn("Traceback", proc.stderr)
        self.assertEqual(proc.returncode, 1, proc.stdout + proc.stderr)
        self.assertIn("build FAILED", proc.stdout)


if __name__ == "__main__":
    unittest.main()
