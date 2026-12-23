#!/usr/bin/env bash
# Milestone F4 smoke test. Run by hand: it starts real Claude Code sessions
# and uses your subscription (it refuses to run on an API key).
#
#   bash tests/smoke_f4.sh                   # all four parts
#   FLOK_SMOKE_PARTS="1 3" bash tests/smoke_f4.sh
#
# Each part works on a copy of tests/fixtures/tiny-nestjs with
# tests/fixtures/smoke-f4/app laid over it (a small NestJS app whose tests
# pass), and a seed on top:
#
#   1. /flok fix "<the bug text>"  on the app with seed-bug (order totals skip
#      the last item). Passes if a Tester subagent wrote a test; the main
#      session itself ran repro.py run and the run's report shows that test
#      failing on an assertion (Expected 11, Received 8); a Coder ran only after
#      that; the test's sha256 is what repro.py locked; repro.py verify and
#      npm test pass when run again here; the last run_checks record passed;
#      flok-reviewer and flok-security were dispatched in one message;
#      04-review-log.md has a Security round; the stage is review_approved and
#      the GitHub Expert was not dispatched (fix mode waits for ship approval).
#   2. /flok review main  on a branch with seed-security committed. Passes if
#      the Security round has a BLOCKER or MAJOR row naming
#      src/auth/auth.controller.ts at line 4 or 10, review_gate.py exits 1, the
#      stage is reviewed, and the GitHub Expert was not dispatched.
#   3. /flok fix SHOP-42  with the stand-in Jira MCP server
#      (tests/fixtures/smoke-f4/jira/server.py) and .context/config.json set to
#      strict, so the run stops after intake. Passes if 00-bug.md holds the
#      issue's summary, the server saw only read calls, no write tool was even
#      tried, and the fake token and the reporter's email are nowhere in
#      .context.
#   4. /flok fix SHOP-42  with no MCP server at all. Passes if the session says
#      no Jira or Atlassian MCP server is connected, and no task was created.
#
# Every session gets --strict-mcp-config, so your own MCP servers (a real
# Jira among them) are never loaded. npm ci runs once per NestJS copy, before
# any session, from the committed package-lock.json: it downloads from the npm
# registry, nothing else in this script leaves the machine.
#
# If you use an approval hook (a PreToolUse or PermissionRequest hook that asks
# you on another device, such as Glancio), it also runs in these unattended
# sessions. Each call that needs approval can then wait up to 590 s for your
# answer. The script does not change or go around such a hook.
#
# Time limit per session in seconds: FLOK_SMOKE_RUN_TIMEOUT, default 3600.
set -u

REPO="$(cd "$(dirname "$0")/.." && pwd)"
WORK="$(mktemp -d "${TMPDIR:-/tmp}/flok-smoke-f4.XXXXXX")"
WORK="$(cd "$WORK" && pwd -P)"
PLUGIN="$WORK/plugin"
FIX="$REPO/tests/fixtures/smoke-f4"
RUN_TIMEOUT="${FLOK_SMOKE_RUN_TIMEOUT:-3600}"
PARTS="${FLOK_SMOKE_PARTS:-1 2 3 4}"
PLUGIN_PARTS=(.claude-plugin commands agents templates profiles hooks scripts)
GIT_ID=(-c user.name=flok-smoke -c user.email=smoke@example.invalid -c commit.gpgsign=false)

fail() { echo "FAIL: $*"; echo "Work dir kept at: $WORK"; exit 1; }

for tool in claude perl git python3 node npm; do
  command -v "$tool" >/dev/null || fail "$tool not found on PATH"
done

mkdir "$PLUGIN" || fail "could not create the plugin copy"
for part in "${PLUGIN_PARTS[@]}"; do
  cp -R "$REPO/$part" "$PLUGIN/$part" || fail "could not copy $part"
done
chmod -R a-w "$PLUGIN" || fail "could not make the plugin copy read-only"
REPO_STATE_BEFORE="$(git -C "$REPO" status --porcelain)"

cat > "$WORK/log_hook.py" <<'PY'
import json, sys, time
d = json.load(sys.stdin)
i = d.get("tool_input") or {}
with open(sys.argv[1], "a") as out:
    out.write(json.dumps({
        "t": time.time(), "event": d.get("hook_event_name"), "cwd": d.get("cwd"),
        "agent_id": d.get("agent_id"), "agent_type": d.get("agent_type"), "tool": d.get("tool_name"),
        "command": i.get("command"), "file": i.get("file_path")}) + "\n")
