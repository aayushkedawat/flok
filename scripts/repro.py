#!/usr/bin/env python3
"""The reproduce gate of `/flok fix`, and the lock on the reproduction test.
Standard library only.

Usage (run by the /flok orchestrator from the project folder, never by a
specialist; the guard refuses it from a subagent):
  python3 repro.py begin  --task-dir .context/tasks/<task>
  python3 repro.py run    --task-dir ... --test <path> --name "<test name>" --expect "<text>"
  python3 repro.py verify --task-dir ... [--anchor <the anchor run printed>]
  python3 repro.py status --task-dir ...
  python3 repro.py unlock --task-dir ...

begin   Before the Tester is dispatched: notes the code as it is (a snapshot
        of the working tree, made without touching the index) and the repro
        command, so that `run` can tell whether the Tester changed anything
        besides its test, the profile included. Only the first `begin` of a
        task counts.
run     Runs the repro command noted at begin on the one test file, twice, and
        reads the report the runner writes (jest JSON, JUnit XML from pytest or
        node --test, or flutter's JSON). The test is a reproduction only if,
        in both runs, the file ran, the named test failed, no other test in
        the file failed, and the failure contains the --expect text (which is
        required); a thrown error counts as well as an assertion, since the
        Tester named its text. On a reproduction the test is locked:
        repro.json records its path, name, sha256 and the command, and so does
        the message of a snapshot commit under refs/flok/repro/ whose tree
        holds the code and the test as they are now, which is what a fix is
        measured against. It prints an `anchor`: a sha256 over the test's
        sha256, its name, the --expect text and the command. The orchestrator
        notes it where specialists cannot write and gives it to verify.
verify  After the fix: refuses (exit 3) if the test differs from the one in the
        snapshot commit, if repro.json differs from the commit's record, if
        the anchor given differs, or if the profile's repro command is no
        longer the locked one. Then runs the test twice with the locked command
        and requires it to pass both times, counts the lines the fix changed
        (the test left out) against `fix_max_lines` from the profile, and
        lists the changed files that configure the test runner
        (`runner_config`): known config and setup files, and the files
        the test scripts of package.json or the setup, config, transform,
        environment, reporter and resolver keys of a jest/vitest/vite
        config name (not start, build, lint, coverage or entry paths). Any of them changed is
        exit 5, unless --accept-runner-config gives the developer's reason,
        which is written into the run's log and the result.
        The anchor is a sha256 over all of repro.json (base_tree, runs and
        the time included); verify recomputes it and compares it with the
        one stored and the one given.
status  What is begun and locked, and the command that will run.
unlock  Removes the lock. Only on the developer's word.

The `repro` entry of .flok/profile.json:
  {"run": "npm test -- --ci --json --outputFile={report} --runTestsByPath {file}",
   "format": "jest-json", "timeout": 300}
{file} is the test's path from the project folder and {report} where the
runner writes its report, both quoted for the shell. A profile written before
F4 has no `repro` entry: the plugin's profile for the same stack is used.

Exit codes:
  0  run: reproduced twice and locked. verify: the test passes twice, unchanged.
     Others: done.
  1  run: the test passed, so the bug is not reproduced. verify: it still
     fails, in one run or both.
  2  cannot run: no begin, already locked, no lock, no repro command, no such
     test file, an --expect too short to mean anything, something
     unreadable. Nothing was locked.
  3  verify: the locked test, its record, its snapshot or the repro command
     was changed or deleted, or the anchor does not match.
  5  verify: the test passes twice, but the fix changed files that configure
     the test runner (`runner_config`) and no --accept-runner-config was
     given. Not a pass: the developer decides.
  4  run: the test failed for another reason: the file did not compile or
     load, setup or a fixture failed, the test is not there, another test in
     the file failed, no --expect was given or the failure does not contain
     it outside its stack frames, the runner timed out or wrote no report, the two runs disagree
     (flaky), or the Tester changed other files too, the repro command in the
     profile included. Nothing was locked.
"""
import argparse
import contextlib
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
REPRODUCED, PASSED, CANNOT, CHANGED, OTHER, CONFIG = 0, 1, 2, 3, 4, 5
FAILING = 1
DEFAULT_LIMIT = 80
MAX_TIMEOUT = 540  # the Bash tool stops a call after 600 seconds
ANSI = re.compile(r"\x1b\[[0-9;]*[A-Za-z]")
SNAPSHOT_MESSAGE = "flok snapshot: do not push"
ANCHORED = ("test", "name", "expect", "sha256", "config")
MIN_EXPECT = 3
# Changed files that configure how a test runs. A fix that touches one can make
# the locked test pass without fixing anything, so the developer sees them.
RUNNER_CONFIG = re.compile(r"(^|/)(package\.json|(jest|vitest|vite|babel|karma)\.config\.[^/]+|\.babelrc[^/]*|"
                           r"\.swcrc|tsconfig[^/]*\.json|jest\.setup[^/]*|setupTests[^/]*|\.mocharc[^/]*|"
                           r"jest-setup\.[^/]+|setup-jest\.[^/]+|jest-e2e\.json|vitest\.(setup|workspace)[^/]*|"
                           r"\.env\.test[^/]*|"
                           r"pytest\.ini|pyproject\.toml|setup\.cfg|tox\.ini|conftest\.py|pubspec\.yaml|"
                           r"dart_test\.yaml|analysis_options\.yaml|flutter_test_config\.dart)$|(^|/)__mocks__/|"
                           r"(^|/)tests?/setup\.[^/]+$")
