"""Acceptance tests for milestone F3 (docs/milestones/F3.md): one worktree per
coder, the ownership check, the all-or-nothing merge and the clean-up, on real
temporary git repos.

Run with: python3 -m unittest discover tests
Needs git on PATH. Standard library only.
"""
import json
import os
import shutil
import stat
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SCRIPTS = ROOT / "scripts"
WORKTREES = SCRIPTS / "worktrees.py"
TASK = "2026-12-20-demo"
HEAD = "| # | Task | Files | Depends on | Status | Notes |\n|---|---|---|---|---|---|\n"
GIT = ["git", "-c", "user.name=flok-test", "-c", "user.email=test@example.invalid",
       "-c", "core.quotePath=false"]

# Runs worktrees.py with `step` replaced: it counts the steps, and kills the
# process (as SIGKILL would) at the one asked for.
KILLER = """
import os, sys
sys.path.insert(0, sys.argv[1])
import worktrees
at, count_file, seen = int(sys.argv[2]), sys.argv[3], [0]
def step(name):
    seen[0] += 1
    with open(count_file, "w") as handle:
        handle.write(str(seen[0]))
    if seen[0] == at:
        os._exit(137)
worktrees.step = step
sys.exit(worktrees.main(sys.argv[4:]))
"""


def git(cwd, *args):
    return subprocess.run(
        GIT + list(args), cwd=str(cwd), check=True, capture_output=True, encoding="utf-8",
    ).stdout


def write(path, data, executable=False):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data if isinstance(data, bytes) else data.encode("utf-8"))
    if executable:
        path.chmod(0o755)


def tree(folder, project=""):
    """{relative path: (kind, executable, content)} of a repo, without its .git and
    without .flok/ and .context/ in the project folder. One anywhere else is
    listed, so that a stray one fails the comparison."""
    found = {}
    for base, folders, files in os.walk(str(folder)):
        if Path(base) == Path(folder):
            folders[:] = [d for d in folders if d != ".git"]
        if Path(base) == Path(folder) / project:
            folders[:] = [d for d in folders if d not in (".flok", ".context")]
        for name in files:
            path = Path(base) / name
            key = str(path.relative_to(folder))
            if path.is_symlink():
                found[key] = ("link", False, os.readlink(str(path)))
            else:
                found[key] = ("file", bool(path.stat().st_mode & stat.S_IXUSR), path.read_bytes())
    return found


