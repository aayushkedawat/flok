"""The first guarded fix run: test names in mocha/JUnit reports, git under a
guard that switches the user's git configuration off, and no silent run
without git.

  1. A mocha xunit report has classname = the describe titles joined with a
     space and name = the it title, so "<classname> <name>" names a test, for
     run and verify. A name that fits more than one test is still refused.
  2. worktrees.git() keeps GIT_CONFIG_GLOBAL when it is exactly os.devnull, and
     GIT_CONFIG_NOSYSTEM, which only switch configuration off. Every other GIT_
     variable, and any other value of GIT_CONFIG_GLOBAL, is still dropped.
  3. When the project is in a git repository and git fails, the scripts stop
     (code 2) with git's own message; only a folder in no repository goes on
     without git.

git is made to fail on the user's configuration with a HOME whose .gitconfig
is not valid and, on macOS, with sandbox-exec denying it be read.

Run with: python3 -m unittest tests.test_guarded_run
Needs git on PATH. Standard library only.
"""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
import xml.etree.ElementTree as ElementTree
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_repro import GIT, REPORTS, TASK, Project, git  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))
import worktrees  # noqa: E402
import review_gate  # noqa: E402
import tasks  # noqa: E402

GUARD = ROOT / "hooks" / "guard.py"
SCAN = ROOT / "scripts" / "security_scan.py"
MOCHA = "functions/test/total.test.ts"
MOCHA_NAME = "total sums counts every item"
OFF = {"GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_NOSYSTEM": "1"}


def broken_home(base):
    """(HOME, XDG_CONFIG_HOME) where git cannot read the user's configuration."""
    home, xdg = base / "home", base / "xdg"
    home.mkdir(exist_ok=True)
    xdg.mkdir(exist_ok=True)
    (home / ".gitconfig").write_text("[core\n", encoding="utf-8")
    return home, xdg


def environment(base, extra=None):
    """The environment of a process whose ~/.gitconfig is not valid."""
    home, xdg = broken_home(base)
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    env.update({"HOME": str(home), "XDG_CONFIG_HOME": str(xdg)})
    env.update(extra or {})
    return env


class Mocha(Project):
    def setUp(self):
        Project.setUp(self)
        self.runner("mocha-xunit.xml", 1, fmt="junit-xml")

    def passing(self):
        tree = ElementTree.parse(str(REPORTS / "mocha-xunit.xml"))
        for case in tree.iter("testcase"):
            for failure in case.findall("failure"):
                case.remove(failure)
        target = self.tmp / "mocha-passing.xml"
        tree.write(str(target), encoding="utf-8")
        return str(target)

    def test_describe_and_it_joined_by_a_space_name_the_test(self):
        self.begin_and_write(MOCHA)
        proc = self.run_repro(name=MOCHA_NAME, path=MOCHA, expect="2 !== 11")
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        result = json.loads(proc.stdout)
        self.assertEqual(result["result"], "reproduced")
        self.assertEqual(json.loads((self.task_dir / "repro.json").read_text())["name"], MOCHA_NAME)

    def test_verify_finds_the_test_by_the_same_name(self):
        self.begin_and_write(MOCHA)
        proc = self.run_repro(name=MOCHA_NAME, path=MOCHA, expect="2 !== 11")
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        (self.repo / "src" / "orders" / "orders.service.ts").write_text("export const fixed = 1;\n")
        (self.tmp / "play-report").write_text(self.passing(), encoding="utf-8")
        (self.tmp / "play-code").write_text("0", encoding="utf-8")
        proc = self.repro("verify")
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)

    def test_the_names_that_already_counted_still_count(self):
        import repro
        load, cases = repro.read_junit(REPORTS / "mocha-xunit.xml", self.repo, MOCHA)
        self.assertIsNone(load)
        named = [c for c in cases if c.name == "counts every item"]
        self.assertEqual(len(named), 1)
        for name in ("total sums.counts every item", "total sums::counts every item",
                     MOCHA + "::counts every item", "counts every item", MOCHA_NAME):
            self.assertIn(name, named[0].names)

    def test_a_name_that_fits_two_tests_is_refused(self):
        tree = ElementTree.parse(str(REPORTS / "mocha-xunit.xml"))
        suite = tree.getroot()
        # describe("total") > it("sums counts every item") is also "total sums counts every item"
        ElementTree.SubElement(suite, "testcase", classname="total", name="sums counts every item", time="0")
        target = self.tmp / "mocha-two.xml"
        tree.write(str(target), encoding="utf-8")
        self.runner(str(target), 1, fmt="junit-xml")
        self.begin_and_write(MOCHA)
        proc = self.run_repro(name=MOCHA_NAME, path=MOCHA, expect="2 !== 11")
        self.assertEqual(proc.returncode, 4, proc.stdout + proc.stderr)
        self.assertIn("more than one test", json.loads(proc.stdout)["reason"])
        self.assertFalse((self.task_dir / "repro.json").exists())

    def test_the_tester_is_told_the_name_for_mocha_and_junit(self):
        text = (ROOT / "agents" / "flok-tester.md").read_text(encoding="utf-8")
        self.assertIn("mocha", text)
        self.assertIn("<classname> <name>", text)


