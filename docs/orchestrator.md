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
- **`agent_type` is in the hook input of a subagent's calls** and is missing in the main session's. That is how the guard lets only the orchestrator run `repro.py` (its run is the one that counts as the reproduction) and refuses it to the Tester and the Coder.
- **`--mcp-config` with `--strict-mcp-config`** gives a `claude -p` run exactly the servers named, none of the user's. The F4 smoke uses that to connect a stand-in Jira server and, in its last part, none at all.

**Why the reproduction is the orchestrator's own run.** A Tester that says "it fails" may have seen a compile error, or a failure of a fixture, or another test. `scripts/repro.py` runs the one file with the runner's machine-readable report and reads which test failed and why; anything other than an assertion failure of the named test (or an error the Tester named) is not a reproduction, and flok stops for the developer.

**Where its state lives.** `repro.json` in the task folder, written only by `scripts/repro.py`, as `wave.json` is by `worktrees.py`. No new key in `status.json`; the mode is told by the intake file (`00-bug.md` or `00-review.md`) and the stage names.

**Why the security agent does not write the log.** It runs at the same time as the Reviewer, which appends to `04-review-log.md`. Two writers of one file at once lose a round. The security agent has only Read, Glob and Grep and returns its round; the orchestrator appends it once both have finished. `review_gate.py` then reads both rounds and the scan, so the gate does not rest on either agent's verdict.
