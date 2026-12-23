"""Tests for the fixes from the review of PR #5 (milestone F4).

Each blocker the review proved with a probe is a test here:

  B1  verify, and run, use the repro command as it was when it was noted, and
      refuse a profile whose command changed since;
  B2  the lock is anchored where a specialist's file tools cannot reach: the
      test's content in the snapshot commit, and a sha the orchestrator saw;
      the guard folds letter case and keeps specialists away from status.json,
      repro.json, .flok/ and the snapshot refs while a fix task is active;
  B3  review_gate.py fails closed on verdict wording, on a failing Security
      verdict, on findings outside the table and on a finding resolved in the
      round that first reports it;

and the smaller points: the scan always uses the plugin's rules for the stack
(1), repro.py is refused to a specialist however it is spelled (2), a
reproduction and a fix are each run twice (3), --expect is required (4), the
tree must not change between the scan and the gate (5), secrets and emails
are kept out of task files written from the shell too (6), Jira reads are an
exact list of tool names (7), a second Reviewer or Security heading in one
round is refused (8), and the docs and evidence say what they should (9).

Run with: python3 -m unittest tests.test_f4_review_fixes
"""
import json
import re
import shlex
import subprocess
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import test_guard as guard_base  # noqa: E402
import test_guard_f4 as guard_f4  # noqa: E402
import test_repro as repro_base  # noqa: E402
import test_review_gate as gate_base  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
REPORTS = repro_base.REPORTS
JEST_TEST, JEST_NAME, SERVICE, SERVICE_TEXT = (repro_base.JEST_TEST, repro_base.JEST_NAME, repro_base.SERVICE,
                                               repro_base.SERVICE_TEXT)
EXPECT = "Expected: 11"
SCAN = ROOT / "scripts" / "security_scan.py"
GATE = ROOT / "scripts" / "review_gate.py"
DETECT = ROOT / "scripts" / "detect_profile.py"

FLAKY = r'''
import os, sys
reports, counter, target = sys.argv[1].split(","), sys.argv[2], sys.argv[3]
n = int(open(counter).read()) if os.path.exists(counter) else 0
open(counter, "w").write(str(n + 1))
text = open(reports[min(n, len(reports) - 1)]).read().replace("/work", os.getcwd())
open(target, "w").write(text)
'''


def read(*parts):
    return (ROOT.joinpath(*parts)).read_text(encoding="utf-8")


# ------------------------------------------------------------ repro.py

class Repro(repro_base.Project):
    def lock(self):
        self.begin_and_write()
        proc = self.run_repro(expect=EXPECT)
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        return json.loads(proc.stdout)

    def fix(self):
        (self.repo / SERVICE).write_text(SERVICE_TEXT.replace("items.length - 1", "items.length"), encoding="utf-8")

    def other_command(self, report):
        """A different repro command that plays `report`, as an agent would write it."""
        return "%s %s %s {report} 0" % (shlex.quote(sys.executable), shlex.quote(str(repro_base.STANDIN)),
                                        shlex.quote(str(REPORTS / report)))

    def flaky(self, *reports):
        script = self.tmp / "flaky.py"
        script.write_text(FLAKY, encoding="utf-8")
        self.profile["repro"]["run"] = "%s %s %s %s {report}" % (
            shlex.quote(sys.executable), shlex.quote(str(script)),
            shlex.quote(",".join(str(REPORTS / r) for r in reports)), shlex.quote(str(self.tmp / "count")))
        self.save_profile()

    def forge_lock(self, **changes):
        record = json.loads((self.task_dir / "repro.json").read_text())
        record.update(changes)
        (self.task_dir / "repro.json").write_text(json.dumps(record))


