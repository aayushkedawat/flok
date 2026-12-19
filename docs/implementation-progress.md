# Implementation progress

## F1: orchestration moved into the `/flok` command

Status: **COMPLETED**, PR open against `main`, not merged. Branch `flok-f1`, 19 Dec 2026. Spec: `docs/milestones/F1.md`.

### Done when

| Line | Result | Evidence |
| --- | --- | --- |
| `python3 -m unittest discover tests` passes | Pass | 13 tests (11 original, 2 added in the review fixes below) |
| `tests/smoke.sh` passes and the transcript shows the product manager running as a subagent | Pass on the second of two runs of the tightened script | "Review fixes" below; the earlier script's passing run is under "Smoke test" |
| README and the PRD amendment are updated | Done | `README.md`, `docs/PRD.md` section 5.8; checked by three of the static tests |

### Tests first

The acceptance tests were committed before any implementation (f8346e1) and all 11 failed against v0.1.1:

```
Ran 11 tests in 0.003s
FAILED (failures=11)
```

`tests/test_static.py` was not edited during the implementation (`tests/smoke.sh` was, once, with approval; see below). Both were changed later in the review fixes, by request: two static tests added, smoke assertions tightened, none loosened. After the implementation:

```
$ python3 -m unittest discover tests
...........
----------------------------------------------------------------------
Ran 11 tests in 0.001s

OK
```

`python3 contracts/check_contracts.py` still reports every example `ok`; `contracts/` is untouched.

### Smoke test (before the review fixes)

Last run of the script as it stood at 1dc44bf: 19 Dec 2026, macOS, Claude Code 2.1.353, against a copy of `tests/fixtures/tiny-node`, with the code as committed on this branch.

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

### Review fixes (19 Dec 2026)

An independent review of 1dc44bf listed 13 findings. Nine were fixed by request; four are follow-ups (below).

| # | Finding | Fix |
| --- | --- | --- |
| 1 | The smoke sessions could write to the flok repo (`--add-dir "$REPO"` with `acceptEdits`, plus `cp` and `mv` allowed) | `tests/smoke.sh` loads the plugin from a read-only copy in the work dir; `cp` and `mv` are no longer allowed; the script fails if the copy or the repo's working tree changed; `status.json` is compared against the repo's own template |
| 2 | The smoke test passed even if the main session wrote the PRD itself | It now requires the write of `01-prd.draft.md` to carry the product manager dispatch's `parent_tool_use_id`, no write of it by the main session, and a dispatch result that is not an error |
| 3 | On a normal install the template reads can be refused, and the command had no rule for that | `commands/flok.md` §1 carries the `status.json` skeleton inline (a static test checks it equals `templates/status.json`), reads `00-brief.md` before creating anything, and stops with a fixed message if a needed template cannot be read; §5 covers a specialist that cannot read its template |
| 4 | An agent with no `tools:` line inherits the Agent tool and passed the static test | `test_every_agent_lists_its_tools` |
| 5 | The `/flok status` check was loose | The status run is now stream-json: no subagent call, no file tool, `status.json` and the draft byte-identical before and after, and the output must name `prd_drafted`, `01-prd.draft.md` and say it awaits approval |
| 6 | Only key names of `status.json` were checked | Also `stage == "prd_drafted"`, `pending_approval.artifact`, and `content_hash` equal to the draft's sha256 |
| 7 | No timeout | Each session has a limit (1200 s goal, 900 s status, overridable); a timeout fails and says whether a tool call was left waiting |
| 9 | The stage table said dispatch then set `*_in_progress`; the paragraph said the opposite | Table rows reordered: set the stage, then dispatch |
| 11 | The PRD amendment's redirect missed section 6 | Added |

Smoke runs of the tightened script (Claude Code 2.1.353):

