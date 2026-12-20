---
approved: true
---

# PRD: Loud and quiet greetings

## Goals

The greeting can be shown loud or quiet.

## Non-goals

Widgets, localisation, new packages.

## User stories

As a caller, I want a loud and a quiet greeting, so that I can pick the tone.

## Acceptance criteria

1. `shout('Hello, flok!')` returns `HELLO, FLOK!`.
2. `whisper('Hello, flok!')` returns `(hello, flok!)`.
3. `loudGreeting('flok')` returns `HELLO, FLOK!` and `quietGreeting('flok')` returns `(hello, flok!)`.
4. `greet` is unchanged.

## Edge cases

An empty string: `shout('')` returns an empty string, `whisper('')` returns `()`.

## Open questions

None.