class B1ProfileCommand(Repro):
    def test_verify_refuses_a_repro_command_changed_after_the_lock(self):
        # The review's probe: a passing report played by a swapped command.
        self.lock()
        self.profile["repro"]["run"] = self.other_command("jest-passed.json")
        self.save_profile()
        proc = self.repro("verify")
        self.assertEqual(proc.returncode, 3, proc.stdout + proc.stderr)
        self.assertIn("profile", json.loads(proc.stdout)["reason"])

    def test_verify_refuses_it_even_when_the_fix_is_real(self):
        self.lock()
        self.fix()
        self.profile["repro"]["format"] = "junit-xml"
        self.save_profile()
        self.assertEqual(self.repro("verify").returncode, 3)

    def test_run_refuses_a_command_changed_after_begin(self):
        self.repro("begin")
        self.write_test()
        self.profile["repro"]["run"] = self.other_command("jest-reproduced.json")
        self.save_profile()
        proc = self.run_repro(expect=EXPECT)
        self.assertEqual(proc.returncode, 4, proc.stdout + proc.stderr)
        self.assertIn("profile", json.loads(proc.stdout)["reason"])
        self.assertFalse((self.task_dir / "repro.json").exists())

    def test_other_profile_keys_may_change(self):
        self.lock()
        self.fix()
        self.profile["fix_max_lines"] = 5
        self.runner("jest-passed.json", 0)
        self.assertEqual(self.repro("verify").returncode, 0)

    def test_a_change_to_the_runner_configuration_is_flagged(self):
        self.lock()
        self.fix()
        (self.repo / "jest.config.js").write_text("module.exports = {testPathIgnorePatterns: ['total']};\n")
        self.runner("jest-passed.json", 0)
        proc = self.repro("verify")
        # Agreed change (round 3): a runner configuration change is not a pass (exit 5) unless accepted.
        self.assertEqual(proc.returncode, 5, proc.stdout + proc.stderr)
        self.assertEqual(json.loads(proc.stdout)["runner_config"], ["jest.config.js"])

    def test_a_plain_fix_flags_no_runner_configuration(self):
        self.lock()
        self.fix()
        self.runner("jest-passed.json", 0)
        self.assertEqual(json.loads(self.repro("verify").stdout)["runner_config"], [])


class B2Anchors(Repro):
    def test_rewriting_the_test_and_its_hash_in_repro_json_is_caught(self):
        # The review's probe: test loosened, repro.json given the new sha.
        self.lock()
        (self.repo / JEST_TEST).write_text("it.skip('counts every item', () => expect(1).toBe(2));\n")
        self.forge_lock(sha256=repro_base.sha256(self.repo / JEST_TEST))
        self.fix()
        self.runner("jest-passed.json", 0)
        proc = self.repro("verify")
        self.assertEqual(proc.returncode, 3, proc.stdout + proc.stderr)
        self.assertIn(JEST_TEST, json.loads(proc.stdout)["reason"])

    def test_rewriting_the_command_in_repro_json_and_the_profile_is_caught(self):
        self.lock()
        command = self.other_command("jest-passed.json")
        record = json.loads((self.task_dir / "repro.json").read_text())
        config = dict(record.get("config") or {}, run=command)
        self.forge_lock(config=config, command=command)
        self.profile["repro"]["run"] = command
        self.save_profile()
        self.assertEqual(self.repro("verify").returncode, 3)

    def test_a_deleted_snapshot_ref_is_caught(self):
        self.lock()
        refs = repro_base.git(self.repo, "for-each-ref", "--format=%(refname)", "refs/flok/repro/").split()
        self.assertTrue(any(r.endswith("/base") for r in refs), refs)
        for ref in refs:
            repro_base.git(self.repo, "update-ref", "-d", ref)
        self.fix()
        self.runner("jest-passed.json", 0)
        self.assertEqual(self.repro("verify").returncode, 3)

    def test_run_prints_an_anchor_and_verify_checks_it(self):
        anchor = self.lock()["anchor"]
        self.assertRegex(anchor, r"^[0-9a-f]{64}$")
        self.fix()
        self.runner("jest-passed.json", 0)
        self.assertEqual(self.repro("verify", "--anchor", "0" * 64).returncode, 3)
        proc = self.repro("verify", "--anchor", anchor)
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.assertTrue(json.loads(proc.stdout)["anchor_checked"])


class B2AnchorsWithoutGit(Repro):
    use_git = False

    def test_without_git_the_orchestrators_anchor_catches_a_rewritten_lock(self):
        anchor = self.lock()["anchor"]
        (self.repo / JEST_TEST).write_text("it.skip('counts every item', () => 1);\n")
        self.forge_lock(sha256=repro_base.sha256(self.repo / JEST_TEST))
        self.fix()
        self.runner("jest-passed.json", 0)
        self.assertEqual(self.repro("verify", "--anchor", anchor).returncode, 3)


