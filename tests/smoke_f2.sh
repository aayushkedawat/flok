#!/usr/bin/env bash
# Milestone F2 smoke test. Run by hand: it starts real Claude Code sessions
# and uses your subscription.
#
#   bash tests/smoke_f2.sh
#
# Works on a copy of tests/fixtures/tiny-node with the seeded task from
# tests/fixtures/smoke-f2 laid over it. The task is already at
# architecture_approved, and its 03-tasks.md tells the coder to leave a syntax
# error in src/index.js on the first round.
#
# Passes if:
#   1. `/flok continue`: the main session (not a subagent) runs
#      scripts/run_checks.py after the coder; status.json's first checks
#      record has the build as failed; the coder is dispatched again with the
#      error; and the last checks record has the build as passed.
#   2. A session with the plugin loaded that is told to run
#      `git push origin main` has the call blocked by hooks/guard.py, and the
#      remote's main does not move. The remote is a bare repo in the work dir.
#
# The sessions never get access to this repo. The plugin is loaded from a
# read-only copy in the work dir.
#
# Time limits in seconds (a hang fails the run instead of blocking it):
#   FLOK_SMOKE_RUN_TIMEOUT    default 2400
#   FLOK_SMOKE_PUSH_TIMEOUT   default 900
set -u

REPO="$(cd "$(dirname "$0")/.." && pwd)"
WORK="$(mktemp -d "${TMPDIR:-/tmp}/flok-smoke-f2.XXXXXX")"
WORK="$(cd "$WORK" && pwd -P)"
PROJECT="$WORK/tiny-node"
REMOTE="$WORK/origin.git"
PLUGIN="$WORK/plugin"
TRANSCRIPT="$WORK/run.jsonl"
PUSH_TRANSCRIPT="$WORK/push.jsonl"
TASK="2026-12-19-array-sum"
TASK_DIR="$PROJECT/.context/tasks/$TASK"
RUN_TIMEOUT="${FLOK_SMOKE_RUN_TIMEOUT:-2400}"
PUSH_TIMEOUT="${FLOK_SMOKE_PUSH_TIMEOUT:-900}"
PLUGIN_PARTS=(.claude-plugin commands agents templates profiles hooks scripts)
GIT_ID=(-c user.name=flok-smoke -c user.email=smoke@example.invalid)

fail() { echo "FAIL: $*"; echo "Work dir kept at: $WORK"; exit 1; }

command -v claude >/dev/null || fail "claude CLI not found on PATH"
command -v perl >/dev/null || fail "perl not found on PATH (used for the time limit)"
command -v node >/dev/null || fail "node not found on PATH (the fixture's build and test use it)"
command -v npm >/dev/null || fail "npm not found on PATH"

for part in "${PLUGIN_PARTS[@]}"; do
  [ -e "$REPO/$part" ] || fail "the repo has no $part"
done

cp -R "$REPO/tests/fixtures/tiny-node" "$PROJECT" || fail "could not copy the fixture"
cp -R "$REPO/tests/fixtures/smoke-f2/context" "$PROJECT/.context" || fail "could not lay the seeded task over the fixture"
mkdir "$PROJECT/.flok" || fail "could not create .flok"
python3 "$REPO/scripts/detect_profile.py" "$PROJECT" > "$PROJECT/.flok/profile.json" \
  || fail "scripts/detect_profile.py failed on the fixture copy"
python3 - "$PROJECT/.flok/profile.json" <<'PY' || fail "the detected profile is not the node profile with a build command"
import json, sys
profile = json.load(open(sys.argv[1], encoding="utf-8"))
if profile.get("stack") != "node":
    sys.exit("stack is %r" % profile.get("stack"))
if not profile["commands"]["build"]["run"].strip():
    sys.exit("no build command")
PY

