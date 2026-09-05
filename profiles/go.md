# Profile: Go

**Detected via:** `go.mod`

## Conventions

- Follow standard Go project layout conventions already present (`cmd/`, `internal/`, `pkg/`) — don't restructure unless the architecture doc calls for it.
- Errors: return errors, don't panic in library code; wrap with `fmt.Errorf("...: %w", err)` for context, matching existing error-handling style in the package.
- Keep exported identifiers documented with a doc comment starting with the identifier name, matching `go vet`/`golint` expectations if the project enforces them (check for a `.golangci.yml`).

## Commands

- Build: `go build ./...`
- Vet: `go vet ./...`
- Lint: `golangci-lint run` if `.golangci.yml` is present.
- Format: `gofmt -l .` / `go fmt ./...`
- Tests: `go test ./...` (add `-race` if the project's CI config uses it).

## Testing

- Table-driven tests in `_test.go` files beside the code under test, per Go convention.
- Use the standard library `testing` package unless the project already depends on `testify` or similar — match what's already imported elsewhere in the repo.
