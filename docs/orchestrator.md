# Why the orchestrator is the `/flok` command

Since v0.2.0-alpha.1 (milestone F1) the flok orchestrator is the `/flok` slash command, running in the main Claude Code session. The procedure is in `commands/flok.md`. In v0.1 it was a subagent, `agents/flok-manager.md`, which has been removed. This note records why, and what was checked.

## What was wrong in v0.1

`/flok` handed every request to the `flok-manager` subagent, and the manager was told to start the six specialists through the Task tool. In practice the pipeline either stopped at the first hand-off or the manager did every stage itself in one context. Either way the specialists did not run with a context of their own, which is the point of having them.

Two more reasons the orchestrator belongs in the main session:

- The orchestrator's main job is the approval conversation with the developer. A subagent returns one result to its caller and cannot stop and wait for the developer.
- One level of dispatch is easy to see in a transcript and easy to test. `tests/smoke.sh` looks for exactly one thing: a subagent call for `flok-product-manager` made by the main session.

## What the Claude Code docs say (checked 19 Dec 2026, Claude Code 2.1.353)

- **Tool name.** The subagent tool is `Agent`. "In version 2.1.63, the Task tool was renamed to Agent. Existing `Task(...)` references in settings and agent definitions still work as aliases." (code.claude.com/docs/en/sub-agents). Seen on this machine: an interactive session offers the tool as `Agent`; a headless `claude -p` run lists it as `Task`. The command says "the Agent tool (older versions call it Task)" and the smoke test accepts both.
- **Nesting.** The milestone spec says subagents cannot start other subagents. That was true when v0.1 was written. The current docs say a subagent that lists `Agent` in its `tools` can spawn subagents of its own "while the depth limit allows it". flok does not rely on this: no flok agent lists `Agent` or `Task`, so a specialist cannot dispatch anything, and `tests/test_static.py` fails if one ever does.
- **Agent names.** Plugin agents are namespaced by plugin name, so the specialists are dispatched as `flok:flok-product-manager` and so on. The command writes them in that form.
- **Templates.** `${CLAUDE_PLUGIN_ROOT}` is substituted in plugin command bodies, so the orchestrator reads templates from `${CLAUDE_PLUGIN_ROOT}/templates/`.
- **Loading a working copy.** `claude --plugin-dir <repo>` replaces a same-named installed marketplace plugin for that session. Confirmed here with flok 0.1.1 installed: the init event of the run reported the working tree as the plugin path.

## What moved where

| v0.1 (`agents/flok-manager.md`) | v0.2 (`commands/flok.md`) |
| --- | --- |
| §0 orientation | §0, plus `status`/`continue` handling and resuming an interrupted stage |
| §1 bootstrap | §1 |
| §2 stage state machine | §2, same stages and transitions |
| §3 draft → approved lifecycle | §3, same rules and hash check |
| §4 retry loops | §4, same limit of 3 |
| §5 delegating via the Task tool | §5, dispatching with the Agent tool as `flok:flok-<name>` |
| §6 tone | §6 |

## Parallel coders (F3)

Checked 20 Dec 2026 with Claude Code 2.1.353, in the docs and by experiment.

| Question | Answer | Basis |
| --- | --- | --- |
| Do several Agent calls in one message run at the same time? | Yes, in the background and in the foreground (`run_in_background: false`, headless `claude -p`) | Experiment: two `flok:flok-coder` agents started 2.3 s apart and ran together for about 12 s |
| Does the session wait for them? | In the foreground, yes. In the background the call returns at once and the report arrives later, so §8 tells the orchestrator to count the reports. Background is the default when nothing is set | Experiment; docs, sub-agents page |
| Does a subagent's `cd` last? | No. The next Bash call starts in the project folder again | Experiment |
| What `cwd` does a hook see for a coder in a worktree? | The project folder, on every call, with `CLAUDE_PROJECT_DIR` the same. The hook runs before the command's own `cd` | Experiment; the docs are silent |
| Does the hook input name the subagent? | Yes: `agent_id` and `agent_type`, `flok:flok-coder` for ours. The main session's calls have neither. It names the kind of agent, not its task, so the hook cannot check ownership | Experiment and docs |
| What is refused without asking in a headless run? | `cd <folder> && git ...`. `cd <folder> && flutter ...` is allowed when `flutter` is. Coders use `git -C` | Experiment |

**Why not `isolation: worktree`?** Claude Code can give a subagent a worktree itself, but it starts from the default branch or `HEAD`. It would miss the developer's uncommitted work and, because flok does not commit before the ship stage, the result of the previous wave.

