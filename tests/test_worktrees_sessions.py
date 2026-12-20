"""Tests for the recheck of F3: scripts/worktrees.py while other sessions, an
editor or a fetch use the same repo, and what must still be reported.

Run with: python3 -m unittest discover tests
Needs git on PATH. Standard library only.
"""
import json
import os
import shutil
import subprocess
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import test_worktrees as first  # noqa: E402
import test_worktrees_review as review  # noqa: E402

git, write, TASK = first.git, first.write, first.TASK


class Base(review.Base):
    def other(self, place=".claude/worktrees/o", branch="o", ignored=False):
        """A worktree of the same repo that another session works in."""
        if ignored:
            write(self.repo / ".git/info/exclude", ".claude/worktrees/\n")
        git(self.repo, "worktree", "add", "-q", "-b", branch, str(self.repo / place))
        return (self.repo / place).resolve()

    def commit(self, folder, text="theirs\n"):
        write(folder / "lib/other.txt", text)
        git(folder, "commit", "-q", "--allow-empty", "-am", text.strip())

    def upstream(self):
        """A remote that has the first commit, and a second clone of it."""
        up, clone = self.base / "up.git", self.base / "clone"
        git(self.base, "init", "-q", "--bare", "-b", "main", str(up))
        git(self.repo, "remote", "add", "origin", str(up))
        git(self.repo, "push", "-q", "origin", "main")
        git(self.repo, "fetch", "-q")
        git(self.base, "clone", "-q", str(up), str(clone))
        return clone


