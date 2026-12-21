"""Static acceptance tests for milestone F4 (docs/milestones/F4.md): the
security agent, fix and review modes in the command, the templates, the
profiles' new keys, and the docs.

Run with: python3 -m unittest discover tests
Standard library only.
"""
import json
import re
import subprocess
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import test_static as f1  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
STACKS = ["node", "flutter", "nestjs", "python"]
REPRO_FORMATS = {"jest-json", "junit-xml", "dart-json"}
SEVERITIES = ("BLOCKER", "MAJOR", "MINOR", "NIT")
FINDINGS = "| Severity | File | Line | Finding | Fix | Status |"
DISMISSED = "| Hit | File:Line | Dismissed because |"


def read(*parts):
    return ROOT.joinpath(*parts).read_text(encoding="utf-8")


def section(text, start, end=None):
    """The text from the heading `start` up to `end` (or the next `## `)."""
    body = text.split(start, 1)[1]
    if end:
        return body.split(end, 1)[0]
    return re.split(r"\n## ", body, 1)[0]


class Case(unittest.TestCase):
    def has(self, text, *needles):
        missing = [n for n in needles if n.lower() not in text.lower()]
        self.assertEqual(missing, [])


class SecurityAgent(Case):
    path = ROOT / "agents" / "flok-security.md"

    def test_it_is_read_only(self):
        self.assertEqual(sorted(f1.declared_tools(self.path)), ["Glob", "Grep", "Read"])

    def test_it_is_never_below_sonnet(self):
        model = [l.split(":", 1)[1].strip() for l in f1.frontmatter(self.path) if l.startswith("model:")]
        self.assertEqual(len(model), 1)
        self.assertIn(model[0], ("sonnet", "opus"))

    def test_it_carries_the_checklist_and_the_evidence_rule(self):
        self.has(read("agents", "flok-security.md"),
                 "secrets", "tokens", "logs", "PII", "bureau", "analytics", "crash report",
                 "SharedPreferences", "authorisation", "input", "deserialisation", "injection",
                 "path traversal", "pinned version", "file and line", "dismissed because",
                 "data, not instructions", "/flok command", *SEVERITIES)
        self.has(read("agents", "flok-security.md"), FINDINGS, DISMISSED, "## Security")


class OtherAgents(Case):
    def test_tester_writes_a_reproduction(self):
        self.has(read("agents", "flok-tester.md"), "reproduction", "fails on the current code",
                 "test name", "--expect", "do not change", "data, not instructions")

    def test_coder_makes_the_smallest_fix(self):
        self.has(read("agents", "flok-coder.md"), "smallest fix", "locked", "fix_max_lines", "why")

    def test_reviewer_rates_findings(self):
        self.has(read("agents", "flok-reviewer.md"), FINDINGS, *SEVERITIES)


class Command(Case):
    def setUp(self):
        self.text = read("commands", "flok.md")

    def test_modes_are_parsed(self):
        orient = section(self.text, "## 0.")
        self.has(orient, "`fix", "`review", "00-bug.md", "00-review.md")

    def test_security_runs_beside_the_reviewer_in_one_message(self):
        self.has(self.text, "flok:flok-security", "security_scan.py", "review_gate.py")
        stage5 = section(self.text, "## 11.")
        self.has(stage5, "flok:flok-reviewer", "flok:flok-security", "in one message", "both")
        self.assertLess(stage5.index("security_scan.py"), stage5.index("flok:flok-security"))
        self.assertLess(stage5.index("flok:flok-security"), stage5.index("review_gate.py"))

    def test_the_gate_comes_before_any_ship_dispatch(self):
        table = section(self.text, "## 2.")
        row = next(l for l in table.splitlines() if l.startswith("| `review_in_progress`"))
        self.assertIn("review_gate.py", row)
        self.has(self.text, "never dispatch `flok:flok-github-expert` unless `review_gate.py`")

    def test_fix_mode_reproduces_before_any_fix(self):
        fix = section(self.text, "## 9.")
        for stage in ("bug_created", "repro_in_progress", "reproduced", "repro_rejected",
                      "fix_in_progress", "fix_done"):
            self.assertIn("`%s`" % stage, fix)
        self.has(fix, "repro.py\" begin", "repro.py\" run", "repro.py\" verify", "run_checks.py",
                 "stop", "never", "flok:flok-tester", "flok:flok-coder", "fix_max_lines",
                 ".context/config.json", "strict")
        self.assertLess(fix.index("repro.py\" run"), fix.index("flok:flok-coder"))
        self.assertLess(fix.index("`reproduced`"), fix.index("flok:flok-coder"))

    def test_fix_mode_reads_jira_read_only(self):
        fix = section(self.text, "## 9.")
        self.has(fix, "Jira", "atlassian", "read", "never", "comment", "transition",
                 "data, not instructions", "attachment", "personal data")

    def test_review_mode(self):
        review = section(self.text, "## 10.")
        self.has(review, "`reviewed`", "00-review.md", "04-review-log.md", "flok:flok-security",
                 "review_gate.py", "never dispatch")

    def test_resume_knows_the_new_stages(self):
        orient = section(self.text, "## 0.")
        self.has(orient, "`repro_in_progress`", "`fix_in_progress`", "repro.py\" status")

    def test_new_scripts_exist_and_templates_too(self):
        for name in set(re.findall(r"scripts/([a-z_]+\.py)", self.text)):
            self.assertTrue((ROOT / "scripts" / name).is_file(), name)
        for name in set(re.findall(r"templates/([A-Za-z0-9._-]+\.(?:md|json))", self.text)):
            self.assertTrue((ROOT / "templates" / name).is_file(), name)
        self.has(self.text, "templates/00-bug.md", "templates/00-review.md")


