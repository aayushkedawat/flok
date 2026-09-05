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