class OtherSessions(Base):
    """Whatever they do in their own worktree, the wave goes through."""

    def through(self, act, *waves):
        for wave in waves or ("1,2", "1"):
            with self.subTest(wave=wave):
                trees = self.start(wave)
                write(trees.get(1, self.project) / "lib/a.txt", "by the coder of %s\n" % wave)
                act(wave)
                self.ok("check")
                act(wave + " again")  # they do not stop for the merge
                if trees:
                    self.ok("merge")
                self.ok("clean")
                self.assertEqual((self.project / "lib/a.txt").read_text(), "by the coder of %s\n" % wave)
                self.assertEqual(git(self.repo, "for-each-ref", "refs/flok"), "")

    def test_edits_and_commits(self):
        for n, (place, ignored) in enumerate(((".claude/worktrees/o", False), ("deep/er/wt [1] é", False),
                                              ("../outside", False), (".claude/worktrees/i", True))):
            with self.subTest(place, ignored=ignored):
                other = self.other(place, "o%d" % n, ignored)

                def act(text):
                    self.commit(other, place + text)
                    write(other / "lib/a.txt", text)
                    write(other / "new.txt", text)
                self.through(act)
                self.assertEqual((other / "lib/a.txt").read_text(), "1 again")

    def test_worktree_made_and_removed_meanwhile(self):
        self.other()

        def act(text):
            if "again" in text:
                git(self.repo, "worktree", "remove", "--force", ".claude/worktrees/new")
                git(self.repo, "branch", "-D", "new")
            else:
                self.commit(self.other(".claude/worktrees/new", "new"))
        self.through(act)
        self.start()
        git(self.repo, "worktree", "remove", "--force", ".claude/worktrees/o")
        git(self.repo, "branch", "-D", "o")
        self.ok("check")

    def test_branch_that_stayed_when_its_worktree_went(self):
        self.start()
        self.commit(self.other())
        git(self.repo, "worktree", "remove", "--force", ".claude/worktrees/o")
        self.ok("check")

    def test_merged_branch_deleted(self):
        git(self.repo, "branch", "merged", "main")
        self.start()
        git(self.repo, "branch", "-D", "merged")
        self.ok("check")

    def test_worktree_that_comes_and_goes_during_one_snapshot(self):
        for command, before in (("start", []), ("check", ["start"])):
            with self.subTest(command):
                for step in before:
                    self.start()
                out = AtTheSameMoment.run_during(self, "<add -A", AtTheSameMoment.ADD, command, *(
                    [] if before else ["--tasks", "1,2"]), then=("<write-tree", AtTheSameMoment.GO))
                self.assertEqual(out.returncode, 0, out.stdout + out.stderr)
                self.ok("check"), self.ok("clean")

    def test_branches_switched_there(self):
        other = self.other()
        self.start()
        git(other, "switch", "-q", "-c", "second")
        git(other, "switch", "-q", "-c", "third")
        self.ok("check")

    def test_flok_in_a_linked_worktree_itself(self):
        main = self.repo
        linked = self.other(ignored=True)
        shutil.copytree(str(self.task_dir), str(linked / ".context/tasks" / TASK))
        self.repo = self.project = linked
        self.task_dir = linked / ".context/tasks" / TASK
        self.start()
        write(main / "lib/other.txt", "x\n")
        git(main, "commit", "-q", "-am", "in the main checkout")
        self.ok("check")
        git(linked, "commit", "-q", "--allow-empty", "-m", "here")
        self.refused("check", needles=["HEAD"])

    def test_stash_made_and_dropped_there(self):
        other = self.other(ignored=True)
        write(other / "lib/a.txt", "x\n")
        git(other, "stash")

        def act(text):
            git(other, "stash", "pop", "-q")
            write(other / "lib/a.txt", text)
            git(other, "stash", "push", "-q", "-m", "work: " + text)
        self.through(act)

    def test_stash_on_a_detached_head_there(self):
        git(self.repo, "worktree", "add", "-q", "--detach", "../outside")
        self.start()
        write(self.base / "outside/lib/a.txt", "x\n")
        git(self.base / "outside", "stash")
        self.ok("check")

    def test_not_in_the_snapshot(self):
        other = self.other()
        write(other / ".env.local", "KEY=1\n")
        self.start()
        main = next(r for r in git(self.repo, "for-each-ref", "--format=%(refname)", "refs/flok").split()
                    if r.endswith("/main"))
        self.assertNotIn(".claude", git(self.repo, "ls-tree", "-r", "--name-only", main))
        self.assertFalse((self.project / ".flok/worktrees" / TASK / "inner").exists())

    def test_sparse_checkout(self):
        git(self.repo, "stash", "push", "-q")
        git(self.repo, "sparse-checkout", "set", "lib", ".context")
        other = self.other()
        self.start()
        write(other / "lib/a.txt", "x\n")
        self.ok("check")

    def test_folder_that_differs_in_letter_case_is_not_theirs(self):
        other = self.other("wt/o")
        git(self.repo, "worktree", "lock", str(other))
        shutil.rmtree(str(other))
        write(self.project / "wt/O/mine.txt", "x\n")
        self.start()
        write(self.project / "wt/O/mine.txt", "stray\n")
        self.refused("check", needles=["wt/O/mine.txt"])

    def test_worktree_without_a_commit(self):
        try:
            git(self.repo, "worktree", "add", "-q", "--orphan", "-b", "empty", "fresh")
        except subprocess.CalledProcessError:
            self.skipTest("this git has no worktree add --orphan")
        self.start()
        self.ok("check")

    def test_worktree_that_was_committed_by_mistake(self):
        for ignored in (False, True):
            with self.subTest(ignored=ignored):
                name = "i" if ignored else "o"
                other = self.other(".claude/worktrees/" + name, name)
                git(self.repo, "add", ".claude/worktrees/" + name)
                if ignored:
                    write(self.repo / ".git/info/exclude", ".claude/worktrees/\n")
                self.start()
                self.commit(other)
                self.ok("check"), self.ok("clean")

    def test_worktree_of_a_repo_inside_this_one(self):
        inner = self.nested("pkg/inner")
        git(inner, "worktree", "add", "-q", "-b", "o", ".claude/worktrees/o")
        self.start()
        write(inner / ".claude/worktrees/o/in.txt", "theirs\n")
        self.ok("check")
        write(inner / "in.txt", "stray\n")
        self.refused("check", needles=["pkg/inner/in.txt"])

    def test_wave_open_since_the_version_before(self):
        """It has the other worktree in its record."""
        other = self.other()
        self.start()
        record = self.project / ".flok/worktrees" / TASK / "wave.json"
        data = json.loads(record.read_text())
        main = next(r for r in git(self.repo, "for-each-ref", "--format=%(refname)", "refs/flok").split()
                    if r.endswith("/main"))
        env = dict(os.environ, GIT_INDEX_FILE=str(self.base / "index"))

        def run(*args):
            return subprocess.run(first.GIT + list(args), cwd=str(self.repo), env=env, check=True,
                                  capture_output=True, encoding="utf-8").stdout.strip()
        run("read-tree", main)
        run("update-index", "--add", "--cacheinfo", "160000," + git(other, "rev-parse", "HEAD").strip()
            + ",.claude/worktrees/o")
        data["main"] = run("write-tree")
        data["inner"] = {".claude/worktrees/o": {"tree": git(other, "rev-parse", "HEAD^{tree}").strip()}}
        data.pop("others", None), data.pop("since", None)
        record.write_text(json.dumps(data))
        self.commit(other)
        self.ok("check"), self.ok("merge"), self.ok("clean")

    def test_task_that_owns_files_there(self):
        other = self.other()
        self.write_tasks(rows=[(1, "`.claude/worktrees/o/lib/a.txt`", "—"), (2, "`lib/b.txt`", "—")])
        for tasks in ("1,2", "1"):
            self.refused("start", "--tasks", tasks, needles=["task 1", ".claude/worktrees/o"], code=2)
        self.assert_nothing_left_but(other)

    def test_coder_that_puts_files_in_its_place(self):
        other = self.other()
        self.write_tasks(rows=[(1, "`.claude/`", "—"), (2, "`lib/b.txt`", "—")])
        trees = self.start()
        write(trees[1] / ".claude/worktrees/o/lib/a.txt", "by a coder\n")
        self.refused("check", needles=["task 1", ".claude/worktrees/o/lib/a.txt"])
        self.assertEqual((other / "lib/a.txt").read_text(), "a\n")

    def assert_nothing_left_but(self, other):
        self.assertEqual(git(self.repo, "for-each-ref", "refs/flok"), "")
        self.assertEqual(len(git(self.repo, "worktree", "list").splitlines()), 2)


