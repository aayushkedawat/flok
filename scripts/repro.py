#!/usr/bin/env python3
"""The reproduce gate of `/flok fix`, and the lock on the reproduction test.
Standard library only.

Usage (run by the /flok orchestrator from the project folder, never by a
specialist; the guard refuses it from a subagent):
  python3 repro.py begin  --task-dir .context/tasks/<task>
  python3 repro.py run    --task-dir ... --test <path> --name "<test name>" [--expect "<text>"]
  python3 repro.py verify --task-dir ...
  python3 repro.py status --task-dir ...
  python3 repro.py unlock --task-dir ...

begin   Before the Tester is dispatched: notes the code as it is (a snapshot
        of the working tree, made without touching the index), so that `run`
        can tell whether the Tester changed anything besides its test. Only the
        first `begin` of a task counts.
run     Runs the profile's `repro` command on the one test file and reads the
        report the runner writes (jest JSON, JUnit XML from pytest or
        node --test, or flutter's JSON). The test is a reproduction only if
        the file ran, the named test failed, no other test in the file failed,
        and it failed on an assertion; a thrown error counts only if the
        Tester named its text with --expect, and then the failure must contain
        that text. On a reproduction the test is locked: repro.json records
        its path, name and sha256, and the code as it is now, which is what a
        fix is measured against.
verify  After the fix: refuses if the locked test changed in any way, runs it
        again and requires it to pass, then counts the lines the fix changed
        (the test left out) against `fix_max_lines` from the profile.
status  What is begun and locked, and the command that will run.
unlock  Removes the lock. Only on the developer's word.

The `repro` entry of .flok/profile.json:
  {"run": "npm test -- --ci --json --outputFile={report} --runTestsByPath {file}",
   "format": "jest-json", "timeout": 300}
{file} is the test's path from the project folder and {report} where the
runner writes its report, both quoted for the shell. A profile written before
F4 has no `repro` entry: the plugin's profile for the same stack is used.

Exit codes:
  0  run: reproduced and locked. verify: the test passes, unchanged. Others: done.
  1  run: the test passed, so the bug is not reproduced. verify: it still fails.
  2  cannot run: no begin, already locked, no lock, no repro command, no such
     test file, something unreadable. Nothing was locked.
  3  verify: the locked test was changed or deleted.
  4  run: the test failed for another reason: the file did not compile or
     load, setup or a fixture failed, the test is not there, another test in
     the file failed, it threw an error the Tester did not name, the failure
     does not contain the --expect text, the runner timed out or wrote no
     report, or the Tester changed other files too. Nothing was locked.
"""
import argparse
import datetime
import hashlib
import json
import os
import re
import shlex
import signal
import subprocess
import sys
import xml.etree.ElementTree as ElementTree
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import worktrees  # noqa: E402

PLUGIN = Path(__file__).resolve().parent.parent
REPRODUCED, PASSED, CANNOT, CHANGED, OTHER = 0, 1, 2, 3, 4
FAILING = 1
DEFAULT_LIMIT = 80
MAX_TIMEOUT = 540  # the Bash tool stops a call after 600 seconds
ANSI = re.compile(r"\x1b\[[0-9;]*[A-Za-z]")


class Stop(Exception):
    def __init__(self, code, message):
        Exception.__init__(self, message)
        self.code = code


# ---------------------------------------------------------------- the files

