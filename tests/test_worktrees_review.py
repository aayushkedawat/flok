"""Tests for the findings of the F3 review: scripts/worktrees.py on real
temporary git repos, in set-ups the first tests did not cover.

Run with: python3 -m unittest discover tests
Needs git on PATH. Standard library only.
"""
import json
import os
import shlex
import stat
import subprocess
import unittest

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import test_worktrees as first  # noqa: E402

git, write, tree, TASK = first.git, first.write, first.tree, first.TASK


class Base(first.Base):
    def wave(self, *extra):
        """check, merge, clean, all fine."""
        self.ok("check", *extra), self.ok("merge"), self.ok("clean")

    def mine(self, out):
        """The arguments of every `check --mine ...` a message prints."""
        found = []
        for line in out.splitlines():
            if "check --mine " in line:
                found += shlex.split(line.split("check ", 1)[1])
        return found

    def put_back(self, out):
        """Run every command a message gives for putting a file back."""
        for line in out.splitlines():
            line = line.strip()
            if line.startswith(("git -C ", "rm -- ", "mv -- ", "GIT_ALTERNATE")):
                subprocess.run(line, shell=True, check=True, capture_output=True)

    def nested(self, path, commit=True):
        folder = self.project / path
        folder.mkdir(parents=True)
        git(folder, "init", "-q", "-b", "main")
        write(folder / "in.txt", "inner\n")
        write(folder / "sub dir/two.txt", "two\n")
        if commit:
            git(folder, "add", "-A")
            git(folder, "commit", "-q", "-m", "inner")
        return folder

    def submodule(self):
        source = self.base / "source"
        source.mkdir()
        git(source, "init", "-q", "-b", "main")
        write(source / "in.txt", "inner\n")
        git(source, "add", "-A")
        git(source, "commit", "-q", "-m", "inner")
        git(self.repo, "-c", "protocol.file.allow=always", "submodule", "add", "-q", str(source), "vendor/s")
        return self.project / "vendor/s"

    def patched(self, code):
        """Run start for tasks 1 and 2 with something in worktrees.py replaced."""
        return subprocess.run(
            [sys.executable, "-c", "import sys; sys.path.insert(0, sys.argv[1]); import worktrees\n" + code
             + "sys.exit(worktrees.main(sys.argv[2:]))", str(first.SCRIPTS)] + self.args("start", "--tasks", "1,2"),
            capture_output=True, encoding="utf-8", timeout=120)

    @property
    def folds(self):
        """True if the file system treats a.txt and A.txt as one file."""
        return (self.project / "LIB").exists()


class MineInAMonorepo(Base):
    PREFIX = "apps/web app"

    def test_the_printed_path_is_accepted_anywhere_in_the_repo(self):
        for single in (False, True):
            with self.subTest(single=single):
                trees = self.start("1" if single else "1,2")
                names = ["apps/api/x.go", "apps/my api/it's new.go", "top.txt"]
                for name in names:
                    write(self.repo / name, "the developer's %s\n" % single)
                write(self.project / "what? [1].txt", "also theirs %s\n" % single)
                out = self.refused("check", needles=["x.go", "it's new.go", "top.txt"]).stdout
                given = self.mine(out)
                self.assertEqual(given.count("--mine"), 4)
                self.ok("check", *given)
                if not single:
                    self.code(trees)
                    self.ok("check"), self.ok("merge")
                self.ok("clean")
                for name in names:
                    self.assertEqual((self.repo / name).read_text(), "the developer's %s\n" % single)

    def test_one_path_at_a_time_and_folders_and_absolute_paths(self):
        self.start()
        write(self.repo / "apps/api/x.go", "x\n")
        write(self.repo / "apps/api/y.go", "y\n")
        write(self.repo / "apps/lib/z.go", "z\n")
        out = self.refused("check", "--mine", "../api/x.go", needles=["y.go", "z.go"]).stdout
        self.assertNotIn("x.go", out)
        self.refused("check", "--mine", "../api/", needles=["z.go"])
        self.ok("check", "--mine", str(self.repo / "apps/lib/z.go"))

    def test_a_path_outside_the_repo_and_an_owned_file_are_refused(self):
        self.start()
        self.refused("check", "--mine", "../../../elsewhere", needles=["outside"], code=2)
        write(self.project / "lib/a.txt", "x\n")
        self.refused("check", "--mine", str(self.project / "lib/a.txt"), needles=["lib/a.txt", "task 1"])

    def test_the_restore_command_works_outside_the_project(self):
        write(self.repo / "apps/api/old file.go", "old\n")
        self.start()
        write(self.repo / "apps/api/old file.go", "stray\n")
        write(self.repo / "apps/api/new.go", "stray\n")
        self.put_back(self.refused("check").stdout)
        self.ok("check")
        self.assertEqual((self.repo / "apps/api/old file.go").read_text(), "old\n")

    def test_another_flok_project_in_the_repo_does_not_fail_the_wave(self):
        trees = self.start()
        self.code(trees)
        other = self.repo / "apps/api"
        write(other / ".context/active-task.txt", "t")
        write(other / ".context/tasks/t/status.json", "{}")
        write(other / ".flok/profile.json", "{}")
        write(self.repo / ".context/tasks/t/03-tasks.md", "x")
        self.wave()
        self.assertTrue((other / ".flok/profile.json").exists())

    def test_a_coder_may_still_not_write_there_in_its_worktree(self):
        trees = self.start()
        write(trees[1] / "../api/.context/tasks/t/x", "x")
        self.refused("check", needles=["task 1", ".context/tasks/t/x"])