# Stack frames of a failure: JavaScript `at ...`, Python `File "...", line n`
# and `path.py:7: Error`, Dart `file.dart 12:3`, and `#3 ...` frames.
FRAME = re.compile(r"^\s*(at\s+\S|File \".*\", line \d+|#\d+\s|\S+\.py:\d+:\s|\S+\.dart \d+:\d+)")
# What package.json and the runner configs name that counts as configuring the
# tests: the test scripts, and the setup, config, transform, environment,
# reporter and resolver keys.
TEST_SCRIPT = re.compile(r"^(pre|post)?test(:(?!cov).*)?$")
CONFIG_KEY = re.compile(r"^(\w*setup\w*|\w*Setup\w*|\w*[Tt]eardown\w*|\w*[Cc]onfig(File)?|transform\w*|"
                        r"\w*[Ee]nvironment|reporters?|\w*[Rr]esolver|preset|moduleNameMapper|testRunner|"
                        r"projects|snapshotSerializers|alias)$")
# Programs that run package.json scripts by name: npm run, yarn, pnpm, and
# npm-run-all's run-s and run-p.
RUN_ALL = ("run-s", "run-p", "npm-run-all")
SHELL_OPERATOR = re.compile(r"&&|\|\||[;|&()]")
OPERATOR_TOKEN = re.compile(r"[();<>|&]+")
# Options of npm, yarn and pnpm that take the next word as their value.
RUNNER_VALUE_FLAGS = ("-w", "--workspace", "--prefix", "-C", "--dir", "--filter", "-F", "--cwd")
CONFIG_FILE_KEY = re.compile(r"(?:^|[{,\s])['\"]?([A-Za-z_]\w*)['\"]?\s*:(?!:)")
EXTENSION = re.compile(r"\.(?:[cm]?[jt]sx?|json|ya?ml|env|cfg|ini|toml)$")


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

    def tree_now(self):
        return worktrees.snapshot(self.top, [self.prefix + ".context", self.prefix + ".flok"],
                                  others=worktrees.others_below(self.top))

    def snapshot(self, name, record=None):
        """The tree of the working tree as it is now (no .context/, no .flok/),
        held under refs/flok/repro/ so git keeps it, with `record` as JSON in
        the commit message. None without git."""
        if self.top is None:
            return None
        tree = self.tree_now()
        message = SNAPSHOT_MESSAGE + ("\n\n" + json.dumps(record, sort_keys=True) if record is not None else "")
        commit = worktrees.line(self.top, "commit-tree", tree, "-m", message)
        worktrees.flok_ref(self.top, self.refs + name, commit)
        return tree

    def snapshot_record(self, name):
        """(tree, record) of the snapshot commit `name`, or None if the ref is gone."""
        commit = worktrees.maybe(self.top, "rev-parse", "--verify", "-q", self.refs + name + "^{commit}")
        if not commit:
            return None
        text = os.fsdecode(worktrees.git(self.top, "cat-file", "commit", commit.strip()))
        header, _, message = text.partition("\n\n")
        tree = re.search(r"^tree ([0-9a-f]+)$", header, re.M).group(1)
        body = message.split("\n\n", 1)[1] if "\n\n" in message else ""
        try:
            record = json.loads(body) if body.strip() else {}
        except ValueError:
            record = {}
        return tree, record

    def blob_matches(self, tree, test, path):
        """True if the file at `path` is the blob `test` has in `tree`."""
        want = worktrees.maybe(self.top, "rev-parse", "--verify", "-q", "%s:%s" % (tree, self.prefix + test))
        if not want or not path.is_file():
            return False
        have = worktrees.line(self.top, "hash-object", "--path", self.prefix + test, str(path))
        return want.strip() == have.strip()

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


