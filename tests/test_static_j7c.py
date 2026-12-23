"""J7c: flok under agentkit's guard.

agentpack.json at the repo root is the manifest agentkit's guard runs flok
by. These tests hold it to the contract schema, to the agent files, and to
what a guarded run must never be given. They also hold the parts of the
plugin the guard reads itself (hooks/hooks.json, plugin.json, the agent
frontmatter) to the form it accepts, check that hooks/guard.py works with
almost no environment, and check that the stop before ship records
pending_approval.

Run with: python3 -m unittest discover tests
Standard library only.
"""
import json
import os
import re
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import test_guard  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
PACK = ROOT / "agentpack.json"
CHECK = ROOT / "contracts" / "check_contracts.py"


def pack():
    return json.loads(PACK.read_text(encoding="utf-8"))


def frontmatter(path):
    text = path.read_text(encoding="utf-8")
    if not text.startswith("---\n"):
        return {}
    block = text[4:text.index("\n---", 4)]
    keys = {}
    for line in block.splitlines():
        m = re.match(r"^([A-Za-z][\w-]*):\s*(.*)$", line)
        if m:
            keys[m.group(1)] = m.group(2).strip()
    return keys


def blocks(p):
    """Every permission block: the pack's and each agent's."""
    yield "pack", p["permissions"]
    for agent in p["agents"]:
        yield agent["name"], agent["permissions"]


def shell_patterns(p):
    for name, block in blocks(p):
        for pattern in block["shell"]:
            yield name, pattern


def covers(glob, entry):
    """True if the pack's path glob holds every path the entry holds.

    The same glob, or a glob dir/** over an entry under dir/. A bare ** does
    not reach names that start with a dot (agentkit's guard reads it so).
    """
    if glob == entry:
        return True
    if glob == "**":
        return not any(part.startswith(".") for part in entry.split("/"))
    if glob.endswith("/**"):
        return entry.startswith(glob[:-2]) and ".." not in entry
    return False


def allows(pattern, command):
    """True if the shell pattern, with * matching anything, matches the command."""
    rx = "".join(".*" if ch == "*" else re.escape(ch) for ch in pattern)
    return re.fullmatch(rx, command) is not None


