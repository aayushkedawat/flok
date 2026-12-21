"""Static acceptance tests for milestone F1 (docs/milestones/F1.md).

Run with: python3 -m unittest discover tests
Standard library only.
"""
import json
import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
AGENTS = ROOT / "agents"
COMMAND = ROOT / "commands" / "flok.md"
TEMPLATES = ROOT / "templates"

STAGES = [
    "brief_created",
    "prd_drafted",
    "prd_approved",
    "architecture_drafted",
    "architecture_approved",
    "coding_in_progress",
    "coding_done",
    "testing_in_progress",
    "tests_failed",
    "tests_passed",
    "review_in_progress",
    "review_changes_requested",
    "review_approved",
    "shipping_in_progress",
    "shipped",
]

STATUS_KEYS = [
    "task",
    "title",
    "created",
    "stage",
    "pending_approval",
    "coder_progress",
    "retry_count",
    "retry_limit",
    "history",
]

# Keys the orchestrator procedure has to read to drive the state machine.
KEYS_COMMAND_MUST_MENTION = [
    "stage",
    "pending_approval",
    "retry_count",
    "retry_limit",
    "history",
]


def frontmatter(path):
    """Return the lines between the leading '---' fences, or []."""
    lines = path.read_text(encoding="utf-8").splitlines()
    if not lines or lines[0].strip() != "---":
        return []
    for i in range(1, len(lines)):
        if lines[i].strip() == "---":
            return lines[1:i]
    return []


def declared_tools(path):
    """Tool names from a `tools:` key, inline (a, b) or as a YAML list."""
    fm = frontmatter(path)
    tools = []
    for i, line in enumerate(fm):
        m = re.match(r"^tools\s*:\s*(.*)$", line)
        if not m:
            continue
        inline = m.group(1).strip().strip("[]")
        if inline:
            tools += [t.strip().strip("\"'") for t in inline.split(",")]
        for nxt in fm[i + 1:]:
            item = re.match(r"^\s+-\s*(.+)$", nxt)
            if not item:
                break
            tools.append(item.group(1).strip().strip("\"'"))
    # "Task(foo)" or "Agent(foo)" still declares the tool.
    return [re.sub(r"\(.*$", "", t).strip() for t in tools if t]


def command_text():
    return COMMAND.read_text(encoding="utf-8")


def specialist_stems():
    return sorted(p.stem for p in AGENTS.glob("flok-*.md"))


class AgentFiles(unittest.TestCase):
    def test_no_agent_declares_task_or_agent_tool(self):
        offenders = {}
        for path in sorted(AGENTS.glob("*.md")):
            bad = [t for t in declared_tools(path) if t in ("Task", "Agent")]
            if bad:
                offenders[path.name] = bad
        self.assertEqual(offenders, {})

    def test_every_agent_lists_its_tools(self):
        # An agent with no `tools:` line inherits every tool, Agent included.
        missing = [
            path.name
            for path in sorted(AGENTS.glob("*.md"))
            if not declared_tools(path)
        ]
        self.assertEqual(missing, [])

    def test_manager_agent_removed(self):
        self.assertFalse((AGENTS / "flok-manager.md").exists())
        files = (
            sorted(AGENTS.glob("*.md"))
            + sorted((ROOT / "commands").glob("*.md"))
            + [ROOT / "README.md"]
        )
        mentions = [
            str(p.relative_to(ROOT))
            for p in files
            if "flok-manager" in p.read_text(encoding="utf-8")
        ]
        self.assertEqual(mentions, [])

    def test_there_are_specialists(self):
        self.assertEqual(
            specialist_stems(),
            [
                "flok-architect",
                "flok-coder",
                "flok-github-expert",
                "flok-product-manager",
                "flok-reviewer",
                "flok-security",
                "flok-tester",
            ],
        )


class OrchestratorCommand(unittest.TestCase):
    def test_command_names_every_specialist(self):
        text = command_text()
        missing = [s for s in specialist_stems() if ("flok:" + s) not in text]
        self.assertEqual(missing, [])

    def test_dispatched_names_exist(self):
        dispatched = set(re.findall(r"flok:(flok-[a-z-]*[a-z])", command_text()))
        self.assertTrue(dispatched, "command dispatches no flok:flok-* agent")
        unknown = sorted(
            d for d in dispatched if not (AGENTS / (d + ".md")).exists()
        )
        self.assertEqual(unknown, [])

    def test_referenced_templates_exist(self):
        referenced = set(
            re.findall(r"templates/([A-Za-z0-9._-]+\.(?:md|json))", command_text())
        )
        self.assertIn("status.json", referenced)
        self.assertIn("00-brief.md", referenced)
        missing = sorted(r for r in referenced if not (TEMPLATES / r).exists())
        self.assertEqual(missing, [])

    def test_status_template_has_keys_command_reads(self):
        status = json.loads((TEMPLATES / "status.json").read_text(encoding="utf-8"))
        for key in STATUS_KEYS:
            self.assertIn(key, status)
        text = command_text()
        read = set(re.findall(r"status\.json\.([a-z_]+)", text))
        self.assertEqual(sorted(k for k in read if k not in status), [])
        for key in KEYS_COMMAND_MUST_MENTION:
            self.assertIn(key, text)

    def test_inline_status_skeleton_equals_template(self):
        # The command carries its own copy so it never has to read the
        # template from the plugin folder. The two must not drift.
        template = json.loads(
            (TEMPLATES / "status.json").read_text(encoding="utf-8")
        )
        skeletons = []
        for block in re.findall(r"```json\n(.*?)```", command_text(), re.S):
            try:
                data = json.loads(block)
            except ValueError:
                continue
            if isinstance(data, dict) and "stage" in data:
                skeletons.append(data)
        self.assertEqual(len(skeletons), 1, "expected one status.json skeleton")
        self.assertEqual(skeletons[0], template)
        self.assertEqual(list(skeletons[0]), list(template))

    def test_stage_names_unchanged(self):
        text = command_text()
        self.assertEqual([s for s in STAGES if s not in text], [])
        status = json.loads((TEMPLATES / "status.json").read_text(encoding="utf-8"))
        self.assertEqual(status["stage"], "brief_created")
        self.assertEqual(status["retry_limit"], 3)


class Docs(unittest.TestCase):
    def test_plugin_version(self):
        manifest = json.loads(
            (ROOT / ".claude-plugin" / "plugin.json").read_text(encoding="utf-8")
        )
        self.assertEqual(manifest["version"], "0.2.0-alpha.1")

    def test_prd_has_f1_amendment(self):
        lines = (ROOT / "docs" / "PRD.md").read_text(encoding="utf-8").splitlines()
        start = next(i for i, l in enumerate(lines) if l.startswith("## 5."))
        end = next(i for i, l in enumerate(lines) if l.startswith("## 6."))
        headings = [
            l for l in lines[start:end]
            if l.startswith("#") and "amendment" in l.lower()
        ]
        self.assertTrue(headings, "no Amendment heading under PRD section 5")

    def test_readme_describes_command_orchestrator(self):
        text = (ROOT / "README.md").read_text(encoding="utf-8")
        self.assertNotIn("seven agent", text.lower())
        self.assertNotIn("flok-manager", text)
        self.assertIn("orchestrator", text.lower())


if __name__ == "__main__":
    unittest.main()
