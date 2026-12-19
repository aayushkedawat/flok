# Implementation progress

## F1: orchestration moved into the `/flok` command

Status: **COMPLETED**, PR open against `main`, not merged. Branch `flok-f1`, 19 Dec 2026. Spec: `docs/milestones/F1.md`.

### Done when

| Line | Result | Evidence |
| --- | --- | --- |
| `python3 -m unittest discover tests` passes | Pass | 11 tests, output below |
| `tests/smoke.sh` passes and the transcript shows the product manager running as a subagent | Pass | Output and transcript extract below |
| README and the PRD amendment are updated | Done | `README.md`, `docs/PRD.md` section 5.8; checked by three of the static tests |

### Tests first

The acceptance tests were committed before any implementation (f8346e1) and all 11 failed against v0.1.1:

```
Ran 11 tests in 0.003s
FAILED (failures=11)
```

`tests/test_static.py` was not edited afterwards (`tests/smoke.sh` was, once, with approval; see below). After the implementation:

```
$ python3 -m unittest discover tests
...........
----------------------------------------------------------------------
Ran 11 tests in 0.001s

OK
```

`python3 contracts/check_contracts.py` still reports every example `ok`; `contracts/` is untouched.

### Smoke test

Final run: 19 Dec 2026, macOS, Claude Code 2.1.353, against a copy of `tests/fixtures/tiny-node`, with the code as committed on this branch.

```
$ bash tests/smoke.sh
== 1/2 /flok <goal>
subagent calls from the main session: ['flok:flok-product-manager']
PRD draft: .../tiny-node/.context/tasks/2026-12-19-array-sum/01-prd.draft.md
status.json has the template's keys: ['coder_progress', 'created', 'history', 'last_review', 'pending_approval', 'retry_count', 'retry_limit', 'stage', 'task', 'title']
== 2/2 /flok status  (fresh process)
**Task:** `2026-12-19-array-sum` — Array sum function with test
**Stage:** `prd_drafted`
**Waiting on you:** the PRD draft `01-prd.draft.md` is awaiting your approval (surfaced 2026-12-18 23:46 UTC). Nothing else is in progress — the Architect won't be dispatched until the PRD is approved.
PASS: flok-product-manager ran as a subagent and the task resumed as awaiting approval.
```

Order of calls in the stream-json transcript:

1. Main session: reads the templates, then three `Write` calls (`00-brief.md`, `status.json`, `active-task.txt`).
2. Main session: one `Agent` call with `subagent_type: "flok:flok-product-manager"`.
3. Events carrying that call's `parent_tool_use_id`: the subagent reads the brief, `templates/01-prd.md` and the fixture's files, then writes `01-prd.draft.md`.
4. Main session: `shasum -a 256` on the draft, then writes `status.json` with `stage: "prd_drafted"`, the hash in `pending_approval`, and two `history` entries.

No permission was refused. The init event listed six `flok:` agents and no `flok-manager`, and gave the working tree as the plugin path, so the installed flok 0.1.1 was not what ran.

### Smoke runs before the final one

| Run | Result | What it showed |
| --- | --- | --- |
| 1 (eebf1de, original `smoke.sh`) | Pass, 20 minutes | Template reads were refused because `templates/` is outside the project folder; two permission requests waited nine minutes each. `status.json` was written from the command text and did not match the template (`coder_progress: null`, no `last_review`). The product manager was dispatched twice, the first time before the brief existed. |
| 2 (after the approved `smoke.sh` change) | Pass, 100 seconds | Templates read, key check green. Still two dispatches: the orchestrator sent a shell heredoc write and the dispatch in one message; the write was refused and the dispatch went ahead. |
| 3 (after tightening `commands/flok.md` §1 and §5) | First half pass, second half failed | One dispatch, no refusals. `/flok status` exited non-zero with "You've hit your 5-hour limit": the account's usage limit, not flok. |
| 4 | Stopped by hand | The subagent's model call produced nothing for 20 minutes with no tool call pending. Stopped and rerun. |
| 5 | Pass | The final run above. About 94 seconds of work; the wall time was longer because one model call inside the subagent again stalled for 16 minutes before continuing. |

Changes that came out of these runs:

- `tests/smoke.sh` (acceptance test, changed with approval on 19 Dec 2026, nothing else in the tests touched): `--add-dir "$REPO"` on both `claude` calls, and an assertion that the written `status.json` has exactly the keys of `templates/status.json`.
- `commands/flok.md` §1 and §5: create the task files with the Write tool, confirm they exist, and never send a dispatch in the same message as the writes it depends on.

Open points:

- Slow or stalled model calls inside a subagent (runs 4 and 5) are outside flok, but `tests/smoke.sh` has no timeout, so a stall looks like a hang. A timeout would be another change to the acceptance test; not made.
- Still to be checked by hand in an interactive session: whether reading the templates from the installed plugin folder prompts for permission. The headless run needed `--add-dir` for it.

### Findings recorded for the PR description

- Subagent tool: `Agent` since Claude Code 2.1.63, `Task` still accepted as an alias. A headless run lists it as `Task`; in this run the call itself was named `Agent`.
- The spec's premise that subagents cannot start subagents no longer matches the docs (nesting is possible when an agent lists `Agent` in its tools). flok does not rely on it either way. Details in `docs/orchestrator.md`.
- Bare `/flok` works in `claude -p` (it resolved to `flok:flok`).

### Not done (out of scope or left for you)

- No CI and no CLAUDE.md change (neither is in F1.md).
- Not merged; that is yours.
- The master plan's wider F1 line (architecture draft via subagent, resume mid-stage) is covered by the command's procedure but not by a test; F1.md only asks for the PRD and status checks.
