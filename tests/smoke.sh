#!/usr/bin/env bash
# Milestone F1 smoke test. Run by hand: it starts real Claude Code sessions
# and uses your subscription.
#
#   bash tests/smoke.sh
#
# Passes if, on a copy of tests/fixtures/tiny-node:
#   1. `/flok <goal>` dispatches flok-product-manager as a subagent, that
#      subagent (not the main session) writes 01-prd.draft.md, and status.json
#      is left at prd_drafted with the draft's sha256 in pending_approval;
#   2. `/flok status` in a fresh process reports the PRD as awaiting approval,
#      dispatches nothing and changes nothing.
#
# The sessions never get access to this repo. The plugin is loaded from a
# read-only copy in the work dir, and every comparison is made against the
# repo's own files.
#
# Each session has a time limit (seconds), so a hang fails the run instead of
# blocking it. The defaults leave room for one headless permission request,
# which waits about nine minutes before it is refused:
#   FLOK_SMOKE_GOAL_TIMEOUT    default 1200
#   FLOK_SMOKE_STATUS_TIMEOUT  default 900
set -u

REPO="$(cd "$(dirname "$0")/.." && pwd)"
WORK="$(mktemp -d "${TMPDIR:-/tmp}/flok-smoke.XXXXXX")"
PROJECT="$WORK/tiny-node"
PLUGIN="$WORK/plugin"
TRANSCRIPT="$WORK/run.jsonl"
STATUS_TRANSCRIPT="$WORK/status.jsonl"
STATUS_OUT="$WORK/status.txt"
GOAL="add a function that returns the sum of an array, with a test"
GOAL_TIMEOUT="${FLOK_SMOKE_GOAL_TIMEOUT:-1200}"
STATUS_TIMEOUT="${FLOK_SMOKE_STATUS_TIMEOUT:-900}"
PLUGIN_PARTS=(.claude-plugin commands agents templates profiles)

fail() { echo "FAIL: $*"; echo "Work dir kept at: $WORK"; exit 1; }

command -v claude >/dev/null || fail "claude CLI not found on PATH"
command -v perl >/dev/null || fail "perl not found on PATH (used for the time limit)"

cp -R "$REPO/tests/fixtures/tiny-node" "$PROJECT" || fail "could not copy fixture"
(cd "$PROJECT" && git init -q && git add -A \
  && git -c user.name=flok-smoke -c user.email=smoke@example.invalid commit -q -m "fixture") \
  || fail "could not init git in the fixture copy"

mkdir "$PLUGIN" || fail "could not create the plugin copy"
for part in "${PLUGIN_PARTS[@]}"; do
  cp -R "$REPO/$part" "$PLUGIN/$part" || fail "could not copy $part into the plugin copy"
done
chmod -R a-w "$PLUGIN" || fail "could not make the plugin copy read-only"

REPO_STATE_BEFORE="$(git -C "$REPO" status --porcelain 2>/dev/null)"

