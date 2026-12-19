"""Acceptance tests for milestone F2 (docs/milestones/F2.md): stack profiles,
profile detection, and the docs the milestone asks for.

Run with: python3 -m unittest discover tests
Standard library only.
"""
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PROFILES = ROOT / "profiles"
FIXTURES = ROOT / "tests" / "fixtures"
DETECT = ROOT / "scripts" / "detect_profile.py"

STACKS = ["node", "flutter", "nestjs", "python"]
COMMANDS = ["install", "build", "test", "lint", "format"]


def load_profile(stack):
    return json.loads((PROFILES / (stack + ".json")).read_text(encoding="utf-8"))


def detect(directory):
    """Run the detector on a directory and return its parsed JSON output."""
    proc = subprocess.run(
        [sys.executable, str(DETECT), str(directory)],
        capture_output=True,
        text=True,
        timeout=30,
    )
    if proc.returncode != 0:
        raise AssertionError(
            "detect_profile.py exited %d: %s" % (proc.returncode, proc.stderr)
        )
    return json.loads(proc.stdout)


class ProfileFiles(unittest.TestCase):
    def test_every_profile_parses_and_names_its_stack(self):
        for stack in STACKS:
            with self.subTest(stack=stack):
                profile = load_profile(stack)
                self.assertEqual(profile["stack"], stack)

    def test_every_profile_says_how_to_detect_it(self):
        for stack in STACKS:
            with self.subTest(stack=stack):
                rule = load_profile(stack)["detect"]
                self.assertIsInstance(rule, dict)
                self.assertTrue(rule, "empty detect rule")

    def test_every_profile_has_all_five_commands(self):
        for stack in STACKS:
            with self.subTest(stack=stack):
                self.assertEqual(
                    sorted(load_profile(stack)["commands"]), sorted(COMMANDS)
                )

    def test_every_command_has_a_command_line_and_a_timeout(self):
        for stack in STACKS:
            commands = load_profile(stack)["commands"]
            for name in COMMANDS:
                with self.subTest(stack=stack, command=name):
                    entry = commands[name]
                    self.assertIsInstance(entry["run"], str)
                    self.assertTrue(entry["run"].strip(), "empty command")
                    timeout = entry["timeout"]
                    self.assertIsInstance(timeout, int)
                    self.assertNotIsInstance(timeout, bool)
                    self.assertGreater(timeout, 0)


class Detection(unittest.TestCase):
    def test_each_fixture_gets_its_profile(self):
        for stack in STACKS:
            with self.subTest(stack=stack):
                fixture = FIXTURES / ("tiny-" + stack)
                self.assertTrue(fixture.is_dir(), "missing fixture %s" % fixture)
                found = detect(fixture)
                self.assertEqual(found["stack"], stack)
                self.assertEqual(found["commands"], load_profile(stack)["commands"])

    def test_nestjs_wins_over_node(self):
        # tiny-nestjs has a package.json too; the @nestjs/core dependency decides.
        self.assertTrue((FIXTURES / "tiny-nestjs" / "package.json").is_file())
        self.assertEqual(detect(FIXTURES / "tiny-nestjs")["stack"], "nestjs")

    def test_unknown_project_is_generic_with_empty_commands(self):
        with tempfile.TemporaryDirectory() as empty:
            found = detect(empty)
        self.assertEqual(found["stack"], "generic")
        self.assertEqual(sorted(found["commands"]), sorted(COMMANDS))
        for name in COMMANDS:
            self.assertEqual(found["commands"][name]["run"], "")


class Docs(unittest.TestCase):
    def test_init_command_detects_and_writes_the_profile(self):
        text = (ROOT / "commands" / "flok-init.md").read_text(encoding="utf-8")
        self.assertIn("detect_profile.py", text)
        self.assertIn(".flok/profile.json", text)

    def test_readme_explains_profiles_checks_and_the_hook(self):
        text = (ROOT / "README.md").read_text(encoding="utf-8")
        self.assertIn(".flok/profile.json", text)
        self.assertIn("hooks/guard.py", text)
        self.assertIn("checks", text.lower())

    def test_progress_file_has_the_f2_entry(self):
        lines = (
            (ROOT / "docs" / "implementation-progress.md")
            .read_text(encoding="utf-8")
            .splitlines()
        )
        self.assertTrue(
            [l for l in lines if l.startswith("## F2")], "no '## F2' heading"
        )


if __name__ == "__main__":
    unittest.main()