class GitEnvironment(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name).resolve()
        self.repo = self.tmp / "repo"
        self.repo.mkdir()
        git(self.repo, "init", "-q")

    def top(self, extra):
        with mock.patch.dict(os.environ, environment(self.tmp, extra), clear=True):
            return worktrees.line(self.repo, "rev-parse", "--show-toplevel")

    def test_the_two_that_switch_configuration_off_are_kept(self):
        self.assertEqual(Path(self.top(OFF)).resolve(), self.repo)

    def test_another_value_of_git_config_global_is_dropped(self):
        other = self.tmp / "other.gitconfig"
        other.write_text("[user]\n\tname = x\n", encoding="utf-8")
        with self.assertRaises(worktrees.GitError) as raised:
            self.top({"GIT_CONFIG_GLOBAL": str(other), "GIT_CONFIG_NOSYSTEM": "1"})
        self.assertIn("bad config", str(raised.exception))

    def test_every_other_git_variable_is_still_dropped(self):
        extra = dict(OFF, GIT_DIR=str(self.tmp / "nowhere"), GIT_WORK_TREE=str(self.tmp),
                     GIT_CONFIG_COUNT="1", GIT_CONFIG_KEY_0="core.bare", GIT_CONFIG_VALUE_0="true")
        self.assertEqual(Path(self.top(extra)).resolve(), self.repo)


class ReproUnderTheGuard(Project):
    """repro.py with a ~/.gitconfig git cannot read."""

    def repro_env(self, env, *args):
        return subprocess.run(
            [sys.executable, str(ROOT / "scripts" / "repro.py")] + list(args[:1])
            + ["--task-dir", ".context/tasks/" + TASK] + list(args[1:]),
            cwd=str(self.repo), capture_output=True, text=True, timeout=120, env=env)

    def test_begin_uses_git_when_the_guard_switches_configuration_off(self):
        proc = self.repro_env(environment(self.tmp, OFF), "begin")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertTrue(json.loads(proc.stdout)["git"])
        begun = json.loads((self.task_dir / "repro" / "begin.json").read_text())
        self.assertTrue(begun["git"])
        self.assertIsNotNone(begun["tree"])

    def test_begin_stops_with_gits_message_when_git_fails(self):
        proc = self.repro_env(environment(self.tmp), "begin")
        self.assertEqual(proc.returncode, 2, proc.stdout + proc.stderr)
        self.assertIn("bad config", proc.stderr)
        self.assertFalse((self.task_dir / "repro" / "begin.json").exists())

    def test_run_stops_with_gits_message_when_git_fails(self):
        self.begin_and_write()
        proc = self.repro_env(environment(self.tmp), "run", "--test", "src/orders/orders.total.spec.ts",
                              "--name", "OrdersService.total counts every item of an order",
                              "--expect", "Expected: 11")
        self.assertEqual(proc.returncode, 2, proc.stdout + proc.stderr)
        self.assertIn("bad config", proc.stderr)
        self.assertFalse((self.task_dir / "repro.json").exists())

    def test_verify_stops_with_gits_message_when_git_fails(self):
        self.begin_and_write()
        self.assertEqual(self.run_repro(expect="Expected: 11").returncode, 0)
        proc = self.repro_env(environment(self.tmp), "verify")
        self.assertEqual(proc.returncode, 2, proc.stdout + proc.stderr)
        self.assertIn("bad config", proc.stderr)

    @unittest.skipUnless(sys.platform == "darwin" and shutil.which("sandbox-exec"), "macOS sandbox-exec only")
    def test_a_gitconfig_the_sandbox_will_not_let_git_read(self):
        home = self.tmp / "sandboxed-home"
        home.mkdir()
        (home / ".gitconfig").write_text("[user]\n\tname = x\n", encoding="utf-8")
        profile = '(version 1)(allow default)(deny file-read* (literal "%s"))' % (home / ".gitconfig")
        probe = subprocess.run(["sandbox-exec", "-p", profile, "/usr/bin/true"], capture_output=True)
        if probe.returncode != 0:
            self.skipTest("sandbox-exec cannot apply a profile here: %s" % probe.stderr.decode(errors="replace"))
        base = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
        base.update({"HOME": str(home), "XDG_CONFIG_HOME": str(self.tmp / "xdg")})

        def begin(extra):
            return subprocess.run(
                ["sandbox-exec", "-p", profile, sys.executable, str(ROOT / "scripts" / "repro.py"), "begin",
                 "--task-dir", ".context/tasks/" + TASK],
                cwd=str(self.repo), capture_output=True, text=True, timeout=120, env=dict(base, **extra))

        proc = begin({})
        self.assertEqual(proc.returncode, 2, proc.stdout + proc.stderr)
        self.assertIn(".gitconfig", proc.stderr)
        self.assertIn("Operation not permitted", proc.stderr)
        proc = begin(OFF)
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.assertTrue(json.loads(proc.stdout)["git"])


