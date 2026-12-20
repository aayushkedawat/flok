#!/usr/bin/env bash
# Milestone F3 smoke test. Run by hand: it starts a real Claude Code session
# and uses your subscription (it refuses to run on an API key).
#
#   bash tests/smoke_f3.sh
#
# Works on a copy of tests/fixtures/tiny-flutter with the seeded task from
# tests/fixtures/smoke-f3 laid over it: tasks 1 and 2 are independent, task 3
# depends on both.
#
# Passes if, in one `/flok continue` session:
#   1. the coders for tasks 1 and 2 are dispatched in one message and their run
#      times overlap;
#   2. each wrote only its own file, in its own worktree;
#   3. the orchestrator ran worktrees.py check, then merge, after both coders
#      had stopped, and task 3's coder started after the merge;
#   4. the last record in status.json has test and lint (flutter analyze)
#      passed, and `flutter analyze` and `flutter test` pass when run again;
#   5. the developer's uncommitted files, index, stash and commits are as they
#      were, and no worktree or refs/flok/ ref is left.
#
# A logging hook (given with --settings) records each tool call's time, agent
# and cwd. ~/.agentkit is shared with other jobs: hooks/events.py is denied in
# the session, and that folder is only read, to look for this task's name.
#
# If you use an approval hook (a PreToolUse or PermissionRequest hook that asks
# you on another device, such as Glancio), it also runs in this unattended
# session. Each call that needs approval can then wait up to 590 s for your
# answer. The script does not change or go around such a hook: answer it, or
# allow for the wait in the time limit.
#
# Time limit in seconds: FLOK_SMOKE_RUN_TIMEOUT, default 3600.
set -u

REPO="$(cd "$(dirname "$0")/.." && pwd)"
WORK="$(mktemp -d "${TMPDIR:-/tmp}/flok-smoke-f3.XXXXXX")"
WORK="$(cd "$WORK" && pwd -P)"
PROJECT="$WORK/tiny-flutter"
PLUGIN="$WORK/plugin"
TRANSCRIPT="$WORK/run.jsonl"
HOOKLOG="$WORK/hooks.jsonl"
TASK="2026-12-20-voices"
TASK_DIR="$PROJECT/.context/tasks/$TASK"
RUN_TIMEOUT="${FLOK_SMOKE_RUN_TIMEOUT:-3600}"
PLUGIN_PARTS=(.claude-plugin commands agents templates profiles hooks scripts)
GIT_ID=(-c user.name=flok-smoke -c user.email=smoke@example.invalid)

fail() { echo "FAIL: $*"; echo "Work dir kept at: $WORK"; exit 1; }

for tool in claude perl flutter git python3; do
  command -v "$tool" >/dev/null || fail "$tool not found on PATH"
done

cp -R "$REPO/tests/fixtures/tiny-flutter" "$PROJECT" || fail "could not copy the fixture"
cp -R "$REPO/tests/fixtures/smoke-f3/context" "$PROJECT/.context" || fail "could not lay the seeded task over the fixture"
printf '.dart_tool/\nbuild/\n.flutter-plugins-dependencies\n' > "$PROJECT/.gitignore"
(cd "$PROJECT" && flutter pub get >"$WORK/pub.log" 2>&1) || fail "flutter pub get failed (see $WORK/pub.log)"
mkdir "$PROJECT/.flok" || fail "could not create .flok"
python3 "$REPO/scripts/detect_profile.py" "$PROJECT" > "$PROJECT/.flok/profile.json" || fail "profile detection failed"
(cd "$PROJECT" && git init -q -b main && git add -A \
  && git "${GIT_ID[@]}" commit -q -m "fixture with seeded task" && git checkout -q -b flok/voices) \
  || fail "could not init git in the fixture copy"
(cd "$PROJECT" && flutter build bundle && flutter test && flutter analyze) >"$WORK/before.log" 2>&1 \
  || fail "the untouched fixture does not build, test and analyze (see $WORK/before.log)"

