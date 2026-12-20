---
approved: true
---

# Architecture: Loud and quiet greetings

## Data model

None.

## API contracts

See "Contracts between tasks"; nothing else is public except `String loudGreeting(String name)` and `String quietGreeting(String name)` in `lib/main.dart`.

## Contracts between tasks

| Contract | Made by | Used by |
|---|---|---|
| `String shout(String text)` in `lib/shout.dart`: the text in upper case | 1 | 3 |
| `String whisper(String text)` in `lib/whisper.dart`: the text in lower case, inside round brackets | 2 | 3 |

## File / module plan

- `lib/shout.dart`, `lib/whisper.dart`: new, one function each.
- `lib/main.dart`: imports both, adds `loudGreeting` and `quietGreeting`, prints them from `main`.

## Tradeoffs

One small file per voice keeps the two tasks independent.

## Task breakdown

| # | Task | Files | Depends on | Status | Notes |
|---|------|-------|-----------|--------|-------|
| 1 | Add `shout` | `lib/shout.dart` | — | todo | |
| 2 | Add `whisper` | `lib/whisper.dart` | — | todo | |
| 3 | Add `loudGreeting` and `quietGreeting`, built on `greet`, `shout` and `whisper`, and print both from `main` | `lib/main.dart` | 1, 2 | todo | |
