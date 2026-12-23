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
import fnmatch
import hashlib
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
import test_repro  # noqa: E402
import test_review_gate  # noqa: E402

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


def matches(glob, path):
    """True if a manifest path glob holds the repo-relative path.

    * is one name, ** any number of names; neither reaches a name that starts
    with a dot unless the glob spells the dot itself.
    """
    g, p = glob.split("/"), path.split("/")

    def go(i, j):
        if i == len(g):
            return j == len(p)
        if g[i] == "**":
            k = j
            while True:
                if go(i + 1, k):
                    return True
                if k == len(p) or p[k].startswith("."):
                    return False
                k += 1
        if j == len(p):
            return False
        if p[j].startswith(".") and not g[i].startswith("."):
            return False
        return fnmatch.fnmatchcase(p[j], g[i]) and go(i + 1, j + 1)

    return go(0, 0)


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


REVIEW_LOG = ".context/tasks/*/04-review-log.md"
PLUGIN_ROOT = "/plugin"
SCRIPT_CALL = re.compile(r'python3 "\$\{CLAUDE_PLUGIN_ROOT\}/((?:scripts|hooks)/[a-z_]+\.py)"([^`\n]*)')


def as_guard_sees(command):
    """The command with ${CLAUDE_PLUGIN_ROOT} filled in and the quotes taken off its words."""
    return command.replace('"${CLAUDE_PLUGIN_ROOT}', PLUGIN_ROOT).replace('.py"', ".py", 1)


class Matching(unittest.TestCase):
    def test_globs_both_sides(self):
        self.assertTrue(matches(REVIEW_LOG, ".context/tasks/2026-12-21-total/04-review-log.md"))
        self.assertFalse(matches(REVIEW_LOG, ".context/tasks/2026-12-21-total/status.json"))
        self.assertFalse(matches(REVIEW_LOG, ".context/tasks/a/b/04-review-log.md"))
        self.assertFalse(matches(REVIEW_LOG, ".context/04-review-log.md"))
        self.assertTrue(matches("**", "src/orders/orders.service.ts"))
        self.assertFalse(matches("**", ".git/objects/ab/cd"))
        self.assertFalse(matches("**", "src/.env"))
        self.assertTrue(matches(".git/refs/flok/**", ".git/refs/flok/repro/t-1/begin"))
        self.assertFalse(matches(".git/refs/flok/**", ".git/refs/heads/main"))
        self.assertTrue(matches(".context/**", ".context/tasks/t/review/round-1-scan.json"))

    def test_commands_both_sides(self):
        call = as_guard_sees('python3 "${CLAUDE_PLUGIN_ROOT}/hooks/events.py" opened --task t --artifact a --hash h')
        self.assertEqual(call, "python3 /plugin/hooks/events.py opened --task t --artifact a --hash h")
        self.assertTrue(allows("python3 */hooks/events.py *", call))
        self.assertFalse(allows("python3 */scripts/repro.py *", call))


# The main session's tools. commands/flok.md names no allowed-tools, so the
# orchestrator has the session's own; these are the ones its steps use.
ORCHESTRATOR_TOOLS = {"Read", "Write", "Edit", "Bash", "Agent"}
WRITE_TOOLS = {"Write", "Edit"}


def tools_of(name):
    return {t.strip() for t in frontmatter(ROOT / "agents" / (name + ".md"))["tools"].split(",")}


