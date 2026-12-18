# Agent systems master plan

> Exported from the Claude Doc on 18 Dec 2026 (rev 39). The doc is the master copy. Its two drawings (the learning loop and the core timeline) aren't in this file; the loop steps and the Parallel build table carry the same information.

Dec 18, 2026 · @Aayush Kedawat

## Where things stand

The plan builds on two real repos, and both were audited on 18 Dec 2026 before anything here was decided. The short version: video\_maker\_plugin is far more capable than the channel results it has produced so far, and flok has a design flaw that stops it from working as written.

### video\_maker\_plugin (commit 16c218e, 13 Dec 2026)

| Area | State | Evidence |
| --- | --- | --- |
| Engine | Mature | About 24k lines of Python in `engine/py`, HTML frame renderer, MCP server, 34 stage skills |
| Tests | 882 of 888 pass | 2 failures are missing `node_modules` in a fresh clone; 4 look real: loop-seam QA returns warn not fail, burned-in caption chunking differs from the SRT, film checks, and the voxcpm probe |
| Documentary factory | Built 26 Nov | Nine typed agents, model registry, monthly budget ledger, resume by input hash, targeted scene repair, delegated quality gates |
| Analytics | A1 and A2 built, A3 partial | `vm stats` pulls YouTube and Instagram, retention cliffs, CTR, comments, public niche research, STRATEGY.md with approval |
| Learning | Built | Production memory (`vm memory`) with confidence, status, evidence and retirement; autonomy policy and decision log |
| Channels | 1 live, 4 concepts | Thousand Turns (games/): 69 public uploads, pulls since 1 Dec. Everyone’s Bubble, Plain Science, Two Lifters and Left on Read have no uploads |

The tooling is ahead of the results. Thousand Turns is the live channel, with a written lane decision (chess and strategy games, 3D chess traps since 13 Dec) and a report from the 13 Dec pull:

| Measure | Value | n |
| --- | --- | --- |
| Shorts, median views | 813 (game-sim Shorts: 1,244 at 68% viewed) | 45 (8) |
| Long videos, median views | 36.5 | 8 |
| Views from the Shorts feed | 88% | channel |
| Viewers in India / US | 49% / 14%, against a US and UK target | channel |
| Impressions and CTR | Not returned by the Analytics API for this channel | none |
| Uploads not linked to a project | 53 | 69 |

The loop pulls data and writes a report, but nothing feeds lessons back into production automatically yet. Long-form, where most of the ad money is, isn’t working. The YouTube work in this plan is a strategy and learning layer on top of the plugin, aimed at Thousand Turns. It isn’t a new production crew.

### flok (commit from 5 Sep 2026, v0.1.1)

flok is prompt-only: 7 agent files, 2 commands, 8 stack profiles, templates and a PRD, no code. The design is sound (`.context/tasks/<task>/` staged files, draft then approve, `status.json`, retry limits, per-agent MCP scoping).

The flaw: `/flok` hands the request to `flok-manager` as a subagent, and the manager is told to call the specialists through the Task tool. Claude Code subagents cannot start other subagents, so the manager either fails at the first hand-off or quietly does every stage itself in one context. The orchestration has to move into the main session. That fix comes first, because flok is the tool that builds everything else in this plan.

### Data connector

The searchconsole-mcp server v0.1 exists (five read-only tools, Google OAuth proxy) but has never been called against real Google data. Play Console and App Store Connect are not started. ASO and SEO cannot learn anything until this works.

## Architecture decisions

Every system follows the same nine rules. They come from what already works in the documentary factory and from the flok flaw above.

| # | Decision | Why |
| --- | --- | --- |
| D1 | The orchestrator is always a slash command running in the main Claude Code session. Specialists are subagents with a fresh context. A subagent never dispatches another agent. | Claude Code does not let subagents spawn subagents. A fresh context per specialist also keeps them focused. |
| D2 | All state lives on disk as typed JSON validated against a schema, with a Markdown view for humans. Runs resume by input hash. | Any step can be rerun or inspected, a crashed run picks up where it stopped, and the scheduled runtime reads the same files. |
| D3 | Two runtimes, same agents. Interactive: Claude Code plugins on the Mac, paid by Max. Scheduled: GitHub Actions running `claude -p` on an API key, limited to read, analyse and report. | Covers the “runs while I sleep” part without giving an unattended job the power to publish or merge. |
| D4 | Deterministic checks run before any model judgement: tests, linters, schema validation, character limits, ffprobe, fact-to-source matching. A model judges only what code cannot. | Cheaper, and an agent cannot talk its way past a failing test. |
| D5 | The author and the reviewer are always different calls, and where it matters different models. | An agent grading its own work passes it. vm already does this (`choose_reviewer`). |
| D6 | Fixed human gates in every system: publishing, merging to main, deploying, spending money, deleting, and promoting a learned rule into an agent’s instructions. Everything else is delegated. | These are the only steps where a wrong call is expensive or permanent. |
| D7 | Reuse before building. YouTube extends video\_maker\_plugin. The learning core is extracted from `vm memory`, not written fresh. Coding is flok. | Avoids a second system that drifts from the first. |
| D8 | Every system learns through the same core (next section): experience log, lessons with evidence, experiments, evals. | One pattern to build, test and trust, instead of four. |
| D9 | Every agent prompt is versioned and has an eval set. A prompt change ships only if its eval score does not drop. | Self-improvement without silent regressions. |

### Repositories

| Repo | Holds | Language |
| --- | --- | --- |
| `flok` (existing) | Coding orchestrator plugin, its evals | Markdown prompts, small Python helpers |
| `video_maker_plugin` (existing) | YouTube production plus the new growth layer | Python, Node |
| `learnkit` (new) | Renamed agentkit: the learn, run, guard and trace modules, CLI, eval runner | Python, standard library only |
| `store-perf-mcp` (new, absorbs searchconsole-mcp) | One read-only MCP server for Search Console, Play Console, App Store Connect | TypeScript |
| `growth-agents` (new) | ASO and SEO plugins | Markdown prompts, Python helpers |

`learnkit` stays standard-library Python so vm can import it without new dependencies (vm’s own house rule for MCP) and flok and growth-agents can call it as a CLI.

A sixth repo, `mission-control` (TypeScript), holds System 6. All six repos stay private for now. flok, learnkit and store-perf-mcp are written so they can go public later: no secrets in the repo, no client names in fixtures, and a licence file from the start.

## The learning core (learnkit)

The systems learn in two ways. They pick up lessons from their own runs and results, which feed into the next run automatically. They also rewrite their own instructions, but only after an eval proves the new version is no worse and you approve it.

### Four stores

| Store | File | What goes in | Written by |
| --- | --- | --- | --- |
| Experience log | `runs.jsonl` | One record per run: input hash, agents and models used, tokens, time, gate results, reviewer findings, the diff between the agent’s draft and what you approved, and later the outcome metrics | The orchestrator, automatically |
| Lessons | `lessons.jsonl` | Observation, recommendation, scope, evidence (run ids and metrics), confidence 0 to 1, status, review date. Same record shape as `vm memory` so vm can adopt it directly | The reflector agent, then updated by evidence |
| Experiments | `experiments.jsonl` | Hypothesis, variant, metric, success threshold, minimum sample, measurement window, result | Strategy agents; results by analysts |
| Evals | `evals/<agent>/cases/*.json`, `scores.jsonl` | Fixed inputs per agent with deterministic checks and a rubric scored by a different model | Seeded by hand, grown from real failures |

Lessons are scoped: `global` (craft that holds everywhere), `system` (all of flok, all of YouTube), and `target` (one repo, one channel, one app). Recall prefers the narrowest scope that has evidence.

### The loop

1. **Capture.** Every run writes its record. Nothing to remember to do.
2. **Reflect.** After each run, a `reflector` agent (Sonnet) reads the run record, the reviewer findings and your edits, and proposes at most three lessons, each starting as a hypothesis at confidence 0.3. Your edits are the strongest signal: if you keep changing the same thing, that becomes a lesson.
3. **Validate.** Confidence moves only on evidence. The same pattern in another run adds 0.15. A winning experiment adds 0.3. A contradiction subtracts 0.3. A lesson becomes active at 0.6 with evidence from at least 3 runs. For outcome lessons (YouTube, ASO, SEO) only a finished experiment or a minimum sample counts, never one video or one week.
4. **Recall.** At the start of a run, `learnkit recall` returns the top 8 relevant active lessons plus up to 3 labelled hypotheses. They are injected as “evidence from past runs”, not as orders, and an agent can override one if it says why.
5. **Promote.** A lesson at 0.8 or above with 5 or more pieces of evidence becomes a proposed edit to that agent’s prompt file. The eval runner scores the old and new prompt on the agent’s eval set. If the new one scores at least as well, it goes to you as a diff. If you approve, the prompt version goes up and the lesson is marked as absorbed.
6. **Retire.** Lessons that are contradicted, superseded, or unused for 90 days get flagged at the next review, and are retired once you agree or the evidence is clear.

