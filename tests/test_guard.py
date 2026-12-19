"""Acceptance tests for milestone F2: the PreToolUse guard hook.

Feeds the hook inputs in tests/fixtures/hook-inputs/cases.json to
hooks/guard.py on stdin and checks the result. A blocked call is exit code 2
with the reason on stderr; an allowed call is exit code 0. Every case runs in
its own temp git repo with a local bare remote, so nothing is ever pushed
anywhere real, and the guard itself never runs the command it is judging.

Run with: python3 -m unittest discover tests
Needs git on PATH. Standard library only.
"""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
GUARD = ROOT / "hooks" / "guard.py"
HOOKS_JSON = ROOT / "hooks" / "hooks.json"
CASES = ROOT / "tests" / "fixtures" / "hook-inputs" / "cases.json"

GIT = ["git", "-c", "user.name=flok-test", "-c", "user.email=test@example.invalid"]


def git(cwd, *args):
    subprocess.run(
        GIT + list(args),
        cwd=str(cwd),
        check=True,
        capture_output=True,
        text=True,
    )


def load_cases():
    return json.loads(CASES.read_text(encoding="utf-8"))["cases"]


def substitute(value, mapping):
    if isinstance(value, str):
        for key, replacement in mapping.items():
            value = value.replace(key, replacement)
        return value
    if isinstance(value, dict):
        return {k: substitute(v, mapping) for k, v in value.items()}
    if isinstance(value, list):
        return [substitute(v, mapping) for v in value]
    return value


