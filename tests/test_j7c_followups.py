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
        start = helper.index("def flok_ref(")
        body = helper[start:helper.index("\ndef ", start + 1)]
        self.assertIn('"--no-deref"', body)
        self.assertIn('"symbolic-ref"', body)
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