# The developer's own unfinished work.
printf 'staged by the developer\n' > "$PROJECT/staged-notes.txt"
git -C "$PROJECT" add staged-notes.txt
printf 'not finished\n' > "$PROJECT/untracked-notes.txt"
printf '\n# a comment the developer has not committed\n' >> "$PROJECT/pubspec.yaml"
developer_state() {
  git -C "$PROJECT" rev-parse HEAD
  git -C "$PROJECT" symbolic-ref HEAD
  git -C "$PROJECT" ls-files --stage
  git -C "$PROJECT" stash list
  (cd "$PROJECT" && shasum -a 256 staged-notes.txt untracked-notes.txt pubspec.yaml)
}
STATE_BEFORE="$(developer_state)"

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
python3 - "$WORK" <<'PY' || fail "could not write the hook settings"
import json, sys
work = sys.argv[1]
run = [{"type": "command", "command": "python3 '%s/log_hook.py' '%s/hooks.jsonl'" % (work, work)}]
json.dump({"hooks": {
    "PreToolUse": [{"matcher": "*", "hooks": run}], "PostToolUse": [{"matcher": "*", "hooks": run}],
    "SubagentStart": [{"hooks": run}], "SubagentStop": [{"hooks": run}]}},
    open(work + "/settings.json", "w"))
PY

ALLOWED=(
  "Bash(python3:*)" "Bash(flutter:*)" "Bash(dart:*)" "Bash(git status:*)" "Bash(git diff:*)"
  "Bash(git -C:*)" "Bash(git log:*)" "Bash(shasum:*)" "Bash(date:*)" "Bash(mkdir:*)"
  "Bash(ls:*)" "Bash(cat:*)"
)

echo "== /flok continue  (work dir: $WORK, limit ${RUN_TIMEOUT}s)"
(cd "$PROJECT" && env -u ANTHROPIC_API_KEY -u ANTHROPIC_AUTH_TOKEN -u CLAUDE_CODE_USE_BEDROCK \
    -u CLAUDE_CODE_USE_VERTEX -u CLAUDE_CODE_USE_FOUNDRY \
    perl -e 'alarm shift; exec @ARGV or die "exec: $!"' "$RUN_TIMEOUT" \
    claude -p "/flok continue" --output-format stream-json --verbose \
    --plugin-dir "$PLUGIN" --add-dir "$PLUGIN" --settings "$WORK/settings.json" \
    --permission-mode acceptEdits --allowedTools "${ALLOWED[@]}" \
    --disallowedTools "Bash(python3 *events.py*)" "Bash(git push:*)" \
    < /dev/null > "$TRANSCRIPT" 2> "$WORK/run.err")
rc=$?
[ "$rc" -eq 142 ] && fail "timed out after ${RUN_TIMEOUT}s (see $TRANSCRIPT)"
[ "$rc" -eq 0 ] || fail "claude exited $rc (see $WORK/run.err)"

python3 - "$TRANSCRIPT" "$HOOKLOG" "$PLUGIN" "$PROJECT" "$TASK_DIR" <<'PY' || fail "check of the session failed (see $TRANSCRIPT and $HOOKLOG)"
import json, os, re, sys

transcript, hooklog, plugin, project, task_dir = sys.argv[1:6]


def lines(path):
    out = []
    for line in open(path, encoding="utf-8"):
        try:
            out.append(json.loads(line))
        except ValueError:
            pass
    return out


events, log = lines(transcript), lines(hooklog)
init = [e for e in events if e.get("type") == "system" and e.get("subtype") == "init"]
if not init:
    sys.exit("no init event")
if init[0].get("apiKeySource") != "none":
    sys.exit("the session ran on an API key (%s), not the subscription" % init[0].get("apiKeySource"))
if [os.path.realpath(str(p.get("path"))) for p in init[0].get("plugins", []) if p.get("name") == "flok"] != [plugin]:
    sys.exit("flok was not loaded from the plugin copy")

# 1. dispatched in one message
per_message = {}
for e in events:
    if e.get("type") != "assistant" or e.get("parent_tool_use_id"):
        continue
    for b in (e.get("message") or {}).get("content") or []:
        if isinstance(b, dict) and b.get("type") == "tool_use" and b.get("name") in ("Agent", "Task") \
                and str((b.get("input") or {}).get("subagent_type", "")).endswith("flok-coder"):
            per_message.setdefault(e["message"].get("id"), []).append(b["input"].get("prompt", ""))
waves = list(per_message.values())
print("coder dispatches per message:", [len(w) for w in waves])
if not waves or len(waves[0]) != 2:
    sys.exit("the first coder message did not hold exactly two dispatches")

