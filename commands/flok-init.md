---
description: Initialize flok in this project — creates the .context/ folder structure, detects the project's stack, writes the build/test/lint commands to .flok/profile.json once you confirm them, and reports readiness. Safe to run anytime; never overwrites existing tasks.
---

You are handling a `/flok-init` invocation. This command sets up (or reports on) flok's on-disk context system in the current project. It does not start a task, ask for a goal, or invoke any flok-* agent — it only prepares the ground so `/flok "<goal>"` has somewhere to write to. Do this yourself directly; there's nothing here to dispatch to a specialist.

## What to do

1. **Check current state first — never clobber existing work.**
   - Look for `.context/` in the project root.
   - If it already exists: do not recreate or reset anything. Instead, report what's there — read `.context/active-task.txt` if present (name the active task), and list the folders under `.context/tasks/` with each one's `status.json` `stage` field (a one-line status per task). Then skip step 2 and go to step 3.
   - If it does not exist: proceed to step 2.

2. **Create the scaffold** (first-time setup only):
   - `.context/tasks/` — empty directory; task folders are created lazily by the `/flok` command when a goal is stated, not by this command.
   - `.context/README.md` — a short note (a few lines) explaining that this folder holds flok's per-task planning/build/review artifacts, that it's meant to be reviewed and committed like any other project documentation (it's the human-reviewable record the pipeline produces — don't gitignore it), and pointing to the plugin's own docs for the full format.
   - Do **not** create `.context/active-task.txt` yet — that file only exists once a real task has started; its absence is how the `/flok` command knows there's nothing active.

3. **Detect the stack and settle the commands.** The orchestrator runs the project's real build, test and lint commands after every coder wave, and it reads them from `.flok/profile.json`.
   - If `.flok/profile.json` already exists: read it, show the stack and the five commands, and change nothing unless the developer asks for an edit.
   - Otherwise run `python3 "${CLAUDE_PLUGIN_ROOT}/scripts/detect_profile.py" .` through Bash, as one plain command. It checks the marker files (`pubspec.yaml` → flutter; `package.json` with `@nestjs/core` → nestjs; `package.json` → node; `pyproject.toml`, `requirements.txt` or `Pipfile` → python) and prints the matching profile as JSON: `stack`, `commands` (`install`, `build`, `test`, `lint`, `format`, each with `run` and a `timeout` in seconds) and `also_matched`.
   - Show the developer the detected stack and the five commands with their timeouts, and ask them to confirm or edit. Wait for the answer. If `also_matched` is not empty, say which other stacks matched. If the stack is `generic` (no JSON profile matches, as for Go, Rust or .NET today), every command is empty: ask the developer for the commands. A command left empty is recorded as `skipped` by the checks, never as passed, so say that too.
   - Write the confirmed result to `.flok/profile.json` with the Write tool, keeping the `stack` and `commands` keys as printed. This file is project configuration: it is meant to be committed.

4. **Report back concisely:**
   - Whether this was a fresh init or `.context/` already existed (and if so, the current task summary from step 1).
   - The stack and the commands now in `.flok/profile.json`.
   - A one-line nudge: run `/flok "<your goal>"` to start the first task.

## What not to do

- Don't ask the developer for a goal — that's `/flok`'s job, not this command's.
- Don't dispatch any specialist agent.
- Don't touch anything under an existing task folder.
- Don't run the build, test or lint commands here, and don't write `.flok/profile.json` before the developer has confirmed the commands.
- Don't add `.context/` to `.gitignore` — per the PRD, this folder is the project's persistent, human-reviewable record of *why* implementation decisions were made, and is meant to be committed like any other documentation, not treated as local scratch state.