**Why inside the repo?** The guard blocks writes outside it. The folder hides itself with a `.gitignore` that holds `*`, so neither the project's `.gitignore` nor `.git/info/exclude` is touched.

**Where a wave's state lives.** In `.flok/worktrees/<task>/wave.json`, written only by `scripts/worktrees.py`. `status.json` has no new key: two writers would overwrite each other, and task folders made by F2 keep working.

## Fix mode, the security pass and Jira (F4)

What was checked in the Claude Code docs and against Claude Code 2.1.353 for F4:

- **MCP tools reach PreToolUse hooks** with `tool_name` `mcp__<server>__<tool>`. The matcher is a regular expression over the tool name, so `Bash|Write|Edit|mcp__.*` covers every MCP tool. The guard then decides by name: tools of a server or with a name holding `jira` or `atlassian` pass only if they read.
- **`agent_type` is in the hook input of a subagent's calls** and is missing in the main session's. That is how the guard lets only the orchestrator run flok's own `scripts/repro.py` in a fix task (its run is the one that counts as the reproduction) and refuses it to the Tester and the Coder. The guard looks at what runs: the script's resolved path, `-m repro`, or inline code naming `repro`. A specialist may still read and test `repro.py`, and in a feature task nothing about it is refused.
- **`--mcp-config` with `--strict-mcp-config`** gives a `claude -p` run exactly the servers named, none of the user's. The F4 smoke uses that to connect a stand-in Jira server and, in its last part, none at all.

**Why the reproduction is the orchestrator's own run.** A Tester that says "it fails" may have seen a compile error, or a failure of a fixture, or another test. `scripts/repro.py` runs the one file with the runner's machine-readable report and reads which test failed and why; anything other than an assertion failure of the named test (or an error the Tester named) is not a reproduction, and flok stops for the developer.

**Where its state lives.** `repro.json` in the task folder, written only by `scripts/repro.py`, as `wave.json` is by `worktrees.py`. No new key in `status.json`; the mode is told by the intake file (`00-bug.md` or `00-review.md`) and the stage names.

**Why neither reviewer writes the log.** The Reviewer and the security agent run at the same time, and two writers of one file at once lose a round. Neither reviewer writes the log: the Reviewer has no Write or Edit tool and the security agent has only Read, Glob and Grep, so each returns its round as a block, and the orchestrator checks each block's one heading and appends both, word for word, once both have finished. Under agentkit's guard this is the only way, since the Reviewer's shell may not write files. `review_gate.py` then reads both rounds and the scan, so the gate does not rest on either agent's verdict.

### The lock, after the review of PR #5

The first version of the lock rested on files a specialist could rewrite. Now:

- **The repro command is part of the lock.** `begin` notes it, `run` refuses a profile whose command changed since (exit 4), and `run` and `verify` both run the noted command. `verify` refuses (exit 3) a profile whose command is no longer the locked one, so a Coder cannot swap in a command that writes a passing report.
- **The test's content is anchored in git.** On a reproduction, `run` makes a snapshot commit under `refs/flok/repro/<task>-<hash>/base` whose tree holds the code and the test, and whose message holds the record (test, name, `--expect`, sha256, command). `verify` checks the test against the blob in that tree and `repro.json` against that record, not against `repro.json` alone.
- **The orchestrator keeps its own copy.** `run` prints an `anchor`, a sha256 over all of `repro.json` (the record, `base_tree`, the runs and the time). `verify` recomputes it and compares it with the one stored in `repro.json` and the one given, and checks `base_tree` against the snapshot ref's tree. The orchestrator writes it into the `reproduced` history note of `status.json`, which a specialist cannot write in a fix task, and passes it to `verify --anchor`. Without git this is the only anchor outside `repro.json`.
- **Twice, and with `--expect`.** `run` runs the test twice and locks only if both runs fail on the named test with the `--expect` text in the failure; `verify` requires two passes. A test that disagrees with itself is reported as `flaky`.
- **The guard folds letter case** when it compares paths with the locked ones, and in a fix task it keeps specialists away from `status.json`, `repro.json`, `repro/`, `.flok/`, `.context/active-task.txt`, `.context/config.json` and `refs/flok/`: Write and Edit, shell writes it can read (redirects, `tee`, `cp`, `mv`, `sed -i`, `git checkout`, ...), and inline interpreter code (`python3 -c`, `node -e`, a heredoc fed to an interpreter) that names any of them or the locked test.

### What a determined agent with a shell can still do

The guard reads the words of a command. It does not see what a program does once it runs. A specialist that writes a script to a file under a harmless name and then runs it (`python3 tool.py`) can change any file the user can. Here is what that buys it, and what catches it:

