"""Acceptance tests for milestone F4: the guard locks the reproduction test,
keeps Jira read-only, and keeps secrets and personal data out of the task
files.

Run with: python3 -m unittest discover tests
"""
import json
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import test_guard as base  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
CASES = ROOT / "tests" / "fixtures" / "hook-inputs" / "cases-f4.json"
TASK = "2026-12-19-demo"


class F4Cases(unittest.TestCase):
    def run_guard(self, case):
        # {{PLUGIN}}: this plugin's folder, so that a case names flok's own scripts/repro.py.
        return base.GuardCases.run_guard(self, base.substitute(case, {"{{PLUGIN}}": str(ROOT)}))

    def make_world(self, setup):
        repo, scratch, outside = base.GuardCases.make_world(self, setup)
        task = repo / ".context" / "tasks" / TASK
        if setup.get("fix") and task.is_dir():
            (task / "00-bug.md").write_text("# Bug: totals\n")
        if setup.get("stage") and task.is_dir():
            (task / "status.json").write_text(json.dumps({"stage": setup["stage"]}))
        (repo / "src" / "orders").mkdir(parents=True, exist_ok=True)
        (repo / "src" / "orders" / "orders.service.ts").write_text("export const x = 1;\n")
        if setup.get("locked"):
            (repo / "src" / "orders" / "total.spec.ts").write_text("it('counts', () => expect(8).toBe(11));\n")
            (task / "repro.json").write_text(json.dumps({
                "test": "src/orders/total.spec.ts", "name": "counts", "sha256": "0" * 64}))
        return repo, scratch, outside

    def test_cases(self):
        cases = json.loads(CASES.read_text(encoding="utf-8"))["cases"]
        self.assertGreaterEqual(len(cases), 40)
        for case in cases:
            with self.subTest(case=case["name"]):
                proc = self.run_guard(case)
                want = 2 if case["expect"] == "block" else 0
                self.assertEqual(proc.returncode, want, proc.stderr)
                if want:
                    self.assertIn("flok guard", proc.stderr)
                    self.assertGreater(len(proc.stderr.strip()), 30)


class Wiring(unittest.TestCase):
    def test_the_guard_also_sees_mcp_tools(self):
        config = json.loads((ROOT / "hooks" / "hooks.json").read_text(encoding="utf-8"))
        matchers = [e.get("matcher", "") for e in config["hooks"]["PreToolUse"]
                    if any("guard.py" in h.get("command", "") for h in e.get("hooks", []))]
        self.assertTrue(any("mcp__" in m for m in matchers), matchers)

    def test_guard_reads_the_shared_patterns(self):
        self.assertIn("security_patterns.json", (ROOT / "hooks" / "guard.py").read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
