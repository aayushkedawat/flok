"""Acceptance tests for milestone F4: the reproduce gate and the lock
(scripts/repro.py).

A stand-in runner (tests/fixtures/repro-reports/standin.py) plays back reports
recorded from real runs of jest, pytest, node --test and flutter test, so the
script's judgement is tested without any of those installed:

  - a test that fails on the current code, on that test, for the bug's reason,
    is a reproduction (exit 0) and is locked from then on;
  - a test that passes is not (exit 1);
  - a test that fails for another reason (the file does not compile, setup or a
    fixture is missing, the test is not there, another test fails, it threw
    something the tester did not name) is not either (exit 4);
  - once locked, `verify` refuses any change to the test (exit 3), requires it
    to pass, and measures the fix against the code as it was when the test
    was locked.

Run with: python3 -m unittest discover tests
Needs git on PATH. Standard library only.
"""
import hashlib
import json
import shlex
import shutil
import subprocess
import sys
import tempfile
import unittest
import xml.etree.ElementTree as ElementTree
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
REPRO = ROOT / "scripts" / "repro.py"
REPORTS = ROOT / "tests" / "fixtures" / "repro-reports"
STANDIN = REPORTS / "standin.py"
GIT = ["git", "-c", "user.name=flok-test", "-c", "user.email=test@example.invalid",
       "-c", "commit.gpgsign=false", "-c", "init.defaultBranch=main"]
TASK = "2026-12-21-total"
JEST_TEST = "src/orders/orders.total.spec.ts"
JEST_NAME = "OrdersService.total counts every item of an order"
SERVICE = "src/orders/orders.service.ts"
SERVICE_TEXT = "export function total(items: number[][]): number {\n  let sum = 0;\n" \
               "  for (let i = 0; i < items.length - 1; i++) sum += items[i][0] * items[i][1];\n" \
               "  return sum;\n}\n"


def git(cwd, *args):
    return subprocess.run(GIT + list(args), cwd=str(cwd), check=True, capture_output=True, text=True).stdout


def sha256(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


class Project(unittest.TestCase):
    """A git project with a seeded service, a task folder and a profile."""

    use_git = True

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name).resolve()
        self.repo = self.tmp / "repo"
        (self.repo / "src" / "orders").mkdir(parents=True)
        (self.repo / SERVICE).write_text(SERVICE_TEXT, encoding="utf-8")
        if self.use_git:
            git(self.repo, "init", "-q")
            git(self.repo, "add", "-A")
            git(self.repo, "commit", "-q", "-m", "base")
        self.task_dir = self.repo / ".context" / "tasks" / TASK
        self.task_dir.mkdir(parents=True)
        (self.task_dir / "status.json").write_text(json.dumps({"stage": "repro_in_progress"}))
        (self.repo / ".flok").mkdir()
        self.profile = {
            "stack": "nestjs",
            "commands": {name: {"run": "true", "timeout": 60}
                         for name in ("install", "build", "test", "lint", "format")},
            "repro": {"run": "", "format": "jest-json", "timeout": 60},
            "fix_max_lines": 80,
        }
        self.runner("jest-reproduced.json", 1)

    # -- helpers

    def save_profile(self):
        (self.repo / ".flok" / "profile.json").write_text(json.dumps(self.profile, indent=2))

    def runner(self, report, code, fmt=None, extra=""):
        """Make the profile's repro command the stand-in, playing back `report`.

        The command itself stays the same from call to call: which report it
        plays and its exit code are read from files in the temp folder, outside
        the project, so that a test can change them after the lock without
        changing the locked command (which verify refuses)."""
        source = report if report == "-" or Path(report).is_absolute() else str(REPORTS / report)
        (self.tmp / "play-report").write_text(source, encoding="utf-8")
        (self.tmp / "play-code").write_text(str(code), encoding="utf-8")
        self.profile["repro"]["run"] = "%s %s \"$(cat %s)\" {report} \"$(cat %s)\"%s" % (
            shlex.quote(sys.executable), shlex.quote(str(STANDIN)), shlex.quote(str(self.tmp / "play-report")),
            shlex.quote(str(self.tmp / "play-code")), extra)
        if fmt:
            self.profile["repro"]["format"] = fmt
        self.save_profile()

    def repro(self, *args):
        proc = subprocess.run(
            [sys.executable, str(REPRO)] + list(args[:1]) + ["--task-dir", ".context/tasks/" + TASK]
            + list(args[1:]),
            cwd=str(self.repo), capture_output=True, text=True, timeout=120)
        return proc

    def write_test(self, path=JEST_TEST, text="it('counts every item', () => expect(1).toBe(2));\n"):
        target = self.repo / path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(text, encoding="utf-8")

    def begin_and_write(self, path=JEST_TEST):
        proc = self.repro("begin")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.write_test(path)

    def run_repro(self, name=JEST_NAME, path=JEST_TEST, expect=None):
        args = ["run", "--test", path, "--name", name]
        if expect is not None:
            args += ["--expect", expect]
        return self.repro(*args)

    def subset(self, report, keep, kind):
        """A copy of a recorded report with only some tests left in it."""
        source = REPORTS / report
        target = self.tmp / ("subset-" + report)
        if kind == "junit":
            tree = ElementTree.parse(str(source))
            for parent in tree.iter():
                for case in [c for c in list(parent) if c.tag == "testcase"]:
                    if case.get("name") not in keep:
                        parent.remove(case)
            tree.write(str(target), encoding="utf-8", xml_declaration=True)
        elif kind == "dart":
            names, lines = {}, []
            for line in source.read_text(encoding="utf-8").splitlines():
                event = json.loads(line)
                if event.get("type") == "testStart":
                    names[event["test"]["id"]] = event["test"]["name"]
                test_id = event.get("testID", event.get("test", {}).get("id"))
                name = names.get(test_id)
                if name is not None and not name.startswith("loading ") and name not in keep:
                    continue
                lines.append(line)
            target.write_text("\n".join(lines) + "\n", encoding="utf-8")
        else:
            data = json.loads(source.read_text(encoding="utf-8"))
            for result in data["testResults"]:
                result["assertionResults"] = [a for a in result["assertionResults"] if a["fullName"] in keep]
            target.write_text(json.dumps(data), encoding="utf-8")
        return str(target)


