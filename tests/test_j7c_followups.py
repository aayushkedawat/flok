"""J7c follow-ups, found by walking fix mode under a guard that runs agentpack.json.

1. No `rg` pattern in the manifest: some of its options start programs.
2. The script patterns are bound to the pack (`python3 ${pack}/scripts/...`),
   so a script of the same name in the user's repo never matches. Every
   command line in commands/*.md and agents/*.md that runs one of the
   plugin's scripts fits a pattern once ${CLAUDE_PLUGIN_ROOT} is filled in,
   with its quotes as written (the guard fills in ${pack} and accepts the
   path with or without quotes).
3. Every `git update-ref` on refs/flok/ goes through one helper that uses
   --no-deref and refuses a symbolic ref there, so a planted
   "ref: refs/heads/main" never moves or deletes main.
4. With packed-refs locked (as under that guard, where refs cannot be
   deleted) a whole fix task still runs, unlock and a new lock included.

Run with: python3 -m unittest discover tests
Needs git on PATH. Standard library only.
"""
import json
import re
import subprocess
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import test_repro  # noqa: E402
import test_static_j7c  # noqa: E402
import test_worktrees  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
PACK_ROOT = "/opt/packs/flok"
PLUGIN_CALL = re.compile(r'python3 "\$\{CLAUDE_PLUGIN_ROOT\}/[^`\n]*')
BOUND = re.compile(r"^python3 \$\{pack\}/(scripts|hooks)/[a-z_]+\.py \*$")


def fits(pattern, command, pack=PACK_ROOT):
    """True if the guard's pattern matches the command: ${pack} is the pack's
    folder, written with or without quotes around the whole path."""
    m = re.search(r"\$\{pack\}(\S*)", pattern)
    if not m:
        return test_static_j7c.allows(pattern, command)
    path = pack + m.group(1)
    return any(test_static_j7c.allows(pattern[:m.start()] + "\0" + pattern[m.end():], c)
               for c in (command.replace(path, "\0", 1), command.replace('"%s"' % path, "\0", 1)))


def plugin_command_lines():
    """(file, command) for every command line that runs a script of the plugin."""
    for f in sorted((ROOT / "commands").glob("*.md")) + sorted((ROOT / "agents").glob("*.md")):
        for m in PLUGIN_CALL.finditer(f.read_text(encoding="utf-8")):
            yield f, m.group(0).rstrip().replace("${CLAUDE_PLUGIN_ROOT}", PACK_ROOT)


def git(cwd, *args, check=True):
    return subprocess.run(test_repro.GIT + list(args), cwd=str(cwd), capture_output=True, text=True,
                          check=check).stdout.strip()


class Patterns(unittest.TestCase):
    def setUp(self):
        self.pack = test_static_j7c.pack()

    def test_no_rg_pattern(self):
        for name, pattern in test_static_j7c.shell_patterns(self.pack):
            with self.subTest(block=name, pattern=pattern):
                self.assertNotEqual(pattern.split()[0], "rg")
                self.assertNotIn("rg ", pattern)

    def test_script_patterns_are_bound_to_the_pack(self):
        scripts = [p for _n, p in test_static_j7c.shell_patterns(self.pack) if p.startswith("python3")]
        self.assertEqual(len(scripts), 7)
        for pattern in scripts:
            with self.subTest(pattern=pattern):
                self.assertRegex(pattern, BOUND)
                self.assertNotIn("*/", pattern)

    def test_the_guard_model_both_sides(self):
        pattern = "python3 ${pack}/scripts/repro.py *"
        self.assertTrue(fits(pattern, 'python3 "%s/scripts/repro.py" begin --task-dir x' % PACK_ROOT))
        self.assertTrue(fits(pattern, "python3 %s/scripts/repro.py begin --task-dir x" % PACK_ROOT))
        self.assertFalse(fits(pattern, "python3 scripts/repro.py begin --task-dir x"))
        self.assertFalse(fits(pattern, 'python3 "/home/x/repo/scripts/repro.py" begin'))
        self.assertFalse(fits(pattern, "python3 /home/x/repo/scripts/repro.py begin"))
        self.assertFalse(fits(pattern, "python3 %s/../repo/scripts/repro.py begin" % PACK_ROOT))
        self.assertFalse(fits(pattern, "python3 %s/scripts/repro.py.bak x" % PACK_ROOT))
        self.assertFalse(fits(pattern, 'python3 "%s/scripts/review_gate.py" --task-dir x' % PACK_ROOT))

    def test_every_plugin_command_line_fits_a_pattern(self):
        agents = {a["path"]: a["permissions"]["shell"] for a in self.pack["agents"]}
        lines = list(plugin_command_lines())
        self.assertGreater(len(lines), 15)
        for f, command in lines:
            rel = f.relative_to(ROOT).as_posix()
            shell = agents.get(rel, self.pack["permissions"]["shell"])
            with self.subTest(file=rel, command=command):
                fitted = any(fits(p, command) for p in shell)
                self.assertEqual(fitted, "/scripts/worktrees.py" not in command, command)


