"""Tests added after the F2 review: check runs that are cut short or cannot start.

A run that is killed must not leave the previous wave's record as the last
word. So run_checks.py records the wave as `running` before the first command
starts, stops the command it started when it is told to stop, hands long runs
back to the caller before the Bash tool's limit, and refuses a status.json it
cannot number.

Exit codes of scripts/run_checks.py:
  0 passed   1 a check failed or timed out   2 could not run, nothing recorded
  3 still running, call again with --wait    4 status.json's checks are malformed
  5 the run was interrupted

Run with: python3 -m unittest discover tests
"""
import json
import os
import signal
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
RUN_CHECKS = ROOT / "scripts" / "run_checks.py"
DETECT = ROOT / "scripts" / "detect_profile.py"

PY = '"%s"' % sys.executable
PASS = PY + ' -c "print(\'fine\')"'


def sleeper(seconds, pid_file=None):
    code = "import os, time; "
    if pid_file:
        code += "open(r'%s', 'w').write(str(os.getpid())); " % pid_file
    code += "time.sleep(%s)" % seconds
    return '%s -c "%s"' % (PY, code)


def profile(build=PASS, test=PASS, lint=PASS, timeout=60):
    return {
        "stack": "generic",
        "commands": {
            "install": {"run": "", "timeout": timeout},
            "build": {"run": build, "timeout": timeout},
            "test": {"run": test, "timeout": timeout},
            "lint": {"run": lint, "timeout": timeout},
            "format": {"run": "", "timeout": timeout},
        },
    }


def alive(pid):
    try:
        os.kill(pid, 0)
    except OSError:
        return False
    return True