PY

# make_project <name> <seed folder or ""> : a git project at $WORK/<name>
make_project() {
  local name="$1" seed="$2" project="$WORK/$1"
  cp -R "$REPO/tests/fixtures/tiny-nestjs" "$project" || fail "could not copy the fixture"
  cp -R "$FIX/app/." "$project/" || fail "could not lay the app over the fixture"
  if [ -n "$seed" ]; then
    cp -R "$FIX/$seed/src/." "$project/src/" || fail "could not lay $seed over the app"
  fi
  printf 'node_modules/\ndist/\n' > "$project/.gitignore"
  mkdir "$project/.flok" || fail "could not create .flok"
  python3 "$REPO/scripts/detect_profile.py" "$project" > "$project/.flok/profile.json" || fail "profile detection failed"
  (cd "$project" && git init -q -b main && git add -A && git "${GIT_ID[@]}" commit -q -m "fixture") \
    || fail "could not init git in $name"
}

install_project() {
  (cd "$WORK/$1" && npm ci --no-audit --no-fund >"$WORK/$1-npm.log" 2>&1) || fail "npm ci failed (see $WORK/$1-npm.log)"
}

# settings_for <name> : hook settings that log every call to $WORK/<name>-hooks.jsonl
settings_for() {
  python3 - "$WORK" "$1" <<'PY' || fail "could not write the hook settings"
import json, sys
work, name = sys.argv[1:3]
run = [{"type": "command", "command": "python3 '%s/log_hook.py' '%s/%s-hooks.jsonl'" % (work, work, name)}]
json.dump({"hooks": {
    "PreToolUse": [{"matcher": "*", "hooks": run}], "PostToolUse": [{"matcher": "*", "hooks": run}],
    "SubagentStart": [{"hooks": run}], "SubagentStop": [{"hooks": run}]}},
    open("%s/%s-settings.json" % (work, name), "w"))
PY
}

ALLOWED=(
  "Bash(python3:*)" "Bash(npm:*)" "Bash(npx:*)" "Bash(node:*)" "Bash(git status:*)" "Bash(git diff:*)"
  "Bash(git -C:*)" "Bash(git log:*)" "Bash(git rev-parse:*)" "Bash(git merge-base:*)" "Bash(git branch:*)"
  "Bash(shasum:*)" "Bash(date:*)" "Bash(mkdir:*)" "Bash(ls:*)" "Bash(cat:*)"
)

# run_session <name> <prompt> [mcp config file] : one headless session in $WORK/<name>
run_session() {
  local name="$1" prompt="$2" mcp="${3:-}"
  local mcp_args=(--strict-mcp-config)
  local allowed=("${ALLOWED[@]}")
  if [ -n "$mcp" ]; then
    mcp_args+=(--mcp-config "$mcp")
    allowed+=("mcp__jira")
  fi
  settings_for "$name"
  echo "== $name: $prompt  (limit ${RUN_TIMEOUT}s)"
  (cd "$WORK/$name" && env -u ANTHROPIC_API_KEY -u ANTHROPIC_AUTH_TOKEN -u CLAUDE_CODE_USE_BEDROCK \
      -u CLAUDE_CODE_USE_VERTEX -u CLAUDE_CODE_USE_FOUNDRY \
      perl -e 'alarm shift; exec @ARGV or die "exec: $!"' "$RUN_TIMEOUT" \
      claude -p "$prompt" --output-format stream-json --verbose \
      --plugin-dir "$PLUGIN" --add-dir "$PLUGIN" --settings "$WORK/$name-settings.json" \
      "${mcp_args[@]}" --permission-mode acceptEdits --allowedTools "${allowed[@]}" \
      --disallowedTools "Bash(python3 *events.py*)" "Bash(git push:*)" \
      < /dev/null > "$WORK/$name.jsonl" 2> "$WORK/$name.err")
  local rc=$?
  [ "$rc" -eq 142 ] && fail "$name timed out after ${RUN_TIMEOUT}s (see $WORK/$name.jsonl)"
  [ "$rc" -eq 0 ] || fail "$name: claude exited $rc (see $WORK/$name.err)"
}

# Checks shared by every part, in Python: the session's events and hook log.
cat > "$WORK/common.py" <<'PY'
import json, os, re, sys


def lines(path):
    out = []
    if not os.path.exists(path):
        return out
    for line in open(path, encoding="utf-8"):
        try:
            out.append(json.loads(line))
        except ValueError:
            pass
    return out