| What it changes | Caught by |
| --- | --- |
| The locked test | `verify`: the test is not the blob in the snapshot commit (exit 3) |
| `repro.json` (a new sha, command or name) | `verify`: it differs from the snapshot commit's record (exit 3) |
| The repro command in `.flok/profile.json` | `run` (exit 4) or `verify` (exit 3): not the noted command |
| The snapshot commit and ref too, rebuilt with `git hash-object`, `commit-tree` and `update-ref` from inside the script, plus `repro.json` | `verify --anchor`: the record no longer gives the anchor the orchestrator noted (exit 3) |
| All of the above **and** the anchor in `status.json`'s history note, before a session resumes | **Nothing in the scripts.** In the same session the orchestrator still has the anchor `run` printed in its own context, and §9 tells it to use that one. After a resume it reads the forged note. |
| `status.json`'s stage set to `shipped` or `reviewed` | The guard is then off for the rest of the task. `verify` and `review_gate.py` still run, and the orchestrator sees a stage it did not write. Nothing refuses it by itself. |
| Files git ignores (`node_modules/`, build output, caches), for example a patched test runner or dependency | **Nothing.** Snapshots, the "changed other files" check, the fix size and `runner_config` see only what git does not ignore. A failing reproduction or a passing fix can be faked this way. |
| Test-runner configuration git tracks (jest, vitest or pytest config, `package.json`, `conftest.py`, setup, `__mocks__` and `.env.test` files, and any file a test script of `package.json`, or a setup, config, transform, environment, reporter or resolver key of a jest, vitest or vite config, names; not the files of `start`, `dev`, `build`, `lint` or coverage) | `verify` exits 5 and §9 stops for the developer. It passes only with `--accept-runner-config "<reason>"`, written into the log: a real fix sometimes needs one. A file named some other way (built from a variable, or loaded by code) is not seen. The config scan knows strings, comments, regex literals and brackets but not all of JavaScript; when it is in doubt it also reads the file the plainer way, which can stop a fix that changed nothing there (exit 5) but does not miss a key. |
| A fix that special-cases the test's input | The Reviewer and the developer. No script can tell. |
| Secrets or emails written into `.context/tasks/` | Not caught. The guard checks only Write, Edit, redirects and `tee`, and only text that its patterns match. |

The guard also compares paths with letter case folded but not Unicode forms: on macOS's disk, a name written in another Unicode normal form reaches the same file and is not seen (the hash and snapshot checks still are).

### What the guard does not stop

The guard is a check on the words of a tool call, not a sandbox. After the third review of PR #5 it no longer tries to read intent out of shell text. It refuses what can be named plainly, and it leaves the rest to `verify`, `review_gate.py` and the developer. What it refuses:

- writes to the locked test and `repro.json`, by file tool or by a shell write it can read;
- in a fix task, a specialist's writes to `status.json`, `repro/`, `.flok/`, `.context/active-task.txt`, `.context/config.json` and `refs/flok/`;
- running flok's own `repro.py` from a specialist in a fix task;
- moving or removing `.context/` or `.flok/` as a whole (`rm`, `rmdir`, `mv` of the folder or a folder above it), and `git clean` without `-n`, from anyone.

What it does not stop, and does not try to:

- **Code it cannot read as words.** A script written to a file and then run. Code piped into an interpreter (`echo … | python3`, `cat x | node`). Code built at run time (`eval`, `base64 -d | sh`, `exec(open(…).read())`). A path assembled from variables or pieces. Inline `-c` or `-e` code that names nothing the guard looks for. Another language's interpreter it does not list.
- **Moving or deleting by other means.** A program that renames `.context/` (`os.rename`, `shutil.rmtree`), `find … -delete`, `xargs rm`, `rsync --delete`, or a symlink swapped in for a folder.
- **The stage.** A specialist that gets past the guard by one of the above can set `status.json`'s stage to `shipped` or `reviewed`. The guard is then off for that task.
- **Review mode.** `review_gate.py` compares the scanned tree, `HEAD` and `.flok/` with the project at gate time. Files git ignores (other than `.flok/`), and git hooks (`.git/hooks/`, `core.hooksPath`) and other git config, are in none of those. A hook installed during a review runs later with the developer's rights.

What catches the first three is `verify` (the test against its snapshot blob, `repro.json` against its anchor and the snapshot's record, two runs with the locked command, exit 5 for runner configuration), `review_gate.py`, and the developer's look at the diff before ship. The real answer is the operating system: Claude Code's sandbox, with writes outside the working tree, to `.context/`, `.flok/` and `.git/`, and to the network denied to specialists. That is a later milestone. Until then, a determined agent with a shell can do what the table in the section above lists.