class Task:
    def __init__(self, project, task_dir):
        self.project = project
        self.dir = task_dir
        self.folder = task_dir / "repro"
        self.begin_file = self.folder / "begin.json"
        self.lock_file = task_dir / "repro.json"
        self.top, self.prefix = None, ""
        try:
            self.top = Path(worktrees.line(project, "rev-parse", "--show-toplevel"))
            self.prefix = worktrees.line(project, "rev-parse", "--show-prefix")
        except worktrees.GitError:
            pass
        place = hashlib.sha256(os.fsencode(self.prefix)).hexdigest()[:8]
        self.refs = "refs/flok/repro/%s-%s/" % (task_dir.name, place)

    def read(self, path):
        try:
            return json.loads(path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            return None
        except (OSError, ValueError) as error:
            raise Stop(CANNOT, "%s cannot be read: %s" % (path, error))

    def write(self, path, data):
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_name(path.name + ".tmp")
        tmp.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
        os.replace(str(tmp), str(path))

    def snapshot(self, name):
        """The tree of the working tree as it is now (no .context/, no .flok/),
        held under refs/flok/repro/ so git keeps it. None without git."""
        if self.top is None:
            return None
        tree = worktrees.snapshot(self.top, [self.prefix + ".context", self.prefix + ".flok"],
                                  others=worktrees.others_below(self.top))
        commit = worktrees.line(self.top, "commit-tree", tree, "-m", "flok snapshot: do not push")
        worktrees.git(self.top, "update-ref", self.refs + name, commit)
        return tree

    def changed(self, old, new):
        """Paths from the project folder that differ between two trees."""
        found = []
        for path in worktrees.changes(self.top, old, new):
            if self.prefix and not path.startswith(self.prefix):
                continue
            found.append(path[len(self.prefix):])
        return sorted(found)

    def numstat(self, old, new, leave_out):
        lines, files = 0, []
        out = os.fsdecode(worktrees.git(self.top, "-c", "core.quotePath=false", "diff-tree", "-r", "--numstat",
                                        "--no-renames", old, new))
        for row in out.splitlines():
            added, deleted, path = row.split("\t", 2)
            if self.prefix:
                if not path.startswith(self.prefix):
                    continue
                path = path[len(self.prefix):]
            if path == leave_out:
                continue
            files.append(path)
            lines += (int(added) if added.isdigit() else 0) + (int(deleted) if deleted.isdigit() else 0)
        return lines, sorted(files)

    def next_run(self):
        self.folder.mkdir(parents=True, exist_ok=True)
        numbers = [int(m.group(1)) for m in (re.match(r"^run-(\d+)\.log$", p.name) for p in self.folder.iterdir()) if m]
        return 1 + max(numbers or [0])


# -------------------------------------------------------------- the profile

def profile_of(project):
    try:
        profile = json.loads((project / ".flok" / "profile.json").read_text(encoding="utf-8"))
    except FileNotFoundError:
        raise Stop(CANNOT, "no profile at %s. Run /flok-init (or the profile step of /flok) first."
                   % (project / ".flok" / "profile.json"))
    except (OSError, ValueError) as error:
        raise Stop(CANNOT, "the profile cannot be read: %s" % error)
    if not isinstance(profile, dict):
        raise Stop(CANNOT, "the profile is not a JSON object")
    plugin = {}
    stack = str(profile.get("stack", ""))
    if re.match(r"^[a-z0-9_-]+$", stack):
        try:
            plugin = json.loads((PLUGIN / "profiles" / (stack + ".json")).read_text(encoding="utf-8"))
        except (OSError, ValueError):
            plugin = {}
    return profile, plugin


def repro_config(project):
    profile, plugin = profile_of(project)
    config = profile.get("repro") or plugin.get("repro")
    if not isinstance(config, dict) or not str(config.get("run", "")).strip():
        raise Stop(CANNOT, "no repro command for the stack %r. Add a `repro` entry to .flok/profile.json: "
                   "{\"run\": \"<test command for one file, with {file} and {report}>\", \"format\": "
                   "\"jest-json|junit-xml|dart-json\", \"timeout\": 300}" % profile.get("stack"))
    if config.get("format") not in ("jest-json", "junit-xml", "dart-json"):
        raise Stop(CANNOT, "the repro format %r is not one flok reads (jest-json, junit-xml, dart-json)"
                   % config.get("format"))
    limit = profile.get("fix_max_lines", plugin.get("fix_max_lines", DEFAULT_LIMIT))
    if not isinstance(limit, int) or isinstance(limit, bool) or limit <= 0:
        limit = DEFAULT_LIMIT
    return config, limit


# ------------------------------------------------------------ running a test

def run_command(task, config, test):
    """Run the repro command. Returns (run number, report path, exit code or
    None if it timed out, log path)."""
    n = task.next_run()
    report = task.folder / ("run-%d.report" % n)
    log = task.folder / ("run-%d.log" % n)
    command = config["run"].replace("{report}", shlex.quote(str(report))).replace("{file}", shlex.quote(test))
    timeout = config.get("timeout")
    if not isinstance(timeout, (int, float)) or isinstance(timeout, bool) or timeout <= 0:
        timeout = 300
    timeout = min(timeout, MAX_TIMEOUT)
    with open(str(log), "w", encoding="utf-8") as out:
        out.write("$ %s\n" % command)
        out.flush()
        proc = subprocess.Popen(command, shell=True, cwd=str(task.project), stdout=out, stderr=subprocess.STDOUT,
                                stdin=subprocess.DEVNULL, start_new_session=True)
        try:
            code = proc.wait(timeout=timeout)
        except subprocess.TimeoutExpired:
            os.killpg(proc.pid, signal.SIGKILL)
            proc.wait()
            code = None
        out.write("\n[exit code %s]\n" % ("timed out after %ss" % timeout if code is None else code))
    return n, report, code, log, command, timeout


class Case:
    def __init__(self, name, full, status, kind="", message="", names=()):
        self.name = name          # the test's own title
        self.full = full          # with its describe blocks or class
        self.status = status      # passed, failed, error, skipped
        self.kind = kind          # assertion, exception, setup
        self.message = message
        self.names = set(names) | {name, full}


def clean(text):
    return ANSI.sub("", text or "").strip()


def short(text):
    """The failure without the test runner's own stack frames, at most 30 lines."""
    lines = [l for l in text.splitlines() if not re.search(r"/node_modules/|node:internal|\(<anonymous>\)|"
                                                           r"processTicksAndRejections|package:(test_api|stack_trace)/", l)]
    return "\n".join(lines[:30])


def read_jest(path, project, test):
    data = json.loads(path.read_text(encoding="utf-8"))
    wanted = os.path.realpath(str(project / test))
    results = [r for r in data.get("testResults", []) if os.path.realpath(str(r.get("name", ""))) == wanted]
    if not results:
        results = [r for r in data.get("testResults", []) if str(r.get("name", "")).endswith("/" + test)]
    if not results:
        return "the report has no result for %s" % test, []
    result = results[0]
    if result.get("testExecError") or (result.get("status") == "failed" and not result.get("assertionResults")):
        error = result.get("testExecError")
        return clean(result.get("message") or (error or {}).get("message") or "test suite failed to run"), []
    cases = []
    for a in result.get("assertionResults", []):
        status = {"passed": "passed", "failed": "failed"}.get(a.get("status"), "skipped")
        details = [d for d in a.get("failureDetails") or [] if isinstance(d, dict)]
        kind = "assertion" if any("matcherResult" in d for d in details) else "exception"
        cases.append(Case(a.get("title", ""), a.get("fullName", ""), status, kind if status == "failed" else "",
                          clean("\n".join(a.get("failureMessages") or []))))
    return None, cases


def read_junit(path, project, test):
    root = ElementTree.parse(str(path)).getroot()
    cases, load = [], None
    base = os.path.basename(test)
    for case in root.iter("testcase"):
        name, cls = case.get("name", ""), case.get("classname", "")
        failure, error = case.find("failure"), case.find("error")
        skipped = case.find("skipped")
        problem = failure if failure is not None else error
        message = ""
        if problem is not None:
            message = clean((problem.get("message") or "") + "\n" + (problem.text or ""))
        if problem is not None and (cls == "" or problem.get("message") == "collection failure" or name == base):
            load = message or "the test file did not load"
            continue
        if failure is not None:
            kind = "assertion" if re.search(r"AssertionError|ERR_ASSERTION", message) else "exception"
            status = "failed"
        elif error is not None:
            kind, status = "setup", "error"
        elif skipped is not None:
            kind, status = "", "skipped"
        else:
            kind, status = "", "passed"
        full = "%s.%s" % (cls, name) if cls else name
        cases.append(Case(name, full, status, kind, message,
                          names={"%s::%s" % (cls, name), "%s::%s" % (test, name)}))
    return load, cases


def read_dart(path, project, test):
    names, hidden, errors, cases, load = {}, set(), {}, [], None
    for line in path.read_text(encoding="utf-8").splitlines():
        try:
            event = json.loads(line)
        except ValueError:
            continue
        kind = event.get("type")
        if kind == "testStart":
            names[event["test"]["id"]] = event["test"]["name"]
        elif kind == "error":
            errors.setdefault(event.get("testID"), []).append(
                (bool(event.get("isFailure")), clean(event.get("error", ""))))
        elif kind == "testDone":
            test_id = event.get("testID")
            name = names.get(test_id, "")
            result = event.get("result")
            said = "\n".join(text for _, text in errors.get(test_id, []))
            if name.startswith("loading "):
                if result != "success":
                    load = said or "the test file did not load"
                continue
            if event.get("hidden"):
                if result != "success":  # setUpAll, tearDownAll
                    cases.append(Case(name, name, "error", "setup", said))
                continue
            if event.get("skipped"):
                cases.append(Case(name, name, "skipped"))
            elif result == "success":
                cases.append(Case(name, name, "passed"))
            elif result == "failure":
                cases.append(Case(name, name, "failed", "assertion", said))
            else:
                cases.append(Case(name, name, "failed", "exception", said))
    return load, cases


READERS = {"jest-json": read_jest, "junit-xml": read_junit, "dart-json": read_dart}


def judge(config, report, code, timeout, project, test, name, expect):
    """(outcome, reason, failure text, the named case or None)."""
    if code is None:
        return OTHER, "the test run timed out after %s s" % timeout, "", None
    if not report.is_file() or report.stat().st_size == 0:
        return OTHER, "the runner wrote no report (exit code %s): see the log" % code, "", None
    try:
        load, cases = READERS[config["format"]](report, project, test)
    except (OSError, ValueError, KeyError, ElementTree.ParseError) as error:
        return OTHER, "the report cannot be read as %s: %s" % (config["format"], error), "", None
    if load is not None:
        return OTHER, "the test file did not run (it did not compile or load)", load, None
    named = [c for c in cases if name in c.names]
    if not named:
        found = "; ".join(sorted(c.full for c in cases)) or "none"
        return OTHER, "no test named %r in %s. Tests found: %s" % (name, test, found), "", None
    if len(named) > 1:
        return OTHER, "more than one test is named %r: name it so that only one matches" % name, "", None
    case = named[0]
    if case.status == "passed":
        return PASSED, "the test passed on the current code, so it does not show the bug", "", case
    if case.status == "skipped":
        return OTHER, "the test was skipped", "", case
    others = [c for c in cases if c is not case and c.status in ("failed", "error")]
    if others:
        return OTHER, "another test in the file failed too (%s): a reproduction fails on its one test only" % (
            "; ".join(c.full for c in others)), others[0].message, case
    if case.kind == "setup":
        return OTHER, "the test failed in its setup, not in the test itself", case.message, case
    if expect:
        if expect not in case.message:
            return OTHER, "the test failed, but its failure does not contain the expected text %r" % expect, \
                case.message, case
        return REPRODUCED, "reproduced", case.message, case
    if case.kind != "assertion":
        first = case.message.splitlines()[0] if case.message else "an error"
        return OTHER, ("the test threw an error (%s) instead of failing an assertion. If that error is the bug, "
                       "run again with --expect and text from it" % first), case.message, case
    return REPRODUCED, "reproduced", case.message, case


# -------------------------------------------------------------- the commands

def project_path(project, test):
    target = (project / test).resolve()
    try:
        relative = target.relative_to(project)
    except ValueError:
        raise Stop(CANNOT, "the test %s is outside the project" % test)
    if not target.is_file():
        raise Stop(CANNOT, "the test file %s does not exist" % test)
    return str(relative).replace(os.sep, "/")


def sha256(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def now():
    return datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def begin(task, args):
    existing = task.read(task.begin_file)
    if existing:
        return {"result": "begun", "already": True, "at": existing.get("at")}, 0
    tree = task.snapshot("begin")
    data = {"at": now(), "tree": tree, "git": tree is not None}
    task.write(task.begin_file, data)
    return {"result": "begun", "already": False, "at": data["at"], "git": data["git"]}, 0


def run(task, args):
    if task.read(task.lock_file):
        raise Stop(CANNOT, "a test is locked already (%s). Use verify, or unlock it on the developer's word."
                   % task.lock_file)
    started = task.read(task.begin_file)
    if not started:
        raise Stop(CANNOT, "run `repro.py begin` before the Tester is dispatched, then run this again")
    config, _ = repro_config(task.project)
    test = project_path(task.project, args.test)
    if started.get("tree") and task.top is not None:
        now_tree = worktrees.snapshot(task.top, [task.prefix + ".context", task.prefix + ".flok"],
                                      others=worktrees.others_below(task.top))
        extra = [p for p in task.changed(started["tree"], now_tree) if p != test]
        if extra:
            return {"result": "other", "reason": "the Tester changed other files besides its test, so the test "
                    "does not run on the current code: %s" % ", ".join(extra), "test": test, "name": args.name,
                    "failure": ""}, OTHER
    n, report, code, log, command, timeout = run_command(task, config, test)
    outcome, reason, failure, case = judge(config, report, code, timeout, task.project, test, args.name, args.expect)
    result = {"result": {REPRODUCED: "reproduced", PASSED: "passed"}.get(outcome, "other"), "reason": reason,
              "test": test, "name": args.name, "failure": short(failure), "run": n,
              "log": str(log), "report": str(report)}
    if outcome == REPRODUCED:
        lock = {"test": test, "name": args.name, "full_name": case.full, "expect": args.expect,
                "sha256": sha256(task.project / test), "base_tree": task.snapshot("base"), "run": n,
                "command": command, "locked_at": now()}
        task.write(task.lock_file, lock)
        result["locked"] = str(task.lock_file)
    return result, outcome


def verify(task, args):
    lock = task.read(task.lock_file)
    if not lock:
        raise Stop(CANNOT, "no test is locked (%s): there is nothing to verify" % task.lock_file)
    test = lock["test"]
    path = task.project / test
    if not path.is_file() or sha256(path) != lock["sha256"]:
        return {"result": "changed", "reason": "the locked test %s was %s since it was locked. It must pass "
                "unchanged: put it back as it was locked" % (test, "deleted" if not path.is_file() else "changed"),
                "test": test}, CHANGED
    config, limit = repro_config(task.project)
    n, report, code, log, command, timeout = run_command(task, config, test)
    outcome, reason, failure, case = judge(config, report, code, timeout, task.project, test, lock["name"], None)
    failing = []
    if outcome == PASSED:
        failing = [c.full for c in READERS[config["format"]](report, task.project, test)[1]
                   if c.status in ("failed", "error")]
    passed = outcome == PASSED and not failing
    if passed:
        reason = "the locked test passes, unchanged"
    elif failing:
        reason = "the locked test passes, but another test in its file fails: %s" % "; ".join(failing)
    elif outcome == REPRODUCED:
        reason = "the locked test still fails"
    lines = files = None
    if lock.get("base_tree") and task.top is not None:
        now_tree = worktrees.snapshot(task.top, [task.prefix + ".context", task.prefix + ".flok"],
                                      others=worktrees.others_below(task.top))
        lines, files = task.numstat(lock["base_tree"], now_tree, test)
    result = {"result": "passed" if passed else "failing", "test": test, "name": lock["name"],
              "reason": reason,
              "failure": short(failure), "run": n, "log": str(log),
              "changed_lines": lines, "files": files, "limit": limit,
              "oversize": lines is not None and lines > limit}
    return result, 0 if passed else FAILING


def status(task, args):
    try:
        config, limit = repro_config(task.project)
        command, fmt = config["run"], config["format"]
    except Stop as error:
        command, fmt, limit = None, None, None
        problem = str(error)
    else:
        problem = None
    lock = task.read(task.lock_file)
    result = {"begun": bool(task.read(task.begin_file)), "locked": lock, "command": command, "format": fmt,
              "fix_max_lines": limit,
              "runs": task.next_run() - 1 if task.folder.is_dir() else 0}
    if problem:
        result["problem"] = problem
    if lock:
        path = task.project / lock["test"]
        result["test_unchanged"] = path.is_file() and sha256(path) == lock["sha256"]
    return result, 0


def unlock(task, args):
    lock = task.read(task.lock_file)
    if not lock:
        return {"result": "unlocked", "already": True}, 0
    n = 1 + len(list(task.folder.glob("unlocked-*.json")))
    task.write(task.folder / ("unlocked-%d.json" % n), dict(lock, unlocked_at=now()))
    task.lock_file.unlink()
    if task.top is not None:
        worktrees.maybe(task.top, "update-ref", "-d", task.refs + "base")
    return {"result": "unlocked", "test": lock["test"], "kept_as": str(task.folder / ("unlocked-%d.json" % n))}, 0


COMMANDS = {"begin": begin, "run": run, "verify": verify, "status": status, "unlock": unlock}


def main(argv):
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    sub = parser.add_subparsers(dest="command", required=True)
    for name in COMMANDS:
        command = sub.add_parser(name)
        command.add_argument("--project", default=".", help="project folder (default: current folder)")
        command.add_argument("--task-dir", required=True, help="the task folder")
        if name == "run":
            command.add_argument("--test", required=True, help="the test file, from the project folder")
            command.add_argument("--name", required=True, help="the test's name, as the runner reports it")
            command.add_argument("--expect", help="text the failure must contain")
    args = parser.parse_args(argv)
    project = Path(args.project).resolve()
    task_dir = Path(args.task_dir)
    if not task_dir.is_absolute():
        task_dir = project / task_dir
    try:
        if not task_dir.is_dir():
            raise Stop(CANNOT, "no task folder at %s" % task_dir)
        result, code = COMMANDS[args.command](Task(project, task_dir), args)
    except Stop as error:
        print("flok repro: %s" % error, file=sys.stderr)
        return error.code
    except worktrees.GitError as error:
        print("flok repro: %s" % error, file=sys.stderr)
        return CANNOT
    except OSError as error:
        print("flok repro: could not read or write: %s" % error, file=sys.stderr)
        return CANNOT
    print(json.dumps(result, indent=2))
    labels = {("run", 0): "reproduced, and the test is locked", ("run", 1): "not reproduced: the test passed",
              ("run", 4): "not reproduced: it failed for another reason", ("verify", 0): "the locked test passes",
              ("verify", 1): "the locked test still fails", ("verify", 3): "the locked test was changed"}
    if (args.command, code) in labels:
        print("flok repro %s: %s" % (args.command, labels[(args.command, code)]), file=sys.stderr)
    return code


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