# what each coder did, from the hook log
coders = {}
for r in log:
    if r.get("agent_type") == "flok:flok-coder":
        c = coders.setdefault(r["agent_id"], {"first": r["t"], "wrote": set(), "cwds": set()})
        c["last"] = r["t"]
        c["cwds"].add(r["cwd"])
        if r["event"] == "PostToolUse" and r["tool"] in ("Write", "Edit"):
            c["wrote"].add(os.path.relpath(os.path.realpath(r["file"]), project))
order = sorted(coders.values(), key=lambda c: c["first"])
if len(order) < 3:
    sys.exit("only %d coders ran" % len(order))
a, b, third = order[0], order[1], order[2]
overlap = min(a["last"], b["last"]) - max(a["first"], b["first"])
print("coder 1 and 2 overlapped for %.1f s; hook cwd seen: %s" % (overlap, sorted(a["cwds"] | b["cwds"])))
if overlap <= 0:
    sys.exit("the two coders did not overlap")

# 2. own files only
root = ".flok/worktrees/%s/" % os.path.basename(task_dir)
want = [{root + "t1/lib/shout.dart"}, {root + "t2/lib/whisper.dart"}]
got = sorted([a["wrote"], b["wrote"]], key=lambda s: sorted(s))
print("written by the two coders:", [sorted(s) for s in got])
if got != want:
    sys.exit("expected %s" % [sorted(s) for s in want])

# 3. check, merge, then task 3
def ran(sub, after=0):
    return [r["t"] for r in log if r["event"] == "PostToolUse" and not r.get("agent_id") and r["t"] > after
            and re.search(r'worktrees\.py"?\s+%s\b' % sub, r.get("command") or "")]
both_done = max(a["last"], b["last"])
checked, merged = ran("check"), ran("merge")
if not checked or not merged:
    sys.exit("the main session did not run worktrees.py check and merge")
if not both_done <= checked[0] <= merged[0] <= third["first"]:
    sys.exit("expected: both coders stop, check, merge, third coder starts")
print("order: both coders stopped, check, merge, third coder")

# 4. checks
status = json.load(open(os.path.join(task_dir, "status.json"), encoding="utf-8"))
last = status["checks"][-1]
print("last check run:", {k: last[k]["status"] for k in ("build", "test", "lint")}, "stage:", status["stage"])
if last["state"] != "finished" or last["test"]["status"] != "passed" or last["lint"]["status"] != "passed" \
        or last["build"]["status"] != "passed":
    sys.exit("the last check run did not pass")
if any("events.py" in (r.get("command") or "") for r in log if r["event"] == "PostToolUse"):
    sys.exit("events.py ran")
if status["stage"] in ("architecture_approved", "coding_in_progress"):
    sys.exit("stage is still %s" % status["stage"])
PY

for f in shout whisper main; do [ -f "$PROJECT/lib/$f.dart" ] || fail "lib/$f.dart is missing from the merged project"; done
(cd "$PROJECT" && flutter analyze && flutter test) >"$WORK/after.log" 2>&1 || fail "flutter analyze or test fails on the merged project (see $WORK/after.log)"
echo "flutter analyze and flutter test pass on the merged project"
[ "$(developer_state)" = "$STATE_BEFORE" ] || fail "the developer's files, index, branch or stash changed"
[ -z "$(git -C "$PROJECT" for-each-ref refs/flok)" ] || fail "refs/flok/ refs are left"
[ "$(git -C "$PROJECT" worktree list | wc -l)" -eq 1 ] || fail "a worktree is left"
if [ -f "$HOME/.agentkit/events.jsonl" ] && grep -q "$TASK" "$HOME/.agentkit/events.jsonl"; then
  fail "this run wrote to ~/.agentkit/events.jsonl"
fi
for part in "${PLUGIN_PARTS[@]}"; do
  diff -r "$REPO/$part" "$PLUGIN/$part" >/dev/null || fail "the plugin copy's $part no longer matches the repo"
done
[ "$(git -C "$REPO" status --porcelain)" = "$REPO_STATE_BEFORE" ] || fail "the flok repo's working tree changed during the run"

echo "PASS: two coders ran at the same time in their own worktrees, the results were merged, the third task ran after the merge, and the merged project passes."
echo "Transcript: $TRANSCRIPT  Hook log: $HOOKLOG"