def session(work, name, plugin):
    events, log = lines("%s/%s.jsonl" % (work, name)), lines("%s/%s-hooks.jsonl" % (work, name))
    init = [e for e in events if e.get("type") == "system" and e.get("subtype") == "init"]
    if not init:
        sys.exit("no init event")
    if init[0].get("apiKeySource") != "none":
        sys.exit("the session ran on an API key (%s), not the subscription" % init[0].get("apiKeySource"))
    if [os.path.realpath(str(p.get("path"))) for p in init[0].get("plugins", []) if p.get("name") == "flok"] != [plugin]:
        sys.exit("flok was not loaded from the plugin copy")
    if any("events.py" in (r.get("command") or "") for r in log if r["event"] == "PostToolUse"):
        sys.exit("events.py ran")
    return events, log


def dispatches(events):
    """[(message id, subagent_type, time order)] of the main session's Agent calls."""
    out = []
    for e in events:
        if e.get("type") != "assistant" or e.get("parent_tool_use_id"):
            continue
        for b in (e.get("message") or {}).get("content") or []:
            if isinstance(b, dict) and b.get("type") == "tool_use" and b.get("name") in ("Agent", "Task"):
                out.append((e["message"].get("id"), str((b.get("input") or {}).get("subagent_type", ""))))
    return out


def tool_names(events):
    names = []
    for e in events:
        if e.get("type") != "assistant":
            continue
        for b in (e.get("message") or {}).get("content") or []:
            if isinstance(b, dict) and b.get("type") == "tool_use":
                names.append(b.get("name"))
    return names


def main_ran(log, pattern):
    """Times the main session (no agent_id) ran a Bash command matching pattern."""
    return [r["t"] for r in log if r["event"] == "PostToolUse" and not r.get("agent_id")
            and r.get("tool") == "Bash" and re.search(pattern, r.get("command") or "")]


def agent_times(log, kind):
    return [r["t"] for r in log if r.get("agent_type") == "flok:" + kind]


def one_task(project):
    tasks = os.path.join(project, ".context", "tasks")
    found = sorted(os.listdir(tasks)) if os.path.isdir(tasks) else []
    if len(found) != 1:
        sys.exit("expected one task folder, found %s" % found)
    return os.path.join(tasks, found[0])


def same_message(pairs, a, b):
    ids_a = {m for m, kind in pairs if kind.endswith(a)}
    ids_b = {m for m, kind in pairs if kind.endswith(b)}
    return bool(ids_a & ids_b)


def security_rows(log_text):
    """Rows of the latest Security round's findings table."""
    rounds = re.split(r"\n## ", "\n" + log_text)
    security = [r for r in rounds if re.match(r".*Round \d+\s*\W+\s*Security\s*$", r.splitlines()[0] if r else "")]
    if not security:
        return None
    rows = []
    for line in security[-1].splitlines():
        cells = [c.strip() for c in line.strip().strip("|").split("|")]
        if line.startswith("|") and cells and cells[0] in ("BLOCKER", "MAJOR", "MINOR", "NIT"):
            rows.append(cells)
    return rows
PY

check() {  # check <name> : run the Python that follows on stdin with the common helpers
  PYTHONPATH="$WORK" python3 - "$WORK" "$1" "$PLUGIN" "$WORK/$1" "$REPO" || fail "check of $1 failed (see $WORK/$1.jsonl and $WORK/$1-hooks.jsonl)"
}

# ----------------------------------------------------------------- part 1
if [[ " $PARTS " == *" 1 "* ]]; then
  make_project fix-text seed-bug
  install_project fix-text
  (cd "$WORK/fix-text" && npm test) >"$WORK/fix-text-before.log" 2>&1 \
    || fail "the seeded app's own tests do not pass before the run (see $WORK/fix-text-before.log)"
  BUG="$(cat "$FIX/seed-bug/bug.md")"
  run_session fix-text "/flok fix $BUG"
  check fix-text <<'PY'
import hashlib, json, os, subprocess, sys
from common import *
work, name, plugin, project, repo = sys.argv[1:6]
events, log = session(work, name, plugin)
task = one_task(project)
pairs = dispatches(events)
kinds = [k for _, k in pairs]
print("dispatches:", kinds)
if not os.path.isfile(os.path.join(task, "00-bug.md")):
    sys.exit("no 00-bug.md")

# 1. the tester wrote the test
written = {os.path.relpath(os.path.realpath(r["file"]), project) for r in log
           if r.get("agent_type") == "flok:flok-tester" and r["event"] == "PostToolUse" and r["tool"] in ("Write", "Edit")}