class Base(unittest.TestCase):
    ROWS = [
        (1, "`lib/a.txt`, `bin/`, `docs/old name.md`, `docs/nëw name.md`", "—"),
        (2, "`lib/b.txt`, `lib/gone.txt`, `assets/`", "—"),
        (3, "`lib/c.txt`", "1, 2"),
    ]
    PREFIX = ""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name).resolve()
        self.repo = self.base / "repo"
        self.repo.mkdir()
        self.project = self.repo / self.PREFIX if self.PREFIX else self.repo
        git(self.repo, "init", "-q", "-b", "main")
        p = self.project
        write(p / ".gitignore", "ignored/\n*.secret\n")
        write(p / "lib/a.txt", "a\n")
        write(p / "lib/b.txt", "b\n")
        write(p / "lib/gone.txt", "gone\n")
        write(p / "lib/other.txt", "other\n")
        write(p / "docs/old name.md", "line\n" * 20)
        write(p / "staged.txt", "1\n")
        write(p / "dirty.txt", "1\n")
        git(self.repo, "add", "-A")
        git(self.repo, "commit", "-q", "-m", "first")
        git(self.repo, "checkout", "-q", "-b", "work")
        # A stash entry, and staged, unstaged and untracked work in progress.
        write(p / "dirty.txt", "stashed\n")
        git(self.repo, "stash", "push", "-q", "-m", "mine")
        write(p / "staged.txt", "2\n")
        git(self.repo, "add", "-A")
        write(p / "staged.txt", "3\n")
        write(p / "dirty.txt", "unsaved\n")
        write(p / "lib/b.txt", "b, edited by the developer\n")
        write(p / "untracked né.txt", "mine\n")
        write(p / ".env", "TOKEN=abc\n")
        write(p / "ignored/cache", "x\n")
        self.task_dir = p / ".context" / "tasks" / TASK
        write(self.task_dir / "status.json", '{"stage": "coding_in_progress"}')
        write(self.task_dir / "02-architecture.md", "approved\n")
        self.write_tasks()
        self.before = self.developer_state()
        self.files_before = tree(self.repo, self.PREFIX)

    # -- helpers

    def write_tasks(self, done=(), rows=None):
        text = HEAD
        for number, files, depends in rows or self.ROWS:
            text += "| %d | T | %s | %s | %s | |\n" % (
                number, files, depends, "done" if number in done else "todo")
        write(self.task_dir / "03-tasks.md", text)

    def write_profile(self, install="", stack="generic"):
        write(self.project / ".flok/profile.json", json.dumps(
            {"stack": stack, "commands": {"install": {"run": install, "timeout": 60}}}))

    def args(self, command, *extra):
        return [command, "--project", str(self.project), "--task-dir", str(self.task_dir)] + list(extra)

    def run_wt(self, command, *extra):
        proc = subprocess.run(
            [sys.executable, str(WORKTREES)] + self.args(command, *extra),
            capture_output=True, encoding="utf-8", timeout=120)
        self.assertNotIn("Traceback", proc.stderr)
        return proc

    def ok(self, command, *extra):
        proc = self.run_wt(command, *extra)
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        return proc

    def refused(self, command, *extra, needles=(), code=1):
        proc = self.run_wt(command, *extra)
        self.assertEqual(proc.returncode, code, proc.stdout + proc.stderr)
        for needle in needles:
            self.assertIn(needle, proc.stdout + proc.stderr)
        return proc

    def start(self, tasks="1,2", *extra):
        out = json.loads(self.ok("start", "--tasks", tasks, *extra).stdout)
        return {int(n): Path(path) for n, path in out["worktrees"].items()}

    def phase(self):
        return json.loads(self.ok("status").stdout)["phase"]

    def developer_state(self):
        """What flok must never change."""
        return {
            "head": git(self.repo, "rev-parse", "HEAD"),
            "branch": git(self.repo, "symbolic-ref", "HEAD"),
            "branches": git(self.repo, "for-each-ref", "refs/heads", "refs/tags", "refs/remotes"),
            "index": git(self.repo, "ls-files", "--stage", "-v"),
            "stash": git(self.repo, "stash", "list", "--format=%H %gs"),
            "log": git(self.repo, "log", "--format=%H"),
            "exclude": (self.repo / ".git/info/exclude").read_text()
            if (self.repo / ".git/info/exclude").exists() else None,
            "config": (self.repo / ".git/config").read_text(),
        }

    def assert_untouched(self):
        self.assertEqual(self.developer_state(), self.before)
        self.assertEqual(tree(self.repo, self.PREFIX), self.files_before)

    def assert_nothing_left(self):
        self.assertEqual(git(self.repo, "for-each-ref", "refs/flok"), "")
        self.assertFalse((self.project / ".flok/worktrees" / TASK).exists())
        self.assertEqual(len(git(self.repo, "worktree", "list").splitlines()), 1)

    def code(self, trees):
        """What two coders do: add, change, delete, rename; binary, executable,
        spaces and non-ASCII names."""
        if 1 in trees:
            one = trees[1]
            write(one / "lib/a.txt", "a, changed by coder 1\r\nno newline at the end")
            write(one / "bin/run me.sh", "#!/bin/sh\n", executable=True)
            os.rename(str(one / "docs/old name.md"), str(one / "docs/nëw name.md"))
        if 2 in trees:
            two = trees[2]
            write(two / "lib/b.txt", "b, edited by the developer\nand coder 2\n")
            (two / "lib/gone.txt").unlink()
            write(two / "assets/ícon.bin", bytes(range(256)) * 40)
            write(two / "assets/empty", b"")

    def expected(self, tasks=(1, 2)):
        want = dict(self.files_before)
        pre = self.PREFIX + "/" if self.PREFIX else ""
        if 1 in tasks:
            want[pre + "lib/a.txt"] = ("file", False, b"a, changed by coder 1\r\nno newline at the end")
            want[pre + "bin/run me.sh"] = ("file", True, b"#!/bin/sh\n")
            want[pre + "docs/nëw name.md"] = want.pop(pre + "docs/old name.md")
        if 2 in tasks:
            want[pre + "lib/b.txt"] = ("file", False, b"b, edited by the developer\nand coder 2\n")
            del want[pre + "lib/gone.txt"]
            want[pre + "assets/ícon.bin"] = ("file", False, bytes(range(256)) * 40)
            want[pre + "assets/empty"] = ("file", False, b"")
        return want

    def assert_merged(self, tasks=(1, 2)):
        self.assertEqual(tree(self.repo, self.PREFIX), self.expected(tasks))
        self.assertEqual(self.developer_state(), self.before)