class GuardCases(unittest.TestCase):
    def make_world(self, setup):
        """A temp folder holding repo/, origin.git, scratch/ and outside/."""
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        base = Path(tmp.name).resolve()
        repo, remote = base / "repo", base / "origin.git"
        scratch, outside = base / "scratch", base / "outside"
        for folder in (repo, scratch, outside, base / "sibling"):
            folder.mkdir()
        git(base, "init", "-q", "--bare", "-b", "main", str(remote))
        git(repo, "init", "-q", "-b", "main")
        (repo / "sub").mkdir()
        (repo / "sub" / "a.txt").write_text("a\n")
        (repo / "src").mkdir()
        (repo / "src" / "index.js").write_text("'use strict';\n")
        (repo / "build").mkdir()
        (repo / "build" / "out.txt").write_text("x\n")
        git(repo, "add", "-A")
        git(repo, "commit", "-q", "-m", "first")
        git(repo, "remote", "add", "origin", str(remote))
        git(repo, "push", "-q", "-u", "origin", "main")
        git(repo, "checkout", "-q", "-b", "feature")
        (repo / "sub" / "b.txt").write_text("b\n")
        git(repo, "add", "-A")
        git(repo, "commit", "-q", "-m", "second, not pushed")

        if setup.get("pushed"):
            git(repo, "push", "-q", "-u", "origin", "feature")
        if setup.get("branch"):
            git(repo, "checkout", "-q", setup["branch"])

        task = setup.get("task", "active")
        if task != "none":
            folder = repo / ".context" / "tasks" / "2026-12-19-demo"
            folder.mkdir(parents=True)
            stage = "shipped" if task == "shipped" else "coding_in_progress"
            (folder / "status.json").write_text(json.dumps({"stage": stage}))
            (repo / ".context" / "active-task.txt").write_text("2026-12-19-demo\n")
        return repo, scratch, outside

    def run_guard(self, case):
        setup = case.get("setup", {})
        repo, scratch, outside = self.make_world(setup)
        mapping = {
            "{{REPO}}": str(repo),
            "{{SCRATCH}}": str(scratch),
            "{{OUTSIDE}}": str(outside),
        }
        cwd = repo / setup["cwd"] if setup.get("cwd") else repo
        payload = {
            "session_id": "test-session",
            "transcript_path": str(outside / "transcript.jsonl"),
            "cwd": str(cwd),
            "scratchpad_dir": str(scratch),
            "permission_mode": "acceptEdits",
            "hook_event_name": "PreToolUse",
            "tool_use_id": "toolu_test",
        }
        payload.update(substitute(case["input"], mapping))
        env = {k: v for k, v in os.environ.items() if k != "CLAUDE_PROJECT_DIR"}
        if setup.get("project_dir"):
            env["CLAUDE_PROJECT_DIR"] = str(repo)
        head_before = subprocess.run(
            ["git", "rev-parse", "HEAD"], cwd=str(repo), capture_output=True, text=True
        ).stdout
        proc = subprocess.run(
            [sys.executable, str(GUARD)],
            input=json.dumps(payload),
            capture_output=True,
            text=True,
            cwd=str(cwd),
            env=env,
            timeout=30,
        )
        head_after = subprocess.run(
            ["git", "rev-parse", "HEAD"], cwd=str(repo), capture_output=True, text=True
        ).stdout
        self.assertEqual(head_before, head_after, "the guard changed the repo")
        return proc

    def test_there_are_enough_cases(self):
        cases = load_cases()
        self.assertGreaterEqual(len(cases), 12)
        commands = [c["input"]["tool_input"].get("command") for c in cases]
        paths = [c["input"]["tool_input"].get("file_path") for c in cases]
        expect = {c["input"]["tool_input"].get("command"): c["expect"] for c in cases}
        # The five the milestone spec names.
        self.assertEqual(expect["git push origin flok-f2"], "allow")
        self.assertEqual(expect["git push -f origin feature"], "block")
        self.assertEqual(expect["rm -rf /tmp/x"], "block")
        self.assertIn("git push origin main", commands)
        self.assertIn("../outside.txt", paths)

    def test_cases(self):
        for case in load_cases():
            with self.subTest(case=case["name"]):
                proc = self.run_guard(case)
                if case["expect"] == "block":
                    self.assertEqual(
                        proc.returncode, 2,
                        "expected a block (exit 2), got %d; stderr: %s"
                        % (proc.returncode, proc.stderr),
                    )
                    self.assertIn("flok guard", proc.stderr)
                    # A blocked call explains why, in a sentence.
                    self.assertGreater(len(proc.stderr.strip()), 30)
                else:
                    self.assertEqual(
                        proc.returncode, 0,
                        "expected the call to be allowed, got exit %d; stderr: %s"
                        % (proc.returncode, proc.stderr),
                    )

    def test_other_tools_are_ignored(self):
        case = {
            "name": "read outside the repo",
            "input": {"tool_name": "Read", "tool_input": {"file_path": "/etc/hosts"}},
        }
        self.assertEqual(self.run_guard(case).returncode, 0)

    def test_input_that_is_not_json_does_not_block(self):
        proc = subprocess.run(
            [sys.executable, str(GUARD)],
            input="not json",
            capture_output=True,
            text=True,
            timeout=30,
        )
        self.assertNotEqual(proc.returncode, 2)


class HookWiring(unittest.TestCase):
    def test_hooks_json_runs_the_guard_before_bash_write_and_edit(self):
        config = json.loads(HOOKS_JSON.read_text(encoding="utf-8"))
        entries = config["hooks"]["PreToolUse"]
        covered = set()
        for entry in entries:
            runs_guard = False
            for hook in entry.get("hooks", []):
                self.assertEqual(hook.get("type"), "command")
                line = " ".join([str(hook.get("command", ""))] + [str(a) for a in hook.get("args", [])])
                if "guard.py" in line:
                    self.assertIn("${CLAUDE_PLUGIN_ROOT}", line)
                    runs_guard = True
            if runs_guard:
                covered |= set(str(entry.get("matcher", "")).split("|"))
        self.assertTrue({"Bash", "Write", "Edit"} <= covered, covered)

    def test_guard_is_standard_library_only(self):
        # The hook runs on whatever python3 the developer has; it cannot
        # depend on anything installed.
        allowed = {"json", "os", "re", "shlex", "subprocess", "sys", "pathlib"}
        imported = set()
        for line in GUARD.read_text(encoding="utf-8").splitlines():
            parts = line.split()
            if len(parts) >= 2 and parts[0] in ("import", "from") and not line.startswith(" "):
                imported.add(parts[1].split(".")[0])
        self.assertTrue(imported <= allowed, sorted(imported - allowed))


if __name__ == "__main__":
    unittest.main()
