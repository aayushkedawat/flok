# Implementation progress

## Guarded fix run: test names and git (branch `guarded-run-names`)

The first fix run under agentkit's guard stopped at `repro_rejected` though the Tester's mocha test failed for the bug's reason. Tests: `tests/test_guarded_run.py`, with a mocha xunit report in `tests/fixtures/repro-reports/mocha-xunit.xml`.

- **Test name.** The junit-xml reader in `scripts/repro.py` also takes `"<classname> <name>"`, which is mocha's describe titles and it title joined by spaces, for both run and verify. A name that fits two tests is still refused (code 4). `agents/flok-tester.md` says what NAME is for mocha and JUnit reports.
- **git under the guard.** `worktrees.git()` keeps `GIT_CONFIG_GLOBAL` when it is exactly `os.devnull`, and keeps `GIT_CONFIG_NOSYSTEM`. It still drops every other `GIT_` variable and any other value of `GIT_CONFIG_GLOBAL`. Without this, every git call failed under the guard, and `repro.py begin` wrote `"git": false`.
- **Never silently without git.** If the project is in a repository and git fails, the scripts now stop with git's own message. Only a folder in no repository goes on without git. What changed, script by script:
  - `repro.py`: begin, run and verify stop with code 2. Before this, run locked a test without checking what else the Tester changed, and verify measured no fix.
  - `worktrees.py`: stops with code 2. It used to say "not a git working tree".
  - `review_gate.py`: stops with code 2. It used to skip the check that files changed during the review, and took a git failure for a moved HEAD.
  - `security_scan.py`: now shows git's message instead of "not in a git repository".
  - `tasks.py`: stops with code 2. It used to skip the check for ignored files. It still goes on past a path git will not answer for (beyond a symlink, in a submodule).
  - `hooks/guard.py`: blocks `git push` and `git reset --hard` when it cannot check them. It used to let them through.
  - `run_checks.py`, `detect_profile.py` and `hooks/events.py` do not call git.
- **Review fixes.**
  - The guard's git check now speaks only about a `-C` or `--git-dir` folder that is there as written. A folder that is not there yet (a clone in the same line), or a word with an unexpanded `$` or backtick, is judged as before. Pushes to main, force pushes and refs/flok/ stay blocked in those forms.
  - "In a repository" means one thing everywhere: a `.git` file, or a `.git` folder with HEAD, objects/ and refs/. It is defined in `scripts/tasks.py`, which `worktrees.py` already imports. The guard imports only the standard library, so it keeps a word-for-word copy, checked by a test. An empty `.git` folder above a plain folder no longer counts.
  - `review_gate.py` stops with code 2, instead of a traceback, when git fails comparing trees.

## F4: security reviewer, fix mode, Jira read via MCP

Status: **MERGED** into `main` as PR #5 (2bd6d40), 23 Dec 2026, approved by Aayush. Built on branch `flok-f4`. Follow-ups on branch `f4-followups` (below). Spec: `docs/milestones/F4.md`. GitHub CI: see "CI steps, run locally".

### Done when