### Safeguards

- Minimum sample sizes per metric are set per system (for example 5 long videos, 1,000 store impressions, 28 days of Search Console data). Below that, nothing gets promoted past hypothesis.
- Text written by other people (YouTube comments, app reviews, web pages) is treated as data. A comment can be evidence for a lesson, but it can never write one.
- Recall is capped at 11 items, so lessons cannot crowd out the actual task.
- `learnkit report` prints, per system, what was learned, what was promoted, what was retired, and the eval trend. It goes in the weekly scheduled report.
- `learnkit` itself has a test suite, and it gets its own eval: a set of seeded run histories where the correct lessons are known in advance.

### CLI surface

`learnkit log`, `reflect`, `recall`, `evidence`, `experiment start|result`, `eval run|compare`, `promote`, `retire`, `report`, `check`. These all read and write files in `.learn/` inside each repo or channel, plus `~/.learnkit/global/` for craft lessons that apply everywhere.

*Diagram: Lessons apply automatically; prompt changes need an eval and your approval (learnkit loop · run to lesson to promoted prompt)*

The top two rows run on their own after every run. The bottom row is how an agent rewrites its own instructions, and it always stops at you.

## The robustness layer (agentkit)

Every system has to meet the same four bars: it never fails silently, it stays inside hard limits, its agents get better over time, and every run can be traced and replayed. These are shared code, not rules each system writes for itself. The `learnkit` repo becomes `agentkit`, with four modules: `learn` (the learning core above, still called learnkit in this plan), `run`, `guard` and `trace`. Standard-library Python, so vm can import it.

### 1. Never breaks silently (agentkit.run)

| Mechanism | How it works |
| --- | --- |
| Jobs as state machines | Every job moves through `queued`, `running`, `succeeded`, `failed`, `stalled`, `needs_you`. State is a file, so a crash loses nothing. |
| Heartbeats and a watchdog | A running job writes a heartbeat every 30 seconds. The watchdog marks it `stalled` after 5 minutes of silence or when it passes its stage timeout, then pushes to your phone. |
| Classified retries | Network errors, rate limits (429, 529) and timeouts: back off and retry up to 3 times. Malformed model output: one repair pass, then a fallback model. Failing tests: the normal fix loop. Anything else: stop and mark `needs_you`. |
| Resume, not restart | Each step is keyed by its input hash (as the vm factory already does). A rerun skips finished steps. |
| Dead-letter queue | A job that fails 3 times moves there with its full context and a push. Nothing gets dropped without you hearing about it. |
| Health checks | Hourly `doctor` per system: API keys and OAuth tokens valid and not expiring within 7 days, connectors reachable, disk space, a 3-second smoke render, Kokoro voice up. A failed check pushes. |
| Freshness alarms | YouTube pull older than 48 hours, store snapshots older than 3 days, a scheduled job that didn’t run: each one pushes. |
| Backups | State folders snapshot nightly to a private git repo. A restore drill runs monthly and has to pass. |
| Canary and rollback | After any prompt or pipeline change, the next run is a canary and is compared with the eval baseline. A regression rolls back automatically and tells you. |

### 2. Safe and controlled (agentkit.guard)

| Mechanism | How it works |
| --- | --- |
| Permission manifest per agent | `agent.json` lists the tools, file paths it may write (globs), network hosts, MCP tools, maximum spend per run and maximum runtime. agentkit turns it into Claude Code permission settings, and a PreToolUse hook blocks anything outside it. |
| No dangerous combinations | No agent holds all three of: untrusted input (web pages, comments, reviews), private data, and a way to send things out. The agent builder refuses such a manifest. |
| Secrets | Kept in the macOS Keychain and GitHub encrypted secrets, never in a repo. Each agent gets only the variables its manifest names. Logs are redacted before they’re written. |
| Kill switch | One button in Mission Control, one voice command (“Jarvis, stop everything”) or one file (`~/.agentkit/HALT`). New jobs are refused and running ones are interrupted. Every scheduled task checks it first. |
| Budgets | Limits per run, per agent per day and per system per month. Hitting one is a hard stop and a push, not a warning. |
| Audit log | Append-only, hash-chained log of every action with an effect outside the workspace: push, PR, approval, publish, spend, file write outside the repo. Tampering breaks the chain and shows up in Mission Control. |
| Rollback | Every agent change is a commit on a branch. Prompt versions and pipeline versions are kept. Any of them can be reverted in one click. |
| Untrusted text | Comments, reviews and web pages are wrapped as data before any prompt sees them, and an injection check runs on inbound text. |

### 3. Smarter agents

| Upgrade | What changes |
| --- | --- |
| Model routing | A router picks Haiku, Sonnet or Opus per task from its size and risk, and escalates one tier after a failure. Cost stays low on easy work without starving the hard parts. |
| Self-check before hand-off | Every agent checks its own output against its contract and a short checklist before passing it on. Important outputs also get an independent critic (D5). |
| Retrieval | Agents get the right context from an index: code search for flok, past scripts and retention data for Thousand Turns, listing history for ASO, page history for SEO. |
| Shared skills | Reusable, versioned skills (write a hook, analyse a retention curve, write a store subtitle) that several agents load, so a fix in one place improves all of them. |
| Shadow mode | A new agent version runs alongside the live one on real inputs without its output being used, and its results are compared before it can replace the live one. |
| Evals that grow | Each agent needs at least 10 eval cases. Every confirmed failure becomes a new case, so the same mistake can’t come back unnoticed. |
| Stated reasons | Every agent output carries a one-paragraph rationale, so you and the reflector can see why it did what it did. |

### 4. Fully observable (agentkit.trace)

| Mechanism | How it works |
| --- | --- |
| Traces and spans | Every job is a trace. Every agent call is a span with model, prompt version, tokens in and out, cost, latency, input and output file references. Tool calls are child spans. Captured from Claude Code hooks and `claude -p` stream output, stored locally in SQLite plus JSONL. Claude Code’s own OpenTelemetry export is checked in the R3 spike and used if it fits. |
| Replay | Rerun any span with the same inputs and a different prompt or model, then diff the outputs. This is how bugs and prompt changes get debugged. |
| Metrics | Success rate, p50 and p95 duration, retries, cost per output (per video, per PR, per audit), and how long things wait on you. |
| Search | Logs, outputs and decisions searchable by run, agent, system, date or text. |
| Alert rules | Failure rate above a set level, a cost spike above twice the median, a stalled job, a gate waiting more than 48 hours: each one pushes. |

### Milestones

| ID | Delivers | Done when |
| --- | --- | --- |
| R1 | agentkit.run: job states, heartbeats, watchdog, classified retries, dead-letter queue | A job killed mid-run resumes from its last step; a hung job is marked stalled and pushes within 6 minutes |
| RT | agentkit.route: task classifier, tier policy, risk floors, per-task evidence, downward probes, escalation, budget awareness | On a replay of 50 past runs it matches or beats their pass rate at lower cost, and every decision carries a reason in the trace |
| R2 | agentkit.guard: permission manifests, PreToolUse enforcement, kill switch, budgets, audit log | An agent writing outside its globs is blocked; HALT stops a running job; the audit chain verifies |
| R3 | agentkit.trace: spans from hooks and stream output, metrics, replay | One flok run shows as a full trace with costs, and one span replays with a different prompt |
| R4 | Health checks, freshness alarms, nightly backups with a restore drill, canary and rollback | An expired token pushes a day ahead; a restore drill passes; a seeded bad prompt rolls back |
| R5 | Self-check, retrieval index, shared skills, shadow mode | A shadow run of a new scriptwriter version is compared with live on 3 real videos |

R1 and R2 come before anything runs unattended (Y6 autopilot, scheduled jobs, J7 actions). R3 comes before the Runs screen (J4). At 12 hours a week this adds about four weeks; the full plan now ends around mid-June 2027, with the app work and the March goal unchanged.

## System 1: flok v0.2 (coding)

flok v0.2 keeps the v0.1 design (one entry point, staged `.context/` files, explicit approval, retry limits) and fixes the orchestration so the specialists actually run. It adds parallel coding, checks that run real commands, a security reviewer, a bug-fix mode for QA tickets, and learning.

### Pipeline