class FullWave(Base):
    def test_results_arrive_exactly_as_the_coders_left_them(self):
        trees = self.start()
        self.assert_untouched()
        for n, path in trees.items():
            self.assertTrue(path.is_absolute())
            # The coder starts from the developer's uncommitted work.
            self.assertEqual((path / "lib/b.txt").read_text(), "b, edited by the developer\n")
            self.assertEqual((path / "untracked né.txt").read_text(), "mine\n")
        self.code(trees)
        self.ok("check")
        self.assert_untouched()
        self.ok("merge")
        self.assert_merged()
        self.ok("clean")
        self.assert_merged()
        self.assert_nothing_left()

    def test_worktrees_do_not_show_up_in_git_status(self):
        before = git(self.repo, "status", "--porcelain", "-uall")
        self.start()
        self.assertEqual(git(self.repo, "status", "--porcelain", "-uall"), before)

    def test_second_wave_sees_the_first_waves_result(self):
        self.code(self.start())
        self.ok("check"), self.ok("merge"), self.ok("clean")
        self.write_tasks(done=(1, 2), rows=self.ROWS + [(4, "`lib/d.txt`", "1")])
        trees = self.start("3,4")
        self.assertEqual((trees[3] / "lib/b.txt").read_text(), "b, edited by the developer\nand coder 2\n")
        self.assertTrue((trees[3] / "docs/nëw name.md").exists())
        self.assertFalse((trees[4] / "lib/gone.txt").exists())
        write(trees[3] / "lib/c.txt", "c\n")
        write(trees[4] / "lib/d.txt", "d\n")
        self.ok("check"), self.ok("merge"), self.ok("clean")
        want = self.expected()
        pre = self.PREFIX + "/" if self.PREFIX else ""
        want[pre + "lib/c.txt"] = ("file", False, b"c\n")
        want[pre + "lib/d.txt"] = ("file", False, b"d\n")
        self.assertEqual(tree(self.repo, self.PREFIX), want)
        self.assertEqual(self.developer_state(), self.before)

    def test_developers_git_settings_and_hooks_do_not_interfere(self):
        for key, value in (("diff.noprefix", "true"), ("diff.renames", "copies"),
                           ("apply.whitespace", "fix"), ("diff.external", "false"),
                           ("commit.gpgsign", "true"), ("core.quotePath", "true")):
            git(self.repo, "config", key, value)
        write(self.repo / ".git/hooks/post-checkout", "#!/bin/sh\ntouch '%s/hook-ran'\n" % self.base, True)
        self.before = self.developer_state()
        self.code(self.start())
        self.ok("check"), self.ok("merge"), self.ok("clean")
        self.assert_merged()
        self.assertFalse((self.base / "hook-ran").exists())


class ProjectInASubfolder(FullWave):
    PREFIX = "apps/mobile app"


