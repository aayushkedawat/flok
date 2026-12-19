# Stack profiles

Each file here is a short, stack-specific cheat sheet the Coder agent loads based on which marker file it finds in the project root. Profiles are intentionally brief — conventions and commands, not tutorials. If a project matches none of these, the Coder falls back to `generic.md` and infers conventions from the codebase itself.

| Marker file(s) | Profile |
|---|---|
| `pubspec.yaml` | `flutter.md` |
| `package.json` | `node.md` |
| `go.mod` | `go.md` |
| `requirements.txt`, `pyproject.toml`, `Pipfile` | `python.md` |
| `*.csproj`, `*.sln` | `dotnet.md` |
| `Cargo.toml` | `rust.md` |
| none of the above | `generic.md` |

If a project has more than one marker (e.g. a Flutter app with a Node backend in the same repo), the Coder should treat this as multiple stacks and load a profile per affected module/directory rather than picking just one — check which marker file is closest to (in the same directory tree as) the files a given task touches.

To extend flok to a new stack, add `<stack>.md` here following the same section headings as the existing profiles, and add a row to the table above and in `flok-coder.md`'s detection list.

## Command profiles (`*.json`)

Next to the cheat sheets, a stack can have a `<stack>.json`. It holds what the `/flok` orchestrator needs to check a coder wave itself:

```json
{
  "stack": "node",
  "priority": 10,
  "detect": { "any_files": ["package.json"] },
  "commands": {
    "install": { "run": "npm install", "timeout": 600 },
    "build": { "run": "npm run build --if-present", "timeout": 600, "only_if_package_script": "build" },
    "test": { "run": "npm test", "timeout": 900 },
    "lint": { "run": "npm run lint --if-present", "timeout": 300, "only_if_package_script": "lint" },
    "format": { "run": "npm run format --if-present", "timeout": 300, "only_if_package_script": "format" }
  }
}
```

- `detect.any_files`: the profile matches if at least one of these files is in the project root. `detect.package_json_dependency` (optional) also requires that package in `package.json`; that is how `nestjs.json` is told apart from `node.json`.
- `priority`: when several profiles match, the highest wins (flutter 30, nestjs 20, node and python 10).
- `commands`: all five are required, each with the command line (`run`) and a `timeout` in seconds. The orchestrator runs `build`, `test` and `lint` after every coder wave; the Coder uses `format`; `install` is run when dependencies are missing.
- `only_if_package_script` (optional, per command): the name of a `package.json` script the command depends on. If the project's `package.json` has no such script when the checks run, the check is recorded as `skipped` with the reason, not run and not passed. `node.json` sets it on `build`, `lint` and `format`, whose commands use `--if-present` and would otherwise exit 0 having done nothing.

| Marker | Profile |
|---|---|
| `pubspec.yaml` | `flutter.json` |
| `package.json` listing `@nestjs/core` | `nestjs.json` |
| `package.json` | `node.json` |
| `pyproject.toml`, `requirements.txt`, `Pipfile` | `python.json` |
| anything else | none: `/flok-init` asks for the commands |

`scripts/detect_profile.py <project>` prints the profile that matches. `/flok-init` shows it to the developer and writes the confirmed version to `.flok/profile.json` in the project, which is the only copy the checks read. The defaults here are starting points: a Flutter project that cannot run `flutter build bundle`, or a Python project without `ruff`, is fixed by editing `.flok/profile.json`.

To add a stack, add `<stack>.json` with the same keys. `tests/test_profiles.py` checks the shape.
