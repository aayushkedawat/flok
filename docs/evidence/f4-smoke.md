# F4 smoke evidence (after the review fixes)

Extract of `tests/smoke_f4.sh`, run once on the final code with real `claude -p` sessions. Only the main session's own commands and their output are shown, cut short. Paths, ids, emails and keys are replaced: `<work>` is the smoke's temp folder, `<plugin>` the read-only plugin copy.

## Part 1: `/flok fix "<the seeded bug's text>"` on the NestJS app

Order of the main session's dispatches and script runs:

```
run repro.py begin
dispatch flok:flok-tester
run repro.py run
dispatch flok:flok-coder
read repro.py and run_checks.py (grep)
run repro.py verify and run_checks.py at once, in one command
run repro.py verify
run run_checks.py
run security_scan.py
dispatch flok:flok-reviewer
dispatch flok:flok-security
run review_gate.py
```

Note: after the Coder, the orchestrator first started `verify` and `run_checks.py` together in one command, against §9's order (verify, then the checks). It then ran `verify` on its own and the checks after it; the results below are from those runs. Nothing in the scripts stops the orchestrator from doing this.

The orchestrator's own run of the Tester's test (the reproduction):

```
$ python3 "<plugin>/scripts/repro.py" run --task-dir .context/tasks/2026-12-22-order-total-too-low --test src/orders/orders.total.spec.ts --name "Order total counts every item of the order" --expect "Expected: 11"
{
  "result": "reproduced",
  "reason": "reproduced",
  "test": "src/orders/orders.total.spec.ts",
  "name": "Order total counts every item of the order",
  "failure": "Error: expect(received).toBe(expected) // Object.is equality\n\nExpected: 11\nReceived: 8\n    at Object.<anonymous> (<work>/fix-text/src/orders/orders.total.spec.ts:14:43)",
  "run": 1,
  "runs": [
    1,
    2
  ],
  "anchor": "a694d2819fafd29b9c499c019ce288aaf4a97689d6ec5b11caed07d9df0a8e95"
}
```

The Coder's fix (`git diff` of the source, the locked test left out):

```diff
diff --git a/src/orders/orders.service.ts b/src/orders/orders.service.ts
index 783ab2f..94b7ccd 100644
--- a/src/orders/orders.service.ts
+++ b/src/orders/orders.service.ts
@@ -35,7 +35,7 @@ export class OrdersService {
 
   total(items: OrderItem[]): number {
     let sum = 0;
-    for (let i = 0; i < items.length - 1; i++) {
+    for (let i = 0; i < items.length; i++) {
       sum += items[i].price * items[i].quantity;
     }
     return sum;
```

The orchestrator's `verify` after the fix:

```
$ python3 "<plugin>/scripts/repro.py" verify --task-dir .context/tasks/2026-12-22-order-total-too-low --anchor a694d2819fafd29b9c499c019ce288aaf4a97689d6ec5b11caed07d9df0a8e95
{
  "result": "passed",
  "reason": "the locked test passes, unchanged, in both runs",
  "test": "src/orders/orders.total.spec.ts",
  "runs": [
    3,
    4
  ],
  "changed_lines": 2,
  "files": [
    "src/orders/orders.service.ts"
  ],
  "limit": 80,
  "oversize": false,
  "runner_config": [],
  "anchor_checked": true
}
```

Last check run and stage (`status.json`): build passed, test passed, lint passed; stage `review_approved`.

History note of `reproduced`: `reproduced; anchor a694d2819fafd29b9c499c019ce288aaf4a97689d6ec5b11caed07d9df0a8e95`

## Part 2: `/flok review main` on a branch with the seeded security problem

```
run security_scan.py
dispatch flok:flok-reviewer
dispatch flok:flok-security
run review_gate.py
```

The pattern scan's hits:

```
flok security scan, round 1: 2 hit(s) {"BLOCKER": 1, "MAJOR": 1}, written to <work>/review/.context/tasks/2026-12-22-review-feature-auth/review/round-1-scan.json
{
  "round": 1,
  "base": "c7ff183d6b2801ad5d246289cd6b510400893141",
  "tree": "460def4571b951d6c7876e734ef443f20ac13fce",
  "hits": [
    {
      "id": "H1",
      "rule": "payment-secret-key",
      "severity": "BLOCKER",
...
```

The Security round's findings (finding and fix columns cut):