def judge(config, report, code, timeout, project, test, name, expect, need_expect=True):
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
        if expect not in without_frames(case.message):
            return OTHER, ("the expected text %r is only in the stack frames of the failure, not in what failed: "
                           "give text from the failure itself, such as the expected or the actual value, or the "
                           "error's message if the error is the bug" % expect), case.message, case
        return REPRODUCED, "reproduced", case.message, case
    if case.kind != "assertion":
        first = case.message.splitlines()[0] if case.message else "an error"
        return OTHER, ("the test threw an error (%s) instead of failing an assertion. If that error is the bug, "
                       "run again with --expect and text from it" % first), case.message, case
    if need_expect:
        return OTHER, ("the test failed on an assertion, but no --expect was given: run again with --expect and "
                       "text from the failure that shows the bug (the expected or the actual value)"), \
            case.message, case
    return REPRODUCED, "reproduced", case.message, case


def without_frames(message):
    return "\n".join(l for l in message.splitlines() if not FRAME.match(l))


def named_by_config(project):
    """Files that configure how the tests run, as package.json and the
    jest/vitest/vite configs name them. Paths from the project folder.

    Counted: words of the test scripts (test, pretest, posttest, test:*
    except coverage, and the scripts they run with npm, yarn or pnpm), and
    the values of setup, teardown, config, transform, environment, reporter
    and resolver keys. Not counted: start, dev, build, lint, coverage, entry
    and other keys. <rootDir> and a jest config's relative names resolve
    through its rootDir; a name without an extension counts if a file with one
    of the usual extensions is there."""
    found = set()
    try:
        package = json.loads((project / "package.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        package = None
    if isinstance(package, dict):
        scripts = package.get("scripts") if isinstance(package.get("scripts"), dict) else {}
        wanted = [k for k in scripts if TEST_SCRIPT.match(k)]
        seen = set()
        while wanted:
            name = wanted.pop()
            if name in seen or not isinstance(scripts.get(name), str):
                continue
            seen.add(name)
            for called in called_scripts(scripts[name]):
                for script in matching_scripts(called, scripts):
                    wanted += [script, "pre" + script, "post" + script]
            for word in script_words(scripts[name]):
                value = word.split("=", 1)[1] if word.startswith("-") and "=" in word else word
                if not value.startswith("-") and ("/" in value or EXTENSION.search(value)):
                    path = config_file(project, project, value)
                    if path:
                        found.add(path)
        jest = package.get("jest")
        if isinstance(jest, dict):
            base = project / str(jest.get("rootDir") or ".")
            for key, value in jest.items():
                if CONFIG_KEY.match(key):
                    for text in strings(value):
                        path = config_file(project, base, text)
                        if path:
                            found.add(path)
    for config in sorted(project.iterdir()) if project.is_dir() else ():
        match = re.match(r"^(jest|vitest|vite)\.config\.[^/]+$", config.name)
        if not match or not config.is_file():
            continue
        try:
            text = config.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        base = project
        if match.group(1) == "jest":
            root = re.search(r"\brootDir\s*:\s*['\"`]([^'\"`]+)['\"`]", text)
            base = project / (root.group(1) if root else ".")
        for quoted in config_strings(text):
            path = config_file(project, base, quoted)
            if path:
                found.add(path)
    return found


def script_words(command):
    """A package.json script's words, quotes read first and shell operators
    set apart. An unmatched quote falls back to a plain split: never a crash."""
    try:
        lexer = shlex.shlex(command, posix=True, punctuation_chars=True)
        lexer.whitespace_split = True
        lexer.commenters = ""  # a # inside a word (echo a#b) is not a comment
        return list(lexer)
    except ValueError:
        return SHELL_OPERATOR.sub(lambda m: " %s " % m.group(0), command).split()


def called_scripts(command):
    """The package.json scripts a script runs: npm run [flags] x, yarn [run]
    x, pnpm [run] x, run-s/run-p/npm-run-all x y (patterns kept), npm test."""
    words, found = script_words(command), []
    for i, word in enumerate(words):
        rest = words[i + 1:]
        if word in RUN_ALL:
            for item in rest:
                if OPERATOR_TOKEN.fullmatch(item):
                    break
                if not item.startswith("-"):
                    found.append(item)
            continue
        if word not in ("npm", "yarn", "pnpm"):
            continue
        names, skip = [], False
        for item in rest:
            if OPERATOR_TOKEN.fullmatch(item):
                break
            if skip:
                skip = False
            elif item in RUNNER_VALUE_FLAGS:
                skip = True
            elif not item.startswith("-"):
                names.append(item)
        if not names:
            continue
        if names[0] in ("run", "run-script"):
            if len(names) > 1:
                found.append(names[1])
        elif names[0] in ("test", "t"):
            found.append("test")
        elif word != "npm":
            found.append(names[0])
    return found


def matching_scripts(name, scripts):
    """A called name, or the scripts an npm-run-all pattern names: * within
    one :-separated part, ** across them."""
    if "*" not in name:
        return [name]
    pattern = re.escape(name).replace(r"\*\*", ".*").replace(r"\*", "[^:]*")
    return [k for k in scripts if re.fullmatch(pattern, k)]


REGEX_AFTER = "(,=:[!&|?{};"


def scan_js(text):
    """One pass over a JS config: (code, in_string, depth, ends, strings,
    doubt). code is the text with comments blanked; in_string marks strings
    and regex literals; depth[i] is the bracket depth at i; ends[d] lists,
    in order, the commas and closing brackets that end a value at depth d;
    strings is [(start, text)] of the closed strings. ' and " strings end at
    the end of a line; a backslash outside a string skips the next
    character; a / after one of REGEX_AFTER or `return` starts a regex
    literal. doubt is True if the text ends inside a string, comment,
    template or regex."""
    n = len(text)
    code, in_string, depth, ends = list(text), bytearray(n + 1), [0] * (n + 1), {}
    strings, level, i, last, doubt = [], 0, 0, "", False
    while i < n:
        ch = text[i]
        depth[i] = level
        if ch in "'\"`":
            k = i + 1
            while k < n and text[k] != ch and not (ch != "`" and text[k] == "\n"):
                k += 2 if text[k] == "\\" else 1
            closed = k < n and text[k] == ch
            if not closed and (ch == "`" or k >= n):
                doubt = True
            stop = min(k + 1 if closed else k, n)
            for m in range(i, stop):
                in_string[m], depth[m] = 1, level
            if closed:
                strings.append((i, text[i + 1:k]))
            i, last = stop, "x"
            continue
        if text.startswith("//", i) or text.startswith("/*", i):
            if text[i + 1] == "/":
                stop = text.find("\n", i)
                stop = n if stop < 0 else stop
            else:
                stop = text.find("*/", i + 2)
                if stop < 0:
                    doubt, stop = True, n
                else:
                    stop += 2
            for m in range(i, stop):
                if code[m] != "\n":
                    code[m] = " "
                depth[m] = level
            i = stop
            continue
        if ch == "/" and (last == "" or last in REGEX_AFTER or re.search(r"\breturn$", text[max(0, i - 7):i].rstrip())):
            k, in_class = i + 1, False
            while k < n and text[k] != "\n" and (in_class or text[k] != "/"):
                if text[k] == "\\":
                    k += 1
                elif text[k] == "[":
                    in_class = True
                elif text[k] == "]":
                    in_class = False
                k += 1
            if k >= n or text[k] != "/":
                doubt = True
            stop = min(k + 1, n)
            for m in range(i, stop):
                in_string[m], depth[m] = 1, level
            i, last = stop, "x"
            continue
        if ch == "\\":
            i += 2
            continue
        if ch in "{[(":
            level += 1
        elif ch in "}])":
            ends.setdefault(level, []).append(i)
            level = max(level - 1, 0)
        elif ch == ",":
            ends.setdefault(level, []).append(i)
        if not ch.isspace():
            last = ch
        i += 1
    depth[n] = level
    return "".join(code), in_string, depth, ends, strings, doubt


def config_keys(text):
    return [m for m in CONFIG_FILE_KEY.finditer(text) if CONFIG_KEY.match(m.group(1))]


def config_strings(text):
    """The quoted strings in the values of runner configuration keys of a JS
    config, comments left out. Linear in the size of the text. If the scan
    has a doubt (the text ends inside a string, comment, template or regex,
    or a key the plain search finds is not one the scan finds), the file is
    also read as 5f11dfb read it: a false alarm, never a silent miss."""
    code, in_string, depth, ends, strings, doubt = scan_js(text)
    cover, at, seen = [0] * (len(code) + 1), {}, set()
    for key in config_keys(code):
        start = key.start(1)
        if in_string[start] and code[start - 1] not in "'\"`":
            continue  # a word inside a longer string
        seen.add(start)
        begin = key.end()
        level = depth[begin]
        stops = ends.get(level, [])
        k = at.get(level, 0)
        while k < len(stops) and stops[k] < begin:
            k += 1
        at[level] = k
        cover[begin] += 1
        cover[stops[k] if k < len(stops) else len(code)] -= 1
    found, running, last = [], 0, 0
    for start, value in strings:
        for k in range(last, start + 1):
            running += cover[k]
        last = start + 1
        if running > 0 and value and not re.search(r"[\s'\"`]", value):
            found.append(value)
    if doubt or any(key.start(1) not in seen for key in config_keys(text)):
        found += plain_config_strings(text)
    return found


def plain_config_strings(text):
    """5f11dfb's reading of a config, the fallback: each configuration key's
    value, brackets and quotes counted, comments and regex literals not."""
    found = []
    for key in config_keys(text):
        found += re.findall(r"['\"`]([^'\"`\s]+)['\"`]", value_at(text, key.end()))
    return found


def value_at(text, start):
    """The text of the value that begins at `start` in a JS config, up to the
    comma or closing bracket that ends it at its own depth. Strings and
    nested brackets are kept whole."""
    depth, i, quote = 0, start, None
    while i < len(text):
        ch = text[i]
        if quote:
            if ch == "\\":
                i += 2
                continue
            if ch == quote:
                quote = None
        elif ch in "'\"`":
            quote = ch
        elif ch in "{[(":
            depth += 1
        elif ch in "}])":
            if depth == 0:
                break
            depth -= 1
        elif ch == "," and depth == 0:
            break
        i += 1
    return text[start:i]


def strings(value):
    if isinstance(value, str):
        yield value
    elif isinstance(value, dict):
        for item in value.values():
            yield from strings(item)
    elif isinstance(value, list):
        for item in value:
            yield from strings(item)


def config_file(project, base, name):
    """The project path a config names, or None: <rootDir>/ is `base`, so is
    a relative name; one without an extension needs a file with one."""
    if name.startswith("<rootDir>"):
        name = name[len("<rootDir>"):].lstrip("/") or "."
    if "*" in name or "^" in name or "\\" in name or "$" in name or name.startswith(("http:", "https:")):
        return None
    target = os.path.normpath(str(base / name))
    try:
        relative = os.path.relpath(target, str(project)).replace(os.sep, "/")
    except ValueError:
        return None
    if relative.startswith("../") or relative == ".." or "/node_modules/" in "/" + relative + "/":
        return None
    if EXTENSION.search(relative):
        return relative
    for ext in ("", ".js", ".ts", ".mjs", ".cjs", ".json", ".jsx", ".tsx"):
        if os.path.isfile(target + ext) and (ext or EXTENSION.search(relative)):
            return relative + ext
    return None


def runner_config(project, files):
    named = named_by_config(project)
    return [f for f in files or [] if RUNNER_CONFIG.search(f) or f in named]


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


def anchor_of(lock):
    """The sha256 the orchestrator notes: over all of repro.json but the
    anchor itself (the test's sha256, name, --expect text, repro command,
    base_tree, runs, time)."""
    return hashlib.sha256(json.dumps({k: v for k, v in lock.items() if k != "anchor"},
                                     sort_keys=True).encode("utf-8")).hexdigest()


def current_config(project):
    try:
        return repro_config(project)[0]
    except Stop:
        return None


def now():
    return datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def begin(task, args):
    existing = task.read(task.begin_file)
    if existing:
        return {"result": "begun", "already": True, "at": existing.get("at")}, 0
    config = current_config(task.project)
    tree = task.snapshot("begin", {"config": config})
    data = {"at": now(), "tree": tree, "git": tree is not None, "config": config}
    task.write(task.begin_file, data)
    return {"result": "begun", "already": False, "at": data["at"], "git": data["git"]}, 0


def run(task, args):
    if task.read(task.lock_file):
        raise Stop(CANNOT, "a test is locked already (%s). Use verify, or unlock it on the developer's word."
                   % task.lock_file)
    started = task.read(task.begin_file)
    if not started:
        raise Stop(CANNOT, "run `repro.py begin` before the Tester is dispatched, then run this again")
    if args.expect is not None and len(args.expect.strip()) < MIN_EXPECT:
        raise Stop(CANNOT, "--expect %r is too short to show the bug: give text from the failure, such as the "
                   "expected or the actual value" % args.expect)
    config = repro_config(task.project)[0]
    test = project_path(task.project, args.test)

    def other(reason):
        return {"result": "other", "reason": reason, "test": test, "name": args.name, "failure": ""}, OTHER

    begin_tree, noted = started.get("tree"), started.get("config")
    if started.get("git") and task.top is not None:
        found = task.snapshot_record("begin")
        if found is None:
            return other("the snapshot noted at begin (%sbegin) is gone, so it cannot be told what the Tester "
                         "changed" % task.refs)
        begin_tree, noted = found[0], found[1].get("config", noted)
    if noted is not None and noted != config:
        return other("the repro command in .flok/profile.json changed since begin (it was %r): the reproduction "
                     "runs only with the command noted before the Tester started" % noted.get("run"))
    if begin_tree and task.top is not None:
        extra = [p for p in task.changed(begin_tree, task.tree_now()) if p != test]
        if extra:
            return other("the Tester changed other files besides its test, so the test does not run on the "
                         "current code: %s" % ", ".join(extra))
    runs = []
    for _ in range(2):
        n, report, code, log, command, timeout = run_command(task, config, test)
        outcome, reason, failure, case = judge(config, report, code, timeout, task.project, test, args.name,
                                               args.expect)
        runs.append(n)
        result = {"result": {REPRODUCED: "reproduced", PASSED: "passed"}.get(outcome, "other"), "reason": reason,
                  "test": test, "name": args.name, "failure": short(failure), "run": runs[0], "runs": list(runs),
                  "log": str(log), "report": str(report)}
        if outcome != REPRODUCED:
            if len(runs) == 2:
                result.update(result="other", reason="flaky: run %d reproduced the bug, but run %d did not (%s)"
                              % (runs[0], runs[1], reason))
                return result, OTHER
            return result, outcome
        if len(runs) == 1:
            first = result
    result = dict(first, runs=list(runs))
    record = {"test": test, "name": args.name, "expect": args.expect, "sha256": sha256(task.project / test),
              "config": config}
    lock = dict(record, full_name=case.full, base_tree=task.snapshot("base", record), run=runs[0], runs=runs,
                command=command, locked_at=now())
    lock["anchor"] = anchor_of(lock)
    task.write(task.lock_file, lock)
    result.update(locked=str(task.lock_file), anchor=lock["anchor"], sha256=record["sha256"])
    return result, REPRODUCED


def verify(task, args):
    lock = task.read(task.lock_file)
    if not lock:
        raise Stop(CANNOT, "no test is locked (%s): there is nothing to verify" % task.lock_file)
    test = str(lock.get("test", ""))

    def changed(reason):
        return {"result": "changed", "reason": reason, "test": test}, CHANGED

    if args.accept_runner_config is not None and not args.accept_runner_config.strip():
        raise Stop(CANNOT, "--accept-runner-config needs the developer's reason, in their words")
    if lock.get("anchor") != anchor_of(lock):
        return changed("repro.json was changed since %s was locked: its content no longer matches the anchor "
                       "written with it" % test)
    if args.anchor is not None and args.anchor.strip().lower() != lock["anchor"]:
        return changed("the lock does not match the anchor the orchestrator noted when the test was locked")
    record, base_tree = lock, lock.get("base_tree")
    if base_tree is not None and task.top is not None:
        # Locked with git: the snapshot commit is the record, not repro.json.
        found = task.snapshot_record("base")
        if found is None:
            return changed("the snapshot of the lock (%sbase) is gone, so the locked test cannot be checked. "
                           "Tell the developer" % task.refs)
        if found[0] != base_tree:
            return changed("repro.json's base_tree is not the tree of the lock's snapshot commit (%sbase): it "
                           "was changed since %s was locked" % (task.refs, test))
        base_tree, record = found
        differs = [key for key in ANCHORED if record.get(key) != lock.get(key)]
        if differs:
            return changed("repro.json was changed since %s was locked (%s differ from the snapshot commit's "
                           "record)" % (record.get("test"), ", ".join(differs)))
        test = str(record.get("test"))
        if not task.blob_matches(base_tree, test, task.project / test):
            return changed("the locked test %s is not the one in the snapshot commit: it was changed or deleted "
                           "since it was locked. It must pass unchanged: put it back as it was locked" % test)
    path = task.project / test
    if not path.is_file() or sha256(path) != record.get("sha256"):
        return changed("the locked test %s was %s since it was locked. It must pass unchanged: put it back as it "
                       "was locked" % (test, "deleted" if not path.is_file() else "changed"))
    config = record.get("config")
    profile_config, limit = repro_config(task.project)
    if config is None:  # locked before the command was part of the lock
        config = profile_config
    elif profile_config != config:
        return changed("the repro command in .flok/profile.json changed since the lock (it was %r). The locked "
                       "test runs only with the locked command: put the profile back" % config.get("run"))
    runs, outcomes = [], []
    for _ in range(2):
        n, report, code, log, command, timeout = run_command(task, config, test)
        outcome, reason, failure, case = judge(config, report, code, timeout, task.project, test, record["name"],
                                               None, need_expect=False)
        failing = []
        if outcome == PASSED:
            failing = [c.full for c in READERS[config["format"]](report, task.project, test)[1]
                       if c.status in ("failed", "error")]
        if failing:
            reason = "the locked test passes, but another test in its file fails: %s" % "; ".join(failing)
        elif outcome == REPRODUCED:
            reason = "the locked test still fails"
        runs.append(n)
        outcomes.append((outcome == PASSED and not failing, reason, failure))
        if not outcomes[-1][0] and len(runs) == 1:
            break
    passed = all(ok for ok, _, _ in outcomes)
    if passed:
        reason, failure = "the locked test passes, unchanged, in both runs", ""
    elif len(outcomes) == 2 and outcomes[0][0]:
        reason, failure = "flaky: run %d passed, but run %d did not (%s)" % (runs[0], runs[1], outcomes[1][1]), \
            outcomes[1][2]
    else:
        reason, failure = outcomes[-1][1], outcomes[-1][2]
    lines = files = None
    if base_tree and task.top is not None:
        lines, files = task.numstat(base_tree, task.tree_now(), test)
    configured = runner_config(task.project, files)
    accepted = None
    if passed and configured and args.accept_runner_config is not None:
        accepted = {"files": configured, "reason": args.accept_runner_config.strip(), "at": now()}
        with open(str(log), "a", encoding="utf-8") as handle:
            handle.write("\nflok repro verify: runner configuration change accepted at %s: %s\nreason: %s\n"
                         % (accepted["at"], ", ".join(configured), accepted["reason"]))
    result = {"result": "passed" if passed else "failing", "test": test, "name": record["name"],
              "reason": reason, "failure": short(failure), "run": runs[0], "runs": runs, "log": str(log),
              "changed_lines": lines, "files": files, "limit": limit,
              "oversize": lines is not None and lines > limit,
              "runner_config": configured,
              "anchor_checked": args.anchor is not None}
    if accepted:
        result["accepted_runner_config"] = accepted
    if passed and configured and not accepted:
        result.update(result="runner_config", reason=(
            "the locked test passes twice, but the fix changed files that configure the test runner (%s): it may "
            "pass because of them. Show the developer the change; with their word, verify again with "
            "--accept-runner-config \"<their reason>\"" % ", ".join(configured)))
        return result, CONFIG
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
    if task.top is not None:
        worktrees.flok_ref(task.top, task.refs + "base", check_only=True)
    n = 1 + len(list(task.folder.glob("unlocked-*.json")))
    task.write(task.folder / ("unlocked-%d.json" % n), dict(lock, unlocked_at=now()))
    task.lock_file.unlink()
    if task.top is not None:
        # Optional: under a guard that locks packed-refs a ref cannot be deleted; the next run overwrites it.
        with contextlib.suppress(worktrees.GitError):
            worktrees.flok_ref(task.top, task.refs + "base")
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
            command.add_argument("--expect", help="text the failure must contain (required for a reproduction)")
        if name == "verify":
            command.add_argument("--anchor", help="the anchor `run` printed, as the orchestrator noted it")
            command.add_argument("--accept-runner-config", metavar="REASON",
                                 help="the developer accepts the changed runner configuration, for this reason "
                                      "(written into the log)")
    args = parser.parse_args(argv)
    project = Path(args.project).resolve()
    task_dir = Path(args.task_dir)
    if not task_dir.is_absolute():
        task_dir = project / task_dir
    try:
        if not task_dir.is_dir():
            raise Stop(CANNOT, "no task folder at %s" % task_dir)
        task = Task(project, task_dir)
        if task.top is not None and args.command != "status":  # before anything changes
            worktrees.flok_refs_safe(task.top, task.refs)
        result, code = COMMANDS[args.command](task, args)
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
    labels = {("run", 0): "reproduced twice, and the test is locked", ("run", 1): "not reproduced: the test passed",
              ("run", 4): "not reproduced: it failed for another reason", ("verify", 0): "the locked test passes",
              ("verify", 1): "the locked test still fails", ("verify", 3): "the locked test or its lock was changed",
              ("verify", 5): "the locked test passes, but the fix changed the test runner's configuration"}
    if (args.command, code) in labels:
        print("flok repro %s: %s" % (args.command, labels[(args.command, code)]), file=sys.stderr)
    return code


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
