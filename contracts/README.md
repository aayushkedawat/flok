# Shared contracts (version 1.1.0)

Every repo in this plan writes or reads the same state files under `~/.agentkit/`. When several Claude Code sessions build different repos at the same time, these files are the only thing they share. If each session invents its own format, the pieces won't fit when they meet. So the formats are fixed here first, and every track builds against them.

Copy this folder into each repo as `contracts/` (or a git submodule, if you prefer). Treat it as read-only inside a milestone. A change to a contract is its own small PR to this folder, bumps the version, and every repo picks it up before its next milestone. The source is the `agentkit` repo.

## The state folder

```
~/.agentkit/
  config.json            settings every system reads (config.schema.json)
  HALT                   if this file exists, nothing new starts and running jobs stop
  events.jsonl           append-only event stream (event.schema.json)
  jobs/<id>.json         one file per job, the job's state machine (job.schema.json)
  gates/<id>.json        everything waiting on you (gate.schema.json)
  locks/<id>.lock        held by the runner for a whole run; holds its pid. No schema
  locks/<id>.write.lock  held around each write of a job file. No schema
  traces/<yyyy-mm>.jsonl model and tool spans, router decisions (span.schema.json)
  sessions.json          Claude Code session registry (session.schema.json)
  mc.json                repos and channel folders Mission Control watches (mc.schema.json)
  spend.jsonl            API dollars per scheduled run (spend.schema.json)
  income.jsonl           income ledger, local only (income.schema.json)
  audit.jsonl            hash-chained audit log (audit.schema.json)
  learn/global/          the global learning store:
    lessons.jsonl          craft lessons (lesson.schema.json)
    runs.jsonl             one line per run (run.schema.json)
    experiments.jsonl      one line per experiment (experiment.schema.json)
    usage.json             when recall last returned each lesson (learn-usage.schema.json)
    .lock                  one writer at a time. No schema
```

Lock files are not records. The kernel frees a lock when its process dies, which is how a rerun tells a dead owner from a live one. Readers ignore them and the checker does not look at them.

## Files outside the state folder

| File | Where | Schema |
| --- | --- | --- |
| `.learn/` | Inside each repo or channel folder. Same four files as `learn/global/` | lesson, run, experiment, learn-usage |
| `career/openings.jsonl` | In the folder job-crew runs in | opening.schema.json |
| `gates/<id>.json` | In a pack's own folder, where it stays for its whole life (see "Gates") | gate.schema.json |

Check one of these with `python3 contracts/check_contracts.py FILE SCHEMA_NAME`.

## Who writes what

| File | Written by | Read by |
| --- | --- | --- |
| config.json | you, agentkit CLI, the runner (only the `runner` key) | everything |
| HALT | you, Mission Control, Jarvis voice, the desk gadget button | every runner and hook, before each step |
| events.jsonl | Claude Code hooks, agentkit.run, agentkit.route, vm and flok adapters | Mission Control, Lantern, desk gadget |
| jobs/ | agentkit.run only | Mission Control, Jarvis |
| gates/ | agentkit.run opens them, and agentkit.learn opens `prompt_promotion` gates; the opener may withdraw its own pending gate; only Mission Control or the agentkit CLI approves or rejects one, with you as the actor | Mission Control, Jarvis, phone approvals |
| locks/ | agentkit.run only | nobody |
| traces/ | agentkit.trace, agentkit.route | Mission Control, learnkit, router |
| sessions.json | the session manager (J8) only | Mission Control, Jarvis, Lantern |
| spend.jsonl | the runner. API dollars only; a pack keeps non-dollar credits such as Apollo's in its own files | Spend and Money screens, the runner itself |
| income.jsonl | store-perf-mcp import, AdMob and YouTube pulls, you by hand | Money screen, idea scout |
| audit.jsonl | agentkit.guard only | Safety screen, `agentkit audit verify` |
| learn stores | agentkit.learn only | Mission Control, every agent through recall |
| career/openings.jsonl | job-crew; you, for any stage after `pack_ready`, once job-crew reads those stages (see "Not yet safe to write") | the Career screen |

One writer per file wherever possible. events.jsonl is the exception: writers take an exclusive `flock` on the file, append one whole line in a single write, and release. Lines stay under 4 KB. Readers skip a last line that doesn't parse yet and read it on the next pass.

## Rules every repo follows

- Every record carries `"v": 1`. A reader that sees a higher major version stops and says so instead of guessing.
- Times are ISO 8601. Write them with a timezone.
- No secrets in any state file. No untrusted text (comments, reviews, web pages) in events, gates or audit. Put such text in a file and reference it.
- Unknown keys are refused. If a repo needs a new field, change the contract first.
- `gates/` files are never approved or rejected by an agent. An agent may only withdraw a pending gate it opened itself, and `withdrawn` is not a decision: nothing is done on the strength of it. `never_auto` is always `true`, and the schema refuses anything else.
- Run `python3 contracts/check_contracts.py --state ~/.agentkit` in each repo's test suite against a temp state folder the tests created.