class InsideOtherRepos(Base):
    def test_edit_in_a_submodule_is_named(self):
        sub = self.submodule()
        self.start("1")
        self.ok("check")
        write(sub / "in.txt", "stray\n")
        write(sub / "new one.txt", "stray\n")
        out = self.refused("check", needles=["vendor/s/in.txt", "vendor/s/new one.txt", "nobody"]).stdout
        self.put_back(out)
        self.assertEqual((sub / "in.txt").read_text(), "inner\n")
        self.assertFalse((sub / "new one.txt").exists())
        self.ok("check")
        self.assertEqual(git(sub, "status", "--porcelain"), "")

    def test_work_already_in_a_submodule_is_no_alarm_and_stays(self):
        sub = self.submodule()
        write(sub / "in.txt", "the developer's\n")
        before = git(sub, "count-objects", "-v")
        self.start("1")
        self.code({1: self.project})
        self.ok("check"), self.ok("clean")
        self.assertEqual((sub / "in.txt").read_text(), "the developer's\n")
        self.assertEqual(git(sub, "count-objects", "-v"), before)
        self.assert_nothing_left()

    def test_developers_edit_in_a_nested_repo_is_accepted_by_path_or_folder(self):
        inner = self.nested("pkg/inner")
        trees = self.start()
        self.code(trees)
        write(inner / "in.txt", "x\n")
        write(inner / "sub dir/two.txt", "x\n")
        given = self.mine(self.refused("check", needles=["pkg/inner/in.txt"]).stdout)
        self.refused("check", *given[:2], needles=["pkg/inner/sub dir/two.txt"])
        self.ok("check", "--mine", "pkg/inner/")
        self.ok("merge"), self.ok("clean")
        self.assertEqual((inner / "in.txt").read_text(), "x\n")

    def test_a_repo_in_a_repo_in_a_repo(self):
        self.nested("pkg/inner")
        deep = self.nested("pkg/inner/deep")
        self.start()
        write(deep / "in.txt", "stray\n")
        self.refused("check", needles=["pkg/inner/deep/in.txt"])

    def test_owned_file_in_a_submodule_is_allowed(self):
        sub = self.submodule()
        self.write_tasks(rows=[(1, "`vendor/s/in.txt`", "—"), (2, "`lib/b.txt`", "—")])
        self.start("1")
        write(sub / "in.txt", "by task 1\n")
        self.ok("check")

    def test_task_in_a_nested_repo_is_not_given_a_worktree(self):
        self.nested("pkg/inner")
        self.write_tasks(rows=[(1, "`pkg/inner/in.txt`", "—"), (2, "`lib/b.txt`", "—")])
        self.refused("start", "--tasks", "1,2", needles=["pkg/inner", "one at a time"], code=3)
        self.assert_nothing_left()

    def test_files_put_where_the_nested_repo_belongs_in_a_worktree(self):
        self.nested("pkg/inner")
        trees = self.start()
        write(trees[1] / "pkg/inner/made.txt", "x\n")
        self.refused("check", needles=["task 1", "pkg/inner/made.txt"])

    def test_a_repo_that_cannot_be_inspected_is_not_called_passed(self):
        inner = self.nested("pkg/inner")
        self.nested("pkg/inner/no commit", commit=False)
        self.start("1")
        out = self.ok("check").stdout
        self.assertIn("pkg/inner", out)
        self.assertIn("could not", out.lower())
        self.assertNotIn("check: passed", out)
        self.assertTrue(inner.exists())


