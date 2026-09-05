# flok — Full-Lifecycle Orchestration Kit

A Claude Code plugin that runs a fixed pipeline of specialist agents — **Product Manager → Architect → Coder → Tester → Reviewer → GitHub Expert** — behind a single **Manager** agent, so you can state a goal once and get a plan → build → test → review → ship lifecycle with a human-reviewed, explicitly-approved artifact at every stage.

flok is framework-agnostic: the orchestration core has no language/stack awareness, and the Coder loads a stack-specific "profile" based on files it finds in your project (`pubspec.yaml`, `package.json`, `go.mod`, etc.).

See [`docs/PRD.md`](docs/PRD.md) for the full product requirements this plugin implements.

## Install

flok is a standard Claude Code plugin. Add it from a marketplace or a local/git checkout, then enable it in your project, following Claude Code's plugin install flow. Once enabled, it contributes:

- `/flok` and `/flok-init` slash commands.
- Seven agent definitions (`flok-manager` and the six specialists it drives).
- `templates/` (context-file skeletons) and `profiles/` (stack cheat sheets) that the agents read from at runtime via `${CLAUDE_PLUGIN_ROOT}`.

## Use

Optionally, initialize flok explicitly first:

```
/flok-init
```

This creates `.context/` (and `.context/README.md` explaining what it's for) and reports the stack it detected — safe to run anytime, never touches an existing task. It's optional: `/flok` bootstraps the same scaffold itself the first time you give it a goal, so `/flok-init` is really just a way to check readiness up front. `/flok init` works too — it's an alias for the same thing.

```
/flok "add user authentication with email/OTP"
```

That's the only command you need day-to-day. Everything else — clarifying questions, the PRD draft, the architecture draft, implementation, tests, review, and the PR — happens through the Manager, which will stop and ask for your explicit approval before advancing past any stage.

To check on or resume an in-progress task in a later session, just run `/flok` again (with no goal, or with `continue`/`status`) — the Manager reads `.context/active-task.txt` and `status.json` to pick up exactly where it left off.

**Only talk to `/flok` / `flok-manager`.** The six specialist agents (`flok-product-manager`, `flok-architect`, `flok-coder`, `flok-tester`, `flok-reviewer`, `flok-github-expert`) are meant to be invoked exclusively by the Manager. Their `description` fields say so explicitly, which steers Claude Code's own agent routing — but this is a convention, not a hard technical block, in v0.1 (see [Non-goals](docs/PRD.md#4-non-goals-v01)).

## How it works

### The pipeline

```
You → MANAGER (single entry point)
        │
        ├─→ PRODUCT MANAGER   research + PRD
        ├─→ ARCHITECT          tech design + task breakdown
        ├─→ CODER               implementation, task-by-task
        ├─→ TESTER              tests against PRD acceptance criteria
        ├─→ REVIEWER            code review, requests changes or approves
        └─→ GITHUB EXPERT       branch, commit, PR, description, labels
```

The Manager owns a state machine (`status.json.stage`) and only ever moves forward on either an explicit developer approval (for PRD/architecture drafts) or a green verdict from Tester/Reviewer. Failed tests or requested changes loop back to the Coder, up to a retry limit (default 3), after which the Manager stops and asks you how to proceed instead of looping forever.

### On-disk context

Every task gets its own folder, so state survives across sessions:

```
.context/
  tasks/
    2026-09-05-user-auth/
      00-brief.md          # original ask + Manager's clarifying questions
      01-prd.md              # Product Manager output (locked after approval)
      02-architecture.md     # Architect output (locked after approval)
      03-tasks.md             # task breakdown + per-item status
      04-review-log.md        # reviewer/tester feedback, append-only
      status.json              # machine-readable state
  active-task.txt               # pointer to the current task folder
```

Each stage's output is first written as a `.draft.md` file, shown to you in full, and only locked (renamed, or `approved: true` in frontmatter) on your explicit approval. Editing a draft file by hand is never treated as approval — it's treated as a revision, and the Manager re-surfaces the updated draft for you to approve again.

### Stack-aware Coder

The Coder detects your project's stack from marker files and loads a matching cheat sheet from `profiles/` (Flutter, Node, Go, Python, .NET, Rust, or a generic fallback that infers conventions from the repo itself). Add a new `profiles/<stack>.md` to extend flok to another ecosystem — no changes to the orchestration core needed.

## Repository layout

```
.claude-plugin/plugin.json      # plugin manifest
.claude-plugin/marketplace.json # marketplace catalog (lets /plugin marketplace add work)
commands/flok.md                 # the /flok slash command
commands/flok-init.md            # the /flok-init slash command
agents/                           # the 7 agent definitions
templates/                     # context-file skeletons the Manager copies per task
profiles/                      # stack-specific cheat sheets the Coder loads
docs/PRD.md                    # full product requirements
```

## Status

v0.1 — see [Non-goals](docs/PRD.md#4-non-goals-v01) for what's deliberately out of scope for this release (hard enforcement of the Manager-only boundary, multi-repo orchestration, and auto-merge are all explicitly deferred).