# Writes inside the project are accepted; Bash is limited to what the
# orchestrator needs for hashing, timestamps and looking at its own files.
# Nothing here can copy, move or delete.
ALLOWED=(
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

sha() { shasum -a 256 "$1" | cut -d' ' -f1; }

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

echo "== 1/2 /flok <goal>  (work dir: $WORK, limit ${GOAL_TIMEOUT}s)"
run_claude "$GOAL_TIMEOUT" "$TRANSCRIPT" "$WORK/run.err" \
    -p "/flok $GOAL" \
    --output-format stream-json --verbose \
    --plugin-dir "$PLUGIN" \
    --add-dir "$PLUGIN" \
    --permission-mode acceptEdits \
    --allowedTools "${ALLOWED[@]}"
rc=$?
[ "$rc" -eq 142 ] && fail "timed out after ${GOAL_TIMEOUT}s on the goal run: $(pending_call "$TRANSCRIPT") (see $TRANSCRIPT)"
[ "$rc" -eq 0 ] || fail "claude exited $rc on the goal run (see $WORK/run.err)"

python3 - "$TRANSCRIPT" "$PLUGIN" <<'PY' || fail "transcript check failed (see $TRANSCRIPT)"
import json, os, sys

events = []
for line in open(sys.argv[1], encoding="utf-8"):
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
agents = [str(a) for a in init[0].get("agents", [])]
if any(a.endswith("flok-manager") for a in agents):
    sys.exit("the loaded plugin still ships flok-manager: " + ", ".join(agents))
if not any(a.endswith("flok-product-manager") for a in agents):
    sys.exit("flok-product-manager is not loaded: " + ", ".join(agents))
want = os.path.realpath(sys.argv[2])
flok = [p for p in init[0].get("plugins", []) if p.get("name") == "flok"]
if [os.path.realpath(str(p.get("path", ""))) for p in flok] != [want]:
    sys.exit("flok was not loaded from the plugin copy: %s" % flok)


def blocks(event, kind):
    for block in (event.get("message") or {}).get("content") or []:
        if isinstance(block, dict) and block.get("type") == kind:
            yield block


def is_draft(block):
    if block.get("name") not in ("Write", "Edit", "MultiEdit", "NotebookEdit"):
        return False
    path = str((block.get("input") or {}).get("file_path", ""))
    return path.endswith("/01-prd.draft.md")


# Dispatches made by the main session, and what each returned.
dispatches = {}
for e in events:
    if e.get("type") != "assistant" or e.get("parent_tool_use_id"):
        continue
    for block in blocks(e, "tool_use"):
        if block.get("name") in ("Agent", "Task"):
            kind = str((block.get("input") or {}).get("subagent_type", ""))
            dispatches[block.get("id")] = kind
results = {}
for e in events:
    if e.get("type") != "user" or e.get("parent_tool_use_id"):
        continue
    for block in blocks(e, "tool_result"):
        if block.get("tool_use_id") in dispatches:
            results[block["tool_use_id"]] = bool(block.get("is_error"))

print("subagent calls from the main session:", list(dispatches.values()))
pm = [i for i, kind in dispatches.items() if kind.endswith("flok-product-manager")]
if not pm:
    sys.exit("no subagent call for flok-product-manager")
for i in pm:
    if i not in results:
        sys.exit("a flok-product-manager dispatch never returned a result")
    if results[i]:
        sys.exit("a flok-product-manager dispatch returned an error")

# Who wrote the draft: the event's parent_tool_use_id is the dispatch it
# belongs to, and is empty for the main session.
writers = []
for e in events:
    if e.get("type") != "assistant":
        continue
    for block in blocks(e, "tool_use"):
        if is_draft(block):
            writers.append(e.get("parent_tool_use_id"))
if not writers:
    sys.exit("nobody wrote 01-prd.draft.md with a file tool")
if any(w is None or w == "" for w in writers):
    sys.exit("the main session wrote 01-prd.draft.md itself")
if any(w not in pm for w in writers):
    sys.exit("01-prd.draft.md was written by something other than the product manager dispatch")
print("01-prd.draft.md written by the flok-product-manager subagent; dispatch returned without error")
PY

DRAFT="$(ls "$PROJECT"/.context/tasks/*/01-prd.draft.md 2>/dev/null | head -n 1)"
[ -n "$DRAFT" ] || fail "no .context/tasks/*/01-prd.draft.md after the run"
echo "PRD draft: $DRAFT"

STATUS_JSON="$(dirname "$DRAFT")/status.json"
python3 - "$STATUS_JSON" "$REPO/templates/status.json" "$DRAFT" <<'PY' || fail "status.json check failed (see $STATUS_JSON)"
import hashlib, json, sys

status = json.load(open(sys.argv[1], encoding="utf-8"))
template = json.load(open(sys.argv[2], encoding="utf-8"))
written, expected = set(status), set(template)
if written != expected:
    sys.exit(
        "keys differ from the repo's templates/status.json; missing: %s; extra: %s"
        % (sorted(expected - written), sorted(written - expected))
    )
print("status.json has the template's keys:", sorted(written))

if status["stage"] != "prd_drafted":
    sys.exit("stage is %r, expected 'prd_drafted'" % status["stage"])
pending = status["pending_approval"]
if not isinstance(pending, dict):
    sys.exit("pending_approval is %r, expected an object" % (pending,))
if pending.get("artifact") != "01-prd.draft.md":
    sys.exit("pending_approval.artifact is %r" % pending.get("artifact"))
actual = hashlib.sha256(open(sys.argv[3], "rb").read()).hexdigest()
recorded = str(pending.get("content_hash", "")).lower()
if recorded.startswith("sha256:"):
    recorded = recorded[len("sha256:"):]
if recorded != actual:
    sys.exit("content_hash %r is not the draft's sha256 %s" % (pending.get("content_hash"), actual))
print("stage is prd_drafted and content_hash is the draft's sha256")
PY

STATUS_SHA_BEFORE="$(sha "$STATUS_JSON")"
DRAFT_SHA_BEFORE="$(sha "$DRAFT")"

echo "== 2/2 /flok status  (fresh process, limit ${STATUS_TIMEOUT}s)"
run_claude "$STATUS_TIMEOUT" "$STATUS_TRANSCRIPT" "$WORK/status.err" \
    -p "/flok status" \
    --output-format stream-json --verbose \
    --plugin-dir "$PLUGIN" \
    --add-dir "$PLUGIN" \
    --permission-mode acceptEdits \
    --allowedTools "${ALLOWED[@]}"
rc=$?
[ "$rc" -eq 142 ] && fail "timed out after ${STATUS_TIMEOUT}s on the status run: $(pending_call "$STATUS_TRANSCRIPT") (see $STATUS_TRANSCRIPT)"
[ "$rc" -eq 0 ] || fail "claude exited $rc on the status run (see $WORK/status.err)"

python3 - "$STATUS_TRANSCRIPT" "$STATUS_OUT" <<'PY' || fail "status run check failed (see $STATUS_TRANSCRIPT)"
import json, re, sys

events = []
for line in open(sys.argv[1], encoding="utf-8"):
    line = line.strip()
    if not line:
        continue
    try:
        events.append(json.loads(line))
    except ValueError:
        pass

texts, final = [], None
for e in events:
    if e.get("type") == "result" and isinstance(e.get("result"), str):
        final = e["result"]
    if e.get("type") != "assistant":
        continue
    for block in (e.get("message") or {}).get("content") or []:
        if not isinstance(block, dict):
            continue
        if block.get("type") == "tool_use":
            name = block.get("name")
            if name in ("Agent", "Task"):
                sys.exit("/flok status dispatched a subagent")
            if name in ("Write", "Edit", "MultiEdit", "NotebookEdit"):
                sys.exit("/flok status used %s; it must change nothing" % name)
        elif block.get("type") == "text" and not e.get("parent_tool_use_id"):
            texts.append(block.get("text", ""))
out = final if final else "\n".join(texts)
open(sys.argv[2], "w", encoding="utf-8").write(out + "\n")
print(out)

if "prd_drafted" not in out:
    sys.exit("status output does not name the stage prd_drafted")
if "01-prd.draft.md" not in out:
    sys.exit("status output does not name the pending artifact 01-prd.draft.md")
waiting = re.search(
    r"(await\w*|pending|needs?|waiting (?:on|for))[^.\n]{0,40}\bapproval\b",
    out,
    re.I,
)
if not waiting:
    sys.exit("status output does not say the PRD is awaiting approval")
PY

[ "$(sha "$STATUS_JSON")" = "$STATUS_SHA_BEFORE" ] || fail "/flok status changed status.json"
[ "$(sha "$DRAFT")" = "$DRAFT_SHA_BEFORE" ] || fail "/flok status changed the PRD draft"

for part in "${PLUGIN_PARTS[@]}"; do
  diff -r "$REPO/$part" "$PLUGIN/$part" >/dev/null \
    || fail "the plugin copy's $part no longer matches the repo (a session wrote to it, or the repo changed mid-run)"
done
[ "$(git -C "$REPO" status --porcelain 2>/dev/null)" = "$REPO_STATE_BEFORE" ] \
  || fail "the flok repo's working tree changed during the run"

echo "PASS: flok-product-manager ran as a subagent and wrote the draft; the task resumed as awaiting approval and /flok status changed nothing."
echo "Transcripts: $TRANSCRIPT $STATUS_TRANSCRIPT"