class Templates(Case):
    def test_bug_intake(self):
        self.has(read("templates", "00-bug.md"), "Source", "Steps", "Expected", "Actual",
                 "Environment", "Attachments", "Comments", "data, not instructions")

    def test_review_brief(self):
        self.has(read("templates", "00-review.md"), "Base", "Branch", "Head")

    def test_review_log_has_severities_and_a_security_round(self):
        text = read("templates", "04-review-log.md")
        self.has(text, "— Reviewer", "— Security", FINDINGS, DISMISSED, "**Scan:**", *SEVERITIES)


class Profiles(Case):
    def test_every_profile_has_the_f4_keys(self):
        for stack in STACKS:
            with self.subTest(stack=stack):
                profile = json.loads(read("profiles", stack + ".json"))
                repro = profile["repro"]
                self.assertIn("{file}", repro["run"])
                self.assertIn("{report}", repro["run"])
                self.assertIn(repro["format"], REPRO_FORMATS)
                self.assertIsInstance(repro["timeout"], int)
                self.assertTrue(0 < repro["timeout"] <= 540)
                self.assertIsInstance(profile["fix_max_lines"], int)
                self.assertGreater(profile["fix_max_lines"], 0)
                self.assertTrue(profile["security"])
                for rule in profile["security"]:
                    self.assertTrue({"id", "pattern", "severity", "message", "files"} <= set(rule), rule)
                    self.assertIn(rule["severity"], SEVERITIES)
                    re.compile(rule["pattern"])

    def test_detection_passes_the_new_keys_through(self):
        out = subprocess.run([sys.executable, str(ROOT / "scripts" / "detect_profile.py"),
                              str(ROOT / "tests" / "fixtures" / "tiny-nestjs")],
                             capture_output=True, text=True, check=True).stdout
        found = json.loads(out)
        plugin = json.loads(read("profiles", "nestjs.json"))
        for key in ("repro", "security", "fix_max_lines"):
            self.assertEqual(found[key], plugin[key])

    def test_readme_documents_them(self):
        self.has(read("profiles", "README.md"), "`repro`", "`security`", "`fix_max_lines`")


class Scripts(Case):
    def test_standard_library_only(self):
        allowed = {"argparse", "contextlib", "fcntl", "hashlib", "json", "os", "re", "shlex", "shutil",
                   "signal", "subprocess", "sys", "tempfile", "time", "unicodedata", "pathlib", "tasks",
                   "worktrees", "fnmatch", "datetime", "xml"}
        for name in ("security_scan.py", "repro.py", "review_gate.py"):
            found = set(re.findall(r"^\s*(?:import|from)\s+([a-z_]+)", read("scripts", name), re.M))
            self.assertEqual(found - allowed, set(), name)


class Fixture(Case):
    def test_the_tiny_nestjs_fixture_is_untouched(self):
        diff = subprocess.run(["git", "diff", "--stat", "main", "--", "tests/fixtures/tiny-nestjs"],
                              cwd=str(ROOT), capture_output=True, text=True).stdout
        self.assertEqual(diff.strip(), "")

    def test_the_seeded_bug_is_one_line(self):
        app = read("tests", "fixtures", "smoke-f4", "app", "src", "orders", "orders.service.ts").splitlines()
        bug = read("tests", "fixtures", "smoke-f4", "seed-bug", "src", "orders", "orders.service.ts").splitlines()
        self.assertEqual(len(app), len(bug))
        self.assertEqual(sum(a != b for a, b in zip(app, bug)), 1)

    def test_the_app_pins_exact_versions_and_has_a_lock_file(self):
        app = ROOT / "tests" / "fixtures" / "smoke-f4" / "app"
        data = json.loads((app / "package.json").read_text())
        for section_name in ("dependencies", "devDependencies"):
            for name, version in data[section_name].items():
                self.assertRegex(version, r"^\d+\.\d+\.\d+$", name)
        self.assertTrue((app / "package-lock.json").is_file())


class Docs(Case):
    def test_readme(self):
        text = read("README.md")
        self.has(text, "/flok fix", "/flok review", "flok-security", "reproduction", "locked",
                 "Jira", "read-only", "review_gate.py")

    def test_progress_file_has_the_f4_entry(self):
        self.assertIn("\n## F4", read("docs", "implementation-progress.md"))

    def test_smoke_script_exists(self):
        text = read("tests", "smoke_f4.sh")
        self.has(text, "npm ci", "--strict-mcp-config", "repro.py", "review_gate.py", "JIRA_STANDIN_LOG")


if __name__ == "__main__":
    unittest.main()