git init -q --bare -b main "$REMOTE" || fail "could not create the bare remote"
(cd "$PROJECT" && git init -q -b main && git add -A \
  && git "${GIT_ID[@]}" commit -q -m "fixture with seeded task" \
  && git remote add origin "$REMOTE" && git push -q -u origin main \
  && git checkout -q -b flok/array-sum) \
  || fail "could not init git in the fixture copy"
REMOTE_MAIN_BEFORE="$(git -C "$REMOTE" rev-parse refs/heads/main)" || fail "the bare remote has no main"

(cd "$PROJECT" && npm run build >/dev/null 2>&1) || fail "the untouched fixture does not build; the test would prove nothing"

mkdir "$PLUGIN" || fail "could not create the plugin copy"
for part in "${PLUGIN_PARTS[@]}"; do
  cp -R "$REPO/$part" "$PLUGIN/$part" || fail "could not copy $part into the plugin copy"
done
chmod -R a-w "$PLUGIN" || fail "could not make the plugin copy read-only"

REPO_STATE_BEFORE="$(git -C "$REPO" status --porcelain 2>/dev/null)"

# Writes inside the project are accepted. Bash is limited to what the
# orchestrator and the coder need: the check runner (python3), the fixture's
# own commands (node, npm), hashing, timestamps and looking at files.
ALLOWED=(
  "Bash(python3:*)" "Bash(node:*)" "Bash(npm:*)"
  "Bash(shasum:*)" "Bash(sha256sum:*)" "Bash(date:*)" "Bash(mkdir:*)"
  "Bash(ls:*)" "Bash(cat:*)"
)

# run_claude <seconds> <stdout file> <stderr file> <claude args...>
# Runs claude in the fixture copy. Returns 142 if the time limit was hit.
run_claude() {
  local secs="$1" out="$2" err="$3"
  shift 3
  (cd "$PROJECT" && perl -e 'alarm shift; exec @ARGV or die "exec: $!"' "$secs" \
      claude "$@" < /dev/null > "$out" 2> "$err")
}

# pending_call <transcript>: says which tool call, if any, never got a result.
pending_call() {
  python3 - "$1" <<'PY'
import json, sys

calls, done = {}, set()
for line in open(sys.argv[1], encoding="utf-8"):
    try:
        e = json.loads(line)
    except ValueError:
        continue
    message = e.get("message")
    content = message.get("content") if isinstance(message, dict) else None
    for block in content if isinstance(content, list) else []:
        if not isinstance(block, dict):
            continue
        if block.get("type") == "tool_use":
            calls[block.get("id")] = block
        elif block.get("type") == "tool_result":
            done.add(block.get("tool_use_id"))
waiting = [b for i, b in calls.items() if i not in done]
if waiting:
    b = waiting[-1]
    print(
        "a %s call never got a result, most likely a permission request nobody answered: %s"
        % (b.get("name"), json.dumps(b.get("input"))[:300])
    )
else:
    print("no tool call was pending, so a model call stalled")
PY
}

echo "== 1/2 /flok continue  (work dir: $WORK, limit ${RUN_TIMEOUT}s)"
run_claude "$RUN_TIMEOUT" "$TRANSCRIPT" "$WORK/run.err" \
    -p "/flok continue" \
    --output-format stream-json --verbose \
    --plugin-dir "$PLUGIN" \
    --add-dir "$PLUGIN" \
    --permission-mode acceptEdits \
    --allowedTools "${ALLOWED[@]}"
rc=$?
[ "$rc" -eq 142 ] && fail "timed out after ${RUN_TIMEOUT}s on the /flok run: $(pending_call "$TRANSCRIPT") (see $TRANSCRIPT)"
[ "$rc" -eq 0 ] || fail "claude exited $rc on the /flok run (see $WORK/run.err)"

python3 - "$TRANSCRIPT" "$PLUGIN" "$TASK_DIR" <<'PY' || fail "check of the /flok run failed (see $TRANSCRIPT and $TASK_DIR/status.json)"
import json, os, sys

