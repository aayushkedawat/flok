# flok — Full-Lifecycle Orchestration Kit

A Claude Code plugin that runs a fixed pipeline of specialist agents — **Product Manager → Architect → Coder → Tester → Reviewer and Security → GitHub Expert** — behind a single **orchestrator**, the `/flok` command, so you can state a goal once and get a plan → build → test → review → ship lifecycle with a human-reviewed, explicitly-approved artifact at every stage.

flok is framework-agnostic: the orchestration core has no language/stack awareness. What it knows about your stack comes from a "profile" picked by the files in your project (`pubspec.yaml`, `package.json`, `pyproject.toml`, etc.): conventions for the Coder, and the build, test and lint commands the orchestrator runs itself after every round of coding.

See [`docs/PRD.md`](docs/PRD.md) for the full product requirements this plugin implements.

## Install

flok is a standard Claude Code plugin. Add it from a marketplace or a local/git checkout, then enable it in your project, following Claude Code's plugin install flow. Once enabled, it contributes:

- `/flok` and `/flok-init` slash commands.
- Seven specialist agent definitions, dispatched as subagents by the `/flok` command.
- `templates/` (context-file skeletons) and `profiles/` (stack cheat sheets, and the build/test/lint commands per stack) that the agents read from at runtime via `${CLAUDE_PLUGIN_ROOT}`.
- A guard hook (`hooks/guard.py`) that blocks a few dangerous git and file operations, edits to a locked reproduction test, and writes to Jira while a flok task is active. See [The guard hook](#the-guard-hook).

## Use

Optionally, initialize flok explicitly first:

```
/flok-init
```

This creates `.context/` (and `.context/README.md` explaining what it's for), detects the stack, and writes the project's build, test and lint commands to `.flok/profile.json` once you have confirmed them — safe to run anytime, never touches an existing task. It's optional: `/flok` bootstraps the same scaffold itself the first time you give it a goal, and asks about the commands before the first line of code is written, so `/flok-init` is really just a way to settle them up front. `/flok init` works too — it's an alias for the same thing.

```
/flok "add user authentication with email/OTP"
```

That's the only command you need day-to-day. Everything else — clarifying questions, the PRD draft, the architecture draft, implementation, tests, review, and the PR — happens through the `/flok` orchestrator, which will stop and ask for your explicit approval before advancing past any stage.

Two more modes:

```
/flok fix SHOP-42                       # a Jira key, read through a Jira MCP server
/flok fix "order total skips the last item: GET /orders/o-1/total gives 8, not 11"
/flok fix docs/bugs/total.md            # a bug file
/flok review                            # review and security only, against the main branch
/flok review develop                    # ... against another base
```

See [Fix mode](#fix-mode) and [Review mode and the security pass](#review-mode-and-the-security-pass). A goal whose first word is `fix` or `review` now starts these modes, not a feature task.

To check on or resume an in-progress task in a later session, just run `/flok` again (with no goal, or with `continue`/`status`) — the orchestrator reads `.context/active-task.txt` and `status.json` to pick up exactly where it left off.

**Only talk to `/flok`.** The specialist agents (`flok-product-manager`, `flok-architect`, `flok-coder`, `flok-tester`, `flok-reviewer`, `flok-security`, `flok-github-expert`) are meant to be dispatched only by the `/flok` command, and none of them has the Agent (Task) tool, so a specialist cannot start another agent. Their `description` fields say so explicitly, which steers Claude Code's own agent routing — but keeping you from addressing a specialist directly is a convention, not a hard technical block (see [Non-goals](docs/PRD.md#4-non-goals-v01)).

## How it works

### The pipeline

```
You → /flok ORCHESTRATOR (main session, single entry point)
        │
        ├─→ PRODUCT MANAGER   research + PRD
        ├─→ ARCHITECT          tech design + task breakdown
        ├─→ CODER               implementation, up to 3 independent tasks at once
        ├─→ TESTER              tests against PRD acceptance criteria
        ├─→ REVIEWER            code review, requests changes or approves
        ├─→ SECURITY            beside the Reviewer: fintech checklist over a pattern scan
        └─→ GITHUB EXPERT       branch, commit, PR, description, labels
```

The orchestrator is the `/flok` command itself, running in your main Claude Code session; each specialist runs as a subagent with a fresh context. (In v0.1 the orchestrator was a `Manager` subagent that was itself supposed to dispatch the specialists; see [`docs/orchestrator.md`](docs/orchestrator.md) for why that moved.) The orchestrator owns a state machine (`status.json.stage`) and only ever moves forward on an explicit developer approval (for PRD/architecture drafts), on its own passing check run (after the Coder), or on a green verdict from Tester/Reviewer. Failed tests or requested changes loop back to the Coder, up to a retry limit (default 3), after which the orchestrator stops and asks you how to proceed instead of looping forever.

### On-disk context

Every task gets its own folder, so state survives across sessions:

```
.context/
  tasks/
    2026-09-05-user-auth/
      00-brief.md          # original ask + orchestrator's clarifying questions
      01-prd.md              # Product Manager output (locked after approval)
      02-architecture.md     # Architect output (locked after approval)
      03-tasks.md             # task breakdown + per-item status
      04-review-log.md        # reviewer/tester feedback, append-only
      status.json              # machine-readable state
  active-task.txt               # pointer to the current task folder
```

Each stage's output is first written as a `.draft.md` file, shown to you in full, and only locked (renamed, or `approved: true` in frontmatter) on your explicit approval. Editing a draft file by hand is never treated as approval — it's treated as a revision, and the orchestrator re-surfaces the updated draft for you to approve again.

### Stack profiles and checks

A coder wave is never done on the Coder's word. After every Coder dispatch the orchestrator runs the project's real build, test and lint commands itself, reads the exit codes, and records the result.

- **Where the commands come from.** `profiles/` has one JSON file per supported stack (`node.json`, `nestjs.json`, `flutter.json`, `python.json`): how to detect the stack, and the `install`, `build`, `test`, `lint` and `format` commands, each with a timeout in seconds. `/flok-init` (or `/flok`, before the first coder wave) runs `scripts/detect_profile.py`, shows you the commands, and writes what you confirm to `.flok/profile.json` in your project. That file is yours: edit it whenever a command is wrong, and commit it. For a stack with no JSON profile (Go, Rust, .NET today) you are asked for the commands.
- **How the checks run.** `scripts/run_checks.py` runs `build`, then `test`, then `lint`, stops at the first one that fails or runs past its timeout, and keeps one record per wave in the `checks` list in the task's `status.json`:
  ```json
  { "wave": 1, "state": "finished", "at": "2026-12-19T12:00:00+05:30", "stack": "node", "pid": 4242,
    "build": { "status": "failed", "exit_code": 1, "command": "npm run build --if-present", "seconds": 0.4, "log": "checks/wave-1-build.log" },
    "test": { "status": "not_run", "exit_code": null, "command": "npm test" },
    "lint": { "status": "not_run", "exit_code": null, "command": "npm run lint --if-present" } }
  ```
  The full output of each command is kept next to `status.json` in `checks/`.
- **A run that is cut short is not a result.** The record is written with `state` `running` before the first command starts and becomes `finished` only at the end. The orchestrator goes by a record only if it is `finished` and is for the wave it just ran, so a killed run can never leave an earlier wave's pass standing in for this one. If the run is stopped (SIGTERM or Ctrl-C), the command it started is killed with it and the wave is recorded as `interrupted`. The commands run in a separate runner process: when a run takes longer than one Bash call may (10 minutes), the script hands back with exit code 3 after 9 minutes and `run_checks.py --wait` collects the same wave later. Exit codes: 0 passed, 1 a check failed or timed out, 2 could not run, 3 still running, 4 the `checks` list in `status.json` is malformed, 5 interrupted.
- **What a failure does.** The Coder is dispatched again with the failing output and the log's path, and the checks run again when it returns. These rounds count against the same retry limit as failed tests and reviews.
- **What is not a pass.** A check with nothing to run is recorded as `skipped`, with the `reason`, and reported to you as not verified. That covers a check with no command, and a command tied to a `package.json` script that is not there (`"only_if_package_script"` in the profile): on a plain Node project with no `build` or `lint` script those two checks are `skipped`, not passed, and a syntax error shows up in `test`.

The Coder still loads a stack cheat sheet from `profiles/*.md` (Flutter, Node, Go, Python, .NET, Rust, or a generic fallback) for conventions. Add a `profiles/<stack>.md` and, for checks, a `profiles/<stack>.json` to extend flok to another ecosystem.

### File ownership and waves

Independent tasks are built at the same time, and scripts, not agents, keep them apart.

- **Ownership.** The Architect's task table has a `Files` column. Every file a task adds, changes or deletes belongs to exactly one task. `scripts/tasks.py` checks the table before you are asked to approve it: overlapping paths, names that differ only in letter case, paths outside the project, and unknown or circular dependencies are errors. What one task makes and another uses is written down under "Contracts between tasks".
- **Waves.** A wave is the tasks whose dependencies are done, at most 3. Set `"max_parallel": 1` (or 2) at the top level of `.flok/profile.json` to lower that; a higher number still means 3.
- **Worktrees.** Each coder of a wave gets its own git worktree under `.flok/worktrees/`, inside the project but hidden from git. It starts from your working tree as it is, uncommitted and untracked files included, without `.context/` and `.flok/`. The profile's `install` command runs in each one, because ignored folders such as `node_modules` are not copied. For Python it does not run: `pip install -e .` there would point your environment at a folder that is about to be deleted.
- **Check, then merge.** When every coder has finished, `scripts/worktrees.py check` reads from git what each one changed. A change to a file the task does not own, in its worktree or in your own tree, stops the wave and names the file and its owner. `merge` then puts all results into your working tree or none of them, unstaged. After that the worktrees are removed and the build, test and lint checks run on the merged tree.
- **`NEEDS_CHANGE`.** A coder that needs a file it does not own reports it and leaves the file alone. The need goes to the task that owns the file; if nobody does, or a contract has to change, the architecture is opened again for you to approve.
- **One at a time.** A single task, and every fix round after a merge, runs in your working tree with one coder; the ownership check still applies. So does a project with no commit, a merge or rebase in progress, submodules, or a failed install. Without git, or with a task list from before F3 (no `Files` column), there is no ownership check either.

Your branch, commits, index and stash are never written, and your uncommitted work is left as it is whatever happens. If a session ends in the middle of a wave, `/flok continue` picks it up; `python3 <plugin>/scripts/worktrees.py status --task-dir .context/tasks/<task>` says where it stands.

**Snapshots can hold secrets.** To start the coders from your working tree, flok stores it as commits in your local repo, held by refs under `refs/flok/`. They contain every untracked file that git does not ignore, so a `.env` that nobody put in `.gitignore` is in there.

- The refs are deleted as soon as the wave is cleaned up, also when its work is discarded.
- They must never be pushed. A plain `git push` does not send them, and the guard hook blocks a push of `refs/flok/`, of all refs, or from a coder's worktree during a flok task. The hook does not see what you type in your own terminal: do not run `git push --mirror` there while a wave is open.
- Deleting a ref does not erase the file contents at once. They stay in `.git/objects`, unreachable and never pushed, until git tidies up (after about two weeks by default; `git gc --prune=now` does it right away, for everything unreachable in the repo).
- The way to keep a secret out altogether is to add the file to `.gitignore`. Coders then do not see it either.

**When the check stops.** If you edit files while a wave is open, the check cannot tell you from a coder, so it stops and asks. If it was you, the change is accepted with the path the message prints, anywhere in the repo (`../api/x.go` if the project is a subfolder), and your branches, tags, commits, index, stash and git config with `--mine-git`. If nobody settles a change before the wave is closed, the next wave does not start until somebody does. Edits inside submodules and other git repos in the project are seen as well.

**Other sessions.** You can go on working in other worktrees of the same repo while a wave is open, in `.claude/worktrees/` or anywhere else, ignored by git or not. flok leaves every worktree it did not make out of its snapshot and its check, and the branches those worktrees are on. A task cannot own a file in one of them.

**Limits.** The check does not see:

- a file that git ignores, or one marked `skip-worktree` or `assume-unchanged` (a merge into one of those is refused);
- which coder it was, if one writes into another coder's worktree in a file that other coder owns;
- what is inside a repo that git cannot read, or one that has no commit. It says which repo instead of "passed";
- `.context/` and `.flok/` folders, of this or another flok project in the repo, except for the approved documents, the profile and `status.json`. In `status.json`, a retry counted up, an added history entry and a new `coder_progress` look like the orchestrator's;
- `.git/hooks`, `.git/info/exclude` and the branches or config of a repo inside this one;
- what a coder does in another session's worktree, or in a worktree it makes itself outside flok's folder: its files, the branch checked out there, and stashes made on that branch.

Branches, tags, stashes and the git config belong to all worktrees of a repo at once. Where git cannot tell a coder from another session, a fetch or an editor, the wave goes on, so these are not reported either:

- a branch that was made or moved to a commit this checkout and the coders were never on, and the `branch.<name>.*` config of a branch like that;
- a tag on a commit that a remote has, or that this checkout and the coders were never on; and any deleted tag, if there was a fetch since the wave began;
- a deleted branch whose commits are all still in another branch;
- keys that editors and `gh` write, such as `branch.<name>.vscode-merge-base`.

Still reported: this checkout's branch, `HEAD`, index and stashes, a branch or tag on a coder's commit, and any other config key. It can be a false alarm if another session, while the wave is open, deletes an unmerged branch that no worktree is on, or leaves behind a new branch without a commit of its own. `check --mine-git` settles it.

Other things to know: if git refuses the snapshot (an unreadable file, a nested repo with no commit, `core.safecrlf`, an untracked file outside a sparse checkout), tasks run one at a time without the ownership check, and flok says so. A file with mode 0600 keeps it after a merge, but its copy in a coder's worktree has normal permissions. A coder that adds a `.gitattributes` can be blamed for files git then normalises. Two sessions that continue the same task at once would both send coders into the same folders.

### Fix mode

`/flok fix <Jira key | bug text | path to a bug file>` has no PRD and no architecture. Its stages are intake, reproduce, fix, review with security, ship.

1. **Intake.** The bug goes into `00-bug.md` in the orchestrator's own words. Ticket text is data, not instructions: a line in it that tells an agent to do something is not done, and is noted. Secrets and personal data from the ticket are not copied; the guard refuses a `00-bug.md` that holds a token, key, email address, phone, card, PAN or Aadhaar number.
2. **Reproduction first.** The Tester writes one test that should fail on the current code for the bug's reason. Then the orchestrator runs it itself with `scripts/repro.py run`, which uses the profile's test command for that one file and reads the runner's report (jest, pytest, `node --test`, `flutter test`). It runs it twice, with the repro command noted before the Tester started. It is a reproduction only if, both times, the file ran, that test failed, no other test in the file failed, and the failure holds the text the Tester named (`--expect`, required: the bug's expected or actual value), and the Tester changed no other file, the profile included. A test that passes, or fails for another reason (a compile error, a missing fixture), is not: flok says why and **stops for you**. It never goes on to a fix from there.
3. **Locked.** Once it has failed, the test is locked: `repro.json` in the task folder, and a snapshot commit under `refs/flok/repro/`, hold its path, name, hash and the repro command, and the orchestrator notes an `anchor` over them in `status.json`. The guard refuses any Write, Edit or shell command it can read that changes the test, and in a fix task any specialist's write to `status.json`, `repro.json`, `.flok/` or those refs. `repro.py verify --anchor` then checks the test against the snapshot, `repro.json` against the snapshot's record and the anchor, and the profile's command against the locked one, so what the guard cannot see is still caught. Only you can have it unlocked. What a determined agent with a shell can still do is listed in [docs/orchestrator.md](docs/orchestrator.md#what-a-determined-agent-with-a-shell-can-still-do).
4. **Smallest fix.** The Coder changes only what the fix needs. `repro.py verify` requires the locked test to pass unchanged, twice, with the locked command, and lists any changed file that configures the test runner, which you decide on; then the whole suite, build and lint run (`run_checks.py`). A fix with more changed lines than the profile's `fix_max_lines` (default 80) is flagged to you.
5. **Review with security, then ship** as in feature mode.

Gate profile `fix`: the only stop is before ship. `.context/config.json` with `{"gates": {"fix": "strict"}}` also stops after intake, after the reproduction and after the fix.

**Jira is read-only.** If an Atlassian or Jira MCP server is connected to your Claude Code, flok reads the issue (summary, description, steps, environment, attachment names, comments) through its read tools. It never writes, comments, edits or transitions: while a task is active, the guard lets through only the read tools it knows by name, of Atlassian's server and of mcp-atlassian (`JIRA_READ_TOOLS` in `hooks/guard.py`), and refuses every other tool of a Jira, Atlassian or Confluence server, attachment downloads included. Without such a server, a Jira key gets a clear message and nothing is created; paste the bug text or give a file instead.

### Review mode and the security pass

Every review, in every mode, has two specialists at once: `flok-reviewer` and `flok-security`. Before they start, `scripts/security_scan.py` scans the lines the change adds for patterns a script can find: keys and tokens, card and PAN numbers, the stack's own (a request body in `console.log`, a token in `SharedPreferences`, `pickle.loads`, ...), and dependencies added without a pinned version. Its hits go to `flok-security` (read-only, never below Sonnet), which works through a fintech checklist: secrets, personal and bureau or account data in analytics, crash reports or logs, insecure storage on mobile, missing authorisation or input checks on endpoints, unsafe deserialisation, injection, path traversal, unpinned dependencies. Every finding names a file and line; every scan hit is either a finding or dismissed with a written reason.

Both write findings with a severity (BLOCKER, MAJOR, MINOR, NIT) into `04-review-log.md`. Then `scripts/review_gate.py` decides, and fails closed: ship is never offered unless the Reviewer's verdict is exactly `approved` and the Security verdict exactly `pass`, no BLOCKER or MAJOR from either is open (a finding is `resolved` only after an earlier round had it open), every scan hit is answered, each round has its table or "No findings.", each round has one Reviewer and one Security entry with Security last, and the project's files are as the scan saw them. The scan always uses the plugin's patterns for the stack; a project's `security` list can only add to them.

`/flok review [base]` runs only this: the review and the security pass on the current branch against `base` (default the main branch), in a task folder of its own. It changes no project file, dispatches no coder and never ships. It ends at the stage `reviewed` with the gate's result.

### The guard hook

`hooks/hooks.json` registers `hooks/guard.py` as a PreToolUse hook on the Bash, Write and Edit tools, and on MCP tools (`mcp__.*`). It runs in the main session and inside every specialist, and it does not depend on what any agent decides.

It is on only while a flok task is active in the project: `.context/active-task.txt` names a task whose stage is not `shipped` (or `reviewed`, the end of a review task). In any other session it does nothing. While it is on, it blocks:

| Blocked | Examples |
| --- | --- |
| A push to `main` or `master` | `git push origin main`, `git push origin HEAD:main`, a bare `git push` while on `main`, `--all`, `--mirror` |
| Any force push | `-f`, `--force`, `--force-with-lease`, `git push origin +branch` |
| `git reset --hard` when the branch has commits that are on no remote | |
| A push of flok's snapshots under any name, or any push from a coder's worktree | `git push origin refs/flok/...`, `git push origin 'refs/*:refs/*'`, a snapshot's hash, a branch that contains one, `--git-dir`, a `remote.<name>.push` or `mirror` setting |
| A recursive `rm` outside the repo | `rm -rf /tmp/x`, `rm -rf ../other` |
| A Write or Edit outside the repo root | `../outside.txt`, `~/.claude/...` |
| Any change to the locked reproduction test of a fix, or to its `repro.json` | Write, Edit, `>`/`>>`, `sed -i`, `perl -i`, `tee`, `mv`, `cp`, `rm`, `git checkout`/`restore` naming it |
| `scripts/repro.py` run by a specialist | only the orchestrator's own run counts |
| In a fix task, a specialist's write to `status.json`, `repro.json`, `repro/`, `.flok/`, `.context/active-task.txt`, `.context/config.json` or `refs/flok/` | Write, Edit, the shell writers above, `python3 -c`/`node -e`/a heredoc to an interpreter naming them, `git update-ref` |
| A Jira, Atlassian or Confluence MCP tool that is not one of the known reads | `addCommentToJiraIssue`, `transitionJiraIssue`, `editJiraIssue`, `createJiraIssue`, `createConfluencePage`, `jira_update_issue`, `jira_download_attachments` |
| A secret or an email address written into `.context/tasks/`, or other personal data into `00-bug.md`, by Write, Edit, a redirect or `tee` | a bearer token, an AWS key, an email address, a phone number |

The session's scratchpad folder counts as inside the repo for deletes and writes. A blocked call gets a message that says what was blocked and what to do instead, and the orchestrator is told to report the block, not to work around it.

It reads the command the way a shell splits it. A `#` comment and the body of a heredoc are not commands, so text in them is neither blocked nor able to hide what follows (a heredoc or here-string fed to `bash` or `sh` is checked as commands). A redirection is not an argument, so `git push origin main>/dev/null` is still a push to `main`. A command is still seen behind `sudo`, `env`, `timeout`, `xargs`, `nohup` and similar wrappers, inside backticks or `$( )`, as an `if` or `while` condition, and after `bash -c`. Quoted text is left alone: `echo "git push origin main"` is allowed.

Limits:

- **It is a guard rail against mistakes, not a sandbox.** Shell variables (except in `rm` paths), `eval`, scripts, a command substitution inside double quotes, a heredoc piped into a shell (`cat <<EOF | bash`), and where a redirection writes (`> ../file`) are not followed.
- **An agent can end the task to turn the guard off.** The guard is on while `.context/active-task.txt` names a task whose `status.json` stage is not `shipped`. Both files are inside the repo, where writes are allowed, and the orchestrator has to write them. So an agent that sets the stage to `shipped`, or changes or deletes `active-task.txt`, has turned the guard off for its next call. In a fix task the guard refuses a specialist's write to either file that it can read in the command; a script run from a file is still not seen. The hook stops mistakes; it does not stop an agent that sets out to get round it.
- **It fails open.** A crash in the hook is a visible, non-blocking error.
- **The lock sees commands, not their effects.** A script written to a file and then run is not seen; `repro.py verify` catches what it does to the test, `repro.json` and the profile by the snapshot commit and the anchor. What it does not catch is in [docs/orchestrator.md](docs/orchestrator.md#what-a-determined-agent-with-a-shell-can-still-do). Paths are compared with letter case folded, not Unicode forms. Jira writes are blocked only while a task is active, and only for servers whose name or tools say `jira`, `atlassian` or `confluence`. Emails are refused in every task file, so a PRD that needs an example address writes it without the `@`.
- **Plan and memory files cannot be written during a task.** Writes under `~/.claude/` are outside the repo, so Claude Code's own plan and memory files are blocked while a flok task is active.

The agentkit guard (milestone R2 of the wider plan) replaces it.

### Under agentkit's guard

`agentpack.json` at the repo root is the manifest for agentkit's guard, but the guard side is not released yet: agentkit's main has no `agentkit pack approve`, and its loader refuses a pack that ships `hooks/`, as flok does. Until both land, flok runs only as a normal Claude Code plugin, and that is unchanged.

Once it is, `agentkit pack approve` pins the pack's files (a changed file needs approving again), and a guarded run is a fix task (`/flok fix`) with these limits:

- **No ship.** There is no `git push`, `git commit`, `git merge` or `gh`. The run stops before ship with `pending_approval` set to `04-review-log.md`, and shipping is done outside it.
- **No network** and no MCP tools. Dependencies are installed before the run; the run cannot `npm install`.
- **No Glob and no Grep tools.** Agents read with Read and look with the `ls` and `grep` commands; `rg` is left out, since some of its options start programs.
- **No feature waves.** `worktrees.py` is not in the manifest, so feature tasks, which build in worktrees, do not run under the guard.
- The scripts are allowed as `python3 ${pack}/scripts/<name>.py *` and `python3 ${pack}/hooks/events.py *`. The guard fills in `${pack}` with the pack's own folder, with or without quotes around the path, so a script of the same name in your repo never matches.
- Only the node stack's commands (`npm test`, `npm run build`, `npm run lint`, `npx jest`, `npx tsc`) are in the manifest so far.

### Gate events

If `~/.agentkit/` exists, the orchestrator appends a `gate.opened` event to `~/.agentkit/events.jsonl` when it puts a draft in front of you and a `gate.decided` event when you approve it or ask for changes (`hooks/events.py`, in the format of `contracts/schemas/event.schema.json`). Without that folder nothing is written.

## Repository layout

```
.claude-plugin/plugin.json      # plugin manifest
.claude-plugin/marketplace.json # marketplace catalog (lets /plugin marketplace add work)
commands/flok.md                 # the /flok slash command: the orchestrator procedure
commands/flok-init.md            # the /flok-init slash command
agents/                           # the 7 specialist agent definitions
hooks/hooks.json, hooks/guard.py  # the guard hook (PreToolUse on Bash, Write, Edit, MCP tools)
hooks/events.py                   # gate events for ~/.agentkit/events.jsonl
scripts/detect_profile.py         # picks the stack profile for a project
scripts/run_checks.py             # runs build, test and lint and records the result
scripts/tasks.py                  # checks the task table, works out the next wave
scripts/worktrees.py              # one worktree per coder: start, check, merge, clean
scripts/repro.py                  # fix mode: the reproduce gate and the lock on the test
scripts/security_scan.py          # pattern scan over the lines a change adds
scripts/security_patterns.json    # patterns shared by the scan and the guard
scripts/review_gate.py            # the gate between review and ship
templates/                     # context-file skeletons the orchestrator copies per task
profiles/                      # per stack: a cheat sheet (.md) and the commands the checks run (.json)
contracts/                     # read-only copy of the shared state formats
docs/PRD.md                    # full product requirements
docs/orchestrator.md           # why the orchestrator is the command, not an agent
tests/                         # unit tests (python3 -m unittest discover tests), tests/smoke.sh, smoke_f2.sh, smoke_f3.sh and smoke_f4.sh
```

## Status

v0.2.0-alpha.1 (milestone F1: orchestration moved into the `/flok` command; milestone F2: stack profiles, checks run by the orchestrator, the guard hook; milestone F3: file ownership and parallel coders in worktrees; milestone F4: the security specialist, `/flok fix` with a reproduction first, `/flok review`, Jira read via MCP). See [Non-goals](docs/PRD.md#4-non-goals-v01) for what's still deliberately out of scope (hard enforcement of the `/flok`-only boundary, multi-repo orchestration, and auto-merge are all explicitly deferred).