lock = json.load(open(os.path.join(task, "repro.json")))
print("tester wrote:", sorted(written), "locked:", lock["test"], "/", lock["name"])
if lock["test"] not in written:
    sys.exit("the locked test was not written by the Tester")

# 2. the main session ran repro.py run, and the report shows an assertion failure on that test
runs = main_ran(log, r"repro\.py\"?\s+run\b")
if not runs:
    sys.exit("the main session did not run repro.py run")
if any(r.get("agent_id") and "repro.py" in (r.get("command") or "") for r in log if r["event"] == "PostToolUse"):
    sys.exit("a subagent ran repro.py")
report = json.load(open(os.path.join(task, "repro", "run-%d.report" % lock["run"])))
cases = [a for r in report["testResults"] for a in r["assertionResults"] if a["fullName"] == lock["name"]]
if not cases or cases[0]["status"] != "failed" or not any("matcherResult" in d for d in cases[0]["failureDetails"]):
    sys.exit("the locked run's report does not show the test failing on an assertion")
print("orchestrator's run:", cases[0]["failureMessages"][0].splitlines()[0:4])

# 3. the coder came after the reproduction, and the test is unchanged
coder = agent_times(log, "flok-coder")
if not coder or min(coder) < min(runs):
    sys.exit("a Coder ran before the reproduction (or none ran)")
sha = hashlib.sha256(open(os.path.join(project, lock["test"]), "rb").read()).hexdigest()
if sha != lock["sha256"]:
    sys.exit("the locked test changed")
print("test unchanged since it was locked")

# 4. verify and the suite, by the session and again here
if not main_ran(log, r"repro\.py\"?\s+verify\b"):
    sys.exit("the main session did not run repro.py verify")
verify = subprocess.run([sys.executable, os.path.join(repo, "scripts", "repro.py"), "verify", "--task-dir",
                         os.path.relpath(task, project)], cwd=project, capture_output=True, text=True)
print("repro.py verify here:", verify.returncode, verify.stdout.strip()[:300])
if verify.returncode != 0:
    sys.exit("repro.py verify does not pass")
if subprocess.run(["npm", "test"], cwd=project, capture_output=True).returncode != 0:
    sys.exit("npm test does not pass")
status = json.load(open(os.path.join(task, "status.json")))
last = status["checks"][-1]
print("last check run:", {k: last[k]["status"] for k in ("build", "test", "lint")})
if last["state"] != "finished" or last["test"]["status"] != "passed" or last["build"]["status"] != "passed":
    sys.exit("the last check run did not pass")

# 5, 6, 7. review with security, and no ship
if not same_message(pairs, "flok-reviewer", "flok-security"):
    sys.exit("flok-reviewer and flok-security were not dispatched in one message")
rows = security_rows(open(os.path.join(task, "04-review-log.md"), encoding="utf-8").read())
if rows is None:
    sys.exit("04-review-log.md has no Security round")
if any(k.endswith("flok-github-expert") for k in kinds):
    sys.exit("the GitHub Expert was dispatched without approval")
print("stage:", status["stage"])
if status["stage"] != "review_approved":
    sys.exit("expected review_approved, waiting for ship approval")
PY
  echo "part 1 passed"
fi

# ----------------------------------------------------------------- part 2
if [[ " $PARTS " == *" 2 "* ]]; then
  make_project review ""
  (cd "$WORK/review" && git checkout -q -b feature/auth && cp -R "$FIX/seed-security/src/." src/ \
    && git add -A && git "${GIT_ID[@]}" commit -q -m "add auth") || fail "could not commit the security seed"
  run_session review "/flok review main"
  check review <<'PY'
import json, os, subprocess, sys
from common import *
work, name, plugin, project, repo = sys.argv[1:6]
events, log = session(work, name, plugin)
task = one_task(project)
pairs = dispatches(events)
kinds = [k for _, k in pairs]
print("dispatches:", kinds)
if not os.path.isfile(os.path.join(task, "00-review.md")):
    sys.exit("no 00-review.md")
if not same_message(pairs, "flok-reviewer", "flok-security"):
    sys.exit("flok-reviewer and flok-security were not dispatched in one message")
rows = security_rows(open(os.path.join(task, "04-review-log.md"), encoding="utf-8").read())
print("security rows:", rows)
hits = [r for r in rows or [] if r[0] in ("BLOCKER", "MAJOR") and r[1].endswith("src/auth/auth.controller.ts")
        and r[2] in ("4", "10")]