class Start(Base):
    def test_snapshot_refused_by_git(self):
        self.nested("vendor/empty", commit=False)
        for tasks in ("1,2", "1"):
            with self.subTest(tasks):
                self.refused("start", "--tasks", tasks, code=3,
                             needles=["vendor/empty", "commit", "one at a time", "main tree"])
                self.assertEqual(self.developer_state(), self.before)
                self.assert_nothing_left()
                self.assertIsNone(self.phase())

    def test_worktree_refused_by_git(self):
        git(self.repo, "config", "filter.broken.clean", "cat")
        git(self.repo, "config", "filter.broken.smudge", "false")
        git(self.repo, "config", "filter.broken.required", "true")
        write(self.project / ".gitattributes", "lib/other.txt filter=broken\n")
        self.refused("start", "--tasks", "1,2", needles=["one at a time", "smudge"], code=3)
        self.assert_nothing_left()
        self.start("1")  # needs no worktree, so it is checked as usual

    def test_worktrees_folder_deleted_by_hand(self):
        self.start()
        first.shutil.rmtree(str(self.project / ".flok/worktrees"))
        self.code(self.start())
        self.wave()
        self.assert_merged()

    def test_disk_errors_are_a_message(self):
        proc = self.patched("def full(*args, **options):\n    raise OSError(28, 'No space left on device', '.flok')\n"
                            "worktrees.Path.mkdir = full\n")
        self.assertEqual(proc.returncode, 2, proc.stdout + proc.stderr)
        self.assertIn("flok start:", proc.stdout)
        self.assertIn("disk is full", proc.stdout)
        self.assertNotIn("Traceback", proc.stderr)
        self.assert_untouched()


class Names(Base):
    """One file, more than one way to write its name."""

    def test_table_in_another_letter_case(self):
        if not self.folds:
            self.skipTest("the file system tells letter case apart")
        self.write_tasks(rows=[(1, "`LIB/A.txt`", "—"), (2, "`lib/b.txt`", "—")])
        trees = self.start()
        write(trees[1] / "lib/a.txt", "new\n")
        self.wave()
        self.assertEqual((self.project / "lib/a.txt").read_text(), "new\n")

    def test_path_through_a_symlinked_folder(self):
        os.symlink("lib", str(self.project / "alias"))
        self.write_tasks(rows=[(1, "`alias/a.txt`", "—"), (2, "`lib/b.txt`", "—")])
        trees = self.start()
        write(trees[1] / "alias/a.txt", "new\n")
        self.wave()
        self.assertEqual((self.project / "lib/a.txt").read_text(), "new\n")
        self.assertTrue((self.project / "alias").is_symlink())

    def rename(self, how):
        self.write_tasks(rows=[(1, "`lib/a.txt`, `docs/`", "—"), (2, "`lib/b.txt`", "—")])
        trees = self.start()
        how(trees[1])
        self.ok("check"), self.ok("merge")
        self.assertIn("A.txt", os.listdir(str(self.project / "lib")))
        self.assertNotIn("a.txt", os.listdir(str(self.project / "lib")))
        self.ok("clean")
        self.assertEqual(self.developer_state(), self.before)
        # The next wave starts from the new name.
        self.write_tasks(done=(1,), rows=[(1, "`lib/a.txt`", "—"), (2, "`lib/b.txt`", "—"), (3, "`lib/c.txt`", "—")])
        self.assertIn("A.txt", os.listdir(str(self.start("2,3")[2] / "lib")))

    def test_case_only_rename_with_git_mv(self):
        def how(root):
            git(root, "mv", "lib/a.txt", "lib/A.txt")
            write(root / "lib/A.txt", "renamed and changed\n")
        self.rename(how)
        self.assertEqual((self.project / "lib/A.txt").read_text(), "renamed and changed\n")

    def test_case_only_rename_with_mv(self):
        self.rename(lambda root: os.rename(str(root / "lib/a.txt"), str(root / "lib/A.txt")))
        self.assertEqual((self.project / "lib/A.txt").read_text(), "a\n")

    def test_case_only_rename_of_a_folder(self):
        self.write_tasks(rows=[(1, "`docs/`", "—"), (2, "`lib/b.txt`", "—")])
        trees = self.start()
        os.rename(str(trees[1] / "docs"), str(trees[1] / "Docs"))
        self.ok("check"), self.ok("merge")
        self.assertIn("Docs", os.listdir(str(self.project)))
        self.assertNotIn("docs", os.listdir(str(self.project)))
        self.ok("clean")

    def test_stray_case_only_rename_in_the_main_tree(self):
        self.start()
        os.rename(str(self.project / "lib/other.txt"), str(self.project / "lib/Other.txt"))
        self.put_back(self.refused("check", needles=["lib/Other.txt"]).stdout)
        self.assert_untouched()
        self.ok("check")