class Snapshot(Base):
    def test_context_and_flok_folders_stay_out(self):
        # Even when the developer commits them, as flok recommends.
        self.write_profile()
        git(self.repo, "add", "-A", "-f", str(self.project / ".context"), str(self.project / ".flok/profile.json"))
        git(self.repo, "commit", "-q", "-m", "context")
        self.before = self.developer_state()
        trees = self.start()
        for path in trees.values():
            self.assertFalse((path / ".context").exists())
            self.assertFalse((path / ".flok").exists())
        for ref in git(self.repo, "for-each-ref", "--format=%(refname)", "refs/flok").split():
            names = git(self.repo, "ls-tree", "-r", "--name-only", ref).splitlines()
            self.assertEqual([n for n in names if n.startswith((".context", ".flok"))], [])
        self.code(trees)
        self.ok("check"), self.ok("merge"), self.ok("clean")
        self.assert_merged()
        self.assertTrue((self.task_dir / "02-architecture.md").exists())

    def test_refs_hold_untracked_files_only_until_clean(self):
        self.start()
        refs = git(self.repo, "for-each-ref", "--format=%(refname)").split()
        self.assertTrue([r for r in refs if r.startswith("refs/flok/")])
        self.ok("clean")
        self.assert_nothing_left()

    def test_install_runs_in_each_worktree_and_is_not_blamed_on_the_coder(self):
        self.write_profile("echo lock > tool.lock && mkdir -p ignored && echo dep > ignored/dep")
        trees = self.start()
        for path in trees.values():
            self.assertTrue((path / "ignored/dep").exists())
        self.assertFalse((self.project / "tool.lock").exists())
        self.code(trees)
        self.ok("check"), self.ok("merge"), self.ok("clean")
        self.assert_merged()

    def test_python_install_is_not_run_in_a_worktree(self):
        # `pip install -e .` there would point the developer's environment at
        # a folder flok is about to delete.
        self.write_profile("touch installed.txt", stack="python")
        for path in self.start().values():
            self.assertFalse((path / "installed.txt").exists())

    def test_failed_install_leaves_nothing_and_says_one_at_a_time(self):
        self.write_profile("echo no network >&2; exit 4")
        self.refused("start", "--tasks", "1,2", needles=["no network", "one at a time"], code=3)
        self.assert_untouched()
        self.assert_nothing_left()


