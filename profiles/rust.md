# Profile: Rust

**Detected via:** `Cargo.toml`

## Conventions

- Match existing crate/module layout (`src/lib.rs` + modules, or `src/bin/` for multiple binaries).
- Prefer `Result<T, E>` with `?` propagation over `unwrap()`/`expect()` outside of tests; match the project's existing error type strategy (`thiserror`, `anyhow`, or hand-rolled enums).
- Keep `unsafe` blocks out unless the task explicitly requires them, and justify any that are added with a comment on the invariant being upheld.

## Commands

- Build: `cargo build`
- Lint: `cargo clippy -- -D warnings` if clippy is used in CI.
- Format: `cargo fmt`
- Tests: `cargo test`

## Testing

- Unit tests in `#[cfg(test)] mod tests` alongside the code; integration tests under `tests/`.
- Match existing use of test utilities/fixtures already in the crate.
