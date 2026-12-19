# flok — Full-Lifecycle Orchestration Kit

Product Requirements Document (v0.1)

## 1. Summary

flok is a Claude Code plugin that orchestrates a fixed pipeline of specialist AI agents — Product Manager, Architect, Coder, Tester, Reviewer, and GitHub Expert — behind a single Manager agent, so a developer can state a goal once ("add user authentication with email/OTP") and have the full plan → build → test → review → ship lifecycle carried out with minimal re-prompting.

flok is framework-agnostic. It is not tied to Flutter or any single stack; agents load stack-aware context (via detected project files) rather than being hardcoded to one language.

## 2. Problem

Today, using AI coding assistants for non-trivial features means the developer is manually acting as project manager: repeatedly re-explaining context, re-stating requirements, manually sequencing "now write tests," "now review this," "now open a PR." There's no persistent, reviewable record of why a given implementation decision was made, and no single place that holds the full arc of a task from idea to merged PR.

## 3. Goals

* Single entry point: developer states an outcome once; the system handles decomposition, sequencing, and delegation.
* No direct invocation of specialist agents (Product Manager, Architect, Coder, Tester, Reviewer, GitHub Expert) — only the Manager is meant to be addressed directly, enforced via strong convention (agent descriptions + docs), not a hard technical block.
* Full transparency and human control: every stage produces a human-reviewable artifact that requires explicit approval before the pipeline advances.
* Persistent, on-disk context per task, so state survives across sessions and isn't lost when a chat ends.
* Framework-agnostic core, with pluggable stack-aware context for the Coder agent.

## 4. Non-goals (v0.1)

* Hard/enforced technical blocking of direct subagent invocation (hook-based enforcement) — deferred; convention-based steering only for now.
* Multi-repo or monorepo-wide orchestration — single project scope only.
* Automatic merging to main without human approval.
* Support for non-Claude-Code environments (this is a Claude Code plugin).

## 5. Agent Pipeline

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

### 5.1 Manager

* Sole entry point for the developer.
* Owns the state machine: reads `status.json`, decides which specialist to invoke next, handles retry loops (Coder↔Tester, Coder↔Reviewer).
* Surfaces every draft artifact to the developer for review; never advances a stage without explicit approval.

### 5.2 Product Manager

* Clarifies intent, does market/feature research (web search) where useful.
* Produces `01-prd.draft.md`: goals, user stories, acceptance criteria, non-goals, edge cases.

### 5.3 Architect

* Reads the approved PRD + existing codebase.
* Produces `02-architecture.draft.md`: data model, API contracts, file/module plan, tradeoffs, and a task breakdown.

### 5.4 Coder

* Implements tasks one at a time (or in parallel across independent modules) against the approved architecture doc.
* Loads a stack-aware "profile" based on detected project files (`pubspec.yaml` → Flutter, `package.json` → Node, `go.mod` → Go, etc.).

### 5.5 Tester

* Writes/runs tests against the PRD's acceptance criteria.
* Reports pass/fail + coverage back to Manager.

### 5.6 Reviewer

* Reviews code for security, style, and architecture adherence.
* Approves, or requests changes (loops back to Coder via Manager).

### 5.7 GitHub Expert

* Handles branch creation, commits, PR description, labels, merge strategy.
* Only invoked once Tester and Reviewer stages are both green.

### 5.8 Amendment (v0.2, milestone F1): the Manager is now the `/flok` command

In v0.1 the Manager (5.1) was a subagent, `flok-manager`, that `/flok` handed every request to, and it was told to start the six specialists itself. That did not work in practice: the pipeline either stopped at the first hand-off or the Manager did every stage itself in one context, so the specialists never ran with a context of their own. A Manager inside a subagent also cannot hold the approval conversation with the developer, and at the time subagents could not start other subagents at all.

From v0.2 the orchestrator is the `/flok` command, running in the main session. It does everything 5.1 describes (single entry point, state machine, approval gating, retry loops) and dispatches each specialist as a subagent. Specialists never dispatch anything: no agent file lists the Agent (Task) tool, and `tests/test_static.py` checks that.

What did not change: the pipeline order, `status.json` and its stage names, the draft → approved lifecycle, the content-hash check and the retry limit.

Where later sections of this document say "Manager" or point at `flok-manager.md` §3 or §4 (sections 6, 7, 8 and 10), read "the `/flok` orchestrator" and `commands/flok.md` §3 and §4. Background and the Claude Code findings behind this are in `docs/orchestrator.md`.

## 6. Context & State System

### 6.1 Folder structure

