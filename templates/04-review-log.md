# Review log: {{TASK_TITLE}}

Append-only. Every round (Tester, Reviewer, Security) is added as a new dated entry below — never edit or delete a prior entry. The gate between review and ship is `scripts/review_gate.py`: it reads the latest Reviewer and Security rounds and the latest pattern scan, and blocks ship while the Reviewer asks for changes, while any BLOCKER or MAJOR finding is `open`, or while a scan hit is not answered.

Severities: **BLOCKER** (must not ship: a leaked secret, a security hole, data loss, wrong results), **MAJOR** (must be fixed before ship), **MINOR** (should be fixed, does not block), **NIT** (taste). Status: `open` or `resolved` (resolved only when a later round checked the fix).

---

## {{DATE}} — Round 1 — Tester

**Verdict:** <!-- pass / fail -->

<!-- Findings, failing cases, coverage notes -->

---

## {{DATE}} — Round 1 — Reviewer

**Verdict:** <!-- approved / changes_requested -->

| Severity | File | Line | Finding | Fix | Status |
|---|---|---|---|---|---|

<!-- One row per finding, file and line where the problem is. "No findings." in place of the table if there are none. -->

---

## {{DATE}} — Round 1 — Security

**Verdict:** <!-- pass / fail -->
**Scan:** review/round-<n>-scan.json

| Severity | File | Line | Finding | Fix | Status |
|---|---|---|---|---|---|

### Scan hits dismissed

| Hit | File:Line | Dismissed because |
|---|---|---|

<!-- Every hit of the scan is answered: by a finding above at its file and line (at least its severity), or here with a reason. -->
