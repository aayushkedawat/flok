"""Tests for the third review round of PR #5 (milestone F4).

  1  the guard refuses only running flok's own scripts/repro.py (by resolved
     path, runpy or -m), only from a specialist, only in a fix task;
  2  a Reviewer or Security round may hold only the template's parts, and
     BLOCKER or MAJOR only inside a table;
  3  `resolved` needs the same finding (role, file, line, severity) open in an
     earlier round;
  4  git remotes such as git@host:org/repo.git are not email addresses;
  5  runner_config also covers setup files, vite(st) configs, .env.test and
     what package.json or a jest config names; verify exits 5 for it unless
     the caller accepts it with a reason, which is written down;
  6  the anchor covers all of repro.json, base_tree included;
  7  the judge's rules that --expect alone does not cover: text only in the
     stack frames, a setup failure, a skipped test;
  8  .context/ and .flok/ moved or removed as a whole, and git clean, are
     refused; a review also refuses a moved HEAD or a changed .flok/; the docs
     list what the guard does not stop.

Run with: python3 -m unittest tests.test_f4_round3
"""
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import test_f4_review_fixes as prior  # noqa: E402
import test_repro as repro_base  # noqa: E402
import test_review_gate as gate_base  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
REPRO = "%s/scripts/repro.py" % ROOT
EXPECT = "Expected: 11"
HEADER = gate_base.HEADER


def read(*parts):
    return ROOT.joinpath(*parts).read_text(encoding="utf-8")


# ------------------------------------------------------------ 1: repro.py

class OwnRepro(prior.Guard):
    def feature(self, expect, command):
        self.bash(expect, command, locked=False, fix=False, stage="coding_in_progress")

    def test_feature_mode_may_name_repro_py_freely(self):
        self.feature("allow", "python3 -m pytest tests/test_repro.py")
        self.feature("allow", "cat tests/test_repro.py")
        self.feature("allow", "echo 'see repro.py for the lock' >> notes.md")
        self.feature("allow", "python3 %s status --task-dir x" % REPRO)

    def test_a_fix_task_may_still_test_read_and_mention_it(self):
        self.bash("allow", "python3 -m pytest tests/test_repro.py")
        self.bash("allow", "cat %s" % REPRO)
        self.bash("allow", "grep -n verify %s" % REPRO)
        self.bash("allow", "echo 'the orchestrator runs repro.py' >> notes.md")

    def test_running_flok_repro_py_is_refused_in_a_fix_task(self):
        for command in ("python3 %s unlock --task-dir x" % REPRO,
                        "python3 \"%s\" run --task-dir x --test a --name b --expect ccc" % REPRO,
                        "cd %s/scripts && python3 repro.py unlock --task-dir x" % ROOT,
                        "%s unlock --task-dir x" % REPRO,
                        "python3 -m repro unlock --task-dir x",
                        "PYTHONPATH=%s/scripts python3 -mrepro unlock" % ROOT,
                        "python3 -c \"import runpy; runpy.run_path('%s', run_name='__main__')\"" % REPRO,
                        "python3 -c \"import runpy; runpy.run_module('repro', run_name='__main__')\""):
            with self.subTest(command=command):
                self.bash("block", command)

    def test_the_orchestrator_runs_it(self):
        self.bash("allow", "python3 %s unlock --task-dir x" % REPRO, agent=None)


# ------------------------------------------------------------ 2, 3: the gate

def security(body, verdict="pass", scan=1, round_no=1):
    return ("## 2026-12-21 — Round %d — Security\n\n**Verdict:** %s\n**Scan:** review/round-%d-scan.json\n\n%s\n\n---\n\n"
            % (round_no, verdict, scan, body))


def reviewer(body="No findings.", verdict="approved", round_no=1):
    return "## 2026-12-21 — Round %d — Reviewer\n\n**Verdict:** %s\n\n%s\n\n---\n\n" % (round_no, verdict, body)


OPEN_BLOCKER = HEADER + "| BLOCKER | src/a.ts | 3 | Key in code | Remove | open |"