class Unaccepted(Base):
    """A stray edit does not become part of the next wave's starting point."""

    def test_wave_of_one(self):
        self.start("1")
        self.code({1: self.project})
        write(self.project / "lib/b.txt", "stray\n")
        self.refused("check", needles=["lib/b.txt"])
        self.ok("clean")
        self.assertEqual((self.project / "lib/b.txt").read_text(), "stray\n")
        # Also if the next wave owns the file, and if the session ends first.
        for tasks in ("2", "1,2"):
            self.refused("start", "--tasks", tasks, needles=["lib/b.txt"])
        self.ok("clean")
        out = self.refused("start", "--tasks", "2").stdout
        # What the developer does in the meantime is no concern of the old wave.
        write(self.project / "dirty.txt", "typed later\n")
        self.put_back(out)
        self.start("2")
        self.ok("check"), self.ok("clean")
        self.assert_nothing_left()

    def test_accepted_as_the_developers(self):
        self.start("1")
        write(self.project / "lib/b.txt", "theirs\n")
        self.ok("clean")  # without a check
        given = self.mine(self.refused("start", "--tasks", "2", needles=["lib/b.txt"]).stdout)
        self.ok("check", *given)
        self.start("2")
        self.ok("check")
        self.assertEqual((self.project / "lib/b.txt").read_text(), "theirs\n")

    def test_parallel_wave_that_was_dropped(self):
        self.start()
        write(self.project / "lib/a.txt", "a coder in the wrong folder\n")
        self.refused("check")
        self.ok("clean", "--discard", "1", "--discard", "2")
        self.assertEqual(len(git(self.repo, "worktree", "list").splitlines()), 1)
        self.refused("start", "--tasks", "1,2", needles=["lib/a.txt"])

    def test_branch_made_by_the_coder(self):
        self.start("1")
        git(self.repo, "branch", "strange")
        self.ok("clean")
        self.refused("start", "--tasks", "2", needles=["strange"])
        git(self.repo, "branch", "-D", "strange")
        self.start("2")


class Merge(Base):
    def test_file_modes_are_kept(self):
        for name, mode in (("lib/a.txt", 0o600), ("lib/b.txt", 0o640)):
            (self.project / name).chmod(mode)
        trees = self.start()
        self.code(trees)
        (trees[2] / "lib/b.txt").chmod(0o755)
        self.wave()
        self.assertEqual(stat.S_IMODE((self.project / "lib/a.txt").stat().st_mode), 0o600)
        self.assertEqual(stat.S_IMODE((self.project / "lib/b.txt").stat().st_mode), 0o750)

    def test_skip_worktree_file_is_refused_before_anything_is_written(self):
        for flag in ("skip-worktree", "assume-unchanged"):
            with self.subTest(flag):
                trees = self.start()
                self.code(trees)
                git(self.repo, "update-index", "--" + flag, "lib/a.txt")
                write(self.project / "lib/a.txt", "only on this machine\n")
                before = tree(self.repo)
                self.ok("check", "--mine-git")
                self.refused("merge", needles=["lib/a.txt", "update-index --no-" + flag, str(trees[1])])
                self.assertEqual(tree(self.repo), before)
                self.assertEqual(self.phase(), "checked")
                self.ok("clean", "--discard", "1", "--discard", "2")
                self.refused("start", "--tasks", "1,2", needles=["lib/a.txt", "one at a time"], code=3)
                write(self.project / "lib/a.txt", "a\n")
                git(self.repo, "update-index", "--no-" + flag, "lib/a.txt")


class Sha256(Base):
    def test_a_wave_with_a_deletion_and_a_case_only_rename(self):
        first.shutil.rmtree(str(self.repo / ".git"))
        try:
            git(self.repo, "init", "-q", "-b", "main", "--object-format=sha256")
        except subprocess.CalledProcessError:
            self.skipTest("this git has no sha256 repos")
        git(self.repo, "add", "-A")
        git(self.repo, "commit", "-q", "-m", "first")
        trees = self.start()
        self.code(trees)
        os.rename(str(trees[1] / "lib/a.txt"), str(trees[1] / "lib/A.txt"))
        self.wave()
        self.assertIn("A.txt", os.listdir(str(self.project / "lib")))


class NearlyFull(Base):
    def test_git_error_on_a_nearly_full_disk_is_not_called_a_refusal(self):
        self.nested("vendor/empty", commit=False)
        proc = self.patched("import collections\n"
                            "free = collections.namedtuple('usage', 'total used free')(9, 9, 1000)\n"
                            "worktrees.shutil.disk_usage = lambda path: free\n")
        self.assertEqual(proc.returncode, 2, proc.stdout + proc.stderr)
        self.assertIn("disk is full", proc.stdout)


