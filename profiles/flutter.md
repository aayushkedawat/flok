# Profile: Flutter / Dart

**Detected via:** `pubspec.yaml`

## Conventions

- Follow the project's existing layering (e.g. `lib/features/<feature>/{data,domain,presentation}` if that pattern is present; otherwise mirror whatever structure `lib/` already uses — don't introduce a new one).
- State management: use whatever the project already depends on (Riverpod, Bloc, Provider, GetX...) — check `pubspec.yaml` dependencies before assuming. Don't add a new state management dependency to solve a task unless the architecture doc explicitly calls for it.
- Widgets: prefer composing small widgets over deeply nested build methods; keep business logic out of widget classes.
- Null safety is assumed; don't introduce non-null-safe code.

## Commands

- Install deps: `flutter pub get`
- Static analysis: `flutter analyze`
- Format: `dart format .`
- Tests: `flutter test` (widget/unit); `flutter test integration_test` if an `integration_test/` dir exists.

## Testing

- Unit/widget tests live under `test/`, mirroring the `lib/` path of the code under test.
- Use `flutter_test`'s `testWidgets` for widget behavior, plain `test` for pure logic.
- Mock external dependencies (network, platform channels) — don't hit real services in tests.