class FixModeWrites(test_repro.Project):
    """A whole fix task, step by step, with the real scripts in a temp repo.

    Each step names who takes it and the tool it takes it with. The tool must
    be one the writer has (its agent file's tools, or the orchestrator's), and
    every file the step creates, changes or removes inside the repo (.git
    included) must be inside the writer's write globs in the manifest: the
    pack's own for the orchestrator and its scripts, the agent's for a
    specialist. The scripts' writes are whatever the scripts really write. A
    specialist without a file tool writes nothing: it returns text, and the
    orchestrator appends it.
    """

    def snapshot(self):
        seen = {}
        for folder, _dirs, files in os.walk(str(self.repo)):
            for name in files:
                path = Path(folder) / name
                st = path.stat()
                seen[path.relative_to(self.repo).as_posix()] = (
                    st.st_mtime_ns, hashlib.sha256(path.read_bytes()).hexdigest())
        return seen

    def step(self, who, tool, action):
        before = self.snapshot()
        result = action()
        after = self.snapshot()
        written = {k for k in set(before) | set(after) if before.get(k) != after.get(k)}
        self.writes.append((who, tool, sorted(written)))
        return result

    def script(self, path, *args, code=0, env=None):
        proc = subprocess.run([sys.executable, str(ROOT / path)] + list(args), cwd=str(self.repo),
                              capture_output=True, text=True, timeout=300, env=env)
        self.assertEqual(proc.returncode, code, proc.stdout + proc.stderr)
        return proc

    def append(self, path, text):
        with open(str(self.repo / path), "a", encoding="utf-8") as handle:
            handle.write(text)

    def walk(self):
        self.writes = []
        task = ".context/tasks/" + test_repro.TASK
        log = task + "/04-review-log.md"
        home = self.tmp / "home"
        home.mkdir()
        env = dict(os.environ, HOME=str(home))
        # Intake (§9 steps 3, 5, 6): the orchestrator writes these with the Write tool.
        self.step("pack", "Write", lambda: [self.append(".context/active-task.txt", test_repro.TASK + "\n"),
                                            self.append(task + "/00-bug.md", "# Bug\n")])
        self.step("pack", "Bash", lambda: self.repro("begin"))
        self.step("flok-tester", "Write", lambda: self.write_test())
        run = self.step("pack", "Bash", lambda: self.run_repro(expect="Expected: 11"))
        self.assertEqual(run.returncode, 0, run.stdout + run.stderr)
        anchor = json.loads(run.stdout)["anchor"]
        self.step("flok-coder", "Edit", lambda: (self.repo / test_repro.SERVICE).write_text(
            test_repro.SERVICE_TEXT.replace("items.length - 1", "items.length"), encoding="utf-8"))
        self.runner("jest-passed.json", 0)  # the test's stand-in runner, not a step
        verify = self.step("pack", "Bash", lambda: self.repro("verify", "--anchor", anchor))
        self.assertEqual(verify.returncode, 0, verify.stdout + verify.stderr)
        self.step("pack", "Bash", lambda: self.script("scripts/run_checks.py", "--task-dir", task))
        template = (ROOT / "templates" / "04-review-log.md").read_text(encoding="utf-8").split("\n---\n")[0]
        self.step("pack", "Write", lambda: self.append(log, template + "\n---\n\n"))
        self.step("pack", "Bash", lambda: self.script("scripts/security_scan.py", "--task-dir", task))
        # §11 steps 3 to 5: both return their rounds; the orchestrator appends them word for word.
        reviewer = self.step("flok-reviewer", None, lambda: test_review_gate.reviewer())
        security = self.step("flok-security", None, lambda: test_review_gate.security())
        self.step("pack", "Edit", lambda: self.append(log, reviewer))
        self.step("pack", "Edit", lambda: self.append(log, security))
        text = (self.repo / log).read_text(encoding="utf-8")
        self.assertTrue(text.endswith(reviewer + security), "the rounds were not appended word for word")
        self.step("pack", "Bash", lambda: self.script("scripts/review_gate.py", "--task-dir", task))
        digest = hashlib.sha256((self.repo / log).read_bytes()).hexdigest()
        for kind in (["opened"], ["decided", "--decision", "approved"]):
            self.step("pack", "Bash", lambda kind=kind: self.script(
                "hooks/events.py", kind[0], "--task", test_repro.TASK, "--artifact", "04-review-log.md",
                "--hash", digest, *kind[1:], env=env))
        self.step("pack", "Write", lambda: self.append(task + "/status.json", "\n"))
        return self.writes

    def test_every_step_s_writer_tool_and_writes_match_the_manifest(self):
        p = pack()
        globs = {"pack": p["permissions"]["write"]}
        globs.update({a["name"]: a["permissions"]["write"] for a in p["agents"]})
        writes = self.walk()
        self.assertIn("flok-reviewer", [who for who, _tool, _paths in writes])
        for who, tool, paths in writes:
            tools = ORCHESTRATOR_TOOLS if who == "pack" else tools_of(who)
            with self.subTest(who=who, tool=tool):
                if tool is None:
                    self.assertEqual(paths, [], "%s used no tool but wrote %s" % (who, paths))
                else:
                    self.assertIn(tool, tools, "%s has no %s tool" % (who, tool))
            for path in paths:
                with self.subTest(who=who, path=path):
                    self.assertTrue(any(matches(g, path) for g in globs[who]),
                                    "%s writes %s, which its write globs %s do not hold" % (who, path, globs[who]))

    def test_an_agent_without_a_file_tool_has_no_write_globs(self):
        for agent in pack()["agents"]:
            with self.subTest(agent=agent["name"]):
                if not tools_of(agent["name"]) & WRITE_TOOLS:
                    self.assertEqual(agent["permissions"]["write"], [])
        names = [a["name"] for a in pack()["agents"] if not tools_of(a["name"]) & WRITE_TOOLS]
        self.assertEqual(sorted(names), ["flok-github-expert", "flok-reviewer", "flok-security"])