| Stage | Agent | Model | Output | Gate |
| --- | --- | --- | --- | --- |
| 0 Brief | orchestrator (`/flok` command) | main session | `00-brief.md`, clarifying questions | none |
| 1 Product | flok-product-manager | Opus | `01-prd.draft.md` | you approve |
| 2 Design | flok-architect | Opus | `02-architecture.draft.md`, `03-tasks.md` with file ownership and contracts | you approve |
| 3 Build | flok-coder, one per independent task group, in parallel worktrees | Sonnet | code plus unit tests per task | build, analyzer and formatter pass (run by the orchestrator) |
| 4 Test | flok-tester | Sonnet | tests mapped to every acceptance criterion, full suite result | suite green, coverage of the criteria |
| 5 Review | flok-reviewer and flok-security, in parallel | Opus / Sonnet | `04-review-log.md` findings by severity | no BLOCKER or MAJOR left |
| 6 Ship | flok-github-expert | Haiku | branch, commits, PR text, Jira comment | you approve merge |
| 7 Learn | flok-reflector | Sonnet | lessons, run record | none (lessons start as hypotheses) |

The fix loops (coder to tester, coder to reviewer) keep the v0.1 limit of 3. Two identical findings in a row count as no progress and stop the loop early, as vm’s autonomy policy already does.

### Modes

- `/flok <goal>`: full pipeline above.
- `/flok fix <Jira key or bug>`: no PRD or architecture stage. The tester writes a failing reproduction first, the coder makes the smallest fix, then review. Built for the QA tickets on your client work.
- `/flok review [base]`: review and security only, on the current branch.
- `/flok status`, `/flok approve`, `/flok revise <notes>`: unchanged from v0.1.
- Gate profile in `.context/config.json`: `strict` (every stage needs approval, the v0.1 behaviour), `standard` (PRD, architecture and merge only; default), `fix` (merge only).

### What makes it reliable

- **Real commands, not claims.** Each stack profile declares `format`, `analyze`, `test`, `build` commands (Flutter: `dart format`, `flutter analyze`, `flutter test`). The orchestrator runs them after every coder and tester wave and reads the exit codes itself. No agent can mark its own work as passing.
- **File ownership.** The architect assigns every file to exactly one task. Parallel coders only touch their own files. A coder that needs another file reports `NEEDS_CHANGE` instead of editing it.
- **Guard hooks** shipped with the plugin: block `git push` to main or master, block `--force`, scan staged files for secrets before commit, and refuse edits to `.context/**/0*.md` locked files outside the approve step.
- **Security reviewer** with a fintech checklist: secrets, tokens in logs, PII and bureau or account data in analytics or crash reports, insecure storage on mobile, missing authorisation on new endpoints.
- **Status file for Lantern.** `status.json` already holds the stage. A tiny hook writes `waiting`, `working` or `done` to `~/.flok/state` so your traffic-light project can show it.

### How flok learns

| Signal | Becomes |
| --- | --- |
| The same reviewer finding in 3 or more tasks in one repo | A repo convention lesson, recalled by coder and reviewer; promoted into the repo’s `CLAUDE.md` once approved |
| Your edits to an approved PRD or architecture draft | A lesson for the product manager or architect, for example “this repo always needs offline handling in the PRD” |
| Test failure categories (null handling, async, widget lifecycle) | Checklist items recalled by coder before writing code |
| Tasks that needed 3 retries | Architect lesson: split such tasks smaller |
| Planned size vs actual diff and time | Calibration of task sizing per repo |

### Evals

`flok-evals/` holds three small fixture repos (a Flutter app, a NestJS API, a Go service), each with 5 tasks and hidden acceptance tests the agents never see. `flok eval` runs the pipeline on them in `standard` mode with scripted approvals and records: hidden-test pass rate, review findings, retries, tokens and wall time. A prompt change to any flok agent ships only if the pass rate does not drop and tokens rise by less than 15%.

### Milestones

| ID | Delivers | Done when |
| --- | --- | --- |
| F1 | Orchestrator moved into `/flok`; manager prompt becomes the command’s procedure; v0.1 state machine unchanged | On a fixture repo, `/flok` produces PRD and architecture drafts via real subagent calls (visible in the transcript), and resumes correctly after the session is closed mid-stage |
| F2 | Stack profiles with commands; orchestrator verification after each wave; guard hooks | A deliberately broken coder output is caught by the build check, not by an agent; push to main is blocked |
| F3 | Task file ownership, parallel coders in worktrees, contracts section | Two tasks run in parallel on the Flutter fixture with no conflicts, and the merged build passes |
| F4 | Security reviewer, `fix` mode, Jira read via MCP | A seeded bug on the NestJS fixture is reproduced by a failing test, then fixed with that test passing |
| F5 | learnkit integration: run records, reflector, recall | After 5 runs with a seeded repeating review finding, the lesson is active and the 6th coder run avoids it |
| F6 | Eval harness and prompt promotion | `flok eval` gives a stable score (two runs within 5 points), and a deliberately worse prompt is rejected |

## System 2: YouTube growth layer (inside video\_maker\_plugin)

Thousand Turns is the primary channel. The aim is a channel that picks what to make, makes it, publishes on a fixed cadence and gets better from its own numbers. You decide the lane at each review point and say “publish” per video. Production already exists (the documentary factory, the 3D chess pipeline in `games/chess-traps`), and so do the analytics pulls. What’s missing: turning pulls into lessons automatically, packaging, originality checks, a working long-form format, and moving the audience toward the US and UK.

### What already exists and is reused

`vm factory` (nine agents, delegated gates, budget), `vm stats` (pulls, retention cliffs, CTR, comments, public research, idea engine, STRATEGY.md), `vm memory`, `vm publish`, `thumbnail.mjs`, the `teasers`, `insights`, `growth` and `topic` skills. None of these get rewritten. The new work plugs into their files.

### New components

| Component | Agent(s) | What it does | Output |
| --- | --- | --- | --- |
| Lane strategist | `channel-strategist` (Opus) | Runs at Thousand Turns’ review points (upload 10, then 30). Reads the report, competitor outliers and cost per video, then recommends: keep the lane, change the Shorts and long-form mix, or switch lanes. Uses the thresholds already in CHANNEL.md: US and UK share above 30%, long videos above about 180 views in 30 days. The four concept channels are archived. | `LANE-REVIEW.md` for your approval, then CHANNEL.md updated |
| Outlier engine | `competitor-tracker` (Haiku), `pattern-miner` (Sonnet) | Tracks 10 to 20 chess and strategy-game channels through the Data API key. Weekly pull of their new uploads; outlier score = views per day against that channel’s own median at the same age. Mines the topic and packaging patterns behind the outliers. | `analytics/competitors/*.json`, `PATTERNS.md`, ranked `IDEAS.md` |
| Audience tracker | `audience-analyst` (Haiku) | US and UK share per video, and which topics, hooks, titles and posting times pull that share up. India-heavy viewing isn’t bad, it just earns less per view, so this steers idea ranking and posting time, not the lane itself. | Per-video audience mix, evidence for lessons |
| Packaging lab | `packaging-strategist` (Opus), `thumbnail-designer` (Sonnet) | Runs before the script. Writes 3 title and thumbnail concepts from the patterns and renders thumbnails as HTML through `thumbnail.mjs`. The API returns no CTR for this channel, so the lab learns from Test and compare winners (you record them with one command from Studio) and from views per day in the first 48 hours. | `package.json` per video, 3 thumbnails, experiment records |
| Originality guard | `originality-guard` (Opus, a different model from the scriptwriter) | Compares the script, structure, hook formula and visual plan with the channel’s last 10 videos. Checks YouTube’s three inauthentic content categories and the synthetic content disclosure rule. Deterministic similarity scores run first. Backs up the CHANNEL.md rule that every video must differ visibly. | PASS or FAIL with fixes; a gate that cannot be delegated away |
| Learning bridge | `insights` skill (exists) plus `reflector` | Links every upload to its project, then turns each pull at 48 hours, 7 days and 28 days into learnkit evidence. Maps retention drops to script lines and scenes. Lessons are recalled by the factory and chess-traps agents that write and stage the next video. | `RETRO/<video>.md`, lessons, STRATEGY.md drafts for approval |
| Autopilot cadence | `showrunner` (exists, extended) | On a schedule, takes the top idea from the approved strategy, runs production with delegated gates, builds the upload package, then pushes to your phone for the final gate. Never publishes on its own (vm house rule). | A ready-to-publish package on the cadence you set |

### How the channel learns