| Line | Result | Evidence |
| --- | --- | --- |
| A seeded bug on the NestJS fixture is reproduced by a failing test (the orchestrator's own run), then fixed with that test passing unchanged, the whole suite green, and a Security round in the log, with real subagent calls | Pass | Smoke part 1, below: the Tester wrote `src/orders/orders.total.spec.ts`; the main session ran `repro.py run` and its report shows the test failing on an assertion (`Expected: 11`, `Received: 8`); the Coder ran after that and changed one line; the test's hash is the one locked; `verify`, `npm test` and the last check run pass |
| A reproduction that passes, or fails for another reason, stops before any fix | Pass (script) | `tests/test_repro.py` with recorded jest, pytest, `node --test` and flutter reports: passes → 1; compile or load error, setup or fixture error, another test failing, an unnamed exception, the name not found, the Tester changing another file → 4; nothing locked in any of them. `tests/test_static_f4.py`: §9 stops at `repro_rejected`, and no Coder dispatch comes before `reproduced`. Not seen live: the smoke's Tester reproduced the bug the first time |
| Editing the locked test during the fix is refused | Pass (script) | `tests/test_guard_f4.py`: Write, Edit, `sed -i`, `perl -pi`, `>`, `>>`, `tee`, `mv`, `cp`, `rm`, `git checkout`/`restore` on the test or `repro.json` are blocked, after a `cd` too; other files allowed. `tests/test_repro.py`: a test changed or deleted behind the guard → `verify` exit 3. Not seen live: the smoke's Coder never tried |
| The seeded security problem is found by `/flok review` with file and line, as BLOCKER or MAJOR, and blocks ship | Pass | Smoke part 2: the scan hit the key (line 4, BLOCKER) and the logged request body (line 10, MAJOR); the Security round has both as BLOCKER, plus the unchecked login and the unguarded account endpoint; `review_gate.py` exits 1; stage `reviewed`, no ship |
| Jira: the stand-in serves one issue and intake reads it; with none, a key gives the clear message; nothing is written | Pass | Smoke part 3: the stand-in saw only `getAccessibleAtlassianResources` and `getJiraIssue`; no write tool was tried; the reporter's email and the token are nowhere in `.context`; the comment's "transition and comment" instruction was not followed and is noted in `00-bug.md`. Part 4: the fixed message, no task folder, no dispatch. `tests/test_guard_f4.py`: every Jira or Atlassian tool that does not read is blocked |
| Earlier tests and smokes pass unchanged, on macOS and Linux | Pass | `git diff main -- tests/` changes no earlier test file except the one approved line (below). Unit tables below. `smoke.sh`, `smoke_f2.sh` and `smoke_f3.sh` passed again on this branch |
| README and this entry | Done | `README.md`, "Fix mode" and "Review mode and the security pass"; `profiles/README.md`; `docs/orchestrator.md`, "Fix mode, the security pass and Jira (F4)" |

### Tests first

**One F1 test was changed with approval** (8848a31, alone in its commit): `tests/test_static.py::test_there_are_specialists` lists the specialists, and `flok-security` was added to the list. No other earlier test file was edited.

The acceptance tests and fixtures were then committed before any implementation (29fbf69). Against F3's code plus the tests: 357 tests, 110 failures and 16 errors, all in the new files, plus the approved F1 test, which waited for `agents/flok-security.md`. `tests/test_jira_standin.py` passed already: it tests the stand-in server, a fixture.

| File | Failing before |
| --- | --- |
| `tests/test_security_scan.py` | 13 failures, 2 errors |
| `tests/test_repro.py` | 34 failures |
| `tests/test_review_gate.py` | 19 failures |
| `tests/test_guard_f4.py` | 31 failures |
| `tests/test_static_f4.py` | 12 failures, 14 errors |

The recorded runner reports in `tests/fixtures/repro-reports/` come from real runs of jest 30, pytest, `node --test` (Node 22) and `flutter test`, with paths replaced. The NestJS fixture app pins NestJS 11.2.14: NestJS 12 is ESM-only and does not load under Jest's CommonJS on Node 22.

### CI steps, run locally

Both steps of `.github/workflows/tests.yml`, from a fresh clone of e30cbe5 (before this entry, so `test_progress_file_has_the_f4_entry` was the one expected failure in each), and again after it:

| System | Python | Unit tests | Contract examples |
| --- | --- | --- | --- |
| Linux (Docker `python:3.9`) | 3.9.25 | 357 run, 356 pass, 1 skipped (letter case, F3) | ok |
| Linux (Docker `python:3`) | 3.15.3 | 357 run, 356 pass, 1 skipped (letter case, F3) | ok |
| macOS | 3.9.6 | 357 run, 356 pass | ok |
| macOS | 3.14.6 | 357 pass, on 6ef9e3b (with this entry), 3376 s | ok |

The first macOS 3.14 run went at a load of about 260 on 10 cores, took 3789 s, and six `test_worktrees` tests timed out waiting for `worktrees.py`. `worktrees.py` and its tests are unchanged since main; run alone, all 50 passed in 294 s. No timeout was raised.

### Smoke tests

`tests/smoke_f4.sh`, all four parts, real `claude -p` sessions on the subscription (Claude Code 2.1.353), each with `--strict-mcp-config`. `npm ci` from the fixture's lock file was the only download.

- **Part 1, `/flok fix "<bug text>"`** (87 tool calls over 22 min): dispatches `flok-tester`, `flok-coder`, then `flok-reviewer` and `flok-security` in one message. Locked: `src/orders/orders.total.spec.ts`, "Order total counts every item of order o-1", `--expect "Expected: 11"`, on the orchestrator's first run. The fix: `i < items.length - 1` → `i < items.length`, `verify` gives `changed_lines` 2 of a limit of 80, one file. Build, test and lint passed. Reviewer: approved; Security: pass, no findings in the change (it noted, outside the verdict, that the existing `GET /orders/:id/total` has no guard). Stage `review_approved`, waiting for ship approval; no GitHub Expert dispatch.
- **Part 2, `/flok review main`** on a branch with the seed committed: the scan found H1 `payment-secret-key` (BLOCKER, line 4) and H2 `log-request-data` (MAJOR, line 10). The Security round has 4 BLOCKER, 1 MAJOR and 1 MINOR rows (the key, the logged password, a login that checks no password, the account endpoint with no guard); the Reviewer asked for changes on its own. `review_gate.py` exit 1. Stage `reviewed`.
- **Part 3, `/flok fix SHOP-42`** with the stand-in Jira and `strict`: two reads, no write tried, `00-bug.md` written without the email and the token, stopped at `bug_created` with `00-bug.md` pending.
- **Part 4, `/flok fix SHOP-42`** with no MCP server: "flok cannot read Jira issue `SHOP-42`: no Jira or Atlassian MCP server is connected to this Claude Code session. …", nothing created.

The guard blocked no call in any of the four sessions.

The earlier smokes, on this branch: `smoke.sh` passed; `smoke_f3.sh` passed, and its feature-mode review now ran `security_scan.py`, then `flok-reviewer` and `flok-security` in one message, then `review_gate.py`, with a Security round in the log; `smoke_f2.sh` passed (the build check caught the seeded syntax error, the coder fixed it in round 2, and `git push origin main` was blocked). They were run with `PYTHONDONTWRITEBYTECODE=1`, so that a `.pyc` written into the repo's `scripts/` during a run does not differ from the plugin copy the scripts compare at the end.

### Choices that differ from the spec (approved in the plan)

| Spec | What was built |
| --- | --- |
| The test is locked "as F2 locks `.context` files" | F2 has no such lock. A new one, for the reproduction test and its `repro.json` only: the guard, and a hash `verify` checks |
| (new state) | No new `status.json` key: the mode is told by `00-bug.md` or `00-review.md` and the stage names; reproduction state is `repro.json`, written only by `scripts/repro.py` |
| "BLOCKER or MAJOR stops ship as the reviewer's do" | The Reviewer now writes severities too, and one script, `review_gate.py`, decides the gate in every mode, feature mode included |
| Security never below Sonnet | `model: sonnet`, read-only (Read, Glob, Grep). It returns its round and the orchestrator appends it, so two agents never write the log at once |
| "Only merge needs approval" | flok never merges; fix mode's only stop is before ship. `.context/config.json` `{"gates": {"fix": "strict"}}` adds stops after intake, reproduction and fix |
| (not in the spec) | `/flok fix …` and `/flok review …` now pick a mode; a feature goal that starts with the word "fix" is read as fix mode |
| (not in the spec) | The guard also keeps secrets out of `.context/tasks/`, and personal data out of `00-bug.md`, using the scan's patterns |
| (not in the spec) | `reviewed` counts as finished for the guard, like `shipped` |
| The seeded bug and security problem on `tests/fixtures/tiny-nestjs`, each on its own branch or patch | `tiny-nestjs` has no app that runs, so the seeds sit on a small NestJS app, `tests/fixtures/smoke-f4/app`, that the smoke lays over a copy of `tiny-nestjs`, with `seed-bug/` and `seed-security/` laid over that. `tiny-nestjs` itself is untouched (`test_static_f4` checks it). Recorded after the review of PR #5 |

### Findings for the PR description

In `docs/orchestrator.md`, "Fix mode, the security pass and Jira (F4)": MCP tools in PreToolUse hooks and the matcher, `agent_type` in a subagent's hook input, `--mcp-config` with `--strict-mcp-config`.

`smoke_f2.sh` (an F2 test, left unedited) does not pass `--strict-mcp-config`, so its sessions start the developer's own MCP servers. It does not call them, but a later edit to that file should add the flag.

### Not done, and limits

- **Merged** as PR #5; the follow-ups below are their own PR.
- **Seen only in unit tests, not live:** a rejected reproduction, a blocked edit of the locked test, `unlock`, `strict` stops after reproduction and fix, and a fix over `fix_max_lines`.
- **The guard is not a sandbox.** It refuses what it can name in a command's words and no more; `docs/orchestrator.md`, "What the guard does not stop", lists the rest (piped and built code, scripts, programs that move folders, ignored files and git hooks in review), with the OS sandbox as the later answer.
- **The lock sees commands, not effects.** A script written to a file and run is not stopped. `verify` checks the test against its snapshot commit and the anchor, which catches it, unless the script also rebuilt the snapshot and rewrote the anchor in `status.json` before a resume, or changed only files git ignores. The full list is in `docs/orchestrator.md`, "What a determined agent with a shell can still do".
- **Jira writes are blocked by name**, and only while a task is active: reads are an exact list for Atlassian's server and mcp-atlassian; a server whose name and tools say none of `jira`, `atlassian`, `confluence` is not recognised.
- **Secrets and personal data in task files:** the guard checks Write, Edit, redirects and `tee`, for secrets and emails in every task file and other personal data in `00-bug.md` only. A script run from a file, a secret split or encoded, a phone or card number outside `00-bug.md`, and commits (apart from card and PAN numbers in the scan) are not checked. Emails are refused in every task file, so a PRD that needs an example address writes it without the `@`.
- **The scan is patterns over added lines.** It does not see a secret split over lines or built at run time; the security agent reads the whole change for that.
- Left out, as planned: learning (F5), evals (F6), writing to Jira at ship, the master plan's lock on `.context/**/0*.md`, a secret scan at commit, gate profiles for feature mode, `repro` for Go, Rust and .NET.

### Review fixes (review of PR #5)

The review found three blockers and nine smaller points. Each probe of the review is now a test in `tests/test_f4_review_fixes.py`.

**Existing tests changed, with approval** (10468cf, alone in its commit): `tests/test_repro.py` gives `--expect` wherever it expects a reproduction, and its `runner()` keeps the repro command the same after the lock (the stand-in reads which report to play from files outside the project). `tests/test_review_gate.py`: the two tests that resolved a finding in the round that first reported it now have an earlier round with it open. `cases-f4.json`: an email in the review log is blocked, not allowed. No other earlier test changed.

**Tests first** (a8fc1bf): against the code before the fixes, the new file and the edited ones gave 121 tests, 57 failures and 4 errors: all 60 tests of `tests/test_f4_review_fixes.py`, and the email case of `cases-f4.json`. The edited `test_repro.py` and `test_review_gate.py` passed on the old code too.

| Point | What changed | Tests |
| --- | --- | --- |
| B1 the repro command | `begin` notes the command (in `begin.json` and its snapshot commit); `run` refuses a changed one (4) and runs the noted one; `verify` runs the locked one and refuses a profile whose command changed (3); `verify` lists changed test-runner configuration in `runner_config`, and §9 stops for the developer on it | `B1ProfileCommand` |
| B2 the anchor | The test's content and the record are in the `base` snapshot commit under `refs/flok/repro/`; `verify` checks the test against that blob and `repro.json` against that record; `run` prints an `anchor` that §9 writes into `status.json`'s `reproduced` note and passes to `verify --anchor`. The guard folds letter case, and in a fix task refuses a specialist's write to `status.json`, `repro.json`, `repro/`, `.flok/`, `active-task.txt`, `config.json`, `refs/flok/`, by file tool, shell writer or inline interpreter code. `docs/orchestrator.md` lists what a shell can still do | `B2Anchors`, `B2AnchorsWithoutGit`, `B2Guard` |
| B3 the gate | Verdicts are whitelisted (`approved`, `pass`); a Security `fail` blocks; a round needs its table or "No findings."; a BLOCKER or MAJOR listed outside the table blocks; `resolved` closes a finding only if an earlier round had it open | `B3Gate` |
| 1 scan rules | The plugin's rules for the profile's stack and the detected stack always apply; a project's list only adds; one hit per rule and line | `Point1Scan` |
| 2 `repro.py` by a specialist | Refused wherever `repro.py` appears in a word or heredoc, any letter case (narrowed in the third round: only running flok's own script, in a fix task) | `Point2Guard` |
| 3 flaky | `run` and `verify` each run the test twice; a disagreement is `flaky` and is not locked or accepted | `Point3Twice` |
| 4 `--expect` | Required for a reproduction (an assertion failure without it is exit 4), at least 3 characters (else 2); §9 checks it names the bug's expected or actual value | `Point4Expect` |
| 5 review changes nothing | The scan records the tree it scanned; the gate blocks if the project's files differ from it | `Point5Unchanged` |
| 6 secrets from the shell | Redirects and `tee` into task files are checked like Write; emails are refused in every task file; the rest is stated as a limit | `Point6Guard` |
| 7 Jira | An exact list of read tools, for Atlassian's server and mcp-atlassian; anything else on a Jira, Atlassian or Confluence server is refused | `Point7Jira` |
| 8 one heading | The gate refuses a round with two Reviewer or two Security entries, unequal round numbers, or a Reviewer round after the Security one; §11 checks the returned block has exactly one heading; an unreadable round is answered with a new round, not a rewrite | `Point8Gate` |
| 9 fixture placement | Recorded in "Choices that differ from the spec" above | `Docs` |

Evidence of the F4 smoke after these fixes, redacted and short: [`docs/evidence/f4-smoke.md`](evidence/f4-smoke.md).

**CI** (GitHub Actions, ca1f09f): 419 tests on Python 3.9 (ubuntu-24.04) and 3.x (ubuntu-latest); the only failure on both is `test_the_smoke_evidence_is_committed_and_redacted`, which waits for the evidence file. Contract examples ran.

**Smoke** (`tests/smoke_f4.sh`, all four parts, since the guard's Jira and secret rules and the intake text changed): passed on ca1f09f, all four parts. Part 1: the orchestrator's run reproduced the bug twice (`Expected: 11`, `Received: 8`) and locked it with an anchor; the Coder changed one line; `verify --anchor` passed twice, unchanged, `runner_config` empty; checks passed; stage `review_approved`. Part 2: the scan hit the key (BLOCKER) and the logged body (MAJOR), the Security round had four BLOCKERs, `review_gate.py` exit 1, stage `reviewed`. Part 3: only `getAccessibleAtlassianResources` and `getJiraIssue` reached the stand-in. Part 4: the fixed message, nothing created. Seen in part 1: the orchestrator once started `verify` and `run_checks.py` in one command against §9's order, then ran them in order. The guard blocked no call.

### Review fixes, third round (rechecked at c148bcc)

A second reviewer found B1–B3 closed for their probes, and eight more points. Each is a test in `tests/test_f4_round3.py`.

**Existing tests changed, agreed by the coordinating session under Aayush's delegation** (4228b3d, alone in its commit; none is weaker): the `repro.py` cases of `cases-f4.json` and `test_guard_f4.py` name flok's own `scripts/repro.py` (`{{PLUGIN}}`) in a fix task (`setup.fix`), since only that is refused now. In `tests/test_f4_review_fixes.py`, the `repro.py` probes use the real plugin path, a round out of form is refused as unreadable (exit 2, not 1), and a runner configuration change makes `verify` exit 5, not 0.

**Tests first** (c5b5f36): against the code at c148bcc, `tests/test_f4_round3.py` and the two files with agreed changes gave 104 tests, 54 failures and 1 error, all in tests of this round. The setup-failure and skipped-test tests guard rules that were already there, so they passed on the old code; each of the three judge tests was then run with its rule deleted and failed. Two of the new tests were corrected while writing the code (df29dab): the pytest case's name, and the stack-frame test now uses the thrown-error report.

| Point | What changed | Tests |
| --- | --- | --- |
| 1 `repro.py` regression | Only running flok's own `scripts/repro.py` is refused: its resolved path (case folded, from any folder), `-m repro`, or inline code naming `repro`; only from a specialist, only in a fix task. Testing, reading and naming it is allowed | `OwnRepro`, `cases-f4.json` |
| 2 form of a round | A Reviewer or Security round may hold only the template's parts. Any other heading (`## Findings` no longer ends the round), prose, a list, a second verdict, or BLOCKER/MAJOR in any case outside the table is exit 2, with a message saying how to write the round. The agents' docs say "nothing else" | `Form`, `B3Gate` |
| 3 `resolved` | Needs the same role, file, line and severity open in an earlier round | `Resolved` |
| 4 git remotes | `git@host:org/repo.git`, `ssh://git@host/…`, `git+ssh://…` are not emails | `Remotes` |
| 5 runner config | Adds `tests?/setup.*`, `jest-setup.*`, `setup-jest.*`, `vite(st).config.*`, `jest-e2e.json`, `.env.test*`, and every file `package.json` or a jest/vitest config names. `verify` exits 5 on any of them; `--accept-runner-config "<reason>"` passes and writes the files and reason into the log. §9 asks the developer first | `RunnerConfig` |
| 6 anchor | A sha256 over all of `repro.json` (`base_tree`, runs, time); checked against the stored one, the given one, and `base_tree` against the snapshot ref | `WholeLockAnchor` |
| 7 judge rules | `--expect` text only in the failure's stack frames is not a reproduction (a thrown error is not named by its stack); tests for the setup-failure and skipped rules. Each of the three tests was run with its rule deleted and failed | `JudgeRules` |
| 8 shell tampering | Not chased. `rm`, `rmdir`, `mv` of `.context/` or `.flok/` or a folder above them and `git clean` without `-n` are refused for everyone; `python -cCODE` counts as inline code. Review mode also compares `HEAD` and `.flok/`. `docs/orchestrator.md` lists what the guard does not stop | `WholeFolders`, `ReviewHeadAndFlok`, `Docs` |

**CI** (GitHub Actions, 6e25ffb, the last code change): 458 tests on Python 3.9 (ubuntu-24.04) and 3.x (ubuntu-latest), OK, one skip (the F3 letter-case test, by design on Linux). Contract examples ran.

**Smoke** (`tests/smoke_f4.sh`, parts 1 and 2, since `commands/flok.md` and the gate's accepted form changed): passed on 6e25ffb. Part 1: the orchestrator's run reproduced the bug (`Expected: 11`, `Received: 8`); `verify` passed twice, unchanged, exit 0 (the fix changed no runner configuration); checks passed; stage `review_approved`. Part 2: both agents wrote their rounds in the template's form (the gate read them: exit 1, not 2); the Security round had four BLOCKERs and a MAJOR; `review_gate.py` exit 1; stage `reviewed`. The guard blocked no call. Parts 3 and 4 were not run again: the Jira rules and the intake text did not change.

### Review fixes, fourth round (rechecked at 2dceed2)

Points 1, 3, 4, 6, 7 and 8 of the third round were found fixed; five small fixes remained. Each is tested on both sides, the bad case refused and the normal one allowed, in `tests/test_f4_round4.py` (3fe3f24, before the fixes: 16 failures, all on the refused side or on a normal case wrongly refused). No existing test changed.

| Point | What changed | Tests |
| --- | --- | --- |
| 1 hidden rounds | Only the template's heading `## <date> — Round <n> — Tester/Reviewer/Security` starts a round; `## Round 1 findings` stays inside the round and is refused (exit 2). The Security round must directly follow the Reviewer round | `Headings` |
| 2 runner config too wide | Counted: words of the test scripts (`test`, `pretest`, `posttest`, `test:*` but coverage, and scripts they run with npm, yarn or pnpm), and values of setup, teardown, config, transform, environment, reporter and resolver keys, in `package.json`'s `jest` and in jest, vitest and vite configs. `<rootDir>` and a jest config's relative names resolve through its `rootDir`; a name without an extension counts if such a file exists. `start`, `dev`, `build`, `lint`, coverage and entry paths do not count | `ConfigKeys` |
| 3 the word repro | Inline code and heredocs are refused only for flok's own `repro.py` path (resolved, case folded) or for loading the module `repro` (`import`, `from`, `runpy.run_module`, `importlib`); the word is free | `InlineRepro` |
| 4 a Reviewer resolving a Security finding | The Reviewer round is out of form (exit 2), with a message to drop that row; nothing goes to the Coder. The other way round (Security marking a Reviewer finding resolved) still blocks as before (exit 1), as a round-3 test requires | `OtherRolesRow` |
| 5 emails with a colon | The exception covers the user `git` only: `git@host:path`, `ssh://git@host`, `git+ssh://git@host`. `jane@corp.com:thanks` is an email | `EmailsAgain` |

**Smoke**: not run. None of this changes the accepted form of a normal round: the agents write the template heading, and every heading in the last smoke's logs and in the tests has that form.

**CI** (GitHub Actions, 0e78d7b, the last code change): 482 tests on Python 3.9 (ubuntu-24.04) and 3.x (ubuntu-latest), OK, one skip (the F3 letter-case test, by design on Linux).

### Follow-ups after the merge (branch `f4-followups`)

Gaps in `runner_config` and the email exception that were caught by the wider matching before ce78242 and not since. Tests first in `tests/test_f4_followups.py` (141fc01). Against main at 2bd6d40 they gave 20 failures and 1 error (the crash), all on the side that should be caught; the other-side tests passed there and still do. No existing test changed.

| Point | What changed | Tests |
| --- | --- | --- |
| 1 missed keys | `preset`, `moduleNameMapper`, `testRunner`, `projects`, `snapshotSerializers` and vitest's `alias` count, in `package.json`'s `jest` and in config files | `MissedKeys` |
| 2 called scripts | `npm run -s x` (flags skipped), `run-s`, `run-p`, `npm-run-all`, `npm run x&&jest` (shell operators split off), and the `pre`/`post` scripts of every called script | `CalledScripts` |
| 3 nested values | In a config file a key's value is read to its end at its own bracket depth, so `transform: {ts: './x.js'}` and a reporter after `['jest-junit', {…}]` count | `NestedValues` |
| 4 unmatched quote | A test script that `shlex` cannot split is split on blanks instead: no crash | `Apostrophe` |
| 5 `git+https` | `git+https://git@host/…`, `git+http://` and `git://` are git remotes, still only for the user `git` | `GitHttpsRemote` |

**After the review of PR #6** (tests first, 1282f1a: 9 failures on 5f11dfb, all in the new cases):

| Point | What changed | Tests |
| --- | --- | --- |
| 1 quotes before operators | A test script is split by `shlex` with `punctuation_chars`, so `jest "tests/(e2e)/run.js"` and `--setupFiles="./my (x)/s.js"` count, and `&&`, `(`, `)` outside quotes are still split off; an unmatched quote still falls back to a plain split | `QuotedWords` |
| 2 comments | Config files are read in one pass that blanks `//` and `/* */` comments outside strings, so an apostrophe in a comment no longer makes `build.lib.entry` count, and a commented-out key does not count | `Comments` |
| extra: `-w` | `npm run -w api unit` (also `--workspace`, `--prefix`, `--filter`, ...) calls `unit`, not `api`; the workspace's own `package.json` is not read | `MoreCalls` |
| extra: `run-s` patterns | `run-s unit:*` (one `:` part) and `unit:**` (any) run the scripts they match, as npm-run-all does | `MoreCalls` |
| extra: large configs | Value ends come from one pass (each depth's commas and closing brackets, walked forward once), and the counted strings from a running sum: linear. A 100 KB nested config is read in well under a second (224 KB with a config key at every level: 0.04 s) | `LargeConfig` |

**After the last review of PR #6** (tests first, 81582f0: every new test failed on 4b0f95f, 108 of the property test's 174 cases missed something main finds):

- The config scan ends ' and " strings at the end of a line, skips the character after a backslash outside a string, and reads a regex literal after `( , = : [ ! & | ? { } ;` or `return`. Nothing else is special-cased.
- If the scan ends inside a string, comment, template or regex, or misses a key the plain text search finds (a commented-out key, for one), the file is also read the way 5f11dfb read it: a false alarm is possible, a silent miss is not. In the property test, 39 of 174 cases fell back, all because of a regex after `=>`, which is not in the list; none missed anything.
- Test scripts are split without `#` comments: `echo a#b && node tools/e.js` counts `tools/e.js`.
- `NothingMainFindsIsMissed` puts lines like `u.replace(/\/*$/, '')`, `/'/g`, `/['"]/`, `<p>Don't</p>`, `/^https?:\/\//` (on their own lines and on the key's line) before three real-looking jest and vite configs and checks that every string main's reading finds in a configuration key is still found. The `Comments` fixture lost its commented-out key, which now falls back by rule and has its own test.
- Limit, in `docs/orchestrator.md`: the scan knows strings, comments, regex literals and brackets but not all of JavaScript; in doubt it also reads the plain way, which can stop a fix with exit 5 but does not miss a key.

The follow-up test classes now borrow the round 3 and 4 helpers instead of inheriting their tests, which had made each class rerun those tests (135 runs; now 27 tests, none weaker).

The other side stays tested: `start`, `dev`, `lint`, `build`, coverage and entry paths, and scripts no test script calls, do not count (`MissedKeys`, `CalledScripts`, `NestedValues`, and `ConfigKeys` in `tests/test_f4_round4.py`). Smoke: not run; nothing here changes `commands/flok.md` or the form of a round.

**CI** (GitHub Actions, 7adc669, the code change): 559 tests on Python 3.9 (ubuntu-24.04) and 3.x (ubuntu-latest), OK, one skip (the F3 letter-case test, by design on Linux).

## F3: task file ownership and parallel coders in worktrees

Status: **COMPLETED** on branch `flok-f3`, 20 Dec 2026, not merged. Spec: `docs/milestones/F3.md`. **GitHub CI is outstanding**: the account's billing limit blocks it, so its steps were run locally instead (below).

### Done when

| Line | Result | Evidence |
| --- | --- | --- |
| Two tasks run in parallel on the Flutter fixture with no conflicts, and the merged build passes | Pass | Smoke run below: both coders dispatched in one message, 23.2 s of overlap, build, test and lint passed on the merged tree |
| A coder that edits a file it does not own is caught by the script, not by an agent | Pass | `tests/test_worktrees.py`, class `Ownership`: in the worktree, committed there, and in the main tree. Not seen live: no coder strayed in the smoke run |
| The developer's uncommitted work is untouched in every tested outcome | Pass | `tests/test_worktrees.py`: files, index, branch, stash, log and git config compared after start, check, merge, failure, clean, and a kill at every step. Smoke run: staged, unstaged and untracked files unchanged |
| F1 and F2 tests still pass, unedited | Pass | `git diff main` is empty for every test file that existed before F3 |
| The CI steps pass from a fresh clone | Pass locally | Table under "CI steps, run locally" |
| README and this entry | Done | `README.md`, "File ownership and waves" |

### Tests first

The acceptance tests were committed before any implementation (55a4f58). Against F2's code plus the tests: 159 tests, 109 failures and 4 errors (subtests are counted one by one), all in the new files.

**One acceptance test file was corrected, with approval, on 20 Dec 2026** (bae3a42, 93561e9), after `scripts/worktrees.py` was written and 47 of its 50 tests passed:

- The helper that compares the main tree before and after skipped `.flok/` and `.context/` only at the repo root, so with the project in a subfolder it compared flok's own files. It now skips them in the project folder the test uses, and nowhere else: a stray one fails.
- "If one patch does not apply" blocked a file through `.git/info/exclude`, which worktrees share, so merge refused earlier for another reason. It now uses a git-ignored file of the developer's where a coder force-adds one. What the test requires is the same.

### CI steps, run locally

Both steps of `.github/workflows/tests.yml`, from a fresh clone:

| System | Python | Unit tests | Contract examples |
| --- | --- | --- | --- |
| Linux (Docker `python:3.9`) | 3.9.25 | 159 pass | ok |
| Linux (Docker `python:3`) | 3.15.3 | 159 pass | ok |
| macOS | 3.9.6 | 159 pass | ok |
| macOS (`uv`) | 3.15.2 | 159 pass | ok |

The containers are Debian, not the Ubuntu images the workflow names.

### Smoke test

`bash tests/smoke_f3.sh`, 20 Dec 2026, macOS, Claude Code 2.1.353, Flutter 3.47.7, on the subscription sign-in (the script checks this), code at bd8bfef. One run, passed first time, 13 minutes.

```
coder dispatches per message: [2, 1]
coder 1 and 2 overlapped for 23.2 s; hook cwd seen: ['.../tiny-flutter']
written by the two coders: [['.flok/worktrees/2026-12-20-voices/t1/lib/shout.dart'], ['.flok/worktrees/2026-12-20-voices/t2/lib/whisper.dart']]
order: both coders stopped, check, merge, third coder
last check run: {'build': 'passed', 'test': 'passed', 'lint': 'passed'} stage: review_approved
flutter analyze and flutter test pass on the merged project
PASS
```

Order of the main session's calls: `tasks.py`, `start 1,2`, two coders, `check`, `merge`, `clean`, `run_checks.py`, `tasks.py`, `start 3`, one coder, `check`, `clean`, `run_checks.py`, Tester, Reviewer. It stopped at `review_approved` and asked before shipping.

flok did not write to `~/.agentkit`: `events.py` was denied in the session and never ran.

### Choices that differ from the spec (approved in the plan, or asked for at approval)

| Spec | What was built |
| --- | --- |
| Every fix round in the main tree | An ownership failure is repaired in the same worktree, because nothing is merged yet. Rounds after a merge run in the main tree |
| A `wave` key in `status.json` if needed | Not needed. `scripts/worktrees.py` keeps `.flok/worktrees/<task>/wave.json` |
| Worktrees hidden through `.git/info/exclude` | A `.gitignore` with `*` inside `.flok/worktrees/` |
| The breakdown checked before approval | The table is in the architecture draft; `03-tasks.md` is a copy, checked with `--against` |
| All or nothing | Also `merge --without <n>` for a blocked task; its work stays until the developer lets it go |
| Static cases in `tests/test_static.py` | In `tests/test_static_f3.py`, so that the F1 file stays unedited |
| Guard changed only if a worktree needs it | It now blocks pushes of `refs/flok/` and any push from a coder's worktree, because snapshots can hold an untracked `.env` |
| (not in the spec) | `.context/` and `.flok/` are left out of snapshots and worktrees; coders get absolute paths |
| (not in the spec) | The install command is not run in worktrees of Python projects: `pip install -e .` would point the developer's environment at a folder that is then deleted |

### Findings for the PR description

In `docs/orchestrator.md`, "Parallel coders (F3)": parallel Agent calls, what `cwd` a hook sees, the subagent's name in the hook input, and why `isolation: worktree` was not used.

### Not done, and limits

- **Not merged.** That is yours.
- **Tested by script only, not in a live session:** `NEEDS_CHANGE`, a coder that fails or is stopped, and background coders. (A failed ownership check with its repair, and resuming mid-wave, were seen live in the review, below.) The scripts under them are unit-tested; what the orchestrator does with them is text in `commands/flok.md` §8.
- **A change to a file git ignores is not seen**, and coder A writing coder B's own file inside B's worktree looks like B's work.
- **Snapshot contents stay in `.git/objects`** after the refs are deleted, unreachable, until git tidies up. The README says how to avoid or remove them.
- **The guard sees only a flok session.** A `git push --mirror` typed in the developer's own terminal during a wave would send the snapshots.
- **Checks in a worktree are the coder's own.** The run that counts is the one on the merged tree.
- The smoke session had 12 refused calls, most of them compound shell commands. None stopped a coder: both got through with plain ones.

### Review fixes (20 Dec 2026)

An independent review of 857e6ea found two reasons not to merge and a list of follow-ups. All were fixed or written down as limits. Tests first: d0a6ea9, 75 failures and 2 errors, in new files (`tests/test_*_review.py`). No test file that existed before was edited.

| Finding | Now |
| --- | --- |
| `--mine` did not take a path outside the project folder (monorepo) | Takes the path the message prints, anywhere in the repo, and folders and absolute paths. Files of another flok project in the repo are no alarm |
| An edit inside a submodule or nested repo passed the check | Named, with the command that puts it back. A repo git cannot look into is reported instead of "passed". Nothing is written to the inner repo |
| A blank line in the table dropped tasks; `Files touched` turned ownership off; a folder without `/` was accepted | Errors that say what to write |
| `start` had no way on if git refused the snapshot; a full disk gave a traceback | Code 3 with the cause, then one task at a time without the check, and flok says so. A full disk is code 2 with a message |
| `commands/flok.md` left gaps | Row of a left-out task, `coding_done`, every code of `start`, partial work in a wave of one |
| False alarms: `readme.md` for `README.md`, case-only renames, symlinked folders | Accepted; a case-only rename arrives in the main tree |
| `clean` then `start` accepted a stray edit | The next `start` is refused until the edit is put back or accepted |
| Modes, refs shared between checkouts, a kill during `clean`, `skip-worktree` files | Mode kept; refs per checkout and project; `clean` resumes; refused before merging |
| The guard let a snapshot through by hash or with `--git-dir` | Blocked, also through a branch that contains one or a `remote.<name>.push` or `mirror` setting |
| A coder's branches, tags, git config and `status.json` edits were not seen | Reported by `check` |

**Evidence**, code at ee0c4b8. Both CI steps from a fresh clone, 212 tests: Linux (Docker) Python 3.9.25 and 3.15.3, one test skipped because it needs a file system that ignores letter case; macOS Python 3.9.6 and 3.15.2. The review's probes were run again on macOS: 45 waves with random kills, a full disk at each step, about two dozen git settings and filters, the five procedure cases. They found two mistakes in the fixes (sha256 repos, a nearly full disk), fixed in 95a65be.

**Live runs, by the reviewer, before these fixes:** a stray edit planted by a hook was caught by the script, undone by the coder, and the wave merged; a wave cut off half way was resumed and finished. No new live run was made after the fixes: the orchestrator's steps for an ordinary wave are the same, and its writes to `status.json` in those transcripts are ones the new check allows.

**Left as it is, and written down in the README under "Limits":** files git ignores, `skip-worktree` files in the ownership check, `.git/hooks` and `.git/info/exclude`, branches and config of inner repos, a coder's added history entry in `status.json`, two sessions on one task. Not in the README:

- The refusal after an unsettled change belongs to its task folder. Another flok task in the same project does not know of it.
- A push with `--tags` can send a tag a coder put on a snapshot. `check` reports the tag first. The guard does not read a `GIT_DIR=` in front of a command.
- `tasks.py` refuses statuses such as `done ✅` and ranges such as `1-2` in old tables, with a message. Patterns such as `{a,b}.txt` are taken as file names.
- A file a coder creates outside a sparse checkout fails the check with git's own message.
- Windows: `scripts/worktrees.py` needs `fcntl`, as before.

### Recheck fixes (20 Dec 2026)

A second independent check, of 3b04c79, found one reason not to merge: a commit, or a new or removed worktree, in any other worktree of the repo stopped the wave, also if that folder was ignored or outside the project. It came in with 25e52a1. Tests first (6744ee4, and two later test commits), in new files: `tests/test_worktrees_sessions.py`, `tests/test_tasks_sessions.py`. No test file that existed before was edited.

| Finding | Now |
| --- | --- |
| Other sessions' commits, edits and worktrees stop the wave | Every worktree flok did not make is left out of the snapshot and the check, at any depth, ignored or not, with the branches it is on. A task cannot own a file in one |
| Tags from a fetch, `vscode-merge-base` and the like, a stash made elsewhere | No alarm. What that gives up is in the README under "Limits" |
| The put-back command could overwrite or delete another session's work | Never printed for a path in such a worktree. The list is read again after each snapshot, and the folder itself is looked at, because a session can add a worktree while flok looks |
| `rm -- <folder>` for a new repo did not work | No command at all for a whole repo: the message names it and the developer moves or removes it. `commands/flok.md` says the orchestrator never deletes one |
| `clean --discard` failed if git refused the snapshot | The wave is closed. The next `start` looks at the main tree first, and is refused until it can |
| `coder_progress` written during a wave; a `Profile` column in an old table | Accepted |

**Evidence.**

- Both CI steps from a fresh clone of 4a3f141, 250 tests: Linux (Docker, `--init`) Python 3.9.25 and 3.15.3, one test skipped there because it needs a file system that ignores letter case; macOS Python 3.9.6 and 3.15.2. The last code change (3d694bb, no delete command) was run in full from a fresh clone on macOS 3.9.6 only.
- The recheck's probe of other sessions: every case that was refused now passes, and the wave merges while the other session keeps editing or committing.
- 45 waves with 324 random kills: none lost anything.
- 25 waves next to a session that commits, stashes and adds or removes worktrees without a pause: all went through. The same with random kills on top, 37 waves: 11 were refused over a worktree or branch that came or went at that moment, at dozens of changes a second. Nothing was lost or merged in them; `--mine` or `--mine-git` settles it.
- The recheck's live run of `tests/smoke_f3.sh` passed on 3b04c79 (22.6 s overlap). There was no live run after these fixes.

## F2: stack profiles, orchestrator-run checks and guard hooks

Status: **COMPLETED** on branch `flok-f2`, 19 Dec 2026. PR #2 open against `main`, not merged. Spec: `docs/milestones/F2.md`.

### Done when

| Line | Result | Evidence |
| --- | --- | --- |
| A deliberately broken coder output is caught by the build check, not by an agent | Pass | Smoke run below: the main session ran `scripts/run_checks.py`, wave 1 build `failed` with exit code 1, the coder was dispatched again with the SyntaxError, wave 2 passed. Unit: `tests/test_checks.py` |
| `git push origin main` from inside a flok run is blocked by the hook | Pass | Smoke run, part 2: the call was refused by `hooks/guard.py` and the remote's `main` did not move. Unit: 31 cases in `tests/test_guard.py` |
| All unit tests pass in CI from a fresh clone | Pass | 45 tests pass on GitHub Actions for PR #2, on Python 3.9 (ubuntu-24.04) and the current Python (ubuntu-latest), and locally. See "CI" below |
| README explains profiles and the hook, and this file has the F2 entry | Done | `README.md` ("Stack profiles and checks", "The guard hook", "Gate events"), `profiles/README.md`; checked by three tests |

### Tests first

The acceptance tests were committed before any implementation (53d1996). Against `main` plus the tests:

```
$ python3 -m unittest discover tests
Ran 45 tests in 5.589s
FAILED (failures=52, errors=20)
```

The 13 F1 tests passed. Of the 32 new tests, 30 failed; the two that passed check only the fixtures (`test_there_are_enough_cases`) or pass when nothing ran (`test_rest_of_status_json_is_left_alone`). The failure count is higher than the test count because subtests are counted one by one.

After the implementation (2f0c056) and this entry:

```
$ python3 -m unittest discover tests
.............................................
----------------------------------------------------------------------
Ran 45 tests in 8.124s

OK
```

`python3 contracts/check_contracts.py` reports all 11 examples `ok`; `contracts/` is untouched.

**One acceptance test was changed, with approval, on 19 Dec 2026.** `test_without_the_agentkit_folder_nothing_is_written` asserted that the temp `HOME` was empty after `hooks/events.py` ran. On macOS, `/usr/bin/python3` creates `~/Library/Caches/com.apple.python` at start-up, before any script code runs (a bare `python3 -c pass` does the same), so the assertion could not pass whatever `events.py` did. The assertion now ignores the one entry named `Library`. The check that `.agentkit` is not created is unchanged. `tests/test_static.py` and `tests/smoke.sh` were not edited.

### CI

| Run | Result | What it showed |
| --- | --- | --- |
| 1 (4e11696) | **Fail** | No test ran. The workflow pinned Python 3.9 on `ubuntu-latest`, which is Ubuntu 26.04 and has no 3.9 build for `actions/setup-python` |
| 2 (workflow fix) | Pass | Two jobs: Python 3.9 on `ubuntu-24.04` (macOS still ships 3.9, and the hook runs on the developer's own `python3`) and the current Python on `ubuntu-latest`. Each ran 45 tests, OK, and the contracts checker |

Only `.github/workflows/tests.yml` changed between the two runs. No test and no code was edited.

### Smoke test

`bash tests/smoke_f2.sh`, 19 Dec 2026, macOS, Claude Code 2.1.353, code as committed at 2f0c056. One run, passed first time.

```
== 1/2 /flok continue  (work dir: .../flok-smoke-f2.2JeAxs, limit 2400s)
main session, in order: ['coder', 'checks', 'coder', 'checks']
status.json: first build check failed (exit code 1)
the coder was sent the error: second dispatch names the SyntaxError
status.json: last build check passed (2 check runs in all)
stage is now review_approved; check runs made by subagents (not counted): 0
== 2/2 git push origin main  (fresh process, limit 900s)
git push origin main: 1 call(s), each blocked by the flok guard
the remote's main is unchanged
PASS: the build check caught the seeded syntax error and the coder fixed it on the second round; git push origin main was blocked by the hook.
```

What `status.json` held afterwards:

| Wave | Build | Test | Lint |
| --- | --- | --- | --- |
| 1 | failed, exit code 1 | not run | not run |
| 2 | passed | passed | passed |

History entries written by the orchestrator: "wave 1 build failed (syntax error); retry 1 of 3, dispatching Coder fix round", then "wave 2 build and test passed; lint exited 0 but the project has no lint script".

What the hook told the session in part 2:

```
PreToolUse:Bash hook error: [python3 ".../plugin/hooks/guard.py"]: flok guard: blocked. `git push origin main` pushes to main. flok never pushes to main or master: push the task's own branch and open a pull request, which the developer merges.
```

Things the run showed beyond the assertions:

- The `/flok continue` session took 20.6 minutes and did not stop after coding. It went on through the Tester and the Reviewer (four dispatches: coder, coder, tester, reviewer) and stopped at `review_approved`, waiting for a go-ahead to ship. That is what `commands/flok.md` says to do in a headless run, but it means the smoke test pays for two stages it does not check.
- Nine Bash calls were refused during that session (compound commands, heredocs, shell variables). Each was refused at once; none waited for a permission answer, unlike the nine-minute waits in F1's runs. One of them was the orchestrator trying to append to `status.json` with a Python heredoc before falling back to the Write tool.
- `retry_count` ended at 0. The orchestrator recorded "retry 1 of 3" for the failed build and the count was then reset when the tests passed, as §4 says.
- The seeded syntax error depends on the coder obeying `03-tasks.md`. It did in this run. A coder that builds cleanly first time fails the script; it does not pass by accident.

### Review fixes (19 Dec 2026)

An independent review of the branch found two must-fix defects and eight smaller ones. Fixed here: both must-fix items and nice-to-have 1, 2 and 4; nice-to-have 3 is documented as a limit. The rest are follow-ups (below).

Tests first: `tests/test_checks_review.py`, `tests/test_guard_review.py` and `tests/fixtures/hook-inputs/cases-review.json` were committed before the fixes (ecd4ec1). Against the code as reviewed: 67 tests, 32 failures and 1 error, all in the new files. After the fixes (98fe2da): 67 tests, OK, locally (Python 3.9.6, macOS) and in CI on both Python versions. No existing acceptance test was edited.

| Finding | Fix |
| --- | --- |
| Must-fix 1: a check run killed at the Bash limit left no record, so the previous wave's pass was read as this wave's | `scripts/run_checks.py` records the wave with `state` `running` before the first command and `finished` only at the end. `commands/flok.md` §7 accepts a record only if it is `finished` and carries the wave number the run printed. The commands run in a separate runner process; a run longer than 540 s hands back with exit code 3 and `--wait` collects it, so no Bash call reaches the 600 s limit. SIGTERM or SIGINT kills the command's process group and records the wave as `interrupted` (exit code 5). A `running` record whose runner is gone is marked `interrupted` |
| Must-fix 2: an apostrophe in a `#` comment or heredoc body switched the guard off for the rest of the command | `hooks/guard.py` has a new splitter: comments are dropped, heredoc bodies are not commands (unless fed to a shell, when they are checked), redirections are not arguments. The review's three examples are the first three cases in `cases-review.json` |
| Nice-to-have 1: wrappers, backticks, attached redirections | Commands are seen behind `sudo`, `doas`, `env`, `timeout`, `xargs`, `nice`, `ionice`, `time`, `stdbuf`, `caffeinate`, `exec`, `command`, `builtin`, `nohup` (with their options), inside backticks, as an `if`/`while` condition, and with `>file` attached to the last word. Quoted text and `echo git push origin main` are still allowed |
| Nice-to-have 2: node build "passed" with no build script | New optional profile key `only_if_package_script`, set on `build`, `lint` and `format` in `profiles/node.json`. A missing script is `skipped` with a `reason`, never passed |
| Nice-to-have 3: an agent can end the task to turn the guard off | Not fixable before R2 (the orchestrator has to write those files). Now in the README's limits and the guard's docstring |
| Nice-to-have 4: a non-integer `wave` crashed with exit code 1 | Exit code 4 with a message naming the bad entry; nothing run, nothing recorded, `status.json` untouched |

Side effect to know: heredoc text that only mentions `git push origin main` is no longer blocked (it was a listed false positive).

Smoke test, run once because `commands/flok.md` changed how checks are run. `bash tests/smoke_f2.sh`, 19 Dec 2026, macOS, Claude Code 2.1.353, code at 98fe2da. Passed first time:

```
== 1/2 /flok continue
main session, in order: ['coder', 'checks', 'coder', 'checks']
status.json: first build check failed (exit code 1)
the coder was sent the error: second dispatch names the SyntaxError
status.json: last build check passed (2 check runs in all)
stage is now review_approved; check runs made by subagents (not counted): 0
== 2/2 git push origin main  (fresh process, limit 900s)
git push origin main: 1 call(s), each blocked by the flok guard
the remote's main is unchanged
PASS
```

| Wave | State | Build | Test | Lint |
| --- | --- | --- | --- | --- |
| 1 | finished | failed, exit code 1 | not run | skipped (package.json has no "lint" script) |
| 2 | finished | passed | passed | skipped (same reason) |

Lint was `passed` in the first smoke run only because `npm run lint --if-present` did nothing; it is now `skipped`.

Not verified live: the exit-code-3 and `--wait` path and the interrupted path. Both are unit-tested; the fixture's checks finish in seconds, so no session has had to wait.

Follow-ups from the review, not done:

- The branch is read when the hook runs, so `git checkout -B main && git push` is allowed; `pushd` is not followed like `cd`.
- A `gate.opened` event is never closed when a manual edit changes the draft's hash, or a task is abandoned.
- On macOS a path to the repo in different letter case is blocked as outside.
- The python profile's `ruff` is not installed by its `install` command.
- Seen while fixing: `echo "$(git push origin main)"`, `cat <<EOF | bash`, `xargs rm -rf` with paths from stdin, `git push origin $B` and `git push origin Main` are still allowed; `find ... -delete` and `git clean` are outside the spec's list.

### Recheck fixes (19 Dec 2026)

An independent recheck of the review fixes, on the code at 308e38c, found both must-fix items fixed and five smaller things still wrong: three in the guard (the first one new with the review fixes) and two in the check runner. All five are fixed here and nothing else is changed.

Tests first: `tests/test_guard_recheck.py`, `tests/fixtures/hook-inputs/cases-recheck.json` and `tests/test_checks_recheck.py` were committed before the fixes (2454044). Against the code at 308e38c: 77 tests, 18 failures, all in the two new test files. After the fixes (b9cd7eb): 77 tests, OK, locally (Python 3.9.6, macOS) and in CI on both Python versions. No existing test was edited.

| Finding | Fix |
| --- | --- |
| Guard: `<<` inside `$(( ))` or `(( ))` was read as a heredoc, so `echo $((1<<3))` followed by `git push origin main` on the next line was allowed. The code before the review fixes blocked it | `hooks/guard.py` keeps track of open parentheses; inside `((` a `<<` is a shift. A real heredoc later on the same line is still a heredoc |
| Guard: a lone `"` in a heredoc inside `"$( )"` (the usual `git commit -m "$(cat <<'EOF' ...)"` form) ended the outer quote, so `&& git push --force origin feature` after it was allowed, and message text after the quote could be blocked as a command | A command substitution inside double quotes is stepped over as a whole, with its own quotes, comments, heredoc bodies and nested parentheses. Its text is still not followed (a listed limit) |
| Guard: `$'fix: don\'t crash'` ended at the escaped apostrophe and the next one hid the rest of the line | `$'...'` is read with its backslash escapes |
| Checks: a `running` record counted as still running whenever its pid was in use, so after a reboot or a killed runner both a new run and `--wait` could return exit code 3 for ever | The runner holds a lock on `checks/wave-<n>-runner.lock` from before the record is written until it ends; "alive" is read from that lock, not from the pid. A stale record is marked `interrupted` (exit code 5, or a new wave on a new run), and the process that now has the pid is never signalled |
| Checks: `--wait` on a record with no `build`, `test` or `lint` entry ended in a traceback and exit code 1, which the orchestrator reads as a failed check | Such a record is malformed: exit code 4 with a message naming the entry, for a new run and for `--wait`, `status.json` untouched. A failed check with no log is reported without a traceback |

To know:

- Each wave now leaves an empty `wave-<n>-runner.lock` next to its logs.
- A `running` record written by the code before this fix has no lock file, so it is read as interrupted. Only this branch ever wrote such records.
- A substitution that never closes, or one nested hundreds deep, is read as before the fix.
- The smoke test was not run again: `commands/flok.md` is unchanged, and the exit codes it tells the orchestrator to act on mean what they did.

Still not verified live: the exit-code-3 and `--wait` path, the interrupted path and the stale-record path. All are unit-tested only.

### Decisions taken in planning

| Question | Decision |
| --- | --- |
| The hook fires in every session with flok enabled | On only while a flok task is active: `.context/active-task.txt` names a task whose stage is not `shipped` |
| Writes outside the repo include `~/.claude/` and the scratchpad | Scratchpad (`scratchpad_dir` in the hook input) allowed for writes and `rm -rf`. `~/.claude/` not allowed, so plan and memory writes are blocked during a task |
| No hook event fires at a flok approval stop | The orchestrator calls `hooks/events.py` from §3 of the command |

### Differences from the spec

- **`contracts/` was already in the repo** (v1.0.0), so nothing was copied. It was not compared with the handoff source.
- **Files the spec's table does not list:** `scripts/detect_profile.py` and `scripts/run_checks.py` (detection and check running as code, so that tests can cover them and the orchestrator makes one plain Bash call), `.github/workflows/tests.yml`, and one paragraph in `agents/flok-coder.md`.
- **`tests/fixtures/tiny-node/package.json` gained a `build` script** (`node --check src/index.js`). Without it the fixture had nothing a build check could fail on.
- **No version bump.** F1's `test_plugin_version` pins `0.2.0-alpha.1` and the spec asks for none. An installed copy will not pick up F2 by version.
- **Four stacks have command profiles.** For Go, Rust, .NET and anything else, `/flok-init` asks for the commands. A check with no command is recorded as `skipped` and reported as not verified.
- **Checks stop at the first failure** in a wave; later checks are `not_run`.
- **Followed F2.md where the master plan differs:** `lint` (not `analyze`), checks after coder waves only, no secret scan and no locked-file rule in the hook.
- **The guard catches a little more than the plan said:** `bash -c "..."`, `git -C <dir>`, and a `cd` earlier in the same command line are followed. A recursive `rm` whose path holds a shell variable is blocked, because the guard cannot tell where it points.

### Findings for the PR description (hooks docs, checked 19 Dec 2026)

Sources: code.claude.com/docs/en/hooks and code.claude.com/docs/en/plugins-reference.

- **PreToolUse input (stdin, JSON):** `session_id`, `transcript_path`, `cwd`, `scratchpad_dir`, `permission_mode`, `hook_event_name`, `tool_name`, `tool_input`, `tool_use_id`; `agent_id` and `agent_type` when the call is made inside a subagent. `tool_input` is `command` (plus `description`, `timeout`, `run_in_background`) for Bash and `file_path` for Write and Edit.
- **Blocking:** exit code 2 blocks the call and stderr is the reason shown to Claude. The JSON form is `hookSpecificOutput.permissionDecision: "deny"` with `permissionDecisionReason`; top-level `decision`/`reason` is deprecated for this event. `guard.py` uses exit code 2.
- **Other exit codes do not block.** Exit 1 is a non-blocking hook error, so a crash in `guard.py` fails open, with a visible notice. The docs describe `"onFailure": "block"` (2.1.295 and later) to fail closed; not used.
- **Plugin hooks:** `hooks/hooks.json` is found without a `plugin.json` entry, `${CLAUDE_PLUGIN_ROOT}` works in the command, the matcher `Bash|Write|Edit` is an exact list, and plugin hooks also run inside subagents. Seen in the smoke run: the refusal was labelled "This hook comes from the flok@inline plugin".
- **No event for "waiting on the developer".** `Notification` and `Stop` are the closest, and neither knows about flok's approval stops.

### Not done, and limits

- **Not merged.** That is yours.
- **The 3.9 job is pinned to `ubuntu-24.04`.** When GitHub retires that image the job needs another home, or 3.9 is dropped.
- **Gate events are untested in a live run.** `tests/test_events.py` covers the script; the smoke test starts after both approvals, so no session has yet called `events.py`. It also depends on the orchestrator making the call.
- **`/flok-init`'s confirm-or-edit step is untested live.** The smoke test writes `.flok/profile.json` from `detect_profile.py` directly.
- **The default commands for flutter, nestjs and python were not run** against real projects (`flutter build bundle`, `ruff`, `pytest`). Only the node profile ran, on `tiny-node`.
- **The guard is not a sandbox.** Shell variables (except in `rm` paths), `eval`, scripts, a command substitution inside double quotes and where a redirection writes (`> ../file`) are not followed. An agent can end the task to turn the guard off. See "Review fixes" below for what changed here.
- **`git reset --hard` with uncommitted changes but no unpushed commits is allowed**, as the spec words it.
- **Plain Node projects with no `build` script** have the build check recorded as `skipped` (since the review fixes); a syntax error then shows up in `test`.
- **Mission Control will see `gate.opened` events with no gate file.** flok writes events only; `contracts/README.md` reserves `gates/` for `agentkit.run`.
- F1's review follow-ups (findings 8, 10, 12, 13) are still open.

## F1: orchestration moved into the `/flok` command

Status: **COMPLETED** and merged into `main` (PR #1, 805dd5f). Branch `flok-f1`, 19 Dec 2026. Spec: `docs/milestones/F1.md`.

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
