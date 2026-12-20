# smoke-f3 seed

A flok task already at `architecture_approved`, for `tests/smoke_f3.sh`: two independent tasks and a third that depends on both. The script copies `tests/fixtures/tiny-flutter` to a temp folder, adds a `.gitignore` and a `pubspec.lock` there, and lays `context/` over it as `.context/` (it is stored here without the dot because this repo ignores `.context/`).
