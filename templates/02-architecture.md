---
approved: false
---

# Architecture: {{TASK_TITLE}}

## Data model

<!-- New/changed entities, schemas, storage -->

## API contracts

<!-- New/changed endpoints, function signatures, events — inputs/outputs, errors -->

## Contracts between tasks

<!--
Everything one task makes that another task uses: the exact signature, type or
endpoint. Coders work at the same time and cannot ask each other, so they
treat these as fixed. Write "None." if no task uses another's work.
-->

| Contract | Made by | Used by |
|---|---|---|
| ... | 1 | 2 |

## File / module plan

<!-- Concrete list of files to add or change, grouped by module -->

## Tradeoffs

<!-- Alternatives considered and why this approach won -->

## Task breakdown

<!--
Independently completable tasks for the Coder; this table becomes 03-tasks.md.
Files: every path the task adds, changes or deletes, each in backticks,
separated by commas; a folder ends in /. Each file belongs to exactly one task.
Shared files (pubspec.yaml, package.json, lock files, generated code, barrel
files) go to one task that the others depend on. Tasks that do not depend on
each other are built at the same time.
-->

| # | Task | Files | Depends on | Status | Notes |
|---|------|-------|-----------|--------|-------|
| 1 | ... | `path/to/file` | — | todo | |
| 2 | ... | `path/to/folder/`, `path/to/other file` | 1 | todo | |