class SymbolicRefs(test_repro.Project):
    """A planted symbolic ref under refs/flok/repro/ never moves or deletes main."""

    def refs(self):
        found = git(self.repo, "for-each-ref", "--format=%(refname)", "refs/flok/").split()
        self.assertTrue(found)
        return found[0].rsplit("/", 1)[0] + "/"

    def plant(self, ref):
        git(self.repo, "symbolic-ref", ref, "refs/heads/" + self.branch)

    def setUp(self):
        super().setUp()
        self.branch = git(self.repo, "symbolic-ref", "--short", "HEAD")
        self.main = git(self.repo, "rev-parse", "refs/heads/" + self.branch)

    def assert_main_untouched(self):
        self.assertEqual(git(self.repo, "rev-parse", "--verify", "-q", "refs/heads/" + self.branch, check=False),
                         self.main)

    def test_run_refuses_a_symbolic_base(self):
        self.begin_and_write()
        base = self.refs() + "base"
        self.plant(base)
        proc = self.run_repro(expect="Expected: 11")
        self.assertEqual(proc.returncode, 2, proc.stdout + proc.stderr)
        self.assertIn("symbolic", proc.stderr)
        self.assertIn(base, proc.stderr)
        self.assert_main_untouched()
        self.assertEqual(git(self.repo, "symbolic-ref", base), "refs/heads/" + self.branch)

    def test_unlock_refuses_a_symbolic_base_and_changes_nothing(self):
        self.begin_and_write()
        self.assertEqual(self.run_repro(expect="Expected: 11").returncode, 0)
        base = self.refs() + "base"
        git(self.repo, "update-ref", "-d", base)
        self.plant(base)
        proc = self.repro("unlock")
        self.assertEqual(proc.returncode, 2, proc.stdout + proc.stderr)
        self.assertIn("symbolic", proc.stderr)
        self.assert_main_untouched()
        self.assertTrue((self.task_dir / "repro.json").is_file())

    def test_a_plain_ref_still_works(self):
        self.begin_and_write()
        self.assertEqual(self.run_repro(expect="Expected: 11").returncode, 0)
        self.assertEqual(self.repro("unlock").returncode, 0)
        self.assert_main_untouched()


class SymbolicWaveRefs(test_worktrees.Base):
    """The same for the wave refs worktrees.py keeps under refs/flok/<task>/."""

    def main_ref(self):
        return git(self.repo, "rev-parse", "--verify", "-q", "refs/heads/main", check=False)

    def test_start_refuses_a_symbolic_ref(self):
        before = self.main_ref()
        git(self.repo, "symbolic-ref", "refs/flok/%s/main" % test_worktrees.TASK, "refs/heads/main")
        proc = self.run_wt("start", "--tasks", "1,2")
        self.assertNotEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.assertIn("symbolic", proc.stdout + proc.stderr)
        self.assertEqual(self.main_ref(), before)

    def test_clean_refuses_a_symbolic_ref(self):
        before = self.main_ref()
        self.start()
        ref = "refs/flok/%s/base" % test_worktrees.TASK
        git(self.repo, "update-ref", "-d", ref)
        git(self.repo, "symbolic-ref", ref, "refs/heads/main")
        proc = self.run_wt("clean")
        self.assertNotEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.assertIn("symbolic", proc.stdout + proc.stderr)
        self.assertEqual(self.main_ref(), before)


