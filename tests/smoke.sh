#!/usr/bin/env bash
# Milestone F1 smoke test. Run by hand: it starts real Claude Code sessions
# and uses your subscription.
#
#   bash tests/smoke.sh
#
# Passes if, on a copy of tests/fixtures/tiny-node:
#   1. `/flok <goal>` dispatches flok-product-manager as a subagent (seen in
#      the stream-json transcript) and leaves a 01-prd.draft.md behind;
#   2. `/flok status` in a fresh process reports the PRD as awaiting approval.
set -u

REPO="$(cd "$(dirname "$0")/.." && pwd)"
WORK="$(mktemp -d "${TMPDIR:-/tmp}/flok-smoke.XXXXXX")"
PROJECT="$WORK/tiny-node"
TRANSCRIPT="$WORK/run.jsonl"
STATUS_OUT="$WORK/status.txt"
GOAL="add a function that returns the sum of an array, with a test"

fail() { echo "FAIL: $*"; echo "Work dir kept at: $WORK"; exit 1; }

command -v claude >/dev/null || fail "claude CLI not found on PATH"

cp -R "$REPO/tests/fixtures/tiny-node" "$PROJECT" || fail "could not copy fixture"
(cd "$PROJECT" && git init -q && git add -A \
  && git -c user.name=flok-smoke -c user.email=smoke@example.invalid commit -q -m "fixture") \
  || fail "could not init git in the fixture copy"

# Writes inside the project are accepted; Bash is limited to what the
# orchestrator needs for hashing, timestamps and moving its own files.
ALLOWED=(
  "Bash(shasum:*)" "Bash(sha256sum:*)" "Bash(date:*)" "Bash(mkdir:*)"
  "Bash(ls:*)" "Bash(cat:*)" "Bash(cp:*)" "Bash(mv:*)"
)

echo "== 1/2 /flok <goal>  (work dir: $WORK)"
(cd "$PROJECT" && claude -p "/flok $GOAL" \
    --output-format stream-json --verbose \
    --plugin-dir "$REPO" \
    --add-dir "$REPO" \
    --permission-mode acceptEdits \
    --allowedTools "${ALLOWED[@]}" \
    < /dev/null > "$TRANSCRIPT" 2> "$WORK/run.err") \
  || fail "claude exited non-zero on the goal run (see $WORK/run.err)"

python3 - "$TRANSCRIPT" <<'PY' || fail "transcript check failed (see $TRANSCRIPT)"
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

init = [e for e in events if e.get("type") == "system" and e.get("subtype") == "init"]
if not init:
    sys.exit("no init event in the stream")
agents = [str(a) for a in init[0].get("agents", [])]
if any(a.endswith("flok-manager") for a in agents):
    sys.exit("the loaded plugin still ships flok-manager: " + ", ".join(agents))
if not any(a.endswith("flok-product-manager") for a in agents):
    sys.exit("flok-product-manager is not loaded: " + ", ".join(agents))

calls = []
for e in events:
    if e.get("type") != "assistant":
        continue
    if e.get("parent_tool_use_id"):
        continue  # only calls made by the main session count
    for block in (e.get("message") or {}).get("content") or []:
        if not isinstance(block, dict) or block.get("type") != "tool_use":
            continue
        if block.get("name") in ("Agent", "Task"):
            calls.append(str((block.get("input") or {}).get("subagent_type", "")))

print("subagent calls from the main session:", calls)
if not any(c.endswith("flok-product-manager") for c in calls):
    sys.exit("no subagent call for flok-product-manager")
PY

DRAFT="$(ls "$PROJECT"/.context/tasks/*/01-prd.draft.md 2>/dev/null | head -n 1)"
[ -n "$DRAFT" ] || fail "no .context/tasks/*/01-prd.draft.md after the run"
echo "PRD draft: $DRAFT"

STATUS_JSON="$(dirname "$DRAFT")/status.json"
python3 - "$STATUS_JSON" "$REPO/templates/status.json" <<'PY' || fail "status.json keys differ from templates/status.json (see $STATUS_JSON)"
import json, sys

written = set(json.load(open(sys.argv[1], encoding="utf-8")))
template = set(json.load(open(sys.argv[2], encoding="utf-8")))
if written != template:
    sys.exit(
        "missing: %s; extra: %s"
        % (sorted(template - written), sorted(written - template))
    )
print("status.json has the template's keys:", sorted(written))
PY

echo "== 2/2 /flok status  (fresh process)"
(cd "$PROJECT" && claude -p "/flok status" \
    --plugin-dir "$REPO" \
    --add-dir "$REPO" \
    --permission-mode acceptEdits \
    --allowedTools "${ALLOWED[@]}" \
    < /dev/null > "$STATUS_OUT" 2> "$WORK/status.err") \
  || fail "claude exited non-zero on the status run (see $WORK/status.err)"

cat "$STATUS_OUT"
grep -qi "prd" "$STATUS_OUT" || fail "status output does not mention the PRD"
grep -Eqi "await|pending|approv" "$STATUS_OUT" \
  || fail "status output does not say the PRD is awaiting approval"

echo "PASS: flok-product-manager ran as a subagent and the task resumed as awaiting approval."
echo "Transcript: $TRANSCRIPT"