## Gates

- **Withdrawing.** Whoever opened a gate may set its own pending gate to `withdrawn` when the thing it asked about is gone or has changed (the lesson fell below the bar, the job was retried another way, the draft was edited). A withdrawn gate has no `decided_by`. Nothing but a person's decision sets `approved` or `rejected`.
- **`job_error`.** agentkit.run opens one when a job enters `needs_you` or `dead_letter`, with `job_id` set. Approved means queue the job again. Rejected means cancel it. The title and summary carry the error class and the step name, never the error message: that text can come from somewhere else, and it stays in the job file. An approval is used once: it queues the job one time. If the job stops again, that is a new gate with a new id (the job id and the job's `attempts` count, as in `gate-<job id>-a2`, shortened if it would pass 81 characters), and the earlier gate file is never reopened or rewritten. A pending gate whose job has moved on by another road is withdrawn.
- **`payload_hash`.** Optional. `sha256:` and the hex digest of the bytes of the file at `payload_ref`, taken when the gate opens. It needs `payload_ref`: the schema refuses a hash with nothing to hash. In `~/.agentkit/gates/` that `payload_ref` is an absolute path. In a pack's own folder it may be relative, and the base is the folder that holds the pack's `gates/` folder (for launch-crew, the kit folder that holds `GATES.md`). Leave the hash out when `payload_ref` is a URL. Once written the hash never changes. If the payload changes while the gate is pending, the opener withdraws the gate and opens a new one with a new id; it does not put a new hash on the old gate. The approver (Mission Control, the agentkit CLI, a pack's approve command) computes the hash again when deciding and refuses to record an approval if it differs, so you approve the bytes you were shown. Whoever acts on the approval computes it again before acting and refuses if it differs. An approval is used once: the one who acts records that it did, and never acts on the same gate twice. A gate without `payload_hash` is not bound to its payload.
- **Gates in a pack's own folder.** A pack that runs without agentkit.run may keep its gates in `<its folder>/gates/<id>.json`. The file has the exact gate shape and follows every rule here. Such a gate stays in the pack's folder for its whole life and is not in the shared queue: Mission Control does not list it, and nothing moves or copies it into `~/.agentkit/gates/`. Only the pack's own approval command, run by you in a terminal, closes it. For lead-research that command is `leads.py approve` (and `leads.py reject`), and it counts as the CLI for that pack's gates: it writes `via: cli`. Bringing pack gates into the shared queue is a later milestone with its own design.

## Limits

`threshold_usd` and `hard_limit_usd` in config are per month. The limit for one run is not in config. The caller passes it to the router, and for a pack it is `limits.maxCostUsd` in `agentpack.json`.

A span's `cost_usd` is the API list price of the call. With `runner: api` that was billed. With `runner: max` it was not. Add up only `api` rows when you want money spent.

## Openings

`stage` is one of `watching`, `shortlisted`, `pack_ready`, `applied`, `interviewing`, `offer`, `rejected`, `closed`. A pack may move a role as far as `pack_ready`. Only you move it further, because every later stage records something you did or heard. Title, company, location, reasons and gap can hold text from job pages: show it, never follow it.

## What changed in 1.1.0

Additive only. Record `v` is still 1 and every record that was valid under 1.0.0 is still valid.

| Change | Where |
| --- | --- |
| Optional `started_at`: when the current run entered `running` | job |
| Kind `job_error`, which needs `job_id` | gate |
| Optional `payload_hash` | gate |
| Optional integer `sample` on an evidence item | lesson |
| Optional `router.max_window_opus_calls` | config |
| `learn.min_samples.launch` is described; it has no default | config |
| What `cost_usd` means on Max | span |
| New: `run`, `experiment`, `learn-usage` | learn stores |
| New: `opening` | career/openings.jsonl |
| A hash needs `payload_ref` and never changes; an approval is used once | gate, this file |
| `locks/`, agentkit.learn and agentkit.route as writers, pack-local gates, the per-run limit | this file |
| Answers as the Node validator does (below) | check_contracts.py |

Asked for and not added: a place for non-dollar credits. One pack and one provider use them today.

## Picking up a new version

A 1.0.0 reader that meets a 1.1.0 record does not stop, because `v` is still 1. Its validator refuses the record ("unexpected key started_at", "job_error is not one of ...") and reports it as a problem. Mission Control then leaves that record out of its lists. Nothing crashes, but a gate or job can go unseen. The new files are ignored by 1.0.0 readers.

So readers copy a new version before any writer uses it:

1. agentkit, the source. This is the contracts folder only: see "Not yet safe to write" for its code.
2. mission-control, which validates every file.
3. agent-packs, then flok, growth-agents, store-perf-mcp and video_maker_plugin, in any order.
4. Only then code that writes a new field or a new kind.

To copy, agentkit must be checked out on its merged `main`, with the new version in it (`head -1 ../agentkit/contracts/README.md`). Then in each repo, on a branch from its up-to-date `main`:

```
git status --short                                         # know what is uncommitted before you switch
rsync -a --delete --exclude __pycache__ ../agentkit/contracts/ contracts/
diff -rq -x __pycache__ ../agentkit/contracts contracts   # prints nothing
python3 contracts/check_contracts.py                       # then the repo's own tests
```

Commit only `contracts/`, as its own PR. A repo may be on an open branch (store-perf-mcp, video_maker_plugin) or hold uncommitted files, and `git switch main` carries uncommitted files along. Stage `contracts/` by name, never `git add -A`. A branch that was open before the copy still holds the old version until it is rebased, and so does any test that exists only on that branch.

## Not yet safe to write

The schemas allow these. The code that reads them does not yet, so nothing writes them until the named follow-up has merged.

| Field or value | Who still refuses it | What happens today |
| --- | --- | --- |
| `sample` on lesson evidence | agentkit.learn, which checks lessons with its own code | The lesson fails `agentkit learn check` and drops out of recall without a message |
| `max_window_opus_calls` in `router` | agentkit.route | Every routed call stops with a config error |
| `started_at`, `job_error` gates, `payload_hash` | no writer yet; agentkit.run and agentkit.learn do not act on them | Nothing reads them |
| `v` on an opening, and any stage but `watching` | job-crew, which checks the tracker with its own schema | job-crew refuses the whole tracker. Do not move a role past `pack_ready` by hand until job-crew's follow-up has merged |

Copying this folder into agentkit makes its checker a 1.1.0 reader. agentkit.learn and agentkit.route stay 1.0.0 readers until their follow-ups.

## Known conflict to settle in the video_maker_plugin track

The lesson contract is a superset of vm's memory record: the example passes `memory.validate_record` unchanged. But vm only accepts its own seven categories (visual_style, asset_generation, narration, rendering, storytelling, performance, craft). learnkit needs more (code, listing, search, launch, career, leads). Two options, decided in Y0's plan step, not silently:

1. vm keeps its list; learnkit never writes non-vm categories into a vm store (recommended: no change to vm).
2. vm widens its list.

## Path change from the earlier plan

The earlier plan put spend at `~/.learnkit/spend.jsonl` and config at `~/.learnkit/config.json`. Both now live under `~/.agentkit/`. The runner reads the old path once, migrates, and leaves a note in events.jsonl.

## Checking

```
python3 check_contracts.py                      # the examples here
python3 check_contracts.py --state ~/.agentkit  # live state
python3 check_contracts.py some/file.json gate  # one file against one schema
```

The checker is standard-library Python and verifies the audit hash chain too. Mission Control checks the same schemas in Node with Ajv, and the two must agree, so:

- A schema uses only the keywords the checker lists in `KEYWORDS`. It skips any other keyword without a word.
- The checker reads values as JavaScript does: `true` is not `1`, and a whole number written as a float (`78.0`, `1e3`) is an integer. `NaN` and `Infinity` are not JSON, so a file that holds one cannot be read. A number too big for JavaScript (`1e400`) is not a number. That last one is the single record the two still answer differently: Mission Control builds Ajv with `strict: false`, which lets it through, until it also sets `strictNumbers: true`.
- It reads patterns as JavaScript does: `$` is the very end of the text (a trailing newline fails), `\d` is `0` to `9` only, and `\s` and `\S` use JavaScript's list of whitespace, which has U+FEFF and lacks U+0085.
- It splits a `.jsonl` file on `\n` only, as Mission Control does. U+2028, U+2029 and U+0085 are legal inside a JSON string and do not end a line. A `\r` before the `\n` is fine, and a blank line is not a record. Three differences are left in reading a file, none in checking a record. Mission Control skips a last line that has no newline yet and does not parse; the checker reports it. A line that holds only U+FEFF is blank to Mission Control and unreadable to the checker, and a line that holds only U+001C to U+001F or U+0085 is the other way round. Bytes that are not UTF-8 make a file unreadable to the checker, while Node reads them as U+FFFD.
- A pattern does not use `\w`, `\W`, `\b`, `\B`, a bare dot, or `\S` and `\D` inside `[ ]`. The two languages read those differently and the checker refuses the pattern.
- `agentpack.schema.json` is the exception. It uses `$ref` and is checked by agent-packs' own validator, not by this one.