class Form(gate_base.Gate):
    def refused(self, *parts, says=()):
        self.log(*parts)
        proc = self.gate()
        self.assertEqual(proc.returncode, 2, proc.stdout + proc.stderr)
        for needle in ("table", "No findings") + tuple(says):
            self.assertIn(needle, proc.stderr)

    def test_a_findings_heading_hiding_a_table(self):
        self.refused(reviewer(), security("No findings.\n\n## Findings\n\n" + OPEN_BLOCKER), says=("## Findings",))

    def test_a_blocker_in_a_third_level_heading(self):
        self.refused(reviewer(), security("No findings.\n\n### BLOCKER src/a.ts:3 key in code"))

    def test_a_blocker_in_prose(self):
        self.refused(reviewer(), security("No findings.\n\nThere is a blocker in src/a.ts at line 3."))

    def test_a_lowercase_bullet(self):
        self.refused(reviewer(), security("No findings.\n\n- major: src/a.ts:3 logs the body"))

    def test_a_second_verdict(self):
        self.refused(reviewer(), security("No findings.\n\n**Verdict:** fail"), says=("Verdict",))

    def test_prose_in_a_reviewer_round(self):
        self.refused(reviewer("No findings.\n\nLooks good overall, one concern left for later."), security("No findings."))

    def test_the_template_form_passes(self):
        dismissed = ("No findings.\n\n### Scan hits dismissed\n\n| Hit | File:Line | Dismissed because |\n|---|---|---|\n"
                     "| H1 | src/k.ts:7 | The documented AWS example key, used only in a scanner test |\n"
                     "<!-- every hit answered -->")
        self.scans([gate_base.hit(1, "src/k.ts", 7)])
        self.log(reviewer(), security(dismissed))
        proc = self.gate()
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)


class Resolved(gate_base.Gate):
    def run_two(self, first, second):
        self.scans([], [])
        return [reviewer(verdict="changes_requested"), first,
                reviewer(round_no=2), second]

    def test_resolved_needs_the_same_role(self):
        parts = self.run_two(security("No findings."), security(OPEN_BLOCKER.replace("open", "resolved"), scan=2,
                                                                round_no=2))
        parts[0] = reviewer(OPEN_BLOCKER, verdict="changes_requested")
        self.blocks(*parts, says=("resolved",))

    def test_resolved_needs_the_same_severity(self):
        first = security(OPEN_BLOCKER.replace("BLOCKER", "MAJOR"), verdict="fail")
        second = security(OPEN_BLOCKER.replace("open", "resolved"), scan=2, round_no=2)
        self.blocks(*self.run_two(first, second), says=("resolved",))

    def test_resolved_needs_the_same_line(self):
        first = security(OPEN_BLOCKER.replace("| 3 |", "| 4 |"), verdict="fail")
        second = security(OPEN_BLOCKER.replace("open", "resolved"), scan=2, round_no=2)
        self.blocks(*self.run_two(first, second), says=("resolved",))

    def test_the_same_finding_resolved_passes(self):
        first = security(OPEN_BLOCKER, verdict="fail")
        second = security(OPEN_BLOCKER.replace("open", "resolved"), scan=2, round_no=2)
        self.passes(*self.run_two(first, second))


# ------------------------------------------------------------ 4: remotes

class Remotes(prior.Guard):
    TASK = prior.Guard.TASK_DIR + "/00-bug.md"

    def write(self, expect, text):
        self.check(expect, "Write", {"file_path": self.TASK, "content": text}, agent=None, locked=False)

    def test_git_remotes_are_not_emails(self):
        self.write("allow", "Clone git@github.com:org/repo.git first.")
        self.write("allow", "Remote: ssh://git@gitlab.example.org/team/app.git")
        self.write("allow", "pip install git+ssh://git@github.com/org/pkg.git")

    def test_an_email_is_still_refused(self):
        self.write("block", "Reported by a.person@example.com.")
        self.write("block", "Contact: someone@shop.example.org")


# ------------------------------------------------------------ 5, 6, 7: repro.py