| Run | Result | What it showed |
| --- | --- | --- |
| 6 | **Fail** | The goal half passed every assertion, in 585 s of a 600 s limit. The status half hit its 300 s limit. Neither was a model stall: in each session one Bash command outside the allow-list (a `cd … && … git status` chain; a `find … ; t=$(cat …)` chain) sat as a permission request. In the goal session it was refused after 9 minutes and the orchestrator carried on with a plain command; in the status session the limit fired first. The limits were shorter than one such wait, so they were raised to 1200 s and 900 s and the timeout message now names the pending call. |
| 7 | **Pass** | The retry, with only the limits and the message changed. Output below. The goal session again lost 9 minutes to a refused `cd … && … git` Bash command (589 s in all); the status session took 7 s. |

```
$ bash tests/smoke.sh
== 1/2 /flok <goal>  (work dir: .../flok-smoke.YfIw8h, limit 1200s)
subagent calls from the main session: ['flok:flok-product-manager']
01-prd.draft.md written by the flok-product-manager subagent; dispatch returned without error
PRD draft: .../tiny-node/.context/tasks/2026-12-19-array-sum/01-prd.draft.md
status.json has the template's keys: ['coder_progress', 'created', 'history', 'last_review', 'pending_approval', 'retry_count', 'retry_limit', 'stage', 'task', 'title']
stage is prd_drafted and content_hash is the draft's sha256
== 2/2 /flok status  (fresh process, limit 900s)
**Active task:** Array sum function (`2026-12-19-array-sum`)
**Stage:** `prd_drafted`. The Product Manager has drafted the PRD, and nothing has been designed or built yet.
**Waiting on you:** `01-prd.draft.md` is awaiting your approval. It was surfaced on 2026-12-19 at 10:11 IST.
[...]
PASS: flok-product-manager ran as a subagent and wrote the draft; the task resumed as awaiting approval and /flok status changed nothing.
```

In run 7 the main session read one template (`00-brief.md`) and never read `templates/status.json`: the written `status.json` came from the inline skeleton and matched the repo's template.

What the smoke test still does not show:

- **A normal install with no `--add-dir`.** The smoke sessions get the read-only plugin copy through `--add-dir`, so the "cannot read a template, stop" path in `commands/flok.md` has not been exercised, headless or interactive. It is covered by the command's text only.
- **The 9-minute permission waits.** They come from the orchestrator choosing compound Bash commands that the smoke allow-list does not cover. The test now survives one per session; it does not prevent them. Either the command should tell the orchestrator to use single plain commands for reading and hashing, or the smoke sessions should refuse unlisted commands at once. Neither was in the requested fixes. The "stalled model calls" in runs 4 and 5 above may have been the same thing; that was not checked.

Follow-ups from the review, not done here:

- Finding 8: on resume, a draft left half-written by an interrupted specialist is surfaced as if finished (`commands/flok.md` §0).
- Finding 10: wording changes outside the spec's file table (`templates/00-brief.md`, `templates/03-tasks.md`, `profiles/generic.md`, `.claude-plugin/marketplace.json`); new briefs get a different heading from v0.1 ones.
- Finding 12: `/flok init` points at `flok-init.md` with no path (older than this branch).
- Finding 13: `last_review` is in the `status.json` template but nothing writes it (older than this branch).

### Findings recorded for the PR description

- Subagent tool: `Agent` since Claude Code 2.1.63, `Task` still accepted as an alias. A headless run lists it as `Task`; in this run the call itself was named `Agent`.
- The spec's premise that subagents cannot start subagents no longer matches the docs (nesting is possible when an agent lists `Agent` in its tools). flok does not rely on it either way. Details in `docs/orchestrator.md`.
- Bare `/flok` works in `claude -p` (it resolved to `flok:flok`).

### Not done (out of scope or left for you)

- No CI and no CLAUDE.md change (neither is in F1.md).
- Not merged; that is yours.
- The master plan's wider F1 line (architecture draft via subagent, resume mid-stage) is covered by the command's procedure but not by a test; F1.md only asks for the PRD and status checks.