class OneWayToARef(unittest.TestCase):
    def test_every_update_ref_goes_through_the_helper(self):
        helper = (ROOT / "scripts" / "worktrees.py").read_text(encoding="utf-8")

        def function(name):
            start = helper.index("def %s(" % name)
            return helper[start:helper.index("\ndef ", start + 1)]

        body = function("flok_ref")
        self.assertIn('"--no-deref"', body)
        self.assertIn("ref_problem(top, ref)", body)
        problem = function("ref_problem")
        self.assertIn('"symbolic-ref"', problem)
        self.assertIn("linked_part(top, ref)", problem)
        self.assertIn("os.path.islink", function("linked_part"))
        # hooks/guard.py names update-ref only to judge an agent's command; it runs no git that writes.
        files = sorted((ROOT / "scripts").glob("*.py")) + [f for f in sorted((ROOT / "hooks").glob("*.py"))
                                                         if f.name != "guard.py"]
        guard = (ROOT / "hooks" / "guard.py").read_text(encoding="utf-8")
        self.assertNotIn('"update-ref", ', guard.replace('("update-ref", "replace")', ""))
        for f in files:
            text = f.read_text(encoding="utf-8")
            if f.name == "worktrees.py":
                text = text.replace(body, "")
            with self.subTest(file=f.name):
                self.assertNotIn('"update-ref"', text)


class PackedRefsLocked(test_repro.Project):
    """Refs cannot be deleted while packed-refs is locked; fix mode does not need to."""

    def test_a_whole_fix_task_with_an_unlock_runs(self):
        lock = self.repo / ".git" / "packed-refs.lock"
        lock.write_text("")
        self.addCleanup(lambda: lock.exists() and lock.unlink())
        self.begin_and_write()
        self.assertEqual(self.run_repro(expect="Expected: 11").returncode, 0)
        proc = self.repro("unlock")
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.assertFalse((self.task_dir / "repro.json").exists())
        run = self.run_repro(expect="Expected: 11")
        self.assertEqual(run.returncode, 0, run.stdout + run.stderr)
        anchor = json.loads(run.stdout)["anchor"]
        (self.repo / test_repro.SERVICE).write_text(
            test_repro.SERVICE_TEXT.replace("items.length - 1", "items.length"), encoding="utf-8")
        self.runner("jest-passed.json", 0)
        verify = self.repro("verify", "--anchor", anchor)
        self.assertEqual(verify.returncode, 0, verify.stdout + verify.stderr)
        self.assertTrue(lock.exists())


if __name__ == "__main__":
    unittest.main()


SCRIPTS = ROOT / "scripts"


def branches(repo):
    return git(repo, "for-each-ref", "--format=%(refname) %(objectname)", "refs/heads")


def link_folder(repo, prefix, to):
    """Make .git/<prefix> (a folder under refs/flok/) a symlink to `to`, moving what it held away."""
    folder = repo / ".git" / prefix.rstrip("/")
    folder.parent.mkdir(parents=True, exist_ok=True)
    if folder.exists():
        folder.rename(folder.with_name(folder.name + ".moved"))
    folder.symlink_to(to)


class LinkedRefFolders(test_repro.Project):
    """A symlinked folder from refs/flok/ down to a ref is refused before anything changes."""

    def setUp(self):
        super().setUp()
        self.branch = git(self.repo, "symbolic-ref", "--short", "HEAD")
        git(self.repo, "branch", "base")  # a branch a linked folder would reach as .../base
        git(self.repo, "branch", "begin")
        self.before = branches(self.repo)

    def prefix(self):
        found = git(self.repo, "for-each-ref", "--format=%(refname)", "refs/flok/").split()
        return found[0].rsplit("/", 1)[0] + "/"

    def refused(self, proc, why="symbolic link"):
        self.assertEqual(proc.returncode, 2, proc.stdout + proc.stderr)
        self.assertIn(why, proc.stderr)
        self.assertIn("Nothing was changed", proc.stderr)
        self.assertEqual(branches(self.repo), self.before)

    def test_run_refuses_a_linked_task_folder(self):
        self.begin_and_write()
        link_folder(self.repo, self.prefix(), "../../heads")
        self.refused(self.run_repro(expect="Expected: 11"))
        self.assertFalse((self.task_dir / "repro.json").exists())
        self.assertFalse(list((self.task_dir / "repro").glob("run-*")))

    def test_run_refuses_a_linked_refs_flok(self):
        self.begin_and_write()
        link_folder(self.repo, "refs/flok", "heads")
        self.refused(self.run_repro(expect="Expected: 11"))
        self.assertFalse((self.task_dir / "repro.json").exists())

    def test_begin_refuses_a_linked_repro_folder(self):
        link_folder(self.repo, "refs/flok/repro", "../heads")
        self.refused(self.repro("begin"))
        self.assertFalse((self.task_dir / "repro" / "begin.json").exists())

    def test_unlock_refuses_a_linked_task_folder(self):
        self.begin_and_write()
        self.assertEqual(self.run_repro(expect="Expected: 11").returncode, 0)
        link_folder(self.repo, self.prefix(), "../../heads")
        self.refused(self.repro("unlock"))
        self.assertTrue((self.task_dir / "repro.json").is_file())

    def test_a_symbolic_base_is_refused_before_the_runs(self):
        self.begin_and_write()
        git(self.repo, "symbolic-ref", self.prefix() + "base", "refs/heads/" + self.branch)
        self.refused(self.run_repro(expect="Expected: 11"), why="symbolic ref")
        self.assertFalse(list((self.task_dir / "repro").glob("run-*")))