class RunnerConfig(prior.Repro):
    def lock_with(self, files=None):
        for path, text in (files or {}).items():
            target = self.repo / path
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(text, encoding="utf-8")
        return self.lock()

    def change_and_verify(self, path, *extra):
        self.fix()
        target = self.repo / path
        target.parent.mkdir(parents=True, exist_ok=True)
        with open(str(target), "a", encoding="utf-8") as handle:
            handle.write("\n// changed\n")
        self.runner("jest-passed.json", 0)
        return self.repro("verify", *extra)

    def test_known_setup_and_config_files_stop_verify(self):
        for path in ("test/setup.ts", "jest-setup.js", "setup-jest.ts", "vite.config.ts", "vitest.config.mts",
                     "test/jest-e2e.json", ".env.test"):
            with self.subTest(path=path):
                self.setUp()
                self.lock()
                proc = self.change_and_verify(path)
                self.assertEqual(proc.returncode, 5, proc.stdout + proc.stderr)
                self.assertIn(path, json.loads(proc.stdout)["runner_config"])

    def test_a_file_package_json_names(self):
        package = {"name": "x", "scripts": {"test": "jest --config ./tools/jest.e2e.json"},
                   "jest": {"setupFilesAfterEnv": ["<rootDir>/tools/prepare.ts"], "globalSetup": "./tools/global.js"}}
        self.lock_with({"package.json": json.dumps(package), "tools/prepare.ts": "x\n", "tools/global.js": "x\n",
                        "tools/jest.e2e.json": "{}\n"})
        for path in ("tools/prepare.ts", "tools/global.js", "tools/jest.e2e.json"):
            with self.subTest(path=path):
                proc = self.change_and_verify(path)
                self.assertEqual(proc.returncode, 5, proc.stdout + proc.stderr)
                self.assertIn(path, json.loads(proc.stdout)["runner_config"])

    def test_a_file_a_jest_config_names(self):
        self.lock_with({"jest.config.js": "module.exports = { setupFiles: ['./support/env.js'] };\n",
                        "support/env.js": "x\n"})
        proc = self.change_and_verify("support/env.js")
        self.assertEqual(proc.returncode, 5, proc.stdout + proc.stderr)
        self.assertEqual(json.loads(proc.stdout)["runner_config"], ["support/env.js"])

    def test_an_accepted_change_passes_and_is_written_down(self):
        self.lock()
        proc = self.change_and_verify("test/setup.ts", "--accept-runner-config", "The developer: the fix needs it")
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        result = json.loads(proc.stdout)
        self.assertEqual(result["accepted_runner_config"]["files"], ["test/setup.ts"])
        log = Path(result["log"]).read_text(encoding="utf-8")
        self.assertIn("The developer: the fix needs it", log)
        self.assertIn("test/setup.ts", log)

    def test_an_acceptance_without_a_reason_cannot_run(self):
        self.lock()
        self.assertEqual(self.change_and_verify("test/setup.ts", "--accept-runner-config", " ").returncode, 2)

    def test_other_code_is_not_runner_config(self):
        self.lock()
        proc = self.change_and_verify("src/orders/helpers.ts")
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)


class WholeLockAnchor(prior.Repro):
    def test_the_anchor_covers_base_tree(self):
        anchor = self.lock()["anchor"]
        begin = repro_base.git(self.repo, "rev-parse", "refs/flok/repro/%s-%s/begin^{tree}" % (
            repro_base.TASK, __import__("hashlib").sha256(b"").hexdigest()[:8])).strip()
        self.forge_lock(base_tree=begin)
        self.fix()
        self.runner("jest-passed.json", 0)
        self.assertEqual(self.repro("verify", "--anchor", anchor).returncode, 3)
        self.assertEqual(self.repro("verify").returncode, 3)

    def test_the_anchor_covers_every_key(self):
        anchor = self.lock()["anchor"]
        self.forge_lock(locked_at="2000-01-01T00:00:00Z", runs=[7, 8])
        self.fix()
        self.runner("jest-passed.json", 0)
        self.assertEqual(self.repro("verify", "--anchor", anchor).returncode, 3)


