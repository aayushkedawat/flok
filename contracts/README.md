# Shared contracts (version 1.0.0)

Every repo in this plan writes or reads the same state files under `~/.agentkit/`. When several Claude Code sessions build different repos at the same time, these files are the only thing they share. If each session invents its own format, the pieces won't fit when they meet. So the formats are fixed here first, and every track builds against them.

Copy this folder into each repo as `contracts/` (or a git submodule, if you prefer). Treat it as read-only inside a milestone. A change to a contract is its own small PR to this folder, bumps the version, and every repo picks it up before its next milestone.

## The state folder

```
~/.agentkit/
  config.json            settings every system reads (config.schema.json)
  HALT                   if this file exists, nothing new starts and running jobs stop
  events.jsonl           append-only event stream (event.schema.json)
  jobs/<id>.json         one file per job, the job's state machine (job.schema.json)
  gates/<id>.json        everything waiting on you (gate.schema.json)
  traces/<yyyy-mm>.jsonl model and tool spans, router decisions (span.schema.json)
  sessions.json          Claude Code session registry (session.schema.json)
  mc.json                repos and channel folders Mission Control watches (mc.schema.json)
  spend.jsonl            API dollars per scheduled run (spend.schema.json)
  income.jsonl           income ledger, local only (income.schema.json)
  audit.jsonl            hash-chained audit log (audit.schema.json)
  learn/global/          global craft lessons (lesson.schema.json)
```

Per-repo learning stores stay inside each repo at `.learn/` with the same lesson shape.

## Who writes what

| File | Written by | Read by |
| --- | --- | --- |
| config.json | you, agentkit CLI, the runner (only the `runner` key) | everything |
| HALT | you, Mission Control, Jarvis voice, the desk gadget button | every runner and hook, before each step |
| events.jsonl | Claude Code hooks, agentkit.run, vm and flok adapters | Mission Control, Lantern, desk gadget |
| jobs/ | agentkit.run only | Mission Control, Jarvis |
| gates/ | agentkit.run opens them; only Mission Control or the CLI closes them, with you as the actor | Mission Control, Jarvis, phone approvals |
| traces/ | agentkit.trace, agentkit.route | Mission Control, learnkit, router |
| sessions.json | the session manager (J8) only | Mission Control, Jarvis, Lantern |
| spend.jsonl | the runner | Spend and Money screens, the runner itself |
| income.jsonl | store-perf-mcp import, AdMob and YouTube pulls, you by hand | Money screen, idea scout |
| audit.jsonl | agentkit.guard only | Safety screen, `agentkit audit verify` |

One writer per file wherever possible. events.jsonl is the exception: writers take an exclusive `flock` on the file, append one whole line in a single write, and release. Lines stay under 4 KB. Readers skip a last line that doesn't parse yet and read it on the next pass.

## Rules every repo follows

- Every record carries `"v": 1`. A reader that sees a higher major version stops and says so instead of guessing.
- Times are ISO 8601. Write them with a timezone.
- No secrets in any state file. No untrusted text (comments, reviews, web pages) in events, gates or audit. Put such text in a file and reference it.
- Unknown keys are refused. If a repo needs a new field, change the contract first.
- `gates/` files are never closed by an agent. `never_auto` is always `true`, and the schema refuses anything else.
- Run `python3 contracts/check_contracts.py --state ~/.agentkit` in each repo's test suite against a temp state folder the tests created.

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

The checker is standard-library Python and verifies the audit hash chain too. It agreed with the `jsonschema` library on every broken case tried while it was written.