class AtTheSameMoment(Base):
    """Another session adds or removes a worktree while a command runs."""

    RUN = """
import subprocess, sys
sys.path.insert(0, sys.argv[1])
import worktrees
repo, todo = sys.argv[2], [sys.argv[n:n + 2] for n in (3, 5) if sys.argv[n]]
real = worktrees.git
def git(cwd, *args, **options):
    def act(side):
        if todo and todo[0][0][0] == side and " ".join(map(str, args)).startswith(todo[0][0][1:]):
            subprocess.run(todo.pop(0)[1], shell=True, cwd=repo, check=True, capture_output=True)
    act("<")
    out = real(cwd, *args, **options)
    act(">")
    return out
worktrees.git = git
code = worktrees.main(sys.argv[7:])
sys.exit(99 if todo else code)
"""
    ADD = "git worktree add -q -b new .claude/worktrees/new"
    GO = "git worktree remove --force .claude/worktrees/new && git branch -D new"

    def run_during(self, when, do, command, *extra, then=("", "")):
        return subprocess.run(
            [sys.executable, "-c", AtTheSameMoment.RUN, str(first.SCRIPTS), str(self.repo), when, do] + list(then)
            + self.args(command, *extra), capture_output=True, encoding="utf-8", timeout=120)

    def during(self, when, do, command, *extra):
        proc = self.run_during(when, do, command, *extra)
        self.assertNotIn("rm -rf", proc.stdout)
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)

    def test_at_every_command(self):
        refs = "for-each-ref --format=%(objectname) %(refname)"
        for when in ("<add -A", ">add -A", "<write-tree", "<" + refs, ">" + refs):
            for do in (self.ADD, self.GO):
                for command, before in (("start", []), ("check", ["start"]), ("merge", ["start", "check"]),
                                        ("clean", ["start"])):
                    with self.subTest(when=when, do=do.split()[2], command=command):
                        # A failed case must not spoil the next one.
                        self.run_wt("clean", "--discard", "1", "--discard", "2"), self.run_wt("check", "--mine-git")
                        subprocess.run(self.GO, shell=True, cwd=str(self.repo), capture_output=True)
                        if do == self.GO:
                            subprocess.run(self.ADD, shell=True, cwd=str(self.repo), check=True, capture_output=True)
                        arguments = {"start": ["--tasks", "1,2"]}
                        for step in before:
                            self.ok(step, *arguments.get(step, []))
                        self.during(when, do, command, *arguments.get(command, []))
                        if command != "clean":
                            self.ok("clean")
                        self.assertEqual(git(self.repo, "for-each-ref", "refs/flok"), "")