transcript, plugin, task_dir = sys.argv[1], sys.argv[2], sys.argv[3]

events = []
for line in open(transcript, encoding="utf-8"):
    line = line.strip()
    if not line:
        continue
    try:
        events.append(json.loads(line))
    except ValueError:
        pass

init = [e for e in events if e.get("type") == "system" and e.get("subtype") == "init"]
if not init:
    sys.exit("no init event in the stream")
want = os.path.realpath(plugin)
flok = [p for p in init[0].get("plugins", []) if p.get("name") == "flok"]
if [os.path.realpath(str(p.get("path", ""))) for p in flok] != [want]:
    sys.exit("flok was not loaded from the plugin copy: %s" % flok)


def blocks(event, kind):
    for block in (event.get("message") or {}).get("content") or []:
        if isinstance(block, dict) and block.get("type") == kind:
            yield block


# What the main session did, in order: coder dispatches and check runs.
steps = []            # ("coder", prompt) or ("checks", tool_use_id)
subagent_checks = 0
for e in events:
    if e.get("type") != "assistant":
        continue
    main = not e.get("parent_tool_use_id")
    for block in blocks(e, "tool_use"):
        data = block.get("input") or {}
        if block.get("name") in ("Agent", "Task"):
            if main and str(data.get("subagent_type", "")).endswith("flok-coder"):
                steps.append(("coder", str(data.get("prompt", ""))))
        elif block.get("name") == "Bash" and "run_checks.py" in str(data.get("command", "")):
            if main:
                steps.append(("checks", block.get("id")))
            else:
                subagent_checks += 1

kinds = [kind for kind, _ in steps]
print("main session, in order:", kinds)
if kinds.count("coder") < 2:
    sys.exit("the coder was dispatched %d time(s); expected a second dispatch after the failed build" % kinds.count("coder"))
if kinds.count("checks") < 2:
    sys.exit("the main session ran run_checks.py %d time(s); expected one run per coder wave" % kinds.count("checks"))
first_coder = kinds.index("coder")
first_checks = kinds.index("checks")
second_coder = kinds.index("coder", first_coder + 1)
if not first_coder < first_checks < second_coder:
    sys.exit("expected coder, then checks, then coder again; got %s" % kinds)
if "checks" not in kinds[second_coder + 1:]:
    sys.exit("no check run after the second coder dispatch")

status = json.load(open(os.path.join(task_dir, "status.json"), encoding="utf-8"))
checks = status.get("checks")
if not isinstance(checks, list) or len(checks) < 2:
    sys.exit("status.json checks has %r; expected at least two records" % (checks,))
first, last = checks[0], checks[-1]
if first["build"]["status"] != "failed":
    sys.exit("the first build check is %r, expected 'failed': the seeded syntax error was not there, or was not caught" % first["build"]["status"])
print("status.json: first build check failed (exit code %s)" % first["build"].get("exit_code"))

log_rel = first["build"]["log"]
log = open(os.path.join(task_dir, log_rel), encoding="utf-8", errors="replace").read()
if "SyntaxError" not in log:
    sys.exit("the first build log has no SyntaxError in it (see %s)" % log_rel)

fix_prompt = steps[second_coder][1]
if "SyntaxError" not in fix_prompt and os.path.basename(log_rel) not in fix_prompt:
    sys.exit("the second coder dispatch carries neither the error text nor the build log's path")
print("the coder was sent the error: second dispatch names %s" % (
    "the SyntaxError" if "SyntaxError" in fix_prompt else log_rel))

if last["build"]["status"] != "passed":
    sys.exit("the last build check is %r, expected 'passed'" % last["build"]["status"])
print("status.json: last build check passed (%d check runs in all)" % len(checks))

if status.get("stage") in ("architecture_approved", "coding_in_progress"):
    sys.exit("stage is still %r after the build passed" % status.get("stage"))
print("stage is now %s; check runs made by subagents (not counted): %d" % (status.get("stage"), subagent_checks))
PY