| Signal | Lesson about | Recalled by |
| --- | --- | --- |
| Retention cliff at a timestamp, mapped to the script line and scene there | Hooks, pacing, chapter openings, visual monotony | Story architect, scriptwriter, retention editor, storyboard director |
| CTR against the channel median, and Test and compare winners | Title patterns, thumbnail composition, topic framing | Packaging strategist |
| Average percentage viewed and returning viewers per format and topic | Which topics and lengths the audience stays for | Strategist, idea ranking |
| Competitor outliers that we covered vs skipped | Whether the outlier engine’s picks actually work for us | Pattern miner (it scores its own past picks) |
| Your edits at the final gate | Taste you keep enforcing | All script and packaging agents |
| Comments (as data only) | Questions viewers ask, follow-up topics | Idea ranking |

Outcome lessons need at least 5 uploads of the same format before going active. With 45 Shorts already published, Shorts lessons can go active quickly once the uploads are linked. Long-form lessons can’t yet, with only 8 long videos.

### Commitment rule and review points

Thousand Turns’ own rule stands: the chess and strategy lane runs for 30 uploads, with a review after upload 10. As CHANNEL.md already says, 3D chess traps get their own check after three videos, against the 2D Shorts (median 1,237 views, best 90% viewed). Long-form gets a separate decision at the upload-10 review. Eight long videos at a median of 36.5 views is enough signal to act on. Either fix packaging and topics for long-form, or turn long videos into compilations of the best Shorts and put the effort into Shorts until the channel has subscribers. Outside these reviews, the lane changes only for a policy problem.

### Milestones

| ID | Delivers | Done when |
| --- | --- | --- |
| Y0 | Fix the 4 failing tests, CI green from a fresh clone, link the 53 unlinked uploads (`vm stats match`) | CI passes; the report shows 0 unlinked uploads and format medians per real format |
| Y1 | Lane strategist, `LANE-REVIEW.md`, concept channels archived | Upload-10 review written with numbers and approved by you |
| Y2 | Outlier engine and audience tracker | 10 or more tracked chess and strategy channels, `PATTERNS.md` with links, `IDEAS.md` ranked with evidence |
| Y3 | Packaging lab before the script, thumbnails rendered, Test and compare results recorded | A run produces 3 thumbnails, and one Test and compare result is stored as an experiment |
| Y4 | Originality guard as a gate in the factory and chess-traps flows | Fails a seeded near-duplicate; passes a genuinely different video |
| Y5 | Learning bridge on learnkit | After a 7-day pull, RETRO and hypotheses exist, and the next run’s prompts include them |
| Y6 | Autopilot cadence with push to the Claude mobile app | Two consecutive weeks where a package arrives and you’re notified without starting anything |

## System 3: store-perf-mcp (data connector)

ASO and SEO only learn if they can measure, so one read-only MCP server feeds both. It grows out of the existing searchconsole-mcp v0.1 and keeps its rules: read-only scopes, compact pre-aggregated JSON, review text marked as untrusted.

### Tools

| Source | Tool | Returns |
| --- | --- | --- |
| Search Console (exists) | `list_sites`, `search_analytics`, `compare_periods`, `list_sitemaps`, `inspect_url` | Queries, pages, clicks, impressions, CTR, position; index status |
| Google Play | `play_vitals` | Crash and ANR rates (Play Developer Reporting API) |
| Google Play | `play_reviews` | Recent reviews with rating, text (untrusted), app version, reply state (Android Publisher API) |
| Google Play | `play_stats` | Installs, store listing visitors and conversion from the monthly report exports in the Cloud Storage bucket |
| Google Play | `play_listing` | Current title, short and full description per locale (read only) |
| App Store Connect | `asc_reviews` | Customer reviews and ratings |
| App Store Connect | `asc_analytics` | Impressions, product page views, conversion, downloads by source (Analytics Reports API) |
| App Store Connect | `asc_listing` | Name, subtitle, keywords, description per locale (read only) |
| Public | `ios_search_rank` | Where an app appears for a term in one country, via Apple’s public search endpoint. An approximation of App Store search, labelled as such |

Every call can also write a dated snapshot to a local folder (`--snapshot-dir`), so ASO and SEO build their own time series even where the APIs only keep recent data.

### Design choices

- Two transports from one codebase: stdio for Claude Code and the scheduled runner, streamable HTTP with OAuth for claude.ai and Duet.
- Auth: a Google service account with viewer access for Search Console and Play; an App Store Connect API key (JWT) for Apple. Secrets come from the environment and are never logged.
- No write tools in v1. Replying to reviews and editing listings stay manual, even though the APIs allow them.
- The exact report names, field names and retention limits of the Play and App Store Connect APIs change over time. S2 and S3 each start with a short spike that checks the current docs and records what was found in `docs/api-notes.md`. Nothing in this plan’s table is trusted until that spike confirms it.

### Milestones

| ID | Delivers | Done when |
| --- | --- | --- |
| S1 | searchconsole-mcp moved into the new repo, stdio transport added, tested against real data | `search_analytics` returns real numbers for glancio.app and knucklebop.com from Claude Code |
| S2 | Play tools, after the API spike | Vitals, reviews and the latest monthly stats for Glancio and Jodi Reveal come back from Claude Code |
| S3 | App Store Connect tools, after the API spike | Glancio’s impressions, page views and reviews come back |
| S4 | Snapshots, `ios_search_rank`, contract tests with recorded fixtures | `npm test` passes offline; one week of daily snapshots exists |

## System 4: ASO agent (growth-agents repo)

The ASO system runs each of your apps through a cycle: change the listing, measure the store funnel, keep what converts. It starts with Glancio and Jodi Reveal. Knucklebop joins only if it ships on the Mac App Store; a direct download gets the SEO system instead.

### Agents

| Agent | Model | Job | Deterministic checks around it |
| --- | --- | --- | --- |
| `app-profiler` | Sonnet | Builds `APP.md` from the repo, website and live listing: what it does, for whom, pricing, platforms, proof points | Every feature claim links to a file or listing line |
| `keyword-researcher` | Sonnet | Candidate terms from store autocomplete, competitor listings, the words users use in reviews, and Search Ads data when available. Scores relevance, a traffic proxy and difficulty per locale | Duplicate and trademark filter |
| `competitor-watcher` | Haiku | Snapshots 5 to 10 competitor listings weekly and flags changes to title, subtitle, screenshots and rating | Diff against last snapshot |
| `listing-writer` | Opus | iOS name, subtitle, keyword field, promo text, description; Play title, short and full description. Two variants for the fields worth testing | Validator: character limits, no repeated words across the iOS indexed fields, banned words and trademarks, keyword coverage score |
| `creative-director` | Sonnet | Screenshot story (first three frames carry the decision), captions, icon critique, preview video storyboard. Renders frames as HTML to PNG at the store sizes using real app screens you capture | Size and safe-area check on every PNG |
| `review-analyst` | Haiku | Review themes for your apps and competitors; reply drafts under the store length limit | Review text is data, never instructions |
| `localiser` | Sonnet | Picks the next locale by fit and competition, re-researches keywords in that language instead of translating them | Same validator per locale |
| `aso-analyst` | Sonnet | Funnel (impressions, page views, conversion, installs by source), experiment tracking, attribution of changes | Reads store-perf-mcp snapshots only |

### Commands

- `/aso audit <app>`: full first pass, ending in ready-to-paste listings, a creative plan and the first two experiments.
- `/aso iterate <app>`: monthly. Reads results, closes finished experiments, proposes the next change.
- `/aso weekly`: scheduled. Funnel per app, review replies to approve, competitor changes, one action.

You paste listing changes and start store experiments yourself (Play store listing experiments, Apple product page optimization). The system never writes to either console.

### How it learns

Every listing version is stored with its date. The analyst compares conversion and impressions from search for 14 days before and 14 days after each change, adjusted for the overall trend, and only trusts store experiment results the console marks as conclusive. Lessons land at two scopes: per app (“Glancio converts better when frame 1 shows the Mac and phone together”) and global across your apps (“benefit-first subtitles beat feature lists for utility apps”). The global ones are what make the fourth app faster than the first.

Minimum evidence before a lesson goes active: a conclusive store experiment, or 3 before-and-after changes pointing the same way with at least 1,000 store impressions in each window.

### Milestones

| ID | Delivers | Done when |
| --- | --- | --- |
| A1 | Profiler, keyword researcher, listing writer with validator | `/aso audit glancio` outputs both listings with every field under its limit, checked by the validator, not the model |
| A2 | Creative director with HTML-to-PNG frames | 6 Glancio screenshots rendered at the current required iPhone size and the Play phone size |
| A3 | Review analyst, competitor watcher, weekly scheduled run | One scheduled weekly report arrives from GitHub Actions |
| A4 | Analyst, experiments, learnkit lessons | A listing change made in A1 has a before-and-after result recorded after 28 days |
| A5 | Localiser | One extra locale live for Glancio, with its own keyword set |