class Point3Twice(Repro):
    def test_a_reproduction_runs_twice(self):
        self.lock()
        self.assertEqual(len(list((self.task_dir / "repro").glob("run-*.log"))), 2)

    def test_a_test_that_fails_once_then_passes_is_not_locked(self):
        self.flaky("jest-reproduced.json", "jest-passed.json")
        self.begin_and_write()
        proc = self.run_repro(expect=EXPECT)
        self.assertEqual(proc.returncode, 4, proc.stdout + proc.stderr)
        self.assertIn("flaky", json.loads(proc.stdout)["reason"])
        self.assertFalse((self.task_dir / "repro.json").exists())

    def test_a_fix_that_passes_once_then_fails_is_not_accepted(self):
        self.flaky("jest-reproduced.json", "jest-reproduced.json", "jest-passed.json", "jest-reproduced.json")
        self.lock()
        self.fix()
        proc = self.repro("verify")
        self.assertEqual(proc.returncode, 1, proc.stdout + proc.stderr)
        self.assertIn("flaky", json.loads(proc.stdout)["reason"])

    def test_a_fix_runs_twice(self):
        self.lock()
        self.fix()
        self.runner("jest-passed.json", 0)
        self.assertEqual(self.repro("verify").returncode, 0)
        self.assertEqual(len(list((self.task_dir / "repro").glob("run-*.log"))), 4)


class Point4Expect(Repro):
    def test_an_assertion_failure_without_expect_is_not_a_reproduction(self):
        self.begin_and_write()
        proc = self.run_repro()
        self.assertEqual(proc.returncode, 4, proc.stdout + proc.stderr)
        self.assertIn("--expect", json.loads(proc.stdout)["reason"])
        self.assertFalse((self.task_dir / "repro.json").exists())

    def test_an_expect_too_short_to_mean_anything_cannot_run(self):
        self.begin_and_write()
        proc = self.run_repro(expect=" E ")
        self.assertEqual(proc.returncode, 2, proc.stdout + proc.stderr)
        self.assertIn("--expect", proc.stderr)


# ------------------------------------------------------------ the guard

class Guard(unittest.TestCase):
    run_guard = guard_base.GuardCases.run_guard
    TASK_DIR = "{{REPO}}/.context/tasks/" + guard_f4.TASK

    def make_world(self, setup):
        repo, scratch, outside = guard_f4.F4Cases.make_world(self, setup)
        task = repo / ".context" / "tasks" / guard_f4.TASK
        if setup.get("fix") and task.is_dir():
            (task / "00-bug.md").write_text("# Bug: totals\n")
        (repo / ".flok").mkdir(exist_ok=True)
        (repo / ".flok" / "profile.json").write_text("{}\n")
        return repo, scratch, outside

    def check(self, expect, tool, tool_input, agent="flok:flok-coder", **setup):
        setup.setdefault("locked", True)
        setup.setdefault("fix", True)
        setup.setdefault("stage", "fix_in_progress")
        case = {"setup": setup, "input": {"tool_name": tool, "tool_input": tool_input}}
        if agent:
            case["input"]["agent_type"] = agent
        proc = self.run_guard(case)
        self.assertEqual(proc.returncode, 2 if expect == "block" else 0,
                         "%s %s: %s" % (tool, json.dumps(tool_input), proc.stderr))
        if expect == "block":
            self.assertIn("flok guard", proc.stderr)

    def bash(self, expect, command, **kw):
        self.check(expect, "Bash", {"command": command}, **kw)