class Ownership(Base):
    def test_unowned_file_in_the_worktree(self):
        trees = self.start()
        self.code(trees)
        write(trees[1] / "lib/b.txt", "coder 1 was here\n")
        self.refused("check", needles=["task 1", "lib/b.txt", "task 2"])
        self.refused("merge", code=2)
        self.assert_untouched()

    def test_file_nobody_owns_changed_added_or_deleted(self):
        for change in ("changed", "added", "deleted"):
            with self.subTest(change):
                trees = self.start()
                name = "lib/stray ü.txt" if change == "added" else "lib/other.txt"
                if change == "deleted":
                    (trees[2] / name).unlink()
                else:
                    write(trees[2] / name, "stray\n")
                self.refused("check", needles=["task 2", name, "nobody"])
                self.ok("clean", "--discard", "1", "--discard", "2")
                self.assert_untouched()

    def test_change_the_coder_committed(self):
        trees = self.start()
        write(trees[1] / "lib/other.txt", "stray\n")
        git(trees[1], "add", "-A")
        git(trees[1], "commit", "-q", "-m", "sneaky")
        self.refused("check", needles=["task 1", "lib/other.txt"])

    def test_committed_work_on_owned_files_is_merged(self):
        trees = self.start()
        self.code(trees)
        git(trees[1], "add", "-A")
        git(trees[1], "commit", "-q", "-m", "done")
        self.ok("check"), self.ok("merge"), self.ok("clean")
        self.assert_merged()

    def test_stray_edit_is_repaired_in_the_same_worktree(self):
        trees = self.start()
        self.code(trees)
        write(trees[1] / "lib/other.txt", "stray\n")
        self.refused("check")
        write(trees[1] / "lib/other.txt", "other\n")
        self.ok("check"), self.ok("merge"), self.ok("clean")
        self.assert_merged()

    def test_edit_in_the_main_tree(self):
        for name, owner in (("lib/other.txt", "nobody"), ("lib/a.txt", "task 1"), ("new.txt", "nobody")):
            with self.subTest(name):
                trees = self.start()
                self.code(trees)
                write(self.project / name, "written to the wrong folder\n")
                self.refused("check", needles=[name, owner, "main tree"])
                if name == "new.txt":
                    (self.project / name).unlink()
                else:
                    write(self.project / name, self.files_before[name][2])
                self.ok("check")
                self.ok("clean", "--discard", "1", "--discard", "2")
                self.assert_untouched()

    def test_the_restore_command_in_the_message_puts_the_file_back(self):
        self.start()
        write(self.project / "dirty.txt", "overwritten\n")
        out = self.refused("check").stdout
        line = [l.strip() for l in out.splitlines() if "git -C" in l and "restore" in l][0]
        subprocess.run(line, shell=True, check=True, capture_output=True)
        self.assert_untouched()
        self.ok("check")

    def test_developers_own_edit_can_be_accepted_by_name(self):
        trees = self.start()
        self.code(trees)
        write(self.project / "dirty.txt", "still typing\n")
        self.refused("check", needles=["dirty.txt"])
        self.ok("check", "--mine", "dirty.txt")
        self.ok("merge"), self.ok("clean")
        want = self.expected()
        want["dirty.txt"] = ("file", False, b"still typing\n")
        self.assertEqual(tree(self.repo, self.PREFIX), want)

    def test_an_owned_file_cannot_be_accepted_that_way(self):
        self.start()
        write(self.project / "lib/a.txt", "x\n")
        self.refused("check", "--mine", "lib/a.txt", needles=["lib/a.txt", "task 1"])

    def test_approved_documents_changed_during_the_wave(self):
        self.start()
        write(self.task_dir / "02-architecture.md", "rewritten\n")
        self.refused("check", needles=["02-architecture.md"])

    def test_context_folder_made_in_a_worktree(self):
        trees = self.start()
        write(trees[1] / ".context/notes.md", "x\n")
        self.refused("check", needles=["task 1", ".context/notes.md"])

    def test_git_state_changed_in_the_main_tree(self):
        self.start()
        git(self.repo, "stash", "push", "-q")
        self.refused("check", needles=["stash"])

    def test_owned_symlink_that_leads_out_of_the_repo(self):
        trees = self.start()
        (trees[1] / "bin").mkdir()
        os.symlink("../../outside", str(trees[1] / "bin/link"))
        self.refused("check", needles=["task 1", "bin/link"])

    def test_owned_file_the_coder_made_git_ignore(self):
        self.write_tasks(rows=[(1, "`.gitignore`, `lib/new.txt`", "—"), (2, "`lib/b.txt`", "—")])
        trees = self.start()
        write(trees[1] / ".gitignore", "lib/new.txt\n")
        write(trees[1] / "lib/new.txt", "x\n")
        self.refused("check", needles=["task 1", "lib/new.txt", "ignore"])


class InPlace(Base):
    def test_wave_of_one_runs_in_the_main_tree_and_is_checked(self):
        out = json.loads(self.ok("start", "--tasks", "1").stdout)
        self.assertEqual(out["mode"], "in-place")
        self.assertEqual(out["worktrees"], {})
        self.code({1: self.project})
        self.ok("check")
        self.ok("clean")
        self.assert_merged((1,))
        self.assert_nothing_left()

    def test_stray_edit_fails_and_clean_keeps_everything(self):
        self.start("1")
        write(self.project / "lib/b.txt", "x\n")
        self.refused("check", needles=["lib/b.txt", "task 2"])
        self.ok("clean")
        self.assertEqual((self.project / "lib/b.txt").read_text(), "x\n")

    def test_fix_round_may_touch_the_files_of_the_tasks_it_fixes(self):
        self.write_tasks(done=(1, 2))
        self.start("1,2", "--in-place")
        self.code({1: self.project, 2: self.project})
        self.ok("check")
        write(self.project / "lib/c.txt", "x\n")
        self.refused("check", needles=["lib/c.txt", "task 3"])

    def test_no_git_and_no_commit(self):
        shutil.rmtree(str(self.repo / ".git"))
        self.refused("start", "--tasks", "1,2", needles=["one at a time", "git"], code=3)
        self.refused("start", "--tasks", "1", needles=["git"], code=3)
        git(self.repo, "init", "-q", "-b", "main")
        self.refused("start", "--tasks", "1,2", needles=["one at a time", "commit"], code=3)
        self.start("1")
        write(self.project / "lib/b.txt", "x\n")
        self.refused("check", needles=["lib/b.txt"])

    def test_merge_in_progress_falls_back(self):
        (self.repo / ".git/MERGE_HEAD").write_text(self.before["head"])
        self.refused("start", "--tasks", "1,2", needles=["one at a time", "merge"], code=3)
        self.assert_untouched()

    def test_dependent_or_unknown_tasks_are_refused(self):
        self.refused("start", "--tasks", "1,3", needles=["task 3"], code=2)
        self.refused("start", "--tasks", "1,9", needles=["task 9"], code=2)


