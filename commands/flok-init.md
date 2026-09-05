---
description: Initialize flok in this project — creates the .context/ folder structure, detects the project's stack, and reports readiness. Safe to run anytime; never overwrites existing tasks.
---

You are handling a `/flok-init` invocation. This command sets up (or reports on) flok's on-disk context system in the current project. It does not start a task, ask for a goal, or invoke any flok-* agent — it only prepares the ground so `/flok "<goal>"` has somewhere to write to. Do this yourself directly; there's no need to delegate to flok-manager for plain filesystem setup.

## What to do

1. **Check current state first — never clobber existing work.**
   - Look for `.context/` in the project root.
   - If it already exists: do not recreate or reset anything. Instead, report what's there — read `.context/active-task.txt` if present (name the active task), and list the folders under `.context/tasks/` with each one's `status.json` `stage` field (a one-line status per task). Then stop; skip straight to step 4.
   - If it does not exist: proceed to step 2.

2. **Create the scaffold** (first-time setup only):
   - `.context/tasks/` — empty directory; task folders are created lazily by flok-manager when a goal is stated, not by this command.
   - `.context/README.md` — a short note (a few lines) explaining that this folder holds flok's per-task planning/build/review artifacts, that it's meant to be reviewed and committed like any other project documentation (it's the human-reviewable record the pipeline produces — don't gitignore it), and pointing to the plugin's own docs for the full format.
   - Do **not** create `.context/active-task.txt` yet — that file only exists once a real task has started; its absence is how flok-manager knows there's nothing active.

3. **Detect the project's stack** by checking for marker files in the project root (`pubspec.yaml` → Flutter, `package.json` → Node, `go.mod` → Go, `requirements.txt`/`pyproject.toml`/`Pipfile` → Python, `*.csproj`/`*.sln` → .NET, `Cargo.toml` → Rust). Report what you found (or "no recognized stack marker — flok-coder will fall back to inferring conventions directly from the codebase" if none matched). This is purely informational here — it confirms to the developer which profile the Coder will use later; it doesn't write anything itself.

4. **Report back concisely:**
   - Whether this was a fresh init or `.context/` already existed (and if so, the current task summary from step 1).
   - The detected stack.
   - A one-line nudge: run `/flok "<your goal>"` to start the first task.

## What not to do

- Don't ask the developer for a goal — that's `/flok`'s job, not this command's.
- Don't invoke flok-manager or any specialist agent.
- Don't touch anything under an existing task folder.
- Don't add `.context/` to `.gitignore` — per the PRD, this folder is the project's persistent, human-reviewable record of *why* implementation decisions were made, and is meant to be committed like any other documentation, not treated as local scratch state.