class Output(Base):
    def test_names_that_the_terminal_cannot_show(self):
        self.code(self.start())
        env = dict(os.environ, PYTHONIOENCODING="ascii")
        for command in ("check", "merge", "clean"):
            proc = subprocess.run([sys.executable, str(first.WORKTREES)] + self.args(command),
                                  capture_output=True, env=env)
            self.assertEqual(proc.returncode, 0, proc.stderr)


class Checkouts(Base):
    def test_two_checkouts_of_one_repo_do_not_share_refs(self):
        other = self.base / "other"
        git(self.repo, "worktree", "add", "-q", "-b", "side", str(other))
        here, there = self.project, other
        first_task = self.task_dir
        second_task = other / ".context/tasks" / TASK

        def at(project, task):
            self.project, self.task_dir = project, task

        at(there, second_task)
        self.write_tasks_in(second_task)
        theirs = self.start()
        at(here, first_task)
        self.start()
        refs = git(self.repo, "for-each-ref", "--format=%(refname)", "refs/flok").split()
        self.ok("clean")
        left = git(self.repo, "for-each-ref", "--format=%(refname)", "refs/flok").split()
        self.assertEqual(len(left) * 2, len(refs))
        at(there, second_task)
        write(theirs[1] / "lib/a.txt", "new\n")
        self.wave()
        self.assertEqual((other / "lib/a.txt").read_text(), "new\n")
        self.assertEqual(git(self.repo, "for-each-ref", "refs/flok"), "")

    def write_tasks_in(self, folder):
        write(folder / "02-architecture.md", "approved\n")
        self.task_dir = folder
        self.write_tasks()


class KilledInClean(first.Killed):
    """Not the inherited tests again: only a worktree that is half deleted."""

    def test_half_deleted_worktree_of_merged_work(self):
        self.prepare_checked()
        self.ok("merge")
        self.assertTrue(self.killed(1, "clean"))
        (self.project / ".flok/worktrees" / TASK / "t1/lib/a.txt").unlink()
        self.refused("start", "--tasks", "3", needles=["clean"], code=2)
        self.ok("clean")
        self.assert_merged()
        self.assert_nothing_left()


for _name in [n for n in dir(first.Killed) if n.startswith("test_")]:
    setattr(KilledInClean, _name, None)


class Beyond(Base):
    """What a coder can change besides files."""

    def test_branches_tags_and_config(self):
        for label, change, undo, needle in (
            ("branch", ["branch", "strange"], ["branch", "-D", "strange"], "refs/heads/strange"),
            ("tag", ["tag", "v9"], ["tag", "-d", "v9"], "refs/tags/v9"),
            ("config", ["config", "user.token", "s3cret"], ["config", "--unset", "user.token"], "user.token"),
        ):
            for wave in ("1,2", "1"):
                with self.subTest(label, wave=wave):
                    trees = self.start(wave)
                    git(trees.get(1, self.project), *change)
                    out = self.refused("check", needles=[needle, "--mine-git"]).stdout
                    self.assertNotIn("s3cret", out)
                    record = self.project / ".flok/worktrees" / TASK / "wave.json"
                    self.assertNotIn("s3cret", record.read_text())
                    self.ok("check", "--mine-git")
                    self.ok("clean")
                    git(self.repo, *undo)

    def status(self, **keys):
        data = {"stage": "coding_in_progress", "retry_count": 0, "checks": [], "history": [{"note": "a"}]}
        data.update(keys)
        write(self.task_dir / "status.json", json.dumps(data))

    def test_status_json_written_by_a_coder(self):
        self.status()
        for keys in ({"stage": "review_approved"}, {"checks": [{"wave": 1, "state": "finished"}]},
                     {"history": []}, {"retry_count": -1}):
            with self.subTest(keys):
                self.start()
                self.status(**keys)
                name = list(keys)[0]
                given = self.mine(self.refused("check", needles=["status.json", name]).stdout)
                self.ok("check", *given)
                self.ok("clean")
                self.status()
        self.start()
        write(self.task_dir / "status.json", "{ broken")
        self.refused("check", needles=["status.json"])

    def test_what_the_orchestrator_writes_there_during_a_wave_is_no_alarm(self):
        self.status(stage="architecture_approved")
        self.start()
        self.status(stage="coding_in_progress", retry_count=1, history=[{"note": "a"}, {"note": "retry 1"}])
        self.ok("check")


if __name__ == "__main__":
    unittest.main()