class Jest(Project):
    def test_a_test_failing_on_an_assertion_is_a_reproduction_and_is_locked(self):
        self.begin_and_write()
        proc = self.run_repro(expect="Expected: 11")
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        result = json.loads(proc.stdout)
        self.assertEqual(result["result"], "reproduced")
        self.assertIn("Expected: 11", result["failure"])
        lock = json.loads((self.task_dir / "repro.json").read_text())
        self.assertEqual(lock["test"], JEST_TEST)
        self.assertEqual(lock["name"], JEST_NAME)
        self.assertEqual(lock["sha256"], sha256(self.repo / JEST_TEST))
        self.assertTrue(list((self.task_dir / "repro").glob("run-1.log")))

    def test_the_expected_text_must_be_in_the_failure(self):
        self.begin_and_write()
        self.assertEqual(self.run_repro(expect="Expected: 11").returncode, 0)

    def test_a_different_expected_text_is_another_reason(self):
        self.begin_and_write()
        proc = self.run_repro(expect="Expected: 12")
        self.assertEqual(proc.returncode, 4, proc.stdout)
        self.assertFalse((self.task_dir / "repro.json").exists())

    def test_a_passing_test_is_no_reproduction(self):
        self.runner("jest-passed.json", 0)
        self.begin_and_write()
        proc = self.run_repro()
        self.assertEqual(proc.returncode, 1, proc.stdout + proc.stderr)
        self.assertEqual(json.loads(proc.stdout)["result"], "passed")
        self.assertFalse((self.task_dir / "repro.json").exists())

    def test_a_file_that_does_not_compile_is_another_reason(self):
        self.runner("jest-compile-error.json", 1)
        self.begin_and_write()
        proc = self.run_repro()
        self.assertEqual(proc.returncode, 4, proc.stdout + proc.stderr)
        result = json.loads(proc.stdout)
        self.assertEqual(result["result"], "other")
        self.assertIn("did not run", result["reason"])
        self.assertIn("TS2304", result["failure"])

    def test_a_missing_fixture_in_setup_is_another_reason(self):
        self.runner("jest-setup-error.json", 1)
        self.begin_and_write()
        self.assertEqual(self.run_repro().returncode, 4)

    def test_a_thrown_error_the_tester_did_not_name_is_another_reason(self):
        self.runner("jest-exception.json", 1)
        self.begin_and_write()
        proc = self.run_repro()
        self.assertEqual(proc.returncode, 4)
        self.assertIn("--expect", json.loads(proc.stdout)["reason"])

    def test_a_thrown_error_the_tester_named_is_a_reproduction(self):
        self.runner("jest-exception.json", 1)
        self.begin_and_write()
        self.assertEqual(self.run_repro(expect="Cannot read properties of undefined").returncode, 0)

    def test_a_test_that_is_not_there_is_another_reason(self):
        self.begin_and_write()
        proc = self.run_repro(name="OrdersService.total does something else")
        self.assertEqual(proc.returncode, 4)
        self.assertIn("counts every item of an order", json.loads(proc.stdout)["reason"])

    def test_another_failing_test_in_the_file_is_another_reason(self):
        report = json.loads((REPORTS / "jest-reproduced.json").read_text())
        for case in report["testResults"][0]["assertionResults"]:
            case["status"] = "failed"
            case["failureDetails"] = [{"matcherResult": {"pass": False}}]
            case["failureMessages"] = case["failureMessages"] or ["Error: expect(received).toBe(expected)"]
        path = self.tmp / "both-fail.json"
        path.write_text(json.dumps(report))
        self.runner(str(path), 1)
        self.begin_and_write()
        proc = self.run_repro()
        self.assertEqual(proc.returncode, 4)
        self.assertIn("totals an empty order as zero", json.loads(proc.stdout)["reason"])

    def test_no_report_is_another_reason(self):
        self.runner("-", 1)
        self.begin_and_write()
        self.assertEqual(self.run_repro().returncode, 4)

    def test_a_runner_over_its_time_is_another_reason(self):
        self.profile["repro"]["timeout"] = 1
        self.runner("jest-reproduced.json", 1, extra=" --sleep 10")
        self.begin_and_write()
        proc = self.run_repro()
        self.assertEqual(proc.returncode, 4)
        self.assertIn("timed out", json.loads(proc.stdout)["reason"])


