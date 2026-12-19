---
approved: true
---

# Architecture: Array sum function

## Data model

None.

## API contracts

`sum(numbers: number[]): number`, exported from `src/index.js`. Returns `0` for an empty array.

## File / module plan

- `src/index.js`: add `sum` and export it. This is the only source file that changes.

## Tradeoffs

A plain `reduce` in the existing file; a new module would be more than this needs.

## Task breakdown

1. Add `sum` to `src/index.js` and export it.