def section(text, start, end):
    return text[text.index(start):text.index(end, text.index(start))]


class ReviewerReturnsItsRound(unittest.TestCase):
    """The Reviewer returns its round as Security does; the orchestrator appends both."""

    def setUp(self):
        self.flok = (ROOT / "commands" / "flok.md").read_text(encoding="utf-8")
        self.agent = (ROOT / "agents" / "flok-reviewer.md").read_text(encoding="utf-8")

    def test_the_reviewer_returns_a_block(self):
        self.assertIn("Return exactly this block, filled in, and nothing after it", self.agent)
        self.assertNotIn("Append a dated round entry", self.agent)
        self.assertIn("nothing else", self.agent)
        self.assertIn("## <date> — Round <n> — Reviewer", self.agent)

    def test_record_checks_both_blocks_alike_and_appends_them_word_for_word(self):
        step = section(self.flok, "5. **Record.**", "6. **The gate**")
        self.assertNotIn("appended its own round", step)
        for heading in ("`— Round <r> — Reviewer`", "`— Round <r> — Security`"):
            self.assertIn(heading, step)
        for words in ("exactly one line starting with `## `", "exactly as it came back", "do not edit"):
            self.assertIn(words, step)
        self.assertLess(step.index("the Reviewer's block"), step.index("below it the Security block"))

    def test_the_state_machine_row_appends_both(self):
        row = [l for l in self.flok.splitlines() if l.startswith("| `review_in_progress` |")][0]
        self.assertIn("append the Reviewer's round and then the Security round", row)

    def test_the_docs_no_longer_say_the_reviewer_appends(self):
        doc = (ROOT / "docs" / "orchestrator.md").read_text(encoding="utf-8")
        self.assertNotIn("the Reviewer, which appends to `04-review-log.md`", doc)
        self.assertIn("Neither reviewer writes the log", doc)


class ReviewerBlockThroughTheGuard(unittest.TestCase):
    """hooks/guard.py lets the orchestrator append a Reviewer block, and still reads what it appends."""

    make_world = test_guard.GuardCases.make_world
    run_guard = test_guard.GuardCases.run_guard

    def write(self, content):
        return self.run_guard({"name": "append the Reviewer's round", "input": {
            "tool_name": "Edit", "tool_input": {
                "file_path": "{{REPO}}/.context/tasks/2026-12-19-demo/04-review-log.md",
                "old_string": "---\n", "new_string": "---\n\n" + content}}})

    def test_the_orchestrator_may_append_it(self):
        proc = self.write(test_review_gate.reviewer())
        self.assertEqual(proc.returncode, 0, proc.stderr)

    def test_but_not_personal_data_in_it(self):
        row = "| MINOR | src/a.ts | 3 | Logs someone@example.com | Drop it | open |\n"
        proc = self.write(test_review_gate.reviewer("changes_requested", row))
        self.assertEqual(proc.returncode, 2, proc.stderr)


class ScriptsTheOrchestratorRuns(unittest.TestCase):
    def test_every_script_flok_md_runs_is_allowed_but_worktrees(self):
        text = (ROOT / "commands" / "flok.md").read_text(encoding="utf-8")
        shell = pack()["permissions"]["shell"]
        calls = [m.group(0) for m in SCRIPT_CALL.finditer(text)]
        scripts = {m.group(1) for m in SCRIPT_CALL.finditer(text)}
        self.assertIn("hooks/events.py", scripts)
        self.assertIn("scripts/repro.py", scripts)
        for call in calls:
            command = as_guard_sees(call.rstrip()).replace("<", "x").replace(">", "x")
            if not command.split()[1].endswith("/scripts/worktrees.py"):
                command += " x" if command.endswith(".py") else ""
            with self.subTest(call=command):
                allowed = any(allows(p.replace("${pack}", PLUGIN_ROOT), command) for p in shell)
                self.assertEqual(allowed, "/scripts/worktrees.py" not in command, command)

    def test_events_is_allowed_like_the_other_scripts(self):
        self.assertIn("python3 ${pack}/hooks/events.py *", pack()["permissions"]["shell"])