```
.context/
  tasks/
    2026-09-05-user-auth/
      00-brief.md          # original ask + Manager's clarifying questions
      01-prd.md             # Product Manager output (locked after approval)
      02-architecture.md    # Architect output (locked after approval)
      03-tasks.md            # task breakdown + per-item status
      04-review-log.md       # reviewer feedback, append-only
      status.json             # machine-readable state, fast-path for Manager
  active-task.txt              # pointer to current task folder
```

### 6.2 Draft → approved lifecycle

* Every stage output is first written as `NN-name.draft.md`.
* Manager surfaces the draft to the developer and asks for changes or approval — behaving like a file edited in manual mode, then confirmed.
* Approval must be explicit ("approve"). A manual edit to the draft file is never treated as implicit approval — it is treated as a revision, and Manager re-surfaces the updated draft for another explicit approval.
* On explicit approval, the draft is locked (renamed/copied to `NN-name.md`, or marked `approved: true` in frontmatter), which is what unlocks the next stage.
* Revisions to an already-locked file re-open it as a new draft round; Manager summarizes what changed rather than just saying "updated."

### 6.3 status.json

Fast-path machine-readable state so Manager doesn't need to parse markdown on every turn:

```json
{
  "task": "user-auth",
  "stage": "architecture_approved",
  "pending_approval": null,
  "coder_progress": { "total": 8, "done": 3 },
  "last_review": "changes_requested",
  "retry_count": 1
}
```

### 6.4 Review log

`04-review-log.md` is append-only — every review round is added, never overwritten, preserving the full negotiation history.

## 7. Installation & Distribution

* Packaged as a Claude Code plugin (`.claude-plugin/plugin.json` manifest).
* Installs agent definitions into the project's `.claude/agents/` directory, one file per agent:

```
.claude/agents/  flok-manager.md  flok-product-manager.md  flok-architect.md  flok-coder.md  flok-tester.md  flok-reviewer.md  flok-github-expert.md
```

* A slash command (e.g. `/flok "<goal>"`) is the developer-facing invocation point, internally routing to `flok-manager`.

### Resolution shipped in v0.1

Actual distribution requires a `.claude-plugin/marketplace.json` catalog in addition to `plugin.json` (Claude Code's `/plugin marketplace add` reads the former, not the latter) — added alongside the manifest. A dedicated `/flok-init` command was also added (with `/flok init` as an alias) so a developer can explicitly stand up `.context/` and confirm stack detection before committing to a goal, rather than only ever discovering the scaffold implicitly on first use.

## 8. Direct-Invocation Boundary

* Enforcement approach for v0.1: strong convention, not a hard technical block.
* Each non-Manager agent's `description` field explicitly states it should only be invoked via `flok-manager` and should not be addressed directly.
* This steers Claude Code's own routing and discourages manual `@mention` use, but does not structurally prevent it.
* Hard enforcement (e.g. a `PreToolUse` hook gating the Task tool by caller) is a documented future option, not required for v0.1.

## 9. Framework-Agnostic Design

* Core orchestration logic (state machine, approval gating, context format) has no language/framework awareness.
* Stack-specific behavior is isolated to swappable "profiles" the Coder agent loads based on project file detection, so the same pipeline works across Flutter, Node/NestJS/Next.js/Angular, Go, etc.

## 10. Open Questions

* Exact mechanism for hash/diff-checking manual edits to draft files (mtime vs. content hash) — to be resolved during build.
* Whether `04-review-log.md` needs its own approval gate, or is purely informational since it doesn't block stage transitions.
* Retry limits before Manager escalates a stuck Coder↔Reviewer or Coder↔Tester loop back to the developer instead of continuing silently.

### Resolutions shipped in v0.1

- **Diff-checking:** content hash (`sha256`), computed and stored in `status.json.pending_approval.content_hash` at the moment a draft is surfaced. Re-approval re-hashes the file on disk; a mismatch is treated as a revision, never an implicit approval. See `flok-manager.md` §3.
- **Review log approval gate:** none. `04-review-log.md` is purely informational/append-only; the actual gate is the Tester/Reviewer verdict recorded in `status.json`. See `flok-manager.md` §3.
- **Retry limit:** default `3` consecutive Coder↔Tester or Coder↔Reviewer loops per stage pairing, tracked in `status.json.retry_count` against `status.json.retry_limit`. Exceeding it stops automatic looping and escalates to the developer with the last rounds' findings. See `flok-manager.md` §4.

## 11. Success Criteria (v0.1)

* Developer can state a single goal and receive a locked PRD, architecture doc, implemented + tested code, and an opened PR without manually re-prompting for each stage.
* Every stage transition has a corresponding approved artifact on disk.
* No stage silently advances without explicit developer approval.
