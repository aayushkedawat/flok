"""Tests for the findings of the F3 review: the guard also stops a snapshot
that is pushed under another name.

Run with: python3 -m unittest discover tests
"""
import os
import subprocess
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import test_worktrees as waves  # noqa: E402

git = waves.git


class PushOfASnapshot(waves.Base):
    def guard(self, command, cwd=None):
        env = dict(os.environ, CLAUDE_PROJECT_DIR=str(self.project))
        data = {"cwd": str(cwd or self.project), "hook_event_name": "PreToolUse",
                "tool_name": "Bash", "tool_input": {"command": command}}
        return subprocess.run([sys.executable, str(waves.ROOT / "hooks/guard.py")],
                              input=waves.json.dumps(data), env=env, cwd=str(self.project),
                              capture_output=True, encoding="utf-8", timeout=60)

    def test_under_any_name(self):
        waves.write(self.project / ".context/active-task.txt", waves.TASK)
        remote = self.base / "remote.git"
        git(self.repo, "init", "-q", "--bare", str(remote))
        git(self.repo, "remote", "add", "origin", str(remote))
        trees = self.start()
        sha = git(self.repo, "for-each-ref", "--format=%(objectname)", "refs/flok").split()[0]
        git(self.repo, "branch", "carrier", sha)
        inner = self.repo / ".git/worktrees/t1"
        self.assertTrue(inner.is_dir())
        for command in (
            "git push origin %s:refs/heads/x" % sha,
            "git push origin %s:refs/heads/x" % sha[:12],
            "git push origin carrier",
            "git --git-dir='%s' push origin HEAD:refs/heads/x" % inner,
            "git --git-dir '%s' push origin HEAD:refs/heads/x" % inner,
        ):
            with self.subTest(command):
                proc = self.guard(command)
                self.assertEqual(proc.returncode, 2, proc.stderr)
                self.assertIn("snapshot", proc.stderr)
        for command in ("git push origin work", "git push", "git push -u origin HEAD",
                        "git --git-dir=.git push origin work", "git push origin :gone"):
            with self.subTest(command):
                self.assertEqual(self.guard(command).returncode, 0)
        for key, value in (("push", "refs/*:refs/*"), ("mirror", "true")):
            with self.subTest(key):
                git(self.repo, "config", "remote.origin." + key, value)
                self.assertEqual(self.guard("git push").returncode, 2)
                self.assertEqual(self.guard("git push origin").returncode, 2)
                git(self.repo, "config", "--unset", "remote.origin." + key)
        self.assertTrue(trees)


if __name__ == "__main__":
    unittest.main()
