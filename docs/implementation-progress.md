# Implementation progress

## F1: orchestration moved into the `/flok` command

Status: **COMPLETED, with one open point for review** (the smoke test's permissions, below). Branch `flok-f1`, 19 Dec 2026. Spec: `docs/milestones/F1.md`.

### Done when

| Line | Result | Evidence |
| --- | --- | --- |
| `python3 -m unittest discover tests` passes | Pass | 11 tests, output below |
| `tests/smoke.sh` passes and the transcript shows the product manager running as a subagent | Pass, at commit eebf1de | Output and transcript extract below |
| README and the PRD amendment are updated | Done | `README.md`, `docs/PRD.md` section 5.8; checked by three of the static tests |

### Tests first

The acceptance tests were committed before any implementation (f8346e1) and all 11 failed against v0.1.1:

```
Ran 11 tests in 0.003s
FAILED (failures=11)
```

They were not edited afterwards. After the implementation (eebf1de):

```
$ python3 -m unittest discover tests
...........
----------------------------------------------------------------------
Ran 11 tests in 0.001s

OK
```

`python3 contracts/check_contracts.py` still reports every example `ok`; `contracts/` is untouched.

### Smoke test

Run once, on macOS with Claude Code 2.1.353, against a copy of `tests/fixtures/tiny-node`:

```
$ bash tests/smoke.sh
== 1/2 /flok <goal>
subagent calls from the main session: ['flok:flok-product-manager', 'flok:flok-product-manager']
PRD draft: .../tiny-node/.context/tasks/2026-12-19-array-sum/01-prd.draft.md
== 2/2 /flok status  (fresh process)
**Task:** `2026-12-19-array-sum` — Add a function that returns the sum of an array, with a test
**Stage:** `prd_drafted`
**Waiting on you:** the PRD draft `.context/tasks/2026-12-19-array-sum/01-prd.draft.md` is awaiting your approval (surfaced 2026-12-18 18:53 UTC). Nothing moves to the Architect until you approve it or ask for changes.
Retries: 0 of 3. I changed nothing and dispatched nothing.
PASS: flok-product-manager ran as a subagent and the task resumed as awaiting approval.
```

From the stream-json transcript: the main session called `Agent` with `subagent_type: "flok:flok-product-manager"`; the events that followed carry that call's `parent_tool_use_id` (the subagent's own Read, Glob and Write calls, ending with the Write of `01-prd.draft.md`). The main session then hashed the draft with `shasum -a 256` and wrote `status.json` with `stage: "prd_drafted"` and a `pending_approval` entry holding the hash. The init event listed six `flok:` agents and no `flok-manager`, and gave the working tree as the plugin path, so the installed flok 0.1.1 was not what ran.

### What the smoke run showed that the pass does not

1. **Templates were not readable in the headless run.** The plugin's `templates/` folder is outside the project directory, and `tests/smoke.sh` does not grant access to it. Three reads of template files were refused. The orchestrator wrote `00-brief.md` and `status.json` from the command text instead, and the product manager wrote the PRD without its template. The resulting `status.json` differs from the template: `coder_progress` is `null` and `last_review` is missing. The smoke test's assertions do not look at this, so it passed.
2. **The run took 20 minutes; about 18 were two permission requests waiting nine minutes each before being refused.**
3. **The product manager was dispatched twice.** The first dispatch went out before the brief was on disk (a Bash write had been refused), so it found nothing and returned. Since then `commands/flok.md` §1 has a step to confirm the files exist before dispatching. That one sentence was added after the smoke run and has not been smoke-tested.

Proposed fix for 1 and 2, **not made, because it changes an acceptance test**: add `--add-dir "$REPO"` to both `claude` calls in `tests/smoke.sh`. No assertion changes. A stricter option on top: assert that the `status.json` written has the same keys as `templates/status.json`.

Still to be checked by hand in an interactive session: whether reading the templates from the installed plugin folder prompts for permission.

### Findings recorded for the PR description

- Subagent tool: `Agent` since Claude Code 2.1.63, `Task` still accepted as an alias. A headless run lists it as `Task`; in this run the call itself was named `Agent`.
- The spec's premise that subagents cannot start subagents no longer matches the docs (nesting is possible when an agent lists `Agent` in its tools). flok does not rely on it either way. Details in `docs/orchestrator.md`.
- Bare `/flok` works in `claude -p` (it resolved to `flok:flok`).

### Not done (out of scope or left for you)

- No CI and no CLAUDE.md change (neither is in F1.md).
- Nothing pushed, no PR opened.
- The master plan's wider F1 line (architecture draft via subagent, resume mid-stage) is covered by the command's procedure but not by a test; F1.md only asks for the PRD and status checks.