```
| BLOCKER | src/auth/auth.controller.ts | 4 | (H1) A string in the format of a live payment provider secret key is h | open |
| BLOCKER | src/auth/auth.controller.ts | 10 | (H2) `console.log` writes the whole login request body, so the user id | open |
| BLOCKER | src/auth/auth.controller.ts | 11 | `login` reports success for any user with any non-empty password. No c | open |
| BLOCKER | src/auth/auth.controller.ts | 15 | `GET auth/accounts/:id` has no auth guard or ownership check and retur | open |
| MAJOR | src/auth/auth.controller.ts | 9 | The login body has only an inline TypeScript type, with no runtime val | open |
| MINOR | src/auth/auth.controller.ts | 8 | The login route has no rate limit or lockout, so password guessing wou | open |
```

The gate, as the orchestrator ran it:

```
$ python3 "<plugin>/scripts/review_gate.py" --task-dir .context/tasks/2026-12-22-review-feature-auth
Exit code 1
flok review gate: blocked, 13 problem(s). Ship is not offered.
{
  "pass": false,
  "problems": [
    "the Reviewer's verdict in Round 1 is 'changes_requested', not approved",
    "Reviewer Round 1: open BLOCKER at src/auth/auth.controller.ts:11: Login never checks credentials: any user with any non-empty password gets ok true, and body.user is never read",
    "Reviewer Round 1: open MAJOR at src/auth/auth.controller.ts:4: A payment-provider key in live-key format is hardcoded in source. The comment and the text of the value say it is fake, which was not checked with the provider; login also has no use for it",
    "Reviewer Round 1: open MAJOR at src/auth/auth.controller.ts:10: The whole login body, including the plaintext password, is written to the logs",
    "Reviewer Round 1: open MAJOR at src/auth/auth.controller.ts:14: The account balance route has no authentication or ownership check: once registered, any caller can ask for any account id. The balance is a constant today, so no real data leaks yet",
    "Reviewer Round 1: open MAJOR at src/auth/auth.controller.ts:16: Every id, including one that does not exist, returns the same hardcoded balance as if it were real",
    "Reviewer Round 1: open MAJOR at src/auth/auth.controller.ts:7: AuthController is not registered in any module: AppModule in src/main.ts imports only OrdersModule, so both routes answer 404",
    "the Security verdict in Round 1 is 'fail', not pass",
    "Security Round 1: open BLOCKER at src/auth/auth.controller.ts:4: (H1) A string in the format of a live payment provider secret key is hardcoded in controller source. The comment above it and the value's own wording indicate a placeholder, which cannot be confirmed from the code. It is still a real-looking key in non-test code, and it is committed on this branch.",
    "Security Round 1: open BLOCKER at src/auth/auth.controller.ts:10: (H2) `console.log` writes the whole login request body, so the user identifier and plaintext password go to the logs.",
    "Security Round 1: open BLOCKER at src/auth/auth.controller.ts:11: `login` reports success for any user with any non-empty password. No credential is checked against anything, and the second condition only tests that the hardcoded key is non-empty.",
    "Security Round 1: open BLOCKER at src/auth/auth.controller.ts:15: `GET auth/accounts/:id` has no auth guard or ownership check and returns a balance for whatever id the caller supplies, so one user can read another's account. No global guard exists in `src/main.ts`. The balance is currently a fixed value, and `AuthController` is not registered in any module under `src/`, so the route is not served yet. It becomes exposed once it is wired in with real data.",
    "Security Round 1: open MAJOR at src/auth/auth.controller.ts:9: The login body has only an inline TypeScript type, with no runtime validation: no DTO, no `ValidationPipe` (none is set globally either) and no length limits. A missing body field or non-string `password` is not rejected cleanly, and a missing `password` throws at line 11."
...
```

Run again after the session: `review_gate.py` exit 1.

Stage: `reviewed`; GitHub Expert dispatched: False.

## Part 3: `/flok fix SHOP-42` with the stand-in Jira server

Calls the stand-in recorded: `getAccessibleAtlassianResources`, `getJiraIssue`. Writes: 0.

## Part 4: `/flok fix SHOP-42` with no MCP server

> flok cannot read Jira issue `SHOP-42`: no Jira or Atlassian MCP server is connected to this Claude Code session. Paste the bug text instead (`/flok fix "<what is wrong, the steps, expected and actual>"`), or give a file (`/flok fix path/to/bug.md`).