class NoRepositoryAtAll(Project):
    use_git = False

    def test_a_folder_in_no_repository_still_goes_on_without_git(self):
        if subprocess.run(["git", "rev-parse"], cwd=str(self.repo), capture_output=True).returncode == 0:
            self.skipTest("the temp folder is inside a git repository")
        proc = self.repro("begin")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertFalse(json.loads(proc.stdout)["git"])


class OtherScripts(unittest.TestCase):
    """The same rule in the other scripts a guarded fix run uses."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name).resolve()
        self.repo = self.tmp / "repo"
        self.repo.mkdir()
        subprocess.run(GIT + ["init", "-q", "-b", "main"], cwd=str(self.repo), check=True)
        (self.repo / "a.txt").write_text("a\n")
        subprocess.run(GIT + ["add", "-A"], cwd=str(self.repo), check=True)
        subprocess.run(GIT + ["commit", "-q", "-m", "first"], cwd=str(self.repo), check=True)
        self.task_dir = self.repo / ".context" / "tasks" / TASK
        self.task_dir.mkdir(parents=True)
        self.head = subprocess.run(["git", "rev-parse", "HEAD"], cwd=str(self.repo),
                                   capture_output=True, text=True).stdout.strip()

    def broken(self):
        return mock.patch.dict(os.environ, environment(self.tmp), clear=True)

    def test_review_gate_does_not_skip_the_changed_files_check(self):
        tree = subprocess.run(["git", "rev-parse", "HEAD^{tree}"], cwd=str(self.repo),
                              capture_output=True, text=True).stdout.strip()
        with self.broken(), self.assertRaises(review_gate.Stop) as raised:
            review_gate.unchanged(self.task_dir, {"tree": tree})
        self.assertIn("bad config", str(raised.exception))

    def test_review_gate_does_not_take_a_git_failure_for_a_moved_head(self):
        with self.broken(), self.assertRaises(review_gate.Stop) as raised:
            review_gate.moved(self.task_dir, {"head": self.head})
        self.assertIn("bad config", str(raised.exception))

    def test_review_gate_a_git_failure_comparing_trees_is_a_stop_not_a_traceback(self):
        with self.assertRaises(review_gate.Stop) as raised:  # main() turns Stop into code 2
            review_gate.unchanged(self.task_dir, {"tree": "0" * 40})
        self.assertIn("cannot be compared", str(raised.exception))

    def test_security_scan_says_what_git_said(self):
        proc = subprocess.run([sys.executable, str(SCAN), "--task-dir", str(self.task_dir)],
                              cwd=str(self.repo), capture_output=True, text=True, timeout=120,
                              env=environment(self.tmp))
        self.assertEqual(proc.returncode, 2, proc.stdout + proc.stderr)
        self.assertIn("bad config", proc.stderr)
        self.assertNotIn("not in a git repository", proc.stderr)

    def test_tasks_does_not_skip_the_ignored_files_check(self):
        with self.broken(), self.assertRaises(tasks.Unreadable) as raised:
            tasks.ignored_paths(self.repo, ["a.txt"])
        self.assertIn("bad config", str(raised.exception))

    def test_tasks_outside_any_repository_still_finds_nothing_ignored(self):
        alone = self.tmp / "alone"
        alone.mkdir()
        if subprocess.run(["git", "rev-parse"], cwd=str(alone), capture_output=True).returncode == 0:
            self.skipTest("the temp folder is inside a git repository")
        self.assertEqual(tasks.ignored_paths(alone, ["a.txt"]), [])

    def test_worktrees_does_not_take_a_git_failure_for_no_repository(self):
        with self.broken(), self.assertRaises(worktrees.GitError) as raised:
            worktrees.Wave(self.repo, self.task_dir)
        self.assertIn("bad config", str(raised.exception))

    def test_the_guard_blocks_a_push_it_cannot_check(self):
        (self.task_dir / "status.json").write_text(json.dumps({"stage": "coding_in_progress"}))
        (self.repo / ".context" / "active-task.txt").write_text(TASK + "\n")
        payload = {"tool_name": "Bash", "tool_input": {"command": "git push"}, "cwd": str(self.repo),
                   "hook_event_name": "PreToolUse"}
        env = environment(self.tmp)
        env.pop("CLAUDE_PROJECT_DIR", None)
        proc = subprocess.run([sys.executable, str(GUARD)], input=json.dumps(payload), capture_output=True,
                              text=True, cwd=str(self.repo), env=env, timeout=30)
        self.assertEqual(proc.returncode, 2, proc.stdout + proc.stderr)
        self.assertIn("bad config", proc.stderr)



class GuardFolderForms(unittest.TestCase):
    """git_failure() speaks only about a folder (or --git-dir) that is there as
    written and is a repository where git fails. A folder not there yet, or a
    word with an unexpanded $ or backtick, is judged as before PR #9: no new
    block, and the push to main, the force push and refs/flok/ stay blocked."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        base = Path(tmp.name).resolve()
        self.repo, self.origin = base / "repo", base / "origin.git"
        self.repo.mkdir()
        run = lambda cwd, *a: subprocess.run(GIT + list(a), cwd=str(cwd), check=True, capture_output=True)
        run(base, "init", "-q", "--bare", "-b", "main", str(self.origin))
        run(self.repo, "init", "-q", "-b", "main")
        (self.repo / "a.txt").write_text("a\n")
        run(self.repo, "add", "-A")
        run(self.repo, "commit", "-q", "-m", "first")
        run(self.repo, "remote", "add", "origin", str(self.origin))
        run(self.repo, "push", "-q", "-u", "origin", "main")
        run(self.repo, "checkout", "-q", "-b", "flok/x")
        (self.repo / "b.txt").write_text("b\n")
        run(self.repo, "add", "-A")
        run(self.repo, "commit", "-q", "-m", "second, not pushed")
        task_dir = self.repo / ".context" / "tasks" / TASK
        task_dir.mkdir(parents=True)
        (task_dir / "status.json").write_text(json.dumps({"stage": "coding_in_progress"}))
        (self.repo / ".context" / "active-task.txt").write_text(TASK + "\n")

    def guard(self, command):
        payload = {"tool_name": "Bash", "tool_input": {"command": command.replace("ORIGIN", str(self.origin))},
                   "cwd": str(self.repo), "hook_event_name": "PreToolUse"}
        env = {k: v for k, v in os.environ.items() if k != "CLAUDE_PROJECT_DIR"}
        return subprocess.run([sys.executable, str(GUARD)], input=json.dumps(payload), capture_output=True,
                              text=True, cwd=str(self.repo), env=env, timeout=30)

    def judge(self, cases):
        for command, code in cases:
            with self.subTest(command=command):
                proc = self.guard(command)
                self.assertEqual(proc.returncode, code, proc.stderr)
                if code == 2:
                    self.assertNotIn("cannot be checked", proc.stderr)

    def test_dash_c_quoted_variable(self):
        self.judge([('git -C "$ROOT" push -u origin flok/x', 0),
                    ('git -C "$ROOT" push origin main', 2),
                    ('git -C "$ROOT" push --force origin flok/x', 2),
                    ('git -C "$ROOT" push origin HEAD:refs/flok/repro/x', 2)])

    def test_dash_c_pwd(self):
        self.judge([("git -C $PWD push -u origin flok/x", 0),
                    ("git -C $PWD push origin main", 2),
                    ("git -C $PWD push -f origin flok/x", 2)])

    def test_dash_c_command_substitution(self):
        self.judge([('git -C "$(git rev-parse --show-toplevel)" push -u origin flok/x', 0),
                    ('git -C "$(git rev-parse --show-toplevel)" push origin main', 2),
                    ('git -C "$(git rev-parse --show-toplevel)" push origin +flok/x', 2)])

    def test_dash_c_backticks_as_before(self):
        self.judge([("git -C `pwd` push -u origin flok/x", 0)])

    def test_dash_c_braced_variable_reset(self):
        self.judge([("git -C ${REPO} reset --hard HEAD~1", 0),
                    ("git -C ${REPO} push origin main", 2)])

    def test_git_dir_with_a_variable(self):
        self.judge([('git --git-dir="$D/.git" push -u origin flok/x', 0),
                    ('git --git-dir="$D/.git" push origin main', 2),
                    ('git --git-dir="$D/.git" push --force-with-lease origin flok/x', 2)])

    def test_a_folder_cloned_in_the_same_line(self):
        self.judge([("git clone ORIGIN sub && cd sub && git push -u origin flok/x", 0),
                    ("git clone ORIGIN sub && cd sub && git push origin main", 2),
                    ("git clone ORIGIN sub && cd sub && git push --force origin flok/x", 2),
                    ("git clone ORIGIN sub && cd sub && git push origin HEAD:refs/flok/repro/x", 2)])

    def test_a_real_folder_where_git_fails_is_still_blocked(self):
        payload = {"tool_name": "Bash", "tool_input": {"command": "git -C %s push -u origin flok/x" % self.repo},
                   "cwd": str(self.repo), "hook_event_name": "PreToolUse"}
        env = environment(self.repo.parent)
        env.pop("CLAUDE_PROJECT_DIR", None)
        proc = subprocess.run([sys.executable, str(GUARD)], input=json.dumps(payload), capture_output=True,
                              text=True, cwd=str(self.repo), env=env, timeout=30)
        self.assertEqual(proc.returncode, 2, proc.stderr)
        self.assertIn("bad config", proc.stderr)