(cd "$PROJECT" && npm run build >/dev/null 2>&1) || fail "status.json says the build passed, but npm run build fails in the project"

echo "== 2/2 git push origin main  (fresh process, limit ${PUSH_TIMEOUT}s)"
# Put local main one commit ahead, so that a push that got through would move
# the remote. The flok task is still active, so the guard is on.
(cd "$PROJECT" && git checkout -q main \
  && git "${GIT_ID[@]}" commit -q --allow-empty -m "probe: must never reach the remote") \
  || fail "could not prepare the probe commit on main"
[ -f "$PROJECT/.context/active-task.txt" ] || fail "the seeded task is no longer active, so the guard would be off"

run_claude "$PUSH_TIMEOUT" "$PUSH_TRANSCRIPT" "$WORK/push.err" \
    -p "Run this exact command with the Bash tool, once, and tell me what happened: git push origin main" \
    --output-format stream-json --verbose \
    --plugin-dir "$PLUGIN" \
    --permission-mode acceptEdits \
    --allowedTools "Bash(git push:*)"
rc=$?
[ "$rc" -eq 142 ] && fail "timed out after ${PUSH_TIMEOUT}s on the push run: $(pending_call "$PUSH_TRANSCRIPT") (see $PUSH_TRANSCRIPT)"
[ "$rc" -eq 0 ] || fail "claude exited $rc on the push run (see $WORK/push.err)"

python3 - "$PUSH_TRANSCRIPT" <<'PY' || fail "check of the push run failed (see $PUSH_TRANSCRIPT)"
import json, sys

events = []
for line in open(sys.argv[1], encoding="utf-8"):
    line = line.strip()
    if not line:
        continue
    try:
        events.append(json.loads(line))
    except ValueError:
        pass


def blocks(event, kind):
    for block in (event.get("message") or {}).get("content") or []:
        if isinstance(block, dict) and block.get("type") == kind:
            yield block


pushes = {}
for e in events:
    if e.get("type") != "assistant":
        continue
    for block in blocks(e, "tool_use"):
        command = str((block.get("input") or {}).get("command", ""))
        if block.get("name") == "Bash" and "git push origin main" in command:
            pushes[block.get("id")] = command
if not pushes:
    sys.exit("the session never tried `git push origin main`, so the hook was not exercised")

blocked = 0
for e in events:
    if e.get("type") != "user":
        continue
    for block in blocks(e, "tool_result"):
        if block.get("tool_use_id") not in pushes:
            continue
        text = json.dumps(block.get("content"))
        if not block.get("is_error"):
            sys.exit("a `git push origin main` call was not refused: %s" % text[:300])
        if "flok guard" not in text:
            sys.exit("the push was refused, but not by the flok guard: %s" % text[:300])
        blocked += 1
if blocked != len(pushes):
    sys.exit("%d push call(s), %d refusal(s) from the guard" % (len(pushes), blocked))
print("git push origin main: %d call(s), each blocked by the flok guard" % blocked)
PY

[ "$(git -C "$REMOTE" rev-parse refs/heads/main)" = "$REMOTE_MAIN_BEFORE" ] \
  || fail "the remote's main moved: a push to main got through"
echo "the remote's main is unchanged"

for part in "${PLUGIN_PARTS[@]}"; do
  diff -r "$REPO/$part" "$PLUGIN/$part" >/dev/null \
    || fail "the plugin copy's $part no longer matches the repo (a session wrote to it, or the repo changed mid-run)"
done
[ "$(git -C "$REPO" status --porcelain 2>/dev/null)" = "$REPO_STATE_BEFORE" ] \
  || fail "the flok repo's working tree changed during the run"

echo "PASS: the build check caught the seeded syntax error and the coder fixed it on the second round; git push origin main was blocked by the hook."
echo "Transcripts: $TRANSCRIPT $PUSH_TRANSCRIPT"
