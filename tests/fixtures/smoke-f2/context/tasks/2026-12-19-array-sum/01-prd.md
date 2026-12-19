---
approved: true
---

# PRD: Array sum function

## Goals

Add a `sum` function to the package that returns the total of an array of numbers.

## Non-goals

No input coercion, no support for nested arrays, no new dependencies.

## User stories

As a caller of this package, I want `sum(numbers)`, so that I do not have to write the reduction myself.

## Acceptance criteria

1. `sum([1, 2, 3])` returns `6`.
2. `sum([])` returns `0`.
3. `sum` is exported from `src/index.js` next to `greet`.
4. `npm run build` and `npm test` both pass.

## Edge cases

An empty array returns `0`.

## Open questions

None.