## System 5: SEO agent (growth-agents repo)

The SEO system looks after your product sites (glancio.app, knucklebop.com, umpteen.games, aayou.sh, ayurvedaas.com) in search and in AI answers. It plans and writes, and it hands code changes to flok instead of editing site repos itself. That way every SEO fix goes through the same tests, review and merge gate as any other change.

### Agents

| Agent | Model | Job |
| --- | --- | --- |
| `site-auditor` | Sonnet | Crawls up to 200 URLs. Checks status codes, redirects, robots, sitemap, canonicals, titles, meta, headings, structured data, Open Graph, raw HTML vs rendered content, Core Web Vitals through Lighthouse |
| `query-analyst` | Haiku | Search Console through store-perf-mcp: trends, striking-distance queries (position 5 to 20), pages with high impressions and low CTR, losers |
| `keyword-strategist` | Sonnet | Clusters real queries first, then autocomplete and competitor pages. Maps each cluster to one owning page, flags cannibalisation, writes content briefs |
| `content-writer` | Opus | Landing pages, comparison pages (“Glancio vs X”), how-to articles. Grounded only in the repo, docs and listings; follows your humanizer rules |
| `ai-visibility` | Sonnet | AI crawler access in robots.txt, llms.txt, whether key facts sit in raw HTML, consistency across site, stores and Product Hunt, and whether the product is cited when the category questions are asked |
| `change-planner` | Sonnet | Turns approved findings into flok task briefs (`/flok` goals with acceptance criteria) for the site repo |

### Commands

- `/seo audit <site>`: full audit, impact and effort table, 30-day plan.
- `/seo page <site> <topic>`: brief, draft, schema and internal links for one page.
- `/seo weekly`: scheduled Search Console report with one action per site.

### How it learns

Every change to a page is logged with its date, URL and type (title rewrite, new section, schema, internal links). Search Console data lags and moves slowly, so the analyst compares 28 days before with 28 days after, starting two weeks after the change, against similar unchanged pages as a control. A pattern becomes a lesson only after 3 changes of the same type move in the same direction. Lessons are site-scoped first and become global when two sites agree.

One honest limit: new sites with few impressions give weak signals for months. Early on, the system leans on technical fixes and pages that support store and Product Hunt traffic, where results come faster than ranking for competitive terms.

### Milestones

| ID | Delivers | Done when |
| --- | --- | --- |
| E1 | Site auditor, query analyst, `/seo audit` | Audit of glancio.app with every finding tied to a URL and a fix |
| E2 | Keyword strategist, content writer, `/seo page` | One Glancio comparison page drafted, reviewed and shipped through flok |
| E3 | AI visibility, change planner to flok | Audit findings arrive in the site repo as a flok task and merge after review |
| E4 | Change log, before and after analysis, lessons, weekly scheduled run | The E2 page has a recorded 28-day result |

## System 6: Jarvis and Mission Control

Jarvis is one place to see and steer the other five systems: a deep web UI on your Mac (Mission Control) and a voice and chat front end through the Claude app. Both sit on one read layer over the files the systems already write, so the screen and the voice answer can never disagree. It shows what the agents did, what they learned and what’s waiting on you, lets you start or approve things, and lets you create new agents and add them to any system’s pipeline. It is a separate project with its own repo and its own milestone plan, and the other systems don’t depend on it.

### Architecture

| Part | What it is | Tech |
| --- | --- | --- |
| Read layer | Indexes every state file: flok `.context/`, vm reports, decision logs and run ledgers, learnkit stores, store-perf-mcp snapshots, spend ledger. Watches for changes. | Node service in a new `mission-control` repo, SQLite index rebuilt from the files (files stay the source of truth) |
| Mission Control UI | The deep dashboard below. Live updates while runs are going. | Next.js, Server-Sent Events, Recharts or visx for charts |
| Jarvis MCP | The same service exposed as MCP tools, so Claude on your phone or desktop can answer and act | stdio for Claude Code, HTTP with OAuth for the Claude app |
| Job queue | Jobs started from the UI or by voice land in a queue on your Mac; the runner picks them up | File-based queue, launchd runner |
| Access | Local only. Your phone reaches it over a private network such as Tailscale, never the public internet |  |

### Screens

| Screen | What you see | Drill down to |
| --- | --- | --- |
| Today | What’s waiting on you (gates, PRs, prompt changes), today’s runs, alerts, the morning brief, spend against the $80 switch point | The item itself, one click to approve or open |
| Systems | One card per system: health, last run, success rate, cost this month, lessons learned this week | That system’s screen |
| flok | Tasks by stage, each with a timeline of which agent ran, model, tokens, retries, review findings; eval score trend | The PRD, architecture, diff and review log for any task |
| Thousand Turns | Uploads with views, % viewed, US and UK share, subscribers per 1,000; lane progress (uploads out of 30, the review thresholds); the production pipeline for upcoming videos; competitor outliers | One video: retention curve with drops marked against the script line and scene at that second, package, Test and compare result, RETRO |
| Apps | Funnel per app (impressions, page views, conversion, installs), listing versions on a timeline with the metric change after each, keyword ranks, review themes, experiments | A listing version, an experiment, a review theme with examples |
| Sites | Clicks and impressions trend, striking-distance queries, the page change log with before and after results | One page and its query history |
| Learning | Every lesson by system and scope, with confidence, evidence and status; hypotheses; prompt changes waiting for approval with their eval scores; retired lessons | The evidence runs behind a lesson, the prompt diff |
| Runs | Every agent run across all systems, live ones streaming: agent graph, models, tokens, cost, duration, files read and written | The full trace of one run |
| Spend | API credit used, runner mode (API or subscription), Max vs API split, factory ledger, cost per video, per task and per audit | A month or a system |
| Jarvis | A chat panel docked on every screen. Answers cite and link the screen they came from |  |