class Ordinary(Base):
    def test_fetch(self):
        clone = self.upstream()
        write(clone / "new.txt", "x\n")
        git(clone, "tag", "old", "HEAD")
        git(clone, "add", "-A"), git(clone, "commit", "-q", "-m", "new"), git(clone, "tag", "-a", "v2", "-m", "v2")
        self.start()
        git(clone, "push", "-q", "origin", "main", "v2", "old")
        git(self.repo, "fetch", "-q", "--tags", "--prune")
        self.assertIn("v2", git(self.repo, "tag"))
        self.ok("check")
        git(clone, "push", "-q", "origin", ":old")
        git(self.repo, "fetch", "-q", "--prune", "--prune-tags")
        self.assertNotIn("old", git(self.repo, "tag"))
        self.ok("check")

    def test_fetch_into_a_branch(self):
        clone = self.upstream()
        self.start()
        git(clone, "commit", "-q", "--allow-empty", "-m", "new"), git(clone, "push", "-q", "origin", "main")
        git(self.repo, "fetch", "-q", "origin", "main:main")
        self.ok("check")

    def test_keys_an_editor_writes(self):
        self.start()
        for key in ("vscode-merge-base", "gk-merge-base", "gk-last-accessed", "gh-merge-base",
                    "github-pr-owner-number"):
            git(self.repo, "config", "branch.feature/a.b." + key, "origin/main")
        git(self.repo, "config", "remote.origin.gh-resolved", "base")
        self.ok("check")

    def test_config_of_a_branch_made_there(self):
        self.upstream()
        for gone in (False, True):
            with self.subTest(gone=gone):
                self.start()
                outside = self.other("../outside%d" % gone, "o%d" % gone)
                self.commit(outside)
                git(outside, "push", "-q", "-u", "origin", "HEAD")
                self.assertIn("branch.o%d.merge" % gone, git(self.repo, "config", "--local", "--list"))
                if gone:
                    git(self.repo, "worktree", "remove", "--force", str(outside))
                self.ok("check"), self.ok("clean")


class StillReported(Base):
    """With another session's worktree there as well."""

    def setUp(self):
        super().setUp()
        self.them = self.other()
        self.commit(self.them)

    def both(self, act, undo, *needles):
        for wave in ("1,2", "1"):
            with self.subTest(wave=wave):
                trees = self.start(wave)
                act(trees.get(1, self.project))
                self.commit(self.them, "during %s\n" % wave)
                out = self.refused("check", needles=needles).stdout
                self.assertNotIn("refs/heads/o", out)
                # Also after the wave was dropped and its worktrees are gone.
                self.ok("clean", *([] if wave == "1" else ["--discard", "1", "--discard", "2"]))
                self.refused("start", "--tasks", "2", needles=needles)
                undo()
                self.start("2")
                self.ok("check"), self.ok("clean")

    def test_branch_with_a_coders_commit(self):
        def act(folder):
            before = git(folder, "rev-parse", "HEAD").strip()
            branch = git(folder, "rev-parse", "--symbolic-full-name", "HEAD").strip()
            made = git(folder, "commit-tree", "HEAD^{tree}", "-p", "HEAD", "-m", "c").strip()
            git(folder, "checkout", "-q", "-b", "coder")
            git(folder, "reset", "-q", "--soft", made)  # commits, but leaves the developer's index alone
            if branch == "HEAD":
                git(folder, "checkout", "-q", "--detach", before)
            else:
                git(folder, "symbolic-ref", "HEAD", branch)
        self.both(act, lambda: git(self.repo, "branch", "-D", "coder"), "refs/heads/coder")

    def test_branch_the_coder_moved_or_deleted(self):
        tip = git(self.repo, "commit-tree", "HEAD^{tree}", "-p", "main", "-m", "only there").strip()
        git(self.repo, "branch", "mine", tip)

        def restore():
            git(self.repo, "branch", "-f", "mine", tip)

        def move(folder):
            git(folder, "branch", "-f", "mine", "HEAD")
        self.both(move, restore, "refs/heads/mine")
        self.both(lambda folder: git(folder, "branch", "-D", "mine"), restore, "refs/heads/mine")

    def test_tag_on_the_coders_commit(self):
        self.both(lambda folder: git(folder, "tag", "v9"), lambda: git(self.repo, "tag", "-d", "v9"), "refs/tags/v9")

    def test_this_checkouts_branch_and_head(self):
        self.start()
        git(self.repo, "checkout", "-q", "-b", "elsewhere")
        self.refused("check", needles=["checked-out branch"])
        git(self.repo, "checkout", "-q", "work")
        git(self.repo, "commit", "-q", "--allow-empty", "-m", "c")
        self.refused("check", needles=["HEAD", "refs/heads/work"])

    def test_config(self):
        self.start()
        git(self.repo, "config", "core.sshCommand", "x")
        git(self.repo, "config", "branch.work.remote", "evil")
        self.refused("check", needles=["core.sshcommand", "branch.work.remote"])

    def test_stash_here_and_by_a_coder(self):
        trees = self.start()
        write(trees[1] / "lib/a.txt", "x\n")
        git(trees[1], "stash")
        self.refused("check", needles=["stash"])
        self.ok("check", "--mine-git")
        git(self.repo, "stash", "drop", "-q", "stash@{1}")  # the developer's own
        self.refused("check", needles=["stash"])


