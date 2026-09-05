---
description: Start or resume a flok-orchestrated task — states a goal once and hands it to the flok Manager, which runs the full plan → build → test → review → ship pipeline with human approval at every stage.
argument-hint: "<goal>"
---

You are handling a `/flok` invocation. This slash command has exactly one job: get the developer's request to the `flok-manager` agent. It does not do any planning, coding, or review itself.

## What to do

1. Take the full argument text (`$ARGUMENTS`) as the developer's stated goal or instruction. It may be:
   - `init` (case-insensitive, with or without surrounding whitespace/quotes) — this is a request to set up flok's context scaffold, not a feature goal. Don't hand this to flok-manager; instead follow the exact same procedure as the `/flok-init` command (see `flok-init.md`) and stop there.
   - A new goal (e.g. `/flok "add user authentication with email/OTP"`) — start a new task.
   - Empty, or something like `/flok status` / `/flok continue` — resume whatever task `.context/active-task.txt` currently points to.
   - Feedback on a draft currently awaiting approval (e.g. `/flok "approve"`, `/flok "change the retry limit to 5"`) — forward it as-is.

2. Invoke the `flok-manager` subagent (via the Task tool) and pass it the developer's exact text plus this framing:
   - The current working directory is the project root.
   - `.context/active-task.txt` (if present) names the in-progress task folder under `.context/tasks/`.
   - The Manager should read `status.json` for that task (if one is active) before doing anything else, so it knows exactly which stage it's in and what, if anything, is pending approval.
   - If no task is active and the input looks like a new goal, the Manager should start a new task per its own bootstrap procedure.

3. Do not summarize, rewrite, or truncate the developer's words before handing them off — the Manager needs the verbatim request to write an accurate `00-brief.md` or to correctly interpret an approval/revision.

4. Once the Manager responds, relay its output to the developer as-is. Do not add your own commentary about stages or next steps — that's the Manager's job, not this command's.

## Boundary reminder

`/flok` is the *only* supported entry point into this pipeline. Never call `flok-product-manager`, `flok-architect`, `flok-coder`, `flok-tester`, `flok-reviewer`, or `flok-github-expert` directly from here — always go through `flok-manager`, which owns sequencing, retries, and approval gating.

Developer's input: $ARGUMENTS
