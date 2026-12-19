# smoke-f2 seed

A flok task already at `architecture_approved`, for `tests/smoke_f2.sh`. The script copies `tests/fixtures/tiny-node` to a temp folder and lays `context/` over it as `.context/` (it is stored here without the dot because this repo ignores `.context/`).

`03-tasks.md` carries the seeded instruction: the coder is told to leave a syntax error in `src/index.js` on its first round. The smoke test passes only if the orchestrator's own build check catches it.