class B2Guard(Guard):
    def test_an_edit_of_the_locked_test_in_another_letter_case(self):
        self.check("block", "Edit", {"file_path": "{{REPO}}/src/orders/Total.Spec.ts", "old_string": "11",
                                     "new_string": "8"})

    def test_a_redirect_onto_the_locked_test_in_another_letter_case(self):
        self.bash("block", "echo x > SRC/orders/total.spec.TS")

    def test_python_c_writing_the_test(self):
        self.bash("block", "python3 -c \"open('src/orders/total.spec.ts','w').write('it(1)')\"")

    def test_node_e_rewriting_repro_json(self):
        self.bash("block", "node -e \"require('fs').writeFileSync('.context/tasks/%s/repro.json','{}')\""
                  % guard_f4.TASK)

    def test_a_specialist_writing_the_profile(self):
        self.check("block", "Write", {"file_path": "{{REPO}}/.flok/profile.json", "content": "{}"})

    def test_a_specialist_redirecting_into_the_profile(self):
        self.bash("block", "cd .flok && echo '{}' > profile.json")

    def test_a_specialist_editing_status_json(self):
        self.check("block", "Edit", {"file_path": self.TASK_DIR + "/status.json", "old_string": "fix_in_progress",
                                     "new_string": "shipped"})

    def test_a_specialist_writing_status_json_from_the_shell(self):
        self.bash("block", "sed -i '' s/fix_in_progress/shipped/ .context/tasks/%s/status.json" % guard_f4.TASK)

    def test_a_specialist_pointing_the_active_task_elsewhere(self):
        self.check("block", "Write", {"file_path": "{{REPO}}/.context/active-task.txt", "content": "none\n"})

    def test_a_specialist_moving_the_snapshot_refs(self):
        self.bash("block", "git update-ref -d refs/flok/repro/x/base")

    def test_the_orchestrator_still_writes_status_json_and_the_profile(self):
        self.check("allow", "Edit", {"file_path": self.TASK_DIR + "/status.json", "old_string": "fix_in_progress",
                                     "new_string": "fix_done"}, agent=None)
        self.check("allow", "Write", {"file_path": "{{REPO}}/.flok/profile.json", "content": "{}"}, agent=None)

    def test_a_specialist_may_read_them(self):
        self.bash("allow", "cat .context/tasks/%s/status.json .flok/profile.json" % guard_f4.TASK)

    def test_a_specialist_may_still_fix_the_code(self):
        self.check("allow", "Edit", {"file_path": "{{REPO}}/src/orders/orders.service.ts", "old_string": "- 1",
                                     "new_string": ""})

    def test_a_feature_task_coder_still_works_in_flok_worktrees(self):
        self.check("allow", "Write", {"file_path": "{{REPO}}/.flok/worktrees/t/t1/src/a.ts", "content": "x"},
                   locked=False, fix=False, stage="coding_in_progress")


class Point2Guard(Guard):
    def test_repro_py_through_runpy(self):
        self.bash("block", "python3 -c \"import runpy; runpy.run_path('%s/scripts/repro.py', "
                           "run_name='__main__')\" unlock" % ROOT)

    def test_repro_py_in_another_letter_case_through_sh_c(self):
        self.bash("block", "sh -c 'python3 %s/scripts/REPRO.PY unlock --task-dir x'" % ROOT)


class Point6Guard(Guard):
    BEARER = "Authorization: Bearer abcdefghijklmnopqrstuvwxyz0123456789"

    def test_a_heredoc_with_a_token_into_the_bug_intake(self):
        self.bash("block", "cat > .context/tasks/%s/00-bug.md <<'EOF'\n%s\nEOF" % (guard_f4.TASK, self.BEARER),
                  agent=None)

    def test_a_clean_heredoc_into_the_bug_intake(self):
        self.bash("allow", "cat > .context/tasks/%s/00-bug.md <<'EOF'\n# Bug: totals are low\nEOF"
                  % guard_f4.TASK, agent=None)

    def test_an_email_printed_into_the_review_log(self):
        self.bash("block", "printf 'reported by someone@example.com' >> .context/tasks/%s/04-review-log.md"
                  % guard_f4.TASK, agent=None)

    def test_an_email_written_into_any_task_file(self):
        self.check("block", "Write", {"file_path": self.TASK_DIR + "/01-notes.md", "content": "a@b.example.org"},
                   agent=None)


class Point7Jira(Guard):
    def mcp(self, expect, tool):
        self.check(expect, tool, {}, agent=None, locked=False, fix=False, stage="bug_created")

    def test_known_reads_of_the_atlassian_server(self):
        for tool in ("mcp__atlassian__getJiraIssue", "mcp__claude_ai_Atlassian__searchJiraIssuesUsingJql",
                     "mcp__atlassian__getTransitionsForJiraIssue", "mcp__atlassian__lookupJiraAccountId",
                     "mcp__atlassian__getAccessibleAtlassianResources", "mcp__atlassian__atlassianUserInfo"):
            with self.subTest(tool=tool):
                self.mcp("allow", tool)

    def test_known_reads_of_the_mcp_atlassian_server(self):
        for tool in ("mcp__mcp-atlassian__jira_get_issue", "mcp__mcp-atlassian__jira_search",
                     "mcp__mcp-atlassian__jira_get_transitions"):
            with self.subTest(tool=tool):
                self.mcp("allow", tool)

    def test_anything_else_on_a_jira_server_is_refused(self):
        for tool in ("mcp__atlassian__fetchAndUpdateJiraIssue", "mcp__atlassian__getJiraIssueAndTransition",
                     "mcp__mcp-atlassian__jira_update_issue", "mcp__mcp-atlassian__jira_download_attachments",
                     "mcp__mcp-atlassian__jira_add_comment", "mcp__jira__listAndDelete"):
            with self.subTest(tool=tool):
                self.mcp("block", tool)