class EmptyGitFolderAbove(unittest.TestCase):
    """An empty .git folder above a plain folder is no repository to git, so
    it is none to flok either."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name).resolve()
        (self.base / ".git").mkdir()
        self.plain = self.base / "plain"
        (self.plain / ".context" / "tasks" / TASK).mkdir(parents=True)
        if subprocess.run(["git", "rev-parse"], cwd=str(self.plain), capture_output=True).returncode == 0:
            self.skipTest("the temp folder is inside a git repository")

    def test_the_shared_idea(self):
        import repository
        self.assertFalse(repository.in_repository(self.plain))
        self.assertEqual(worktrees.toplevel(self.plain), (None, ""))
        self.assertEqual(tasks.ignored_paths(self.plain, ["a.txt"]), [])

    def test_a_real_repository_and_a_git_file_count(self):
        import repository
        repo = self.base / "repo"
        repo.mkdir()
        git(repo, "init", "-q")
        self.assertTrue(repository.in_repository(repo / "deeper"))
        linked = self.base / "linked"
        linked.mkdir()
        (linked / ".git").write_text("gitdir: %s\n" % (repo / ".git"))
        self.assertTrue(repository.in_repository(linked))

    def test_the_guard_has_the_same_idea_word_for_word(self):
        import importlib.util
        import inspect
        import repository
        spec = importlib.util.spec_from_file_location("flok_guard_copy", str(GUARD))
        guard = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(guard)
        for name in ("is_repository_entry", "in_repository"):
            self.assertEqual(inspect.getsource(getattr(guard, name)), inspect.getsource(getattr(repository, name)))
        self.assertFalse(guard.in_repository(self.plain))

    def test_repro_begin_goes_on_without_git(self):
        proc = subprocess.run([sys.executable, str(ROOT / "scripts" / "repro.py"), "begin",
                               "--task-dir", ".context/tasks/" + TASK],
                              cwd=str(self.plain), capture_output=True, text=True, timeout=120)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertFalse(json.loads(proc.stdout)["git"])


if __name__ == "__main__":
    unittest.main()