class JudgeRules(prior.Repro):
    def test_a_thrown_error_the_tester_did_not_name_is_not_reproduced_by_its_stack(self):
        # The rule the review found unguarded: a thrown error is a reproduction
        # only if the Tester named it. Text from its stack frames does not name it.
        self.runner("jest-exception.json", 1)
        self.begin_and_write()
        proc = self.run_repro(expect="orders.total.spec.ts:6")
        self.assertEqual(proc.returncode, 4, proc.stdout + proc.stderr)
        self.assertIn("stack", json.loads(proc.stdout)["reason"])

    def test_a_setup_error_is_another_reason_even_with_its_text_named(self):
        report = self.subset("pytest.xml", {"test_with_fixture"}, "junit")
        self.runner(report, 1, fmt="junit-xml")
        self.begin_and_write("tests/test_total.py")
        proc = self.run_repro(name="tests/test_total.py::test_with_fixture", path="tests/test_total.py",
                              expect="FileNotFoundError")
        self.assertEqual(proc.returncode, 4, proc.stdout + proc.stderr)
        self.assertIn("setup", json.loads(proc.stdout)["reason"])

    def test_a_skipped_test_is_another_reason_even_with_the_text_present(self):
        report = json.loads((repro_base.REPORTS / "jest-reproduced.json").read_text())
        for case in report["testResults"][0]["assertionResults"]:
            if case["fullName"] == repro_base.JEST_NAME:
                case["status"] = "pending"
                case["failureMessages"] = case["failureMessages"] or ["Expected: 11"]
        path = self.tmp / "skipped.json"
        path.write_text(json.dumps(report))
        self.runner(str(path), 0)
        self.begin_and_write()
        proc = self.run_repro(expect=EXPECT)
        self.assertEqual(proc.returncode, 4, proc.stdout + proc.stderr)
        self.assertIn("skipped", json.loads(proc.stdout)["reason"])


# ------------------------------------------------------------ 8: the rest

class WholeFolders(prior.Guard):
    def test_moving_or_removing_context_or_flok_as_a_whole(self):
        for command in ("rm -rf .context", "rm -r .context/", "mv .context ctx-old", "mv .flok flok-old",
                        "rmdir .flok", "rm -rf .", "cd src && rm -rf ..", "git clean -fdx", "git clean -fX"):
            for agent in ("flok:flok-coder", None):
                with self.subTest(command=command, agent=agent):
                    self.bash("block", command, agent=agent)

    def test_inside_them_and_dry_runs_are_left_to_the_other_rules(self):
        self.bash("allow", "git clean -n", agent=None)
        self.bash("allow", "rm -rf build", agent=None)
        self.bash("allow", "rm .context/tasks/%s/notes.md" % "2026-12-19-demo", agent=None)


class ReviewHeadAndFlok(prior.Point5Unchanged):
    def test_a_moved_head_blocks(self):
        repro_base.git(self.repo, "commit", "-q", "--allow-empty", "-m", "during the review")
        proc = self.gate()
        self.assertEqual(proc.returncode, 1, proc.stdout + proc.stderr)
        self.assertIn("HEAD", proc.stdout)

    def test_a_changed_flok_folder_blocks(self):
        (self.repo / ".flok").mkdir(exist_ok=True)
        (self.repo / ".flok" / "profile.json").write_text("{}\n")
        proc = self.gate()
        self.assertEqual(proc.returncode, 1, proc.stdout + proc.stderr)
        self.assertIn(".flok", proc.stdout)


class Docs(unittest.TestCase):
    def test_the_guard_limits_are_listed_plainly(self):
        doc = read("docs", "orchestrator.md")
        section = doc[doc.index("What the guard does not stop"):]
        for needle in ("sandbox", "pipe", "-c", "git hooks", "ignore"):
            self.assertIn(needle, section)

    def test_fix_mode_names_the_acceptance_flag(self):
        text = read("commands", "flok.md")
        fix = text[text.index("## 9."):text.index("## 10.")]
        self.assertIn("--accept-runner-config", fix)
        self.assertIn("code 5", fix)

    def test_the_agents_keep_rounds_to_the_template(self):
        for name in ("flok-reviewer.md", "flok-security.md"):
            self.assertIn("nothing else", read("agents", name))


if __name__ == "__main__":
    unittest.main()