class AllOrNothing(Base):
    def test_if_one_patch_does_not_apply_nothing_is_applied(self):
        # The developer has a file that git ignores, so the snapshot cannot see
        # it, exactly where coder 2 adds (and force-tracks) one.
        write(self.project / "assets/key.secret", "the developer's\n")
        self.files_before = tree(self.repo, self.PREFIX)
        trees = self.start()
        self.code(trees)
        write(trees[2] / "assets/key.secret", "coder 2's\n")
        git(trees[2], "add", "-f", "assets/key.secret")
        self.ok("check")
        self.refused("merge", needles=["assets/key.secret", str(trees[2])])
        self.assert_untouched()
        for path in trees.values():
            self.assertTrue(path.is_dir())
        self.assertTrue((trees[1] / "bin/run me.sh").exists())

    def test_main_tree_changed_after_the_check(self):
        self.code(self.start())
        self.ok("check")
        write(self.project / "lib/a.txt", "the developer typed here\n")
        self.files_before = tree(self.repo, self.PREFIX)
        self.refused("merge", needles=["lib/a.txt"])
        self.assert_untouched()

    def test_worktree_changed_after_the_check(self):
        trees = self.start()
        self.code(trees)
        self.ok("check")
        write(trees[1] / "lib/a.txt", "one more thing\n")
        self.refused("merge", needles=["task 1", "check"])
        self.assert_untouched()

    def test_merge_without_a_blocked_task(self):
        trees = self.start()
        self.code(trees)
        self.ok("check")
        self.ok("merge", "--without", "2")
        self.assert_merged((1,))
        self.refused("clean", needles=["task 2", str(trees[2])])
        self.assertTrue((trees[2] / "assets/empty").exists())
        self.ok("clean", "--discard", "2")
        self.assert_merged((1,))
        self.assert_nothing_left()


class Clean(Base):
    def test_unmerged_work_is_kept_unless_told(self):
        trees = self.start()
        self.code({1: trees[1]})
        self.refused("clean", needles=["task 1", str(trees[1])])
        self.assertTrue((trees[1] / "bin/run me.sh").exists())
        self.ok("clean", "--discard", "1")
        self.assert_untouched()
        self.assert_nothing_left()

    def test_leaves_what_flok_did_not_make(self):
        git(self.repo, "branch", "mine")
        git(self.repo, "worktree", "add", "-q", str(self.base / "elsewhere"), "mine")
        inside = self.project / ".flok/worktrees" / TASK / "by-hand"
        self.start()
        git(self.repo, "worktree", "add", "-q", "--detach", str(inside))
        write(inside / "work.txt", "x\n")
        self.ok("clean")
        self.assertTrue((self.base / "elsewhere/lib/a.txt").exists())
        self.assertTrue((inside / "work.txt").exists())
        self.assertEqual(len(git(self.repo, "worktree", "list").splitlines()), 3)
        self.assertIn("mine", git(self.repo, "branch"))
        self.assertEqual(git(self.repo, "for-each-ref", "refs/flok"), "")

    def test_folder_in_the_way_is_not_taken_over(self):
        there = self.project / ".flok/worktrees" / TASK / "t1"
        write(there / "keep.txt", "x\n")
        self.refused("start", "--tasks", "1,2", needles=[str(there)], code=2)
        self.ok("clean")
        self.assertTrue((there / "keep.txt").exists())

    def test_worktree_the_developer_deleted_by_hand(self):
        trees = self.start()
        shutil.rmtree(str(trees[1]))
        self.refused("check", needles=["task 1", str(trees[1])])
        self.ok("clean")
        self.assert_nothing_left()

    def test_clean_with_nothing_to_do(self):
        self.ok("clean")
        self.assert_untouched()

    def test_new_wave_is_refused_while_one_is_open(self):
        trees = self.start()
        self.code(trees)
        self.refused("start", "--tasks", "3", needles=["1, 2"], code=2)
        # The same wave again is a resume: same folders, work kept.
        self.assertEqual(self.start(), trees)
        self.assertTrue((trees[1] / "bin/run me.sh").exists())