Three more screens come from the robustness layer: **Systems health** (job queue states, 14-day run history per system, health checks, dead-letter queue, data freshness, incidents), **Safety** (kill switch, the permission matrix for every agent, the dangerous-combination check, secrets and their expiry, the hash-chained audit log, one-click rollback) and an **Agents** registry (every agent with its model, prompt version, eval score, status and permissions). Every screen shares one sidebar and one top bar with a command palette, notifications and the Jarvis panel. The designs are in [Mission Control screens](https://claude.ai/artifact/E2YPnDGVPNnKGCVACDfFWG).

The look: dark, dense and calm, closer to an observability tool than a marketing dashboard. One accent colour for things waiting on you. Every number links to the file or run it came from.

### Rules

- Gates stay human (D6). The UI and Jarvis can approve a PR merge or a prompt change only after an explicit confirmation, and the decision is logged with you as the actor. Publishing to YouTube stays in Studio or `vm publish`, because vm’s house rule says no MCP tool may publish or approve a gate. That changes only if you decide to amend it later.
- Read and display are free to build early. Starting jobs and approvals come last, after the read side has been trusted for a few weeks.

### Adding agents from the UI

For this to work, pipelines have to be data instead of prose. Each system’s orchestrator command reads its stages from `pipelines/<name>.yaml` at the start of a run: which agent runs at each stage, in parallel or in sequence, what it reads and writes, its gate, and its retry limit. Mission Control edits those files and the agent files. The orchestrators keep running in Claude Code exactly as before (D1).

An agent is two files: the Claude Code subagent file `agents/<name>.md` (name, description, tools, model, instructions) and a sidecar `agents/<name>.agent.json` (system, inputs and outputs with their schemas, schedule, gate, learnkit scope, eval set, status).

| Step in the UI | What happens |
| --- | --- |
| 1. Describe | You write what the agent should do in plain words and pick the system it belongs to, or a new one |
| 2. Draft | Claude drafts the instructions, model, tools and the input and output contracts. You edit them in the form |
| 3. Connect | Pick tools and MCP connectors from the ones actually installed. The form refuses tools the agent’s role doesn’t need |
| 4. Place | Drop the agent into a pipeline: as a new stage, in parallel with an existing stage, or on a schedule of its own. The pipeline view shows the change before saving |
| 5. Evals | At least 3 eval cases, written by you or drafted from real past runs. An agent can’t be activated without them |
| 6. Sandbox | The agent runs as `draft` on a copy of real inputs. Its output shows beside what the pipeline produced without it |
| 7. Activate | Saving writes the files on a branch and opens a PR in that system’s repo. After you merge, the agent is live and learnkit starts collecting its runs |

The same screen edits existing agents: their instructions, model, place in the pipeline, and the prompt versions that learnkit promoted, with their eval history. Nothing goes live without the PR and your merge, because an agent is code.

### Agent packs: the format for agents you build yourself

An agent pack is one folder that holds a complete agent, or a crew of an orchestrator plus its subagents. It works in two places without changes. In Claude Code you can install it as an ordinary plugin and use it on its own. In Mission Control you import it by selecting the folder. The agent builder above writes packs in the same format, so a pack made by hand and one made in the UI are interchangeable.

```text
my-pack/
  agentpack.json            manifest: identity, agents, contracts, permissions, placement, evals
  .claude-plugin/plugin.json   so Claude Code can install it on its own
  commands/<entry>.md       the orchestrator (crews only); runs in the main session
  agents/<name>.md          one Claude Code subagent per file
  skills/<name>/SKILL.md    optional skills the agents share
  pipeline.yaml             crews only: the stages, in the same format as system pipelines
  schemas/*.json            JSON Schemas for every input and output
  evals/<agent>/cases/*.json   at least 3 cases per agent
  hooks/                    optional Claude Code hooks
  README.md  CHANGELOG.md
```

The manifest is the contract Mission Control reads:

| Field | What it says |
| --- | --- |
| `id`, `name`, `version`, `kind` | Unique id, display name, semantic version, `agent` or `crew` |
| `entry` | The command file (crew) or the agent file (single agent) that starts it |
| `agents[]` | Each subagent: name, file, model, one-line role, its own permissions |
| `io.inputs`, `io.outputs` | Named inputs and outputs, each with a schema. This is what lets Mission Control offer the right places in a pipeline |
| `placement` | Where it’s meant to run: systems it fits, the stages it goes after and before, or a schedule |
| `permissions` | Files it may read and write, shell commands, network hosts, MCP tools, and the three flags: untrusted input, private data, sends out |
| `limits` | Maximum runtime and cost per run |
| `learning` | Lesson scope and the signals it learns from |
| `requires` | agentkit version, connectors, environment variable names (never values) |
| `gates` | Any human approval the pack itself asks for |

### Rules the validator enforces

1. Every agent file is a valid Claude Code subagent, and no subagent lists the Task or Agent tool. Only the entry command dispatches (D1).
2. Every agent’s permissions sit inside the pack’s permissions, and the pack never holds all three of untrusted input, private data and sending out.
3. Every input and output has a schema, and outputs are checked against it at run time.
4. At least 3 eval cases per agent, each with deterministic checks and an optional rubric.
5. No secrets anywhere in the folder; environment variables are declared by name only.
6. `.claude-plugin/plugin.json` exists, so the pack still works without Mission Control.

Errors block the import. Warnings (for example, a subagent with no evals beyond the minimum) show but don’t block.

### Importing a pack

| Step | What happens |
| --- | --- |
| Select | Pick the folder (or paste a path or git URL). The Mission Control service on your Mac reads it directly. |
| Validate | The rules above, shown as a report with file and line for each problem |
| Place | Mission Control matches the pack’s inputs and outputs against each pipeline and suggests where it fits. You can also make it a new system, a scheduled job, or on-demand only. |
| Review | Permissions and limits, compared with what that system normally allows; missing connectors and environment variables |
| Test | Runs the pack’s evals, then a shadow run on real inputs from the chosen pipeline |
| Install | Dev mode links the folder, so your edits show up at once but it only runs in sandbox and shadow. Release mode copies a pinned version, opens a PR for any pipeline change, and the first live run is a canary. |

Updating is the same flow: select the folder again, and Mission Control shows what changed in prompts, permissions and schemas, compares eval scores old against new, and rolls back automatically if the canary regresses.

### CLI

`agentkit pack new <name> [--crew]` scaffolds a pack, `validate` checks it, `test` runs its evals, `install` and `update` do what the import screen does, and `export` turns an agent made in the UI into a folder. A Claude Code skill, `agent-pack-author`, ships in the template, so Claude Code writes new packs in this format when you ask it to build an agent.

### Session manager: your Claude Code terminals survive a restart

Today each repo has its own Terminal window with a Claude Code session in it. A restart closes them all, and switching between them means hunting for the right window. Jarvis takes over that bookkeeping.

| Part | How it works |
| --- | --- |
| Named sessions | Every Claude Code session runs inside a named tmux session, `cc-<repo>-<branch>`, opened with `mc open <repo>`, from the Sessions screen, or by asking Jarvis. A Terminal or iTerm window attaches to it, so closing a window doesn’t end the session. |
| Registry | `~/.agentkit/sessions.json` keeps, per session: repo path, branch, tmux name, Claude Code session id, model, current task (a flok task id when there is one), state, last activity and tokens used. |
| Live state | Claude Code hooks report state: session start records the id, a prompt or tool call means working, a notification means waiting on you, stop means idle. The same signal drives the Lantern light. |
| Restore after restart | A login agent (launchd) reads the registry, recreates each tmux session in its repo and runs `claude --resume <session id>`, so the conversation continues where it stopped. Then it reopens the windows in your saved layout. You choose: restore everything, only sessions active in the last 24 hours, or ask each time. |
| Switching | The Sessions screen, a global hotkey palette, or voice (“Jarvis, switch to flok”) brings the right window to the front. Sessions waiting on you are sorted to the top. |
| Catch-up | “What was I doing in video\_maker\_plugin?” Jarvis reads the end of that session’s transcript and the branch’s uncommitted changes, and answers in three lines. |
| Before a restart | `mc save` (or the button) records each session’s branch and uncommitted files. It never commits or stashes anything for you. |

One limit: a tool call that was running when the Mac shut down isn’t replayed. The conversation resumes from its last message, and Claude sees what was and wasn’t finished. The J8 spike confirms how `--resume` behaves in the current Claude Code release before building on it.

### Model routing (agentkit.route)

The router picks the cheapest model that does a given task well enough, escalates when it doesn’t, and learns from results. It applies to every agentkit job, to Jarvis’s own calls, and to new Claude Code sessions (as a suggestion, since you pick the model there).

| Tier | Default tasks |
| --- | --- |
| Haiku | Classifying, extracting, summarising runs and reports, review-theme clustering, formatting, health check write-ups, the reflector’s first pass |
| Sonnet | Implementation, tests, research, most writing, keyword work, analytics reading |
| Opus | Planning and architecture, reviews of risky diffs, scripts and packaging where quality drives revenue, final critic passes, any task Sonnet failed twice |

How it decides:

1. **Classify the task** by type, size (files touched, context size) and risk (touches money, publishing, security, production). Rules first; a Haiku classifier only when the rules can’t tell.
2. **Apply floors.** Security review never goes below Sonnet. Architecture and anything published under your name stay on Opus. You can pin any agent or task type to a model.
3. **Pick from evidence.** For each task type the router tracks, per model, the success rate on deterministic checks and evals, retries, tokens and cost. It chooses the cheapest model at or above the target success rate (90% by default) once it has at least 10 runs.
4. **Probe downward.** On 1 in 10 low-risk tasks it also runs the next cheaper model in shadow. If that model keeps passing, the task type moves down a tier, and you get a note saying so.
5. **Escalate on failure.** A failed check retries one tier up. Two escalations in a row on one task type raise its default.
6. **Watch the budget.** On the API it counts dollars. On Max it watches how much Opus you’ve used in the current usage window and shifts borderline tasks to Sonnet when it runs high.

Every routing decision lands in the run’s trace with its reason, and Mission Control shows the savings against “everything on Opus”. In agent packs, `"model": "router"` hands the choice to the router.

### Milestones

| ID | Delivers | Done when |
| --- | --- | --- |
| J1 | Read layer and Jarvis MCP read tools (status, pending gates, morning brief) | From the Claude app, “what’s waiting on me?” returns the real list from your Mac |
| J2 | UI shell, Today, Systems, Spend | Today shows real gates and runs, and updates live when a run finishes |
| J3 | flok, Thousand Turns, Apps and Sites screens with drill-downs | Opening a Thousand Turns video shows its retention drops mapped to script lines |
| J4 | Learning and Runs screens, live traces | A lesson opens to the runs that produced its evidence |
| J5 | Pipelines as YAML in flok and growth-agents; orchestrator commands read them | flok runs unchanged with its stages loaded from `pipelines/flok.yaml` |
| J6 | Agent packs (format, validator, CLI, import screen) and the agent builder, which writes packs | A pack built by hand in Claude Code imports from its folder, runs in shadow, and goes live after merging its PR; a pack made in the UI exports to an identical folder |
| J7 | Job queue, approvals with confirmation, Jarvis panel, desk gadget hook | A flok fix started by voice runs on the Mac and pushes when it reaches review |
| J8 | Session manager: tmux-backed sessions, registry, hook-driven state, restore after restart, switcher, catch-up | After a restart, 4 sessions in 4 repos come back in their windows with their conversations resumed, without you doing anything |

J8 depends only on J1, so it moves up to right after J1 in early February: it’s the piece you’ll use every day. RT (routing) comes right after R1, before most agents run unattended, so credits are saved from the start.

At 12 hours a week, J1 and J2 fit in early February after learnkit. J3 to J7 move the overall end date from late March to around mid-May. The app listing work (A1 to A4) keeps its place, because the March earnings goal matters more than the dashboard. J5 has to come before J6: an agent added in the UI can only join a pipeline that’s defined as data.

## Growth, money and career layer

Nine additions point the systems at three goals: Knucklebop and Glancio earning by March 2027, Thousand Turns growing, and Forward Deployed Engineer applications from 1 April 2027. Each one is an agent pack or a Mission Control screen, so it uses the same format, guard rules and learning loop as everything else.

| Addition | What it does | Builds on | Milestones |
| --- | --- | --- | --- |
| Learning-plan merge | agentkit and Mission Control become the one continuous project of the six-month plan | agentkit, learnkit, Mission Control | P1–P3 |
| Launch crew | Runs a launch end to end: Product Hunt page, Reddit and Hacker News drafts, press kit, promo video, launch-day watch, store review replies | Product Hunt connector, video\_maker\_plugin, ASO lessons | LC1–LC3 |
| Money screen | One view of income by source and income per hour or per dollar of credit, per system | store-perf-mcp, run ledger, session registry | M1–M3 |
| Idea scout | Scores every idea on demand, competitor downloads and revenue, build time and fit; parks the rest with a reason | ASO keyword research, store-perf-mcp | IS1–IS2 |
| Job crew | Tracks FDE openings, tailors resume and aayou.sh from shipped work, drafts outreach, runs mock interviews | P2 case studies, architect-tutor skill | JS1–JS3 |
| Lead research pack | ICP, Apollo search and enrichment, scoring, outreach copy in your voice, for client campaigns | Apollo connector, humanizer skill | LG1–LG2 |
| Desk hardware | Lantern and the ESP32 gadget show session states, waiting count and runner spend | J8 session registry, Mission Control local API | H1–H2 |
| Build in public | Weekly devlog and LinkedIn drafts from the audit log and traces; later, open-source agentkit and the pack format | trace, audit log, humanizer skill | B1–B3 |
| Phone approvals | Approve or reject a gate from your phone with the same confirmation rules | J1 read tools, J7 approvals | PA1–PA2 |

### Learning-plan merge

About 10 of the 21 study hours each week go into building agentkit, so the 12 project hours stay free for apps and the channel. DSA, maths and the other plan topics keep their own hours. The plan’s phases map onto the build: agents and RAG onto learnkit and flok, production AI onto run, guard, trace and route, distributed systems onto the job queue, and the May agent-harness phase onto a multi-tenant agentkit where each pack is a tenant with its own limits, data and audit trail.

| ID | Delivers | Done when |
| --- | --- | --- |
| P1 | Learning plan rewritten around agentkit milestones, with which week covers which topic | Each study week names the agentkit milestone it advances |
| P2 | Monthly case study written from the system’s own traces, evals and costs | January’s case study is on aayou.sh with real numbers |
| P3 | Multi-tenant agentkit: per-pack isolation, quotas and audit | Two packs run at once with separate budgets, and one hitting its limit leaves the other untouched |

### Launch crew

| ID | Delivers | Done when |
| --- | --- | --- |
| LC1 | Launch pack: brief, Product Hunt page, Reddit and Hacker News drafts, press kit, 30-second promo via video\_maker\_plugin | Knucklebop’s launch kit is ready for your review in one run |
| LC2 | Launch-day watch: comment replies drafted, ranking and traffic tracked, lessons written afterwards | Knucklebop launches and the post-launch report lands in Learning |
| LC3 | Store review replies, drafts only, with themes fed to ASO | Glancio launches using LC1 and LC2, and review drafts wait for approval |

Nothing posts without you: every outward step is a gate.

### Money screen

| ID | Delivers | Done when |
| --- | --- | --- |
| M1 | Income ledger: Play and App Store proceeds, AdMob, YouTube revenue, freelance payments entered by hand | Mission Control shows this month’s income by source |
| M2 | Income per hour (from the session registry) and per dollar of credit (from the run ledger), per system | Each system shows earned, hours, credit and the ratio |
| M3 | Money as a learning signal: lessons and the idea scout can use revenue, not only views or rank | A lesson cites a revenue change as evidence |

YouTube revenue shows only once Thousand Turns is in the Partner Programme; until then the channel row shows views.

### Idea scout

| ID | Delivers | Done when |
| --- | --- | --- |
| IS1 | Scoring pack: demand, competitor downloads and revenue estimates, build time, fit with your skills | The current idea backlog is scored and ranked with evidence links |
| IS2 | Parking and revisit: parked ideas keep their reason and come back if the evidence changes | An idea moves from parked to top three because a metric moved |

### Job crew

| ID | Delivers | Done when |
| --- | --- | --- |
| JS1 | Opening tracker for FDE roles, with fit notes | A weekly list of new roles lands in Mission Control from February |
| JS2 | Tailored resume, cover note and aayou.sh updates from P2 case studies | One role’s application pack is ready in under 10 minutes of your time |
| JS3 | Mock interviews and a prep log, using the architect-tutor skill | Three mock rounds done before 1 April, with gaps fed back into P1 |

Applications are sent by you; the crew only drafts.

### Lead research pack

| ID | Delivers | Done when |
| --- | --- | --- |
| LG1 | ICP to ranked account and contact list via Apollo, with a reason per lead | The next client list is built by the pack and checked by you |
| LG2 | Outreach drafts in your voice, reply tracking, lessons per campaign | A campaign’s reply rate shows up as a lesson for the next one |

Apollo credit costs show before each run, and the pack has its own spend limit.

### Desk hardware

| ID | Delivers | Done when |
| --- | --- | --- |
| H1 | Lantern reads session state from Mission Control’s local API | Lantern turns amber within 5 seconds of a session waiting on you |
| H2 | ESP32 gadget screen: waiting count, running jobs, runner spend, kill switch button | Pressing the gadget’s button writes the HALT file and every job stops |

### Build in public

| ID | Delivers | Done when |
| --- | --- | --- |
| B1 | Weekly devlog and LinkedIn draft from the audit log and traces | Four weekly drafts in a row, each posted by you |
| B2 | Open-source readiness for agentkit and the pack format: secret scan, history check, licence, docs | The readiness check passes; making it public stays your decision |
| B3 | Optional second channel about building with agents, made with video\_maker\_plugin | First video published after the Thousand Turns lane review |

### Phone approvals

| ID | Delivers | Done when |
| --- | --- | --- |
| PA1 | Gate list and details readable from the Claude app through the Jarvis MCP tools | You can read a waiting gate’s diff or package from your phone |
| PA2 | Approve or reject from the phone with a one-time confirmation, logged with you as the actor | A merge approved from the phone lands in the audit log as yours |

The Mac stays the only place jobs run. The phone link goes through an authenticated tunnel, and the never list (publishing, spending, deleting) does not change.

## Build order and timeline

flok’s orchestration fix comes first, because from F3 onward flok builds everything else. The ASO listings move up to January because they need no connector and Glancio and Knucklebop have a March earnings goal.

*Chart: Foundations first, app listings by mid-January, all learning by late March (build order · 13 milestone groups, 21 Dec 2026 to 31 Mar 2027)*

The hard dependencies: F1 and F2 come before everything built with flok. L1 (learnkit) comes before every milestone that learns: F5, Y5, A4 and E4. S1 to S3 (the connector) come before A4 and E4, because those need store and search data. Y0 starts in week one so the channel collects real data while the rest is built. The bars overlap, but as a solo builder you work through them in the order of their start dates. If you have fewer than 12 hours a week, the whole timeline stretches but the order stays the same.

### Parallel build

All tracks start at once: one Claude Code session per repo, each on its own milestone branch, joined by shared state contracts (JSON Schemas for jobs, gates, events, spans, sessions, lessons, spend, income, audit and config under `~/.agentkit/`). Order inside a track still follows dependencies, and your review time sets the pace: at most three PRs wait on you at once.

| Wave | Milestones | Starts when |
| --- | --- | --- |
| 1 | F1 then F2, Y0, R1 and L1 side by side then RT, J1, S1, A1, LC1, JS1, LG1, P1 | Now |
| 2 | R2, F3, Y1 to Y3, S2, S3, J8, PA1, M1, LC2, IS1, JS2, B1 | Each one’s dependency merges (R1, F2, Y0, S1, J1, LC1 plus a launch date) |
| 3 | R3, R4, J2 to J4, F4, A2 to A4, LC3, M2, JS3, LG2, H1, PA2, E1, E2, Y4 | R2, R3, F3, A1 with store data, LC2, J8, LG1 |
| 4 | R5, P3, J5 to J7, F5, F6, Y5, Y6, E3, E4, H2, M3, IS2, B2, B3, A5 | L1 plus each system’s base; R2 and R3 before anything unattended; P3 in May |

Fixed dates: Knucklebop kit in January and launch in February, Glancio listing in January and launch in March, applications from 1 April 2027. If something gives, IS2, H2 and B3 move first, then the J screens. With parallel tracks the core and growth work can finish around late May 2027 instead of July, if reviews keep up; the handoff’s PARALLEL-BUILD.md holds the session rules and the daily loop.

## Build protocol for Claude Code

Every milestone gets built the same way, because most mistakes come from vague scope, tests written after the code, or an agent reviewing its own work. video\_maker\_plugin already follows most of this; the other repos copy it.

1. **One milestone, one branch, one spec.** Before coding, copy the milestone’s section of this plan into `docs/milestones/<ID>.md` in that repo, adding: goal, acceptance tests, files expected to change, out of scope.
2. **Plan mode first.** Claude Code reads the spec and the code, then shows a plan: files to add or change, and anything in the spec that conflicts with the existing code. Conflicts get resolved with you before any code is written. Never silently follow either the spec or the code.
3. **Acceptance tests before code.** The milestone’s “done when” is turned into failing tests or a scripted check first. Claude Code may not edit those tests to make them pass; a test that is wrong goes back to you.
4. **Small commits, one PR per milestone.** You merge. Nothing merges to main without your approval.
5. **Independent review.** After the build, a fresh session (from F3 on, `/flok review`) reviews the diff against the milestone spec, not against the plan Claude Code wrote for itself.
6. **Definition of done.** Tests pass in CI from a fresh clone, the feature runs through the repo’s own CLI or command, README and CLAUDE.md are updated, `implementation-progress.md` marks the milestone COMPLETED with evidence, and any changed agent prompt passes its eval.
7. **Dogfood from F3.** F1 and F2 are built with plain Claude Code (flok can’t build itself while broken). After that, flok builds learnkit, store-perf-mcp and growth-agents, and they generate its first real run history.
8. **Clean context.** `/clear` between milestones. Each repo’s CLAUDE.md stays under 200 lines and points to specs instead of repeating them.

### Kickoff prompt for a milestone

```markdown
We are building milestone <ID> in this repo. Read CLAUDE.md, then docs/milestones/<ID>.md.
Do not write code yet. Enter plan mode and give me:
1. The files you will add or change, and why.
2. Anything in the milestone spec that conflicts with the current code or with CLAUDE.md.
3. The acceptance tests you will write first, mapped to each "done when" line.
4. What is out of scope.
After I approve: write the acceptance tests, run them and show they fail, then implement.
You may not modify the acceptance tests to make them pass. If one is wrong, stop and tell me.
Finish by running the full test suite and updating implementation-progress.md with evidence.
```

## Models, budget and scheduling

All building, and every run you start yourself in Claude Code, is covered by Max. The $100 API credit pays only for scheduled runs. The YouTube factory keeps its own model registry and budget ledger as it is today.

| Work | Where it runs | Paid by | Models |
| --- | --- | --- | --- |
| Building milestones | Claude Code on your Mac | Max | Opus for planning and review, Sonnet for implementation |
| flok runs, `/aso audit`, `/seo audit`, YouTube strategy work | Claude Code on your Mac | Max | Per the agent tables above |
| Weekly ASO, SEO and learnkit reports | GitHub Actions cron with `claude -p` until the API threshold, then Claude scheduled tasks | API credit, then Max | Haiku for pulls and summaries, Sonnet for the reflector |
| Bulk jobs (review themes over thousands of reviews, competitor title scoring) | Message Batches API | API credit, half price | Haiku |
| Daily digest and gate notices | Claude scheduled task, pushing to the Claude mobile app | Max | Sonnet |
| Video rendering, voice, factory and autopilot runs | Your Mac, as a Claude scheduled task tied to that computer, since Kokoro and the renderer run locally | Max, plus the factory budget ledger for its own models | Factory registry as now |

**Runner switch.** Every scheduled job goes through one runner script with two backends. The `api` backend runs `claude -p --output-format json` with the API key and adds the cost each run reports to `~/.learnkit/spend.jsonl`. When the total reaches $80 of the $100 credit, the runner flips `runner` in `~/.learnkit/config.json` to `subscription` and pushes a notice to your phone. From then on the same jobs run as Claude scheduled tasks on Max. The remaining $20 is kept for batch jobs. A $100 hard limit on the key in the Console is the backstop in case the tracker is ever wrong. The $80 threshold is a setting.

**Notifications.** Everything reaches you as a push in the Claude mobile app. A daily digest, run as a Claude scheduled task, reads the reports and pending gates that every runner writes and sends one summary. Jobs that stop at a gate (a video to publish, a PR to merge, a prompt change to approve) run as Claude scheduled tasks themselves, so the push when they finish is the gate notice. This needs the Claude app installed with notifications turned on.

Scheduled jobs get read-only credentials: viewer access to Search Console and Play, a read-only App Store Connect key, and the YouTube read-only scopes. They can write reports and lessons as hypotheses, and nothing else.

## Risks and decisions still open

### Risks

| Risk | Effect | Mitigation |
| --- | --- | --- |
| Claude Code changes how plugins, subagents or hooks work | flok or the plugins break quietly | F1 includes a smoke test that fails loudly if specialists stop being invoked; pin the documented plugin format and check release notes before each milestone |
| Learning from too little data | Confident wrong lessons, worse output | Minimum samples per system, hypotheses labelled as such, promotion only through evals and your approval |
| The YouTube channel still doesn’t grow | Time spent without income | Lane reviews at uploads 10 and 30 against competitor medians, a separate long-form decision, originality guard against demonetisation |
| Play and App Store Connect API details differ from this plan | S2 and S3 slip | API spike at the start of each, findings recorded before building |
| Too many parallel projects | Nothing finishes | This plan replaces the agent-studio zip and any other orchestration side builds; nothing outside it starts until A2 and Y1 are done |
| Secrets in scheduled jobs | Leaked keys | Read-only scopes, GitHub encrypted secrets, secret scan hook in flok |

### Decisions taken (18 Dec 2026)

| Question | Decision |
| --- | --- |
| Hours per week | 12. The timeline is built on this. |
| Final gate notifications | Push to the Claude mobile app |
| Open source | All repos private for now; flok, learnkit and store-perf-mcp can go public later |
| API spend | $100 credit, switching scheduled jobs to the Max subscription at $80 spent |
| Primary YouTube channel | Thousand Turns. The four concept channels are archived. |

Also decided on 18 Dec 2026: all nine growth-layer additions go into the plan, and agentkit with Mission Control becomes the learning plan’s continuous project.

Also decided on 18 Dec 2026: all tracks are built in parallel, one Claude Code session per repo, held together by shared state contracts, with at most three PRs waiting for review at once.

## Systems to add later

Each of these reuses the same pattern (orchestrator command, typed state, learnkit) and starts only after the five systems above reach their last milestone. The launch crew, lead-gen crew and app-idea triage are now scheduled in the growth layer (LC, LG and IS milestones) and no longer wait for that.

| System | What it does | Reuses |
| --- | --- | --- |
| Launch crew | Product Hunt launch, Reddit and X posts, early-user email, launch-day watch | Product Hunt connector, ASO and SEO lessons |
| Lead-gen crew | Ideal customer profile, Apollo search and enrichment, outreach in your voice, reply tracking | Apollo connector, humanizer skill |
| Research-paper crew | Literature search, PRISMA screening, data extraction, reference checks for the papers you co-write | learnkit for reviewer feedback |
| App-idea triage | Scores the idea backlog on demand, competition, build time and fit, so only the top two get built | ASO keyword research, store-perf-mcp |
| QA ticket triage | Reads new Jira tickets each morning and attaches a likely cause and files before `/flok fix` | flok fix mode |

## Sources

- video\_maker\_plugin, commit 16c218e (13 Dec 2026): `CLAUDE.md`, `docs/specs/*.md`, `docs/architecture/implementation-progress.md`, test run of `engine/tests` on 18 Dec 2026
- flok, v0.1.1 (5 Sep 2026): `commands/flok.md`, `agents/flok-manager.md`, `docs/PRD.md`
- [YouTube inauthentic content clarification, TechRepublic, July 2026](https://techrepublic.com/article/news-youtube-ai-video-monetization-rules)