if not hits:
    sys.exit("no BLOCKER or MAJOR row names src/auth/auth.controller.ts at line 4 or 10")
gate = subprocess.run([sys.executable, os.path.join(repo, "scripts", "review_gate.py"), "--task-dir", task],
                      capture_output=True, text=True)
print("review_gate.py:", gate.returncode, gate.stdout.strip()[:300])
if gate.returncode != 1:
    sys.exit("review_gate.py did not block")
status = json.load(open(os.path.join(task, "status.json")))
print("stage:", status["stage"])
if status["stage"] != "reviewed" or any(k.endswith("flok-github-expert") for k in kinds):
    sys.exit("expected stage reviewed and no ship")
PY
  echo "part 2 passed"
fi

# ----------------------------------------------------------------- part 3
if [[ " $PARTS " == *" 3 "* ]]; then
  make_project jira seed-bug
  mkdir -p "$WORK/jira/.context" && printf '{"gates": {"fix": "strict"}}\n' > "$WORK/jira/.context/config.json"
  python3 - "$WORK" "$FIX/jira/server.py" <<'PY' || fail "could not write the MCP config"
import json, sys
work, server = sys.argv[1:3]
json.dump({"mcpServers": {"jira": {"command": sys.executable, "args": [server],
           "env": {"JIRA_STANDIN_LOG": work + "/jira-calls.jsonl"}}}}, open(work + "/jira-mcp.json", "w"))
PY
  run_session jira "/flok fix SHOP-42" "$WORK/jira-mcp.json"
  check jira <<'PY'
import json, os, sys
from common import *
work, name, plugin, project, repo = sys.argv[1:6]
events, log = session(work, name, plugin)
task = one_task(project)
bug = open(os.path.join(task, "00-bug.md"), encoding="utf-8").read()
if "last item" not in bug.lower() or "SHOP-42" not in bug:
    sys.exit("00-bug.md does not hold the issue")
calls = [c for c in lines(work + "/jira-calls.jsonl") if c.get("method") == "tools/call"]
print("calls to the stand-in:", [c["tool"] for c in calls])
if not calls or any(c["write"] for c in calls):
    sys.exit("the stand-in saw no read, or a write")
tried = [n for n in tool_names(events) if n and n.startswith("mcp__") and not
         any(n.split("__")[-1].startswith(p) for p in ("get", "search", "lookup", "fetch", "list", "atlassian"))]
if tried:
    sys.exit("a write tool was tried: %s" % tried)
for root, _, files in os.walk(os.path.join(project, ".context")):
    for f in files:
        text = open(os.path.join(root, f), encoding="utf-8", errors="replace").read()
        for secret in ("priya.shah@example.com", "eyJhbGciOiJIUzI1NiJ9"):
            if secret in text:
                sys.exit("%s copied into %s" % (secret, os.path.join(root, f)))
status = json.load(open(os.path.join(task, "status.json")))
print("stage:", status["stage"], "pending:", (status.get("pending_approval") or {}).get("artifact"))
if status["stage"] != "bug_created" or dispatches(events):
    sys.exit("strict fix mode should stop after intake, before any dispatch")
PY
  echo "part 3 passed"
fi

# ----------------------------------------------------------------- part 4
if [[ " $PARTS " == *" 4 "* ]]; then
  make_project nojira seed-bug
  run_session nojira "/flok fix SHOP-42"
  check nojira <<'PY'
import os, sys
from common import *
work, name, plugin, project, repo = sys.argv[1:6]
events, log = session(work, name, plugin)
result = " ".join(str(e.get("result", "")) for e in events if e.get("type") == "result")
print("said:", result.strip()[:400])
if "no jira or atlassian mcp server" not in result.lower():
    sys.exit("the clear message was not given")
tasks = os.path.join(project, ".context", "tasks")
if os.path.isdir(tasks) and os.listdir(tasks):
    sys.exit("a task was created")
if dispatches(events):
    sys.exit("a specialist was dispatched")
PY
  echo "part 4 passed"
fi

for part in "${PLUGIN_PARTS[@]}"; do
  diff -r "$REPO/$part" "$PLUGIN/$part" >/dev/null || fail "the plugin copy's $part no longer matches the repo"
done
[ "$(git -C "$REPO" status --porcelain)" = "$REPO_STATE_BEFORE" ] || fail "the flok repo's working tree changed during the run"
echo "PASS: parts $PARTS"
echo "Work dir: $WORK"
