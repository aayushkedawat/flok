"""Acceptance tests for milestone F4: the gate between review and ship
(scripts/review_gate.py).

It reads the latest Reviewer and Security rounds of 04-review-log.md and the
latest pattern scan, and passes (exit 0) only if the reviewer approved, no
BLOCKER or MAJOR finding from either is open, and every scan hit is answered:
by a finding at the same file and line of at least the hit's severity, or by a
dismissal with a written reason. Otherwise exit 1, naming each problem. A log
it cannot read is exit 2.

Run with: python3 -m unittest discover tests
"""
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
GATE = ROOT / "scripts" / "review_gate.py"
HEADER = "| Severity | File | Line | Finding | Fix | Status |\n|---|---|---|---|---|---|\n"
DISMISSED = "### Scan hits dismissed\n\n| Hit | File:Line | Dismissed because |\n|---|---|---|\n"

TESTER = "## 2026-12-21 — Round 1 — Tester\n\n**Verdict:** pass\n\nAll criteria covered.\n\n---\n\n"


def reviewer(verdict="approved", rows="", round_no=1):
    return ("## 2026-12-21 — Round %d — Reviewer\n\n**Verdict:** %s\n\n" % (round_no, verdict)
            + (HEADER + rows if rows else "No findings.\n") + "\n---\n\n")


def security(rows="", dismissed="", round_no=1, scan=1, verdict=None):
    if verdict is None:
        verdict = "fail" if any(s in rows for s in ("| BLOCKER |", "| MAJOR |")) else "pass"
    text = "## 2026-12-21 — Round %d — Security\n\n**Verdict:** %s\n**Scan:** review/round-%d-scan.json\n\n" % (
        round_no, verdict, scan)
    text += (HEADER + rows) if rows else "No findings.\n"
    if dismissed:
        text += "\n" + DISMISSED + dismissed
    return text + "\n---\n\n"


def hit(n, file, line, severity="BLOCKER", rule="aws-access-key"):
    return {"id": "H%d" % n, "rule": rule, "severity": severity, "file": file, "line": line,
            "message": "an AWS access key", "match": "AKIA…MNOP"}