class Manifest(unittest.TestCase):
    def test_1_passes_the_contract_schema(self):
        proc = subprocess.run(
            [sys.executable, str(CHECK), str(PACK), "agentpack"],
            capture_output=True, text=True, timeout=60,
        )
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)

    def test_2_agents_match_the_agent_files(self):
        p = pack()
        files = sorted((ROOT / "agents").glob("*.md"))
        self.assertTrue(files)
        by_path = {a["path"]: a for a in p["agents"]}
        self.assertEqual(len(by_path), len(p["agents"]), "an agent path is listed twice")
        self.assertEqual(sorted(by_path), sorted("agents/" + f.name for f in files))
        for f in files:
            agent = by_path["agents/" + f.name]
            meta = frontmatter(f)
            self.assertEqual(agent["name"], meta["name"], f.name)
            self.assertEqual(agent["model"], meta["model"], f.name)
        self.assertTrue((ROOT / p["entry"]["path"]).is_file(), p["entry"]["path"])

    def test_version_is_the_plugin_version(self):
        plugin = json.loads((ROOT / ".claude-plugin" / "plugin.json").read_text(encoding="utf-8"))
        self.assertEqual(pack()["version"], plugin["version"])

    def test_3_no_agent_is_wider_than_the_pack(self):
        p = pack()
        top = p["permissions"]
        for agent in p["agents"]:
            for kind in ("read", "write"):
                for entry in agent["permissions"][kind]:
                    with self.subTest(agent=agent["name"], kind=kind, entry=entry):
                        self.assertTrue(any(covers(g, entry) for g in top[kind]), entry)
            for entry in agent["permissions"]["shell"]:
                with self.subTest(agent=agent["name"], kind="shell", entry=entry):
                    self.assertIn(entry, top["shell"])

    def test_3_covers_both_sides(self):
        self.assertTrue(covers(".context/**", ".context/tasks/**"))
        self.assertTrue(covers("**", "src/**"))
        self.assertTrue(covers(".git/refs/flok/**", ".git/refs/flok/**"))
        self.assertFalse(covers("**", ".git/objects/**"))
        self.assertFalse(covers("**", ".context/tasks/**"))
        self.assertFalse(covers(".context/tasks/**", ".context/**"))
        self.assertFalse(covers(".git/refs/flok/**", ".git/refs/**"))
        self.assertFalse(covers(".context/**", ".contextual/**"))

    def test_4_nothing_goes_out(self):
        for name, block in blocks(pack()):
            with self.subTest(block=name):
                self.assertEqual(block["network"], [])
                self.assertEqual(block["mcp"], [])
                self.assertIs(block["sendsOut"], False)
                self.assertIs(block["privateData"], False)

    FORBIDDEN = [
        "git push origin main", "git push", "git merge feature", "git commit -m x",
        "gh pr create", "gh", "rm -rf x", "rm x", "curl https://example.invalid",
        "npm install x", "npm install", "npm ci", "npm publish", "agentkit run x",
        "osascript -e x", "launchctl load x", "open x",
    ]
    FIRST_WORDS = {"env", "xargs", "find", "timeout", "nohup", "sh", "bash", "zsh"}
    INTERPRETERS = re.compile(r"^(python[\d.]*|node|nodejs|ruby|perl|php|deno|bun|lua|Rscript|osascript)$")

    def test_5_no_pattern_allows_what_a_guarded_run_must_not_do(self):
        for name, pattern in shell_patterns(pack()):
            with self.subTest(block=name, pattern=pattern):
                for command in self.FORBIDDEN:
                    self.assertFalse(allows(pattern, command), command)
                words = pattern.split()
                self.assertNotIn(words[0], self.FIRST_WORDS)
                if self.INTERPRETERS.match(words[0]):
                    for word in words[1:]:
                        if "*" in word:
                            break
                        self.assertFalse(word.startswith("-"), "an option before the first wildcard")

    def test_5_the_checks_catch_what_they_should(self):
        # Both sides: patterns that must fail the checks above do.
        self.assertTrue(allows("git *", "git push origin main"))
        self.assertTrue(allows("npm *", "npm ci"))
        self.assertFalse(allows("git status *", "git push origin main"))
        self.assertTrue(self.INTERPRETERS.match("python3"))

    def test_6_nothing_private(self):
        def strings(value):
            if isinstance(value, str):
                yield value
            elif isinstance(value, dict):
                for k, v in value.items():
                    yield k
                    yield from strings(v)
            elif isinstance(value, list):
                for v in value:
                    yield from strings(v)

        text = PACK.read_text(encoding="utf-8")
        self.assertNotIn("/Users/", text)
        self.assertNotIn("~", text)
        self.assertNotIn("@", text)
        for s in strings(pack()):
            self.assertFalse(s.startswith("/"), s)
            self.assertIsNone(re.match(r"^[A-Za-z]:[\\/]", s), s)


class GuardAcceptsThePlugin(unittest.TestCase):
    """The parts of the plugin agentkit's guard reads itself, in the form it accepts."""

    HOOK_COMMAND = re.compile(r'^python3 "\$\{CLAUDE_PLUGIN_ROOT\}/([A-Za-z0-9_\-/.]+)\.py"$')

    def test_7_hooks_json_keeps_the_accepted_form(self):
        hooks = json.loads((ROOT / "hooks" / "hooks.json").read_text(encoding="utf-8"))
        self.assertEqual(set(hooks), {"description", "hooks"})
        self.assertEqual(set(hooks["hooks"]), {"PreToolUse"})
        seen = 0
        for group in hooks["hooks"]["PreToolUse"]:
            self.assertLessEqual(set(group), {"matcher", "hooks"})
            for hook in group["hooks"]:
                seen += 1
                self.assertEqual(set(hook), {"type", "command", "timeout"}, hook)
                self.assertEqual(hook["type"], "command")
                self.assertIsInstance(hook["timeout"], (int, float))
                self.assertNotIsInstance(hook["timeout"], bool)
                m = self.HOOK_COMMAND.match(hook["command"])
                self.assertIsNotNone(m, hook["command"])
                self.assertNotIn("..", m.group(1))
                self.assertTrue((ROOT / (m.group(1) + ".py")).is_file(), m.group(1))
        self.assertGreater(seen, 0)

    def test_7_the_form_check_refuses_other_forms(self):
        for bad in ('python3 "${CLAUDE_PLUGIN_ROOT}/hooks/guard.py" --x',
                    'python3 ${CLAUDE_PLUGIN_ROOT}/hooks/guard.py',
                    'bash -c "python3 hooks/guard.py"',
                    'python3 "${CLAUDE_PLUGIN_ROOT}/hooks/../x.py"'):
            m = self.HOOK_COMMAND.match(bad)
            self.assertTrue(m is None or ".." in m.group(1), bad)

    PLUGIN_KEYS = {"$schema", "name", "displayName", "version", "description", "author", "homepage",
                   "repository", "license", "keywords", "category", "tags", "source", "strict",
                   "agents", "commands", "skills"}

    def test_8_plugin_and_frontmatter_keys(self):
        plugin = json.loads((ROOT / ".claude-plugin" / "plugin.json").read_text(encoding="utf-8"))
        self.assertLessEqual(set(plugin), self.PLUGIN_KEYS)
        for f in sorted((ROOT / "agents").glob("*.md")):
            with self.subTest(agent=f.name):
                self.assertLessEqual(set(frontmatter(f)), {"name", "description", "color", "model", "tools"})
        others = sorted((ROOT / "commands").glob("*.md")) + sorted(ROOT.glob("skills/**/SKILL.md"))
        self.assertTrue(others)
        for f in others:
            with self.subTest(file=str(f.relative_to(ROOT))):
                self.assertFalse({"hooks", "mcpServers", "permissionMode"} & set(frontmatter(f)))


