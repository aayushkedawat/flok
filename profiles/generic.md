# Profile: Generic (no recognized stack marker)

No `pubspec.yaml`, `package.json`, `go.mod`, Python dependency file, `.csproj`/`.sln`, or `Cargo.toml` was found. Don't guess a stack — infer conventions directly from the codebase:

1. Look for a build/CI config (`Makefile`, `.github/workflows/*.yml`, `justfile`, `Dockerfile`) — these usually spell out the actual build/lint/test commands in use. Use those verbatim rather than assuming.
2. Look for an existing linter/formatter config file of any kind and match it.
3. Look at how existing tests (if any) are structured and named, and mirror that placement and style exactly.
4. If there is truly no existing test setup and the PRD/architecture requires tests, flag this to the orchestrator rather than silently picking a test framework — that's a decision worth surfacing to the developer.
5. Match existing naming, indentation, and file organization conventions observed in nearby files over any external style guide.