class Gate(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.task = Path(tmp.name) / "task"
        (self.task / "review").mkdir(parents=True)
        self.scans([])

    def scans(self, *rounds):
        for n, hits in enumerate(rounds, start=1):
            (self.task / "review" / ("round-%d-scan.json" % n)).write_text(
                json.dumps({"round": n, "base": "abc", "hits": hits}))

    def log(self, *parts):
        (self.task / "04-review-log.md").write_text("# Review log: demo\n\n" + "".join(parts), encoding="utf-8")

    def gate(self):
        return subprocess.run([sys.executable, str(GATE), "--task-dir", str(self.task)],
                              capture_output=True, text=True, timeout=60)

    def passes(self, *parts):
        self.log(*parts)
        proc = self.gate()
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.assertTrue(json.loads(proc.stdout)["pass"])
        return proc

    def blocks(self, *parts, says=()):
        self.log(*parts)
        proc = self.gate()
        self.assertEqual(proc.returncode, 1, proc.stdout + proc.stderr)
        result = json.loads(proc.stdout)
        self.assertFalse(result["pass"])
        text = json.dumps(result["problems"])
        for needle in says:
            self.assertIn(needle, text)
        return proc


class Verdicts(Gate):
    def test_clean_review_passes(self):
        self.passes(TESTER, reviewer(), security())

    def test_security_blocker_blocks_ship(self):
        rows = "| BLOCKER | src/auth/auth.controller.ts | 4 | A live payments key in code | Move it to config | open |\n"
        self.blocks(reviewer(), security(rows), says=("src/auth/auth.controller.ts:4", "BLOCKER"))

    def test_security_major_blocks_ship(self):
        rows = "| MAJOR | src/auth/auth.controller.ts | 10 | Logs the login body with the password | Drop the log | open |\n"
        self.blocks(reviewer(), security(rows), says=("src/auth/auth.controller.ts:10",))

    def test_reviewer_major_blocks_ship(self):
        rows = "| MAJOR | src/a.ts | 3 | Off by one | Use <= | open |\n"
        self.blocks(reviewer("changes_requested", rows), security(), says=("src/a.ts:3",))

    def test_reviewer_changes_requested_blocks_even_without_rows(self):
        self.blocks(reviewer("changes_requested"), security(), says=("changes",))

    def test_minor_and_nit_do_not_block(self):
        rows = ("| MINOR | src/a.ts | 3 | Name could be clearer | Rename | open |\n"
                "| NIT | src/a.ts | 4 | Trailing space | Trim | open |\n")
        self.passes(reviewer("approved", rows), security(rows))

    def test_a_resolved_blocker_does_not_block(self):
        # Resolved counts only for a finding an earlier round had open, and the
        # round that resolves it passes.
        found = "| BLOCKER | src/a.ts | 3 | Key in code | Remove | open |\n"
        fixed = "| BLOCKER | src/a.ts | 3 | Key in code | Remove | resolved |\n"
        self.scans([], [])
        self.passes(reviewer("changes_requested"), security(found),
                    reviewer(round_no=2), security(fixed, round_no=2, scan=2, verdict="pass"))

    def test_only_the_latest_round_counts(self):
        old = "| BLOCKER | src/a.ts | 3 | Key in code | Remove | open |\n"
        self.scans([], [])
        self.passes(reviewer("changes_requested", old), security(old),
                    reviewer(round_no=2), security(round_no=2, scan=2))


class Evidence(Gate):
    def test_no_security_section_blocks(self):
        self.blocks(TESTER, reviewer(), says=("Security",))

    def test_no_reviewer_section_blocks(self):
        self.blocks(security(), says=("Reviewer",))

    def test_a_security_section_for_an_older_scan_blocks(self):
        self.scans([], [])
        self.blocks(reviewer(), security(scan=1), says=("round-2-scan.json",))

    def test_no_scan_blocks(self):
        (self.task / "review" / "round-1-scan.json").unlink()
        self.blocks(reviewer(), security(), says=("scan",))

    def test_an_unanswered_hit_blocks(self):
        self.scans([hit(1, "src/k.ts", 7)])
        self.blocks(reviewer(), security(), says=("H1", "src/k.ts:7"))

    def test_a_hit_answered_by_a_finding_at_its_line(self):
        self.scans([hit(1, "src/k.ts", 7, severity="MAJOR")], [hit(1, "src/k.ts", 7, severity="MAJOR")])
        found = "| MAJOR | src/k.ts | 7 | Key in code | Remove | open |\n"
        fixed = "| MAJOR | src/k.ts | 7 | Key in code | Remove | resolved |\n"
        self.passes(reviewer("changes_requested"), security(found),
                    reviewer(round_no=2), security(fixed, round_no=2, scan=2, verdict="pass"))

    def test_a_hit_answered_by_a_lower_severity_finding_blocks(self):
        self.scans([hit(1, "src/k.ts", 7, severity="BLOCKER")])
        rows = "| MINOR | src/k.ts | 7 | Probably a test key | — | open |\n"
        self.blocks(reviewer(), security(rows), says=("H1",))

    def test_a_hit_dismissed_with_a_reason(self):
        self.scans([hit(1, "src/k.ts", 7)])
        self.passes(reviewer(), security(dismissed="| H1 | src/k.ts:7 | A documented AWS example key, used only in a unit test |\n"))

    def test_a_dismissal_without_a_reason_blocks(self):
        self.scans([hit(1, "src/k.ts", 7)])
        self.blocks(reviewer(), security(dismissed="| H1 | src/k.ts:7 |  |\n"), says=("H1",))

    def test_a_dismissal_of_a_hit_that_does_not_exist_blocks(self):
        self.blocks(reviewer(), security(dismissed="| H9 | src/k.ts:7 | made up |\n"), says=("H9",))


class Unreadable(Gate):
    def test_no_log_cannot_run(self):
        self.assertEqual(self.gate().returncode, 2)

    def test_an_unknown_severity_cannot_run(self):
        self.log(reviewer("approved", "| HIGH | src/a.ts | 3 | x | y | open |\n"), security())
        proc = self.gate()
        self.assertEqual(proc.returncode, 2)
        self.assertIn("HIGH", proc.stderr)

    def test_a_findings_table_with_another_header_cannot_run(self):
        self.log(reviewer(), security().replace("No findings.", "| Sev | Where | What |\n|---|---|---|\n| MAJOR | a | b |"))
        self.assertEqual(self.gate().returncode, 2)


if __name__ == "__main__":
    unittest.main()