class OtherRunners(Project):
    def test_pytest_assertion_is_a_reproduction(self):
        report = self.subset("pytest.xml", {"test_counts_every_item", "test_empty"}, "junit")
        self.runner(report, 1, fmt="junit-xml")
        self.begin_and_write("tests/test_total.py")
        proc = self.run_repro(name="test_counts_every_item", path="tests/test_total.py", expect="assert 8 == 11")
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)

    def test_pytest_another_test_erroring_is_another_reason(self):
        self.runner("pytest.xml", 1, fmt="junit-xml")
        self.begin_and_write("tests/test_total.py")
        self.assertEqual(self.run_repro(name="test_counts_every_item", path="tests/test_total.py").returncode, 4)

    def test_pytest_fixture_error_is_another_reason(self):
        report = self.subset("pytest.xml", {"test_with_fixture"}, "junit")
        self.runner(report, 1, fmt="junit-xml")
        self.begin_and_write("tests/test_total.py")
        self.assertEqual(self.run_repro(name="test_with_fixture", path="tests/test_total.py").returncode, 4)

    def test_pytest_collection_error_is_another_reason(self):
        self.runner("pytest-collect-error.xml", 2, fmt="junit-xml")
        self.begin_and_write("tests/test_broken.py")
        self.assertEqual(self.run_repro(name="test_x", path="tests/test_broken.py").returncode, 4)

    def test_node_assertion_is_a_reproduction(self):
        report = self.subset("node.xml", {"counts every item", "empty is zero"}, "junit")
        self.runner(report, 1, fmt="junit-xml")
        self.begin_and_write("total.test.js")
        self.assertEqual(self.run_repro(name="counts every item", path="total.test.js", expect="8 !== 11").returncode, 0)

    def test_node_file_that_does_not_load_is_another_reason(self):
        self.runner("node-syntax-error.xml", 1, fmt="junit-xml")
        self.begin_and_write("broken.test.js")
        self.assertEqual(self.run_repro(name="counts every item", path="broken.test.js").returncode, 4)

    def test_flutter_expect_failure_is_a_reproduction(self):
        report = self.subset("flutter.json", {"total counts every item", "total empty is zero"}, "dart")
        self.runner(report, 1, fmt="dart-json")
        self.begin_and_write("test/total_test.dart")
        self.assertEqual(self.run_repro(name="total counts every item", path="test/total_test.dart",
                                        expect="Expected: <11>").returncode, 0)

    def test_flutter_file_that_does_not_compile_is_another_reason(self):
        self.runner("flutter-compile-error.json", 1, fmt="dart-json")
        self.begin_and_write("test/broken_test.dart")
        self.assertEqual(self.run_repro(name="x", path="test/broken_test.dart").returncode, 4)