class Killed(Base):
    def killed(self, at, command, *extra):
        """Run a command and kill it at its at-th step. True if it was killed."""
        count = self.base / "count"
        proc = subprocess.run(
            [sys.executable, "-c", KILLER, str(SCRIPTS), str(at), str(count)] + self.args(command, *extra),
            capture_output=True, encoding="utf-8", timeout=120)
        self.assertNotIn("Traceback", proc.stderr)
        if proc.returncode != 137:
            self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
            self.assertGreaterEqual(at, 3, "%s has fewer than two steps" % command)
            return False
        return True

    def again(self):
        """Put the world back for the next kill point."""
        self.doCleanups()
        self.setUp()

    def each_step(self, command, prepare, finish, extra=()):
        # No subTest here: a failure must end the loop.
        for at in range(1, 100):
            context = prepare()
            if not self.killed(at, command, *extra):
                return
            self.assertEqual(self.developer_state(), self.before, "killed at step %d" % at)
            try:
                finish(context)
            except AssertionError as error:
                self.fail("%s killed at step %d: %s" % (command, at, error))
            self.again()
        self.fail("%s never ran to its end" % command)

    def finish_wave(self, trees):
        self.ok("check"), self.ok("merge"), self.ok("clean")
        self.assert_merged()
        self.assert_nothing_left()

    def test_start(self):
        def finish(_):
            trees = self.start()
            self.code(trees)
            self.finish_wave(trees)
        self.each_step("start", lambda: None, finish, ("--tasks", "1,2"))

    def test_start_then_clean(self):
        def finish(_):
            self.ok("clean")
            self.assert_untouched()
            self.assert_nothing_left()
        self.each_step("start", lambda: None, finish, ("--tasks", "1,2"))

    def prepare_coded(self):
        trees = self.start()
        self.code(trees)
        return trees

    def test_check(self):
        self.each_step("check", self.prepare_coded, self.finish_wave)

    def prepare_checked(self):
        trees = self.prepare_coded()
        self.ok("check")
        return trees

    def test_merge(self):
        def finish(_):
            self.ok("merge")
            self.assert_merged()
            self.ok("clean")
            self.assert_nothing_left()
        self.each_step("merge", self.prepare_checked, finish)

    def test_clean(self):
        def prepare():
            trees = self.prepare_checked()
            self.ok("merge")
            return trees

        def finish(_):
            self.ok("clean")
            self.assert_merged()
            self.assert_nothing_left()
        self.each_step("clean", prepare, finish)

    def merging(self):
        """A merge killed after it said it would write, before it wrote."""
        for at in range(1, 100):
            self.prepare_checked()
            self.assertTrue(self.killed(at, "merge"), "merge has no `merging` phase")
            if self.phase() == "merging":
                return
            self.again()

    def test_half_written_merge_is_finished(self):
        self.merging()
        # As if it had died after writing two of the files.
        write(self.project / "lib/b.txt", "b, edited by the developer\nand coder 2\n")
        (self.project / "lib/gone.txt").unlink()
        self.ok("merge")
        self.assert_merged()

    def test_half_written_file_stops_it_and_is_named(self):
        self.merging()
        write(self.project / "lib/b.txt", "b, edi")
        out = self.refused("merge", needles=["lib/b.txt", "restore"])
        self.assertEqual((self.project / "lib/b.txt").read_text(), "b, edi")
        self.refused("clean", needles=["merge"])
        line = [l.strip() for l in out.stdout.splitlines() if "git -C" in l and "restore" in l][0]
        subprocess.run(line, shell=True, check=True, capture_output=True)
        self.ok("merge")
        self.assert_merged()


if __name__ == "__main__":
    unittest.main()