class Messages(Base):
    def test_new_repo_is_named_but_no_command_deletes_it(self):
        self.nested("pkg/inner")
        for wave in ("1,2", "1"):
            for name in ("pkg/made by it's coder", "pkg/inner/made"):
                with self.subTest(wave=wave, name=name):
                    self.start(wave)
                    made = self.nested(name)
                    out = self.refused("check", needles=["main tree: %s changed" % name, "move or remove it",
                                                         "themselves", "check --mine "]).stdout
                    self.assertNotRegex(out, r"(?m)^\s*(rm|mv|git) ")
                    self.assertNotIn("rm -", out)
                    out = self.ok("clean", *([] if wave == "1" else ["--discard", "1", "--discard", "2"])).stdout
                    self.assertNotIn("rm -", out)
                    self.assertTrue((made / "in.txt").exists())
                    shutil.rmtree(str(made))  # the developer does
                    self.ok("check")

    def test_status_json_coder_progress(self):
        path = self.task_dir / "status.json"
        data = {"stage": "coding_in_progress", "retry_count": 0, "history": [],
                "coder_progress": {"total": 0, "done": 0}}
        write(path, json.dumps(data))
        self.start()
        write(path, json.dumps(dict(data, coder_progress={"total": 3, "done": 1})))
        self.ok("check")
        for wrong in (None, {"total": 1, "done": 3}, {"total": "x", "done": 0}, {"total": 3, "done": 1, "x": 1}):
            write(path, json.dumps(dict(data, coder_progress=wrong)))
            self.refused("check", needles=["coder_progress"])


class CleanWithoutASnapshot(Base):
    def refuse(self):
        """Makes git refuse a snapshot of the main tree."""
        return self.nested("half made", commit=False)

    def test_parallel_wave_can_be_dropped(self):
        self.code(self.start())
        bad = self.refuse()
        self.refused("clean", needles=["--discard 1"])
        out = self.ok("clean", "--discard", "1", "--discard", "2").stdout
        self.assertIn("could not", out)
        self.assertIn("half made", out)
        self.assertEqual(len(git(self.repo, "worktree", "list").splitlines()), 1)
        self.assertEqual(self.phase(), "unresolved")
        # Nothing slips into the next wave: it is looked at as soon as git can.
        write(self.project / "lib/other.txt", "stray\n")
        self.refused("start", "--tasks", "1,2", needles=["half made"], code=2)
        shutil.rmtree(str(bad))
        self.refused("start", "--tasks", "1,2", needles=["lib/other.txt"])
        write(self.project / "lib/other.txt", "other\n")
        self.start()

    def test_wave_of_one(self):
        self.start("1")
        write(self.project / "lib/a.txt", "the coder's own file\n")
        bad = self.refuse()
        self.ok("clean")
        self.ok("clean")  # still not possible to look, and no error
        shutil.rmtree(str(bad))
        self.start("2")
        self.assertEqual((self.project / "lib/a.txt").read_text(), "the coder's own file\n")

    def test_accepted_afterwards(self):
        self.start()
        bad = self.refuse()
        write(self.project / "lib/other.txt", "theirs\n")
        self.ok("clean", "--discard", "1", "--discard", "2")
        shutil.rmtree(str(bad))
        given = self.mine(self.refused("check", needles=["lib/other.txt"]).stdout)
        self.ok("check", *given)
        self.assert_nothing_left()


if __name__ == "__main__":
    unittest.main()
