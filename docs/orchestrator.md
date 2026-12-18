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