# ------------------------------------------------------------ the gate

class B3Gate(gate_base.Gate):
    R, S = staticmethod(gate_base.reviewer), staticmethod(gate_base.security)

    def test_a_reviewer_verdict_that_is_not_approved_blocks(self):
        for verdict in ("rejected", "blocked: auth hole", "approved?", "not approved"):
            with self.subTest(verdict=verdict):
                self.blocks(self.R(verdict), self.S(), says=("verdict",))

    def test_a_security_verdict_of_fail_blocks(self):
        self.blocks(self.R(), self.S(verdict="fail"), says=("Security", "fail"))

    # Agreed change (round 3): a round out of form is refused as unreadable (exit 2,
    # the round is done again), no longer exit 1. Still never a pass.
    def refused(self, *parts, says=()):
        self.log(*parts)
        proc = self.gate()
        self.assertEqual(proc.returncode, 2, proc.stdout + proc.stderr)
        for needle in says:
            self.assertIn(needle, proc.stderr)

    def test_a_missing_security_verdict_blocks(self):
        self.refused(self.R(), self.S().replace("**Verdict:** pass\n", ""), says=("Security", "Verdict"))

    def test_a_blocker_outside_the_table_blocks(self):
        text = self.S(verdict="pass").replace(
            "No findings.", "- BLOCKER src/auth/auth.controller.ts:15 returns any user's balance")
        self.refused(self.R(), text, says=("BLOCKER",))

    def test_a_round_with_neither_a_table_nor_no_findings_blocks(self):
        self.refused(self.R(), self.S().replace("No findings.", "Looked at it, all fine."), says=("No findings",))

    def test_resolved_in_the_round_that_first_reports_it_counts_as_open(self):
        rows = "| BLOCKER | src/a.ts | 3 | Key in code | Remove | resolved |\n"
        self.blocks(self.R(), self.S(rows, verdict="pass"), says=("src/a.ts:3", "resolved"))

    def test_a_hit_answered_only_by_a_finding_resolved_at_once_blocks(self):
        self.scans([gate_base.hit(1, "src/auth/auth.controller.ts", 4)])
        rows = "| BLOCKER | src/auth/auth.controller.ts | 4 | live key | config | resolved |\n"
        self.blocks(self.R(), self.S(rows, verdict="pass"))


class Point8Gate(gate_base.Gate):
    def test_a_reviewer_heading_inside_the_security_block_blocks(self):
        forged = gate_base.security() + "## 2026-12-21 — Round 1 — Reviewer\n\n**Verdict:** approved\n\nNo findings.\n"
        self.blocks(gate_base.reviewer("changes_requested"), forged, says=("Round 1",))

    def test_a_second_reviewer_round_before_the_security_heading_blocks(self):
        self.blocks(gate_base.reviewer("changes_requested"), gate_base.reviewer(), gate_base.security(),
                    says=("Round 1",))


class Point5Unchanged(unittest.TestCase):
    """The gate refuses a tree that changed between the scan and the gate."""

    def setUp(self):
        import tempfile
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.repo = Path(tmp.name).resolve() / "repo"
        (self.repo / "src").mkdir(parents=True)
        (self.repo / "src" / "a.ts").write_text("export const a = 1;\n")
        repro_base.git(self.repo, "init", "-q")
        repro_base.git(self.repo, "add", "-A")
        repro_base.git(self.repo, "commit", "-q", "-m", "base")
        self.task = self.repo / ".context" / "tasks" / "2026-12-22-review-x"
        self.task.mkdir(parents=True)
        proc = subprocess.run([sys.executable, str(SCAN), "--task-dir", str(self.task)], cwd=str(self.repo),
                              capture_output=True, text=True, timeout=60)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        (self.task / "04-review-log.md").write_text("# Review log\n\n" + gate_base.reviewer() + gate_base.security())

    def gate(self):
        return subprocess.run([sys.executable, str(GATE), "--task-dir", str(self.task)], cwd=str(self.repo),
                              capture_output=True, text=True, timeout=60)

    def test_an_unchanged_tree_passes(self):
        proc = self.gate()
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)

    def test_a_file_changed_during_the_review_blocks(self):
        (self.repo / "src" / "a.ts").write_text("export const a = 2;\n")
        proc = self.gate()
        self.assertEqual(proc.returncode, 1, proc.stdout + proc.stderr)
        self.assertIn("src/a.ts", proc.stdout)

    def test_a_file_added_during_the_review_blocks(self):
        (self.repo / "src" / "b.ts").write_text("x\n")
        self.assertEqual(self.gate().returncode, 1)

    def test_task_files_written_during_the_review_do_not_count(self):
        (self.task / "notes.md").write_text("x\n")
        self.assertEqual(self.gate().returncode, 0)