class GuardWithAlmostNoEnvironment(unittest.TestCase):
    """hooks/guard.py as agentkit's guard may start it: -I, PATH only, no Claude variables."""

    CASES = {
        "push to main": 2,
        "ordinary command": 0,
        "push to main with no active flok task": 0,
    }

    # test_guard's helpers, not its tests (those run in test_guard.py).
    make_world = test_guard.GuardCases.make_world
    run_guard = test_guard.GuardCases.run_guard

    def bare(self, case):
        setup = case.get("setup", {})
        repo, scratch, outside = self.make_world(setup)
        mapping = {"{{REPO}}": str(repo), "{{SCRATCH}}": str(scratch), "{{OUTSIDE}}": str(outside)}
        payload = {
            "session_id": "test-session",
            "transcript_path": str(outside / "transcript.jsonl"),
            "cwd": str(repo),
            "scratchpad_dir": str(scratch),
            "permission_mode": "acceptEdits",
            "hook_event_name": "PreToolUse",
            "tool_use_id": "toolu_test",
        }
        payload.update(test_guard.substitute(case["input"], mapping))
        return subprocess.run(
            [sys.executable, "-I", str(test_guard.GUARD)],
            input=json.dumps(payload), capture_output=True, text=True,
            cwd=str(repo), env={"PATH": "/usr/bin:/bin"}, timeout=30,
        )

    def test_9_same_answers_with_almost_no_environment(self):
        cases = {c["name"]: c for c in test_guard.load_cases()}
        for name, code in self.CASES.items():
            with self.subTest(case=name):
                case = cases[name]
                self.assertEqual(code, 2 if case["expect"] == "block" else 0)
                today = self.run_guard(case)
                bare = self.bare(case)
                self.assertEqual(today.returncode, code, today.stderr)
                self.assertEqual(bare.returncode, code, bare.stderr)
                self.assertEqual(bare.stdout, "")
                if code == 2:
                    self.assertIn("flok guard", bare.stderr)


class StopBeforeShip(unittest.TestCase):
    def setUp(self):
        self.text = (ROOT / "commands" / "flok.md").read_text(encoding="utf-8")

    def line(self, start):
        found = [l for l in self.text.splitlines() if l.startswith(start)]
        self.assertEqual(len(found), 1, start)
        return found[0]

    def test_10_step_14_records_pending_approval(self):
        step = self.line("14. `review_approved`")
        for word in ("pending_approval", "04-review-log.md", "events.py", "opened", "decided",
                     "shipping_in_progress"):
            self.assertIn(word, step)

    def test_10_review_approved_row_records_pending_approval(self):
        row = self.line("| `review_approved` |")
        for word in ("pending_approval", "04-review-log.md", "shipping_in_progress"):
            self.assertIn(word, row)


class ReadmeSection(unittest.TestCase):
    def test_under_agentkits_guard(self):
        text = (ROOT / "README.md").read_text(encoding="utf-8")
        m = re.search(r"^### Under agentkit's guard\n(.*?)(?=^#)", text, re.M | re.S)
        self.assertIsNotNone(m, "README has no section \"Under agentkit's guard\"")
        body = m.group(1)
        for word in ("agentkit pack approve", "network", "Glob", "Grep", "ship"):
            self.assertIn(word, body)


if __name__ == "__main__":
    unittest.main()