class LinkedWaveFolders(test_worktrees.Base):
    PREFIX_REF = "refs/flok/%s" % test_worktrees.TASK

    def setUp(self):
        super().setUp()
        self.branches = branches(self.repo)

    def refused(self, proc, why="symbolic link"):
        self.assertNotEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.assertIn(why, proc.stdout + proc.stderr)
        self.assertIn("Nothing was changed", proc.stdout + proc.stderr)
        self.assertEqual(branches(self.repo), self.branches)

    def wave_folder(self):
        return self.project / ".flok" / "worktrees" / test_worktrees.TASK

    def test_start_refuses_a_linked_task_folder(self):
        link_folder(self.repo, self.PREFIX_REF, "../heads")
        self.refused(self.run_wt("start", "--tasks", "1,2"))
        self.assertFalse(self.wave_folder().exists())

    def test_start_refuses_a_symbolic_ref_before_any_change(self):
        git(self.repo, "symbolic-ref", self.PREFIX_REF + "/main", "refs/heads/main")
        self.refused(self.run_wt("start", "--tasks", "1,2"), why="symbolic ref")
        self.assertFalse(self.wave_folder().exists())
        self.assertEqual(git(self.repo, "for-each-ref", "--format=%(refname)", "refs/flok/"),
                         self.PREFIX_REF + "/main")

    def test_clean_refuses_a_linked_task_folder(self):
        trees = self.start()
        self.branches = branches(self.repo)
        link_folder(self.repo, self.PREFIX_REF, "../heads")
        self.refused(self.run_wt("clean"))
        for path in trees.values():
            self.assertTrue(path.is_dir(), path)

    def test_clean_refuses_a_symbolic_ref_before_any_change(self):
        trees = self.start()
        ref = self.PREFIX_REF + "/base"
        git(self.repo, "update-ref", "-d", ref)
        git(self.repo, "symbolic-ref", ref, "refs/heads/main")
        self.refused(self.run_wt("clean"), why="symbolic ref")
        for path in trees.values():
            self.assertTrue(path.is_dir(), path)


class LinkedWorktreeAndReftable(unittest.TestCase):
    """The helper looks in the common git folder of a linked worktree, and adds nothing on reftable."""

    def setUp(self):
        import tempfile
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name).resolve()
        sys.path.insert(0, str(SCRIPTS))
        import worktrees
        self.wt = worktrees

    def repo(self, *init):
        repo = self.base / "repo"
        repo.mkdir()
        git(repo, "init", "-q", *init)
        git(repo, "commit", "-q", "--allow-empty", "-m", "first")
        return repo, git(repo, "rev-parse", "HEAD")

    def test_a_linked_folder_in_the_common_git_folder(self):
        repo, head = self.repo()
        linked = self.base / "linked"
        git(repo, "worktree", "add", "-q", "--detach", str(linked))
        before = branches(repo)
        link_folder(repo, "refs/flok/t", "../heads")
        for call in (lambda: self.wt.flok_ref(linked, "refs/flok/t/main", head),
                     lambda: self.wt.flok_ref(linked, "refs/flok/t/main"),
                     lambda: self.wt.flok_refs_safe(linked, "refs/flok/t/")):
            with self.assertRaises(self.wt.SymbolicRef) as caught:
                call()
            self.assertIn("symbolic link", str(caught.exception))
        self.assertEqual(branches(repo), before)

    def test_reftable(self):
        version = git(self.base, "--version")
        repo, head = None, None
        try:
            repo, head = self.repo("--ref-format=reftable")
        except subprocess.CalledProcessError:
            self.skipTest("this git has no reftable (%s)" % version)
        self.assertEqual(git(repo, "rev-parse", "--show-ref-format"), "reftable")
        self.wt.flok_refs_safe(repo, "refs/flok/t/")
        self.wt.flok_ref(repo, "refs/flok/t/main", head)
        self.assertEqual(git(repo, "rev-parse", "refs/flok/t/main"), head)
        self.wt.flok_ref(repo, "refs/flok/t/main")
        self.assertEqual(git(repo, "for-each-ref", "refs/flok/"), "")
