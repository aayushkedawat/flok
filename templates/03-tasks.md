# Task breakdown: {{TASK_TITLE}}

Source: `02-architecture.md` task breakdown, copied as it was approved. In a parallel wave only the orchestrator changes this file; otherwise the Coder updates the status of its own rows. The orchestrator mirrors the totals into `status.json` (`coder_progress`).

| # | Task | Files | Depends on | Status | Notes |
|---|------|-------|-----------|--------|-------|
| 1 | ... | `path/to/file` | — | todo | |
| 2 | ... | `path/to/folder/`, `path/to/other file` | 1 | todo | |

`Files`: every path the task adds, changes or deletes, each in backticks, separated by commas; a folder ends in `/`. No path belongs to two tasks. `scripts/tasks.py` checks this.

Status values: `todo`, `in_progress`, `done`, `blocked`.