class Process(Project):
    def test_run_needs_begin_first(self):
        self.write_test()
        self.assertEqual(self.run_repro().returncode, 2)

    def test_begin_twice_keeps_the_first(self):
        self.assertEqual(self.repro("begin").returncode, 0)
        first = (self.task_dir / "repro" / "begin.json").read_text()
        (self.repo / "src" / "extra.ts").write_text("export const x = 1;\n")
        self.assertEqual(self.repro("begin").returncode, 0)
        self.assertEqual((self.task_dir / "repro" / "begin.json").read_text(), first)

    def test_a_tester_that_changed_the_code_too_is_another_reason(self):
        self.begin_and_write()
        (self.repo / SERVICE).write_text(SERVICE_TEXT.replace("- 1", "- 2"), encoding="utf-8")
        proc = self.run_repro()
        self.assertEqual(proc.returncode, 4)
        self.assertIn(SERVICE, json.loads(proc.stdout)["reason"])

    def test_run_once_locked_is_refused(self):
        self.begin_and_write()
        self.assertEqual(self.run_repro(expect="Expected: 11").returncode, 0)
        self.assertEqual(self.run_repro(expect="Expected: 11").returncode, 2)

    def test_a_stack_with_no_repro_command_cannot_run(self):
        self.profile["stack"] = "generic"
        del self.profile["repro"]
        self.save_profile()
        self.begin_and_write()
        proc = self.run_repro()
        self.assertEqual(proc.returncode, 2)
        self.assertIn("repro", proc.stderr)

    def test_an_older_profile_falls_back_to_the_plugin_profile(self):
        del self.profile["repro"]
        self.save_profile()
        proc = self.repro("status")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        plugin = json.loads((ROOT / "profiles" / "nestjs.json").read_text())
        self.assertEqual(json.loads(proc.stdout)["command"], plugin["repro"]["run"])

    def test_status_reports_the_lock(self):
        self.begin_and_write()
        self.run_repro(expect="Expected: 11")
        status = json.loads(self.repro("status").stdout)
        self.assertTrue(status["begun"])
        self.assertEqual(status["locked"]["test"], JEST_TEST)

    def test_unlock_removes_the_lock(self):
        self.begin_and_write()
        self.run_repro(expect="Expected: 11")
        proc = self.repro("unlock")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertFalse((self.task_dir / "repro.json").exists())
        self.assertEqual(self.run_repro(expect="Expected: 11").returncode, 0)


class Verify(Project):
    def setUp(self):
        Project.setUp(self)
        self.begin_and_write()
        self.assertEqual(self.run_repro(expect="Expected: 11").returncode, 0)

    def fix(self):
        (self.repo / SERVICE).write_text(SERVICE_TEXT.replace("items.length - 1", "items.length"),
                                         encoding="utf-8")

    def test_a_fix_that_makes_the_test_pass(self):
        self.fix()
        self.runner("jest-passed.json", 0)
        proc = self.repro("verify")
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        result = json.loads(proc.stdout)
        self.assertEqual(result["result"], "passed")
        self.assertEqual(result["files"], [SERVICE])
        self.assertEqual(result["changed_lines"], 2)
        self.assertEqual(result["limit"], 80)
        self.assertFalse(result["oversize"])

    def test_a_fix_over_the_limit_is_flagged(self):
        self.profile["fix_max_lines"] = 1
        self.fix()
        self.runner("jest-passed.json", 0)
        proc = self.repro("verify")
        self.assertEqual(proc.returncode, 0)
        self.assertTrue(json.loads(proc.stdout)["oversize"])

    def test_a_test_that_still_fails(self):
        proc = self.repro("verify")
        self.assertEqual(proc.returncode, 1)
        self.assertEqual(json.loads(proc.stdout)["result"], "failing")

    def test_an_edited_test_is_refused_however_it_was_edited(self):
        self.fix()
        with open(self.repo / JEST_TEST, "a", encoding="utf-8") as handle:
            handle.write("// loosened\n")
        self.runner("jest-passed.json", 0)
        proc = self.repro("verify")
        self.assertEqual(proc.returncode, 3)
        self.assertIn(JEST_TEST, proc.stdout + proc.stderr)

    def test_a_deleted_test_is_refused(self):
        (self.repo / JEST_TEST).unlink()
        self.runner("jest-passed.json", 0)
        self.assertEqual(self.repro("verify").returncode, 3)

    def test_verify_without_a_lock_cannot_run(self):
        self.repro("unlock")
        self.assertEqual(self.repro("verify").returncode, 2)


class WithoutGit(Project):
    use_git = False

    def test_reproduction_works_and_the_size_is_unknown(self):
        self.begin_and_write()
        self.assertEqual(self.run_repro(expect="Expected: 11").returncode, 0)
        (self.repo / SERVICE).write_text(SERVICE_TEXT.replace("items.length - 1", "items.length"))
        self.runner("jest-passed.json", 0)
        proc = self.repro("verify")
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.assertIsNone(json.loads(proc.stdout)["changed_lines"])


if __name__ == "__main__":
    unittest.main()