class ShipStopRejected(unittest.TestCase):
    def setUp(self):
        self.text = (ROOT / "commands" / "flok.md").read_text(encoding="utf-8")

    def test_step_14_says_what_a_no_does(self):
        step = [l for l in self.text.splitlines() if l.startswith("14. `review_approved`")][0]
        for word in ("--decision rejected", "fix_in_progress", "step 10", "active-task.txt", "`strict`"):
            self.assertIn(word, step)

    def test_review_approved_row_says_what_a_no_does(self):
        row = [l for l in self.text.splitlines() if l.startswith("| `review_approved` |")][0]
        for word in ("--decision rejected", "coding_in_progress", "§9 step 14"):
            self.assertIn(word, row)


class ShipStopRejectedIsSavedFirst(unittest.TestCase):
    def setUp(self):
        self.text = (ROOT / "commands" / "flok.md").read_text(encoding="utf-8")

    def test_step_14_saves_the_words_before_anything_else(self):
        step = [l for l in self.text.splitlines() if l.startswith("14. `review_approved`")][0]
        no = step[step.index("If the developer says no"):]
        self.assertIn("before anything else", no)
        self.assertIn("their words", no)
        self.assertLess(no.index("`ship declined: "), no.index("--decision rejected"))
        self.assertLess(no.index("`closed without shipping: "), no.index("--decision rejected"))

    def test_resuming_reads_the_saved_words(self):
        resuming = section(self.text, "### Resuming\n\n- `repro_in_progress`", "## 10.")
        self.assertIn("`ship declined: ", resuming)
        self.assertIn("`closed without shipping: ", resuming)

    def test_the_row_saves_them_first_too(self):
        row = [l for l in self.text.splitlines() if l.startswith("| `review_approved` |")][0]
        self.assertIn("first", row[row.index("On a no"):])


class GitIgnore(unittest.TestCase):
    def test_python_caches_are_ignored(self):
        lines = (ROOT / ".gitignore").read_text(encoding="utf-8").splitlines()
        self.assertIn("__pycache__/", lines)
        self.assertIn("*.pyc", lines)


class ReadmeIsTrueToday(unittest.TestCase):
    def test_says_the_guard_side_is_not_released(self):
        text = (ROOT / "README.md").read_text(encoding="utf-8")
        body = re.search(r"^### Under agentkit's guard\n(.*?)(?=^#)", text, re.M | re.S).group(1)
        for words in ("not released yet", "refuses", "`hooks/`", "Once it is", "worktrees.py",
                      "feature"):
            self.assertIn(words, body)


class ReviewerReplyIsTheBlock(test_review_gate.Gate):
    """flok-reviewer.md says one thing about what to return, and the block it shows passes the gate."""

    def setUp(self):
        super().setUp()
        self.agent = (ROOT / "agents" / "flok-reviewer.md").read_text(encoding="utf-8")

    def example(self, verdict, round_no, status="open", rows=True):
        step = self.agent[self.agent.index("4. Return"):self.agent.index("## What not to do")]
        block = step[step.index("```\n") + 4:step.index("\n   ```", step.index("```\n") + 4)]
        lines = [l[3:] if l.startswith("   ") else l for l in block.splitlines()]
        text = "\n".join(lines).replace("<date>", "2026-12-21").replace("<n>", str(round_no))
        text = text.replace("approved | changes_requested", verdict)
        if not rows:
            head = text[:text.index("| Severity")]
            text = head + "No findings."
        else:
            text = text.replace("| open |", "| %s |" % status)
        return text + "\n\n---\n\n"

    def test_one_instruction_on_what_to_return(self):
        self.assertEqual(self.agent.count("Return exactly this block"), 1)
        self.assertNotIn("Report back", self.agent)
        done = self.agent[self.agent.index("## When done"):]
        for words in ("whole report", "re-review", "code fence", "`resolved`"):
            self.assertIn(words, done)

    def test_no_secret_or_email_in_a_finding(self):
        self.assertIn("Never copy a secret's value or an email address into a finding", self.agent)

    def test_a_first_review_from_the_example_passes(self):
        self.passes(self.example("approved", 1, rows=False), test_review_gate.security())

    def test_a_first_review_with_the_example_row_is_read_and_blocks(self):
        self.blocks(self.example("changes_requested", 1), test_review_gate.security(), says=("orders.service.ts",))

    def test_a_re_review_from_the_example_passes(self):
        self.scans([], [])
        self.passes(self.example("changes_requested", 1), test_review_gate.security(),
                    self.example("approved", 2, status="resolved"), test_review_gate.security(round_no=2, scan=2))

    def test_an_extra_line_after_the_block_is_refused(self):
        self.log(self.example("approved", 1, rows=False).replace(
            "\n\n---", "\n\nPreviously raised issues now resolved: none.\n\n---"), test_review_gate.security())
        self.assertEqual(self.gate().returncode, 2)