class Base(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.project = Path(self._tmp.name).resolve() / "project"
        self.task = self.project / ".context" / "tasks" / "t1"
        self.task.mkdir(parents=True)
        (self.project / ".flok").mkdir()
        self.write_status({"stage": "coding_in_progress", "checks": []})
        self.started = []
        self.addCleanup(self.stop_everything)

    def stop_everything(self):
        for proc in self.started:
            if proc.poll() is None:
                proc.kill()
                proc.wait()
        # Stop a worker that outlived its caller, if a test left one behind.
        try:
            for record in self.status().get("checks", []):
                pid = record.get("pid") if isinstance(record, dict) else None
                if isinstance(pid, int) and record.get("state") == "running" and alive(pid):
                    os.kill(pid, signal.SIGTERM)
        except (OSError, ValueError):
            pass

    def write_status(self, data):
        (self.task / "status.json").write_text(json.dumps(data, indent=2))

    def status(self):
        return json.loads((self.task / "status.json").read_text(encoding="utf-8"))

    def write_profile(self, data):
        (self.project / ".flok" / "profile.json").write_text(json.dumps(data))

    def command(self, *extra):
        return [
            sys.executable, str(RUN_CHECKS),
            "--project", str(self.project),
            "--task-dir", str(self.task),
        ] + list(extra)

    def run_checks(self, *extra):
        return subprocess.run(self.command(*extra), capture_output=True, text=True, timeout=120)

    def start_checks(self, *extra):
        proc = subprocess.Popen(
            self.command(*extra), stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True
        )
        self.started.append(proc)
        return proc

    def wait_for(self, what, test, seconds=20):
        deadline = time.monotonic() + seconds
        while time.monotonic() < deadline:
            try:
                value = test()
            except (OSError, ValueError, KeyError, IndexError):
                value = None
            if value:
                return value
            time.sleep(0.05)
        self.fail("timed out waiting for " + what)

    def running_record(self):
        checks = self.status()["checks"]
        return checks[-1] if checks and checks[-1].get("state") == "running" else None


class InProgressRecord(Base):
    def test_wave_is_recorded_as_running_before_the_first_command_ends(self):
        self.write_profile(profile(build=sleeper(3)))
        proc = self.start_checks()
        record = self.wait_for("a running record", self.running_record)
        self.assertEqual(record["wave"], 1)
        self.assertNotIn(record["build"]["status"], ("passed", "failed"))
        self.assertNotEqual(record["test"]["status"], "passed")
        out, err = proc.communicate(timeout=60)
        self.assertEqual(proc.returncode, 0, out + err)
        record = self.status()["checks"][-1]
        self.assertEqual(record["state"], "finished")
        self.assertEqual(record["build"]["status"], "passed")
        self.assertEqual(len(self.status()["checks"]), 1)

    def test_finished_runs_say_so_and_print_their_wave(self):
        self.write_profile(profile())
        proc = self.run_checks()
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.assertEqual(self.status()["checks"][0]["state"], "finished")
        self.assertIn("wave 1", proc.stdout)

    def test_killed_run_does_not_leave_the_previous_wave_as_the_last_record(self):
        self.write_profile(profile())
        self.assertEqual(self.run_checks().returncode, 0)
        pid_file = self.project / "build.pid"
        self.write_profile(profile(build=sleeper(60, pid_file)))
        proc = self.start_checks()
        self.wait_for("the build to start", pid_file.is_file)
        proc.send_signal(signal.SIGTERM)
        proc.communicate(timeout=30)
        last = self.status()["checks"][-1]
        self.assertEqual(last["wave"], 2)
        self.assertNotEqual(last["state"], "finished")
        self.assertNotEqual(last["build"]["status"], "passed")


class Interrupted(Base):
    def test_sigterm_stops_the_command_it_started_and_exits_5(self):
        pid_file = self.project / "build.pid"
        self.write_profile(profile(build=sleeper(60, pid_file)))
        proc = self.start_checks()
        self.wait_for("the build to start", lambda: pid_file.read_text().strip())
        child = int(pid_file.read_text())
        self.assertTrue(alive(child))
        proc.send_signal(signal.SIGTERM)
        out, err = proc.communicate(timeout=30)
        self.assertEqual(proc.returncode, 5, out + err)
        self.wait_for("the build command to be stopped", lambda: not alive(child), seconds=10)
        record = self.status()["checks"][-1]
        self.assertEqual(record["state"], "interrupted")
        self.assertEqual(record["build"]["status"], "interrupted")
        self.assertEqual(record["test"]["status"], "not_run")

    def test_wait_on_an_interrupted_wave_is_not_a_pass(self):
        self.write_status({"checks": [{
            "wave": 1, "state": "interrupted", "stack": "generic",
            "build": {"status": "interrupted", "exit_code": None, "command": "x"},
            "test": {"status": "not_run", "exit_code": None, "command": "x"},
            "lint": {"status": "not_run", "exit_code": None, "command": "x"},
        }]})
        self.write_profile(profile())
        proc = self.run_checks("--wait")
        self.assertEqual(proc.returncode, 5, proc.stdout + proc.stderr)

    def test_running_record_whose_runner_is_gone_becomes_interrupted(self):
        gone = subprocess.Popen([sys.executable, "-c", "pass"])
        gone.wait()
        self.write_status({"checks": [{
            "wave": 1, "state": "running", "pid": gone.pid, "stack": "generic",
            "build": {"status": "running", "exit_code": None, "command": "x"},
            "test": {"status": "pending", "exit_code": None, "command": "x"},
            "lint": {"status": "pending", "exit_code": None, "command": "x"},
        }]})
        self.write_profile(profile())
        proc = self.run_checks("--wait")
        self.assertEqual(proc.returncode, 5, proc.stdout + proc.stderr)
        self.assertEqual(self.status()["checks"][0]["state"], "interrupted")
        # A new run starts a new wave and leaves the dead one marked.
        proc = self.run_checks()
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        checks = self.status()["checks"]
        self.assertEqual([c["wave"] for c in checks], [1, 2])
        self.assertEqual([c["state"] for c in checks], ["interrupted", "finished"])


class LongRuns(Base):
    def test_long_run_hands_back_with_exit_3_and_wait_collects_the_result(self):
        self.write_profile(profile(build=sleeper(4)))
        proc = self.run_checks("--max-wait", "1")
        self.assertEqual(proc.returncode, 3, proc.stdout + proc.stderr)
        self.assertIn("--wait", proc.stdout)
        self.assertIn("wave 1", proc.stdout)
        self.assertEqual(self.status()["checks"][-1]["state"], "running")
        proc = self.run_checks("--wait")
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        record = self.status()["checks"][-1]
        self.assertEqual(record["state"], "finished")
        for name in ("build", "test", "lint"):
            self.assertEqual(record[name]["status"], "passed")
        self.assertEqual(len(self.status()["checks"]), 1)

    def test_wait_reports_a_failure_found_after_the_first_call_returned(self):
        fail = PY + ' -c "import sys, time; time.sleep(3); print(\'late marker\'); sys.exit(7)"'
        self.write_profile(profile(build=fail))
        self.assertEqual(self.run_checks("--max-wait", "1").returncode, 3)
        proc = self.run_checks("--wait")
        self.assertEqual(proc.returncode, 1, proc.stdout + proc.stderr)
        self.assertIn("late marker", proc.stdout)
        self.assertEqual(self.status()["checks"][-1]["build"]["exit_code"], 7)

    def test_second_start_while_a_wave_is_running_does_not_start_another(self):
        self.write_profile(profile(build=sleeper(4)))
        self.assertEqual(self.run_checks("--max-wait", "1").returncode, 3)
        proc = self.run_checks("--max-wait", "1")
        self.assertEqual(proc.returncode, 3, proc.stdout + proc.stderr)
        self.assertEqual(len(self.status()["checks"]), 1)
        self.assertEqual(self.run_checks("--wait").returncode, 0)

    def test_default_wait_is_under_the_bash_tool_limit(self):
        proc = subprocess.run(
            [sys.executable, str(RUN_CHECKS), "--help"], capture_output=True, text=True
        )
        self.assertIn("--max-wait", proc.stdout)
        text = RUN_CHECKS.read_text(encoding="utf-8")
        self.assertIn("MAX_WAIT = 540", text)

    def test_wait_with_nothing_recorded_is_an_error(self):
        self.write_profile(profile())
        self.assertEqual(self.run_checks("--wait").returncode, 2)


class MalformedStatus(Base):
    def check_refused(self, checks):
        self.write_status({"stage": "coding_in_progress", "checks": checks})
        before = (self.task / "status.json").read_text()
        self.write_profile(profile())
        proc = self.run_checks()
        self.assertEqual(proc.returncode, 4, proc.stdout + proc.stderr)
        self.assertNotIn("Traceback", proc.stderr)
        self.assertIn("checks", proc.stderr)
        self.assertEqual((self.task / "status.json").read_text(), before)

    def test_wave_that_is_not_a_number(self):
        self.check_refused([{"wave": "1"}])

    def test_record_that_is_not_an_object(self):
        self.check_refused(["wave 1 passed"])

    def test_checks_that_is_not_a_list(self):
        self.check_refused({"wave": 1})

    def test_record_without_a_wave(self):
        self.check_refused([{"build": {"status": "passed"}}])


class NodeWithoutScripts(Base):
    def detected(self):
        proc = subprocess.run(
            [sys.executable, str(DETECT), str(self.project)],
            capture_output=True, text=True, check=True,
        )
        return json.loads(proc.stdout)

    def test_node_project_with_no_build_or_lint_script_records_skipped(self):
        (self.project / "package.json").write_text(
            json.dumps({"name": "x", "version": "0.0.1", "scripts": {"test": "node --test"}})
        )
        data = self.detected()
        self.assertEqual(data["stack"], "node")
        data["commands"]["test"] = {"run": PASS, "timeout": 60}  # no npm needed here
        self.write_profile(data)
        proc = self.run_checks()
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        record = self.status()["checks"][0]
        self.assertEqual(record["build"]["status"], "skipped")
        self.assertEqual(record["lint"]["status"], "skipped")
        self.assertEqual(record["test"]["status"], "passed")
        self.assertIn("package.json", record["build"]["reason"])
        self.assertIn("not a pass", proc.stdout)

    def test_check_tied_to_a_script_runs_when_the_script_is_there(self):
        (self.project / "package.json").write_text(
            json.dumps({"name": "x", "scripts": {"build": "true"}})
        )
        data = profile()
        data["commands"]["build"]["only_if_package_script"] = "build"
        data["commands"]["lint"]["only_if_package_script"] = "lint"
        self.write_profile(data)
        proc = self.run_checks()
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        record = self.status()["checks"][0]
        self.assertEqual(record["build"]["status"], "passed")
        self.assertEqual(record["lint"]["status"], "skipped")

    def test_node_profile_ties_optional_scripts_to_package_json(self):
        node = json.loads((ROOT / "profiles" / "node.json").read_text(encoding="utf-8"))
        for name in ("build", "lint", "format"):
            self.assertEqual(node["commands"][name].get("only_if_package_script"), name)


class Wiring(unittest.TestCase):
    def test_orchestrator_accepts_only_a_finished_record_for_this_wave(self):
        text = (ROOT / "commands" / "flok.md").read_text(encoding="utf-8")
        section = text.split("## 7.", 1)[1]
        self.assertIn("--wait", section)
        self.assertIn("`finished`", section)
        self.assertIn("`running`", section)
        self.assertIn("`interrupted`", section)
        for code in ("code 3", "code 4", "code 5"):
            self.assertIn(code, section)


if __name__ == "__main__":
    unittest.main()