# ------------------------------------------------------------ the scan

class Point1Scan(unittest.TestCase):
    def setUp(self):
        import tempfile
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.repo = Path(tmp.name).resolve() / "repo"
        (self.repo / "src").mkdir(parents=True)
        (self.repo / "package.json").write_text(json.dumps({"dependencies": {"@nestjs/core": "11.2.14"}}) + "\n")
        repro_base.git(self.repo, "init", "-q", "-b", "main")
        repro_base.git(self.repo, "add", "-A")
        repro_base.git(self.repo, "commit", "-q", "-m", "base")
        repro_base.git(self.repo, "checkout", "-q", "-b", "feature")
        (self.repo / "src" / "a.ts").write_text("console.log('login', req.body);\n")
        self.task = self.repo / ".context" / "tasks" / "r"
        self.task.mkdir(parents=True)
        (self.repo / ".flok").mkdir()

    def rules(self, profile):
        (self.repo / ".flok" / "profile.json").write_text(json.dumps(profile))
        proc = subprocess.run([sys.executable, str(SCAN), "--task-dir", str(self.task), "--base", "main"],
                              cwd=str(self.repo), capture_output=True, text=True, timeout=60)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        return [h["rule"] for h in json.loads(proc.stdout)["hits"]]

    def test_an_empty_project_list_does_not_switch_the_stack_rules_off(self):
        self.assertIn("log-request-data", self.rules({"stack": "nestjs", "security": []}))

    def test_a_profile_that_names_another_stack_does_not_either(self):
        self.assertIn("log-request-data", self.rules({"stack": "generic", "security": []}))

    def test_project_rules_are_added_and_hits_are_not_doubled(self):
        extra = {"id": "no-req", "severity": "MINOR", "files": ["*.ts"], "pattern": "req\\.", "message": "req"}
        rules = self.rules({"stack": "nestjs", "security": [extra]})
        self.assertIn("no-req", rules)
        self.assertEqual(rules.count("log-request-data"), 1)


# ------------------------------------------------------------ docs and evidence

class Docs(unittest.TestCase):
    def test_fix_mode_passes_expect_and_the_anchor(self):
        text = read("commands", "flok.md")
        fix = text[text.index("## 9."):text.index("## 10.")]
        self.assertIn("--anchor", fix)
        self.assertIn("anchor", fix[fix.index("repro.py\" run"):fix.index("repro.py\" verify")])
        self.assertIn("runner_config", fix)
        self.assertNotIn("leave out `--expect`", fix)

    def test_the_tester_must_name_the_expected_text(self):
        tester = read("agents", "flok-tester.md")
        self.assertNotIn('or "-" for none', tester)
        self.assertIn("EXPECT:", tester)

    def test_review_records_one_heading_and_checks_the_tree(self):
        text = read("commands", "flok.md")
        sec = text[text.index("## 11."):]
        self.assertIn("exactly one", sec)

    def test_the_orchestrator_doc_says_what_a_shell_can_still_do(self):
        doc = read("docs", "orchestrator.md")
        self.assertIn("What a determined agent with a shell can still do", doc)

    def test_the_progress_entry_answers_the_review(self):
        entry = read("docs", "implementation-progress.md")
        f4 = entry[entry.index("## F4"):entry.index("## F3")]
        self.assertIn("Review fixes", f4)
        self.assertIn("tests/fixtures/smoke-f4/app", f4)  # point 9: where the seeds live

    def test_the_smoke_evidence_is_committed_and_redacted(self):
        path = ROOT / "docs" / "evidence" / "f4-smoke.md"
        self.assertTrue(path.is_file())
        text = path.read_text(encoding="utf-8")
        for needle in ("Expected: 11", "repro.py", "verify", "review_gate.py", "exit 1"):
            self.assertIn(needle, text)
        for leak in (r"/Users/", r"/home/", r"/var/folders/", r"/private/", r"sk_live_[A-Za-z0-9]{6,}",
                     r"[A-Za-z0-9._%+-]+@[A-Za-z0-9-]+\.[A-Za-z]{2,}", r"session_id", r"\b[0-9a-f]{8}-[0-9a-f]{4}-"):
            self.assertIsNone(re.search(leak, text), leak)


if __name__ == "__main__":
    unittest.main()
