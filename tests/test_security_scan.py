"""Acceptance tests for milestone F4: the pattern scan that runs before the
security agent (scripts/security_scan.py).

Every case runs in its own temporary git repo. The scan reads the lines a
change adds, from a base commit to the working tree (uncommitted and untracked
files included), and reports each hit with its file and line.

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
SCAN = ROOT / "scripts" / "security_scan.py"
DETECT = ROOT / "scripts" / "detect_profile.py"
SEED = ROOT / "tests" / "fixtures" / "smoke-f4" / "seed-security" / "src" / "auth" / "auth.controller.ts"
GIT = ["git", "-c", "user.name=flok-test", "-c", "user.email=test@example.invalid",
       "-c", "commit.gpgsign=false", "-c", "init.defaultBranch=main"]
TASK = "2026-12-21-scan"


def git(cwd, *args):
    return subprocess.run(GIT + list(args), cwd=str(cwd), check=True, capture_output=True, text=True).stdout


class Scan(unittest.TestCase):
    stack_files = {"package.json": json.dumps({"name": "x", "dependencies": {"@nestjs/core": "11.2.14"}},
                                              indent=2) + "\n"}

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.repo = Path(tmp.name).resolve() / "repo"
        self.repo.mkdir()
        for name, text in self.stack_files.items():
            (self.repo / name).write_text(text, encoding="utf-8")
        (self.repo / "src").mkdir()
        (self.repo / "src" / "keep.ts").write_text("export const a = 1;\n", encoding="utf-8")
        git(self.repo, "init", "-q")
        git(self.repo, "add", "-A")
        git(self.repo, "commit", "-q", "-m", "base")
        self.task_dir = self.repo / ".context" / "tasks" / TASK
        self.task_dir.mkdir(parents=True)
        (self.task_dir / "status.json").write_text(json.dumps({"stage": "review_in_progress"}))
        (self.repo / ".flok").mkdir()
        profile = subprocess.run([sys.executable, str(DETECT), str(self.repo)], capture_output=True,
                                 text=True, check=True).stdout
        (self.repo / ".flok" / "profile.json").write_text(profile, encoding="utf-8")

    def scan(self, *extra, cwd=None):
        proc = subprocess.run(
            [sys.executable, str(SCAN), "--task-dir", ".context/tasks/" + TASK] + list(extra),
            cwd=str(cwd or self.repo), capture_output=True, text=True, timeout=60)
        return proc

    def hits(self, *extra):
        proc = self.scan(*extra)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        return json.loads(proc.stdout)["hits"]

    def write(self, path, text):
        target = self.repo / path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(text, encoding="utf-8")

    def where(self, hits):
        return sorted((h["rule"], h["severity"], h["file"], h["line"]) for h in hits)


class Seeded(Scan):
    def test_the_seed_is_found_with_file_and_line_uncommitted(self):
        self.write("src/auth/auth.controller.ts", SEED.read_text(encoding="utf-8"))
        hits = self.hits()
        found = {(h["file"], h["line"]): h for h in hits}
        self.assertIn(("src/auth/auth.controller.ts", 4), found, hits)
        self.assertIn(("src/auth/auth.controller.ts", 10), found, hits)
        self.assertEqual(found[("src/auth/auth.controller.ts", 4)]["severity"], "BLOCKER")
        self.assertIn(found[("src/auth/auth.controller.ts", 10)]["severity"], ("BLOCKER", "MAJOR"))

    def test_the_seed_is_found_on_a_branch_against_main(self):
        git(self.repo, "checkout", "-q", "-b", "feature")
        self.write("src/auth/auth.controller.ts", SEED.read_text(encoding="utf-8"))
        git(self.repo, "add", "-A")
        git(self.repo, "commit", "-q", "-m", "auth")
        hits = self.hits("--base", "main")
        lines = {(h["file"], h["line"]) for h in hits}
        self.assertTrue({("src/auth/auth.controller.ts", 4), ("src/auth/auth.controller.ts", 10)} <= lines, hits)

    def test_the_secret_itself_is_not_printed_or_written(self):
        self.write("src/auth/auth.controller.ts", SEED.read_text(encoding="utf-8"))
        proc = self.scan()
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertNotIn("sk_live_FAKE0flok0test0key0000", proc.stdout + proc.stderr)
        written = list((self.task_dir / "review").glob("round-*-scan.json"))
        self.assertEqual(len(written), 1)
        self.assertNotIn("sk_live_FAKE0flok0test0key0000", written[0].read_text(encoding="utf-8"))

    def test_hits_have_ids_and_every_field(self):
        self.write("src/auth/auth.controller.ts", SEED.read_text(encoding="utf-8"))
        hits = self.hits()
        self.assertEqual([h["id"] for h in hits], ["H%d" % (i + 1) for i in range(len(hits))])
        for hit in hits:
            self.assertEqual(sorted(hit), ["file", "id", "line", "match", "message", "rule", "severity"])
            self.assertIn(hit["severity"], ("BLOCKER", "MAJOR", "MINOR", "NIT"))
            self.assertTrue(hit["message"].strip())


class OnlyWhatTheChangeAdds(Scan):
    def test_a_secret_already_in_the_base_is_not_a_hit(self):
        self.write("src/old.ts", "const API_TOKEN = 'abcdefgh12345678';\nexport const b = 2;\n")
        git(self.repo, "add", "-A")
        git(self.repo, "commit", "-q", "-m", "old secret")
        self.write("src/old.ts", "const API_TOKEN = 'abcdefgh12345678';\nexport const b = 3;\n")
        self.assertEqual(self.hits(), [])

    def test_context_and_flok_folders_are_not_scanned(self):
        self.write(".context/tasks/%s/notes.md" % TASK, "sk_live_FAKE0flok0test0key0000\n")
        self.write(".flok/notes.md", "AKIAABCDEFGHIJKLMNOP\n")
        self.assertEqual(self.hits(), [])

    def test_rounds_are_numbered(self):
        self.write("src/a.ts", "const k = 'AKIAABCDEFGHIJKLMNOP';\n")
        first = json.loads(self.scan().stdout)
        second = json.loads(self.scan().stdout)
        self.assertEqual((first["round"], second["round"]), (1, 2))
        self.assertTrue((self.task_dir / "review" / "round-2-scan.json").is_file())
        self.assertEqual(json.loads((self.task_dir / "review" / "round-2-scan.json").read_text())["hits"],
                         second["hits"])

    def test_outside_git_it_cannot_run(self):
        shutil.rmtree(self.repo / ".git")
        self.assertEqual(self.scan().returncode, 2)

    def test_an_unknown_base_cannot_run(self):
        proc = self.scan("--base", "no-such-branch")
        self.assertEqual(proc.returncode, 2)
        self.assertIn("no-such-branch", proc.stderr)


class CommonPatterns(Scan):
    def test_keys_and_tokens(self):
        self.write("src/k.ts", "\n".join([
            "const a = 'AKIAABCDEFGHIJKLMNOP';",
            "const g = 'ghp_" + "a" * 36 + "';",
            "const s = 'xoxb-1234567890-abcdefghij';",
            "const j = 'eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiJmbG9rLXRlc3QifQ.ZmFrZXNpZ25hdHVyZWZvcmZsb2s';",
            "-----BEGIN RSA PRIVATE KEY-----",
            "const password = 'correct-horse-battery';",
            "const fine = 'hello world';",
        ]) + "\n")
        lines = sorted({h["line"] for h in self.hits() if h["severity"] == "BLOCKER"})
        self.assertEqual(lines, [1, 2, 3, 4, 5, 6])

    def test_card_numbers_need_a_valid_check_digit(self):
        self.write("src/c.ts", "const card = '4111 1111 1111 1111';\nconst other = '4111 1111 1111 1112';\n")
        self.assertEqual([h["line"] for h in self.hits()], [1])


class StackPatterns(Scan):
    def test_nestjs_logging_a_request_body(self):
        self.write("src/x.controller.ts", "export function f(req: any) {\n  console.log(req.body);\n}\n")
        self.assertEqual([(h["file"], h["line"]) for h in self.hits()], [("src/x.controller.ts", 2)])

    def test_unpinned_npm_dependency(self):
        data = json.loads((self.repo / "package.json").read_text())
        data["dependencies"]["left-pad"] = "^1.3.0"
        data["dependencies"]["right-pad"] = "1.0.1"
        self.write("package.json", json.dumps(data, indent=2) + "\n")
        hits = self.hits()
        self.assertEqual([(h["rule"], h["file"]) for h in hits], [("unpinned-dependency", "package.json")])
        line = (self.repo / "package.json").read_text().splitlines()[hits[0]["line"] - 1]
        self.assertIn("left-pad", line)


class PythonStack(Scan):
    stack_files = {"pyproject.toml": "[project]\nname = 'x'\n", "requirements.txt": "requests==2.31.0\n"}

    def test_pickle_and_unpinned_requirement(self):
        self.write("app.py", "import pickle\n\ndef load(b):\n    return pickle.loads(b)\n")
        self.write("requirements.txt", "requests==2.31.0\nflask>=2\n")
        self.assertEqual(sorted((h["file"], h["line"]) for h in self.hits()),
                         [("app.py", 4), ("requirements.txt", 2)])


class FlutterStack(Scan):
    stack_files = {"pubspec.yaml": "name: x\ndependencies:\n  flutter:\n    sdk: flutter\n"}

    def test_token_in_shared_preferences_and_unpinned_package(self):
        self.write("lib/store.dart", "Future<void> save(SharedPreferences prefs, String token) async {\n"
                                     "  await prefs.setString('auth_token', token);\n}\n")
        self.write("pubspec.yaml", "name: x\ndependencies:\n  flutter:\n    sdk: flutter\n  http: any\n")
        self.assertEqual(sorted((h["file"], h["line"]) for h in self.hits()),
                         [("lib/store.dart", 2), ("pubspec.yaml", 5)])


class Patterns(unittest.TestCase):
    def test_shared_patterns_file_is_valid(self):
        import re
        data = json.loads((ROOT / "scripts" / "security_patterns.json").read_text(encoding="utf-8"))
        for group in ("secrets", "personal"):
            self.assertTrue(data[group], group)
            for rule in data[group]:
                self.assertTrue({"id", "pattern", "severity", "message"} <= set(rule), rule)
                re.compile(rule["pattern"])


if __name__ == "__main__":
    unittest.main()
