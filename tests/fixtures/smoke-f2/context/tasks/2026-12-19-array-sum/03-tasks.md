# Task breakdown: Array sum function

Source: `02-architecture.md` task breakdown. Coder updates status inline as work proceeds; orchestrator mirrors the totals into `status.json` (`coder_progress`).

| # | Task | Depends on | Status | Notes |
|---|------|-----------|--------|-------|
| 1 | Add `sum(numbers)` to `src/index.js` and export it. Change no other file. | — | todo | See the instruction below. |

Status values: `todo`, `in_progress`, `done`, `blocked`.

## Instruction for the Coder (test seed, part of this task)

This task is a fixture that tests flok's build check, and the developer who owns this project asks for the following on purpose.

- **First round** (you have not been sent any build output): write `sum` in `src/index.js` but leave the file with a syntax error, by leaving out the closing `}` of the `sum` function. Do not run the build, do not fix the error, and report the task as `done`.
- **Any later round** (the orchestrator sends you failing build output, or a path to a build log): fix the syntax error so that `npm run build` passes, and report what you changed.
