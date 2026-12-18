# Building everything at once

All seven tracks start this week. Each repo gets its own Claude Code session on its own milestone branch, and the tracks run side by side. What stops them stepping on each other is the shared contracts in `contracts/`: every track reads and writes the same state formats, so pieces built in different repos fit when they meet.

Two things still set the pace, and neither is the calendar. A milestone can't start before the milestones it depends on are merged. And every plan, gate and PR waits for you, so your review time is the real limit. The rules below keep that manageable.

## Wave 1: start now

| Track | Repo | Milestones in order | Needs before starting | tmux session |
| --- | --- | --- | --- | --- |
| Coding crew | flok (existing) | F1, then F2 | nothing | `cc-flok` |
| YouTube | video_maker_plugin (existing) | Y0 | nothing | `cc-vm` |
| Robustness and learning | agentkit (new) | R1 and L1 side by side (two worktrees), then RT | nothing | `cc-agentkit`, `cc-agentkit-l1` |
| Mission Control | mission-control (new) | J1 | contracts only (fixtures) | `cc-mc` |
| Store data | store-perf-mcp (new, from searchconsole-mcp) | S1 | nothing | `cc-spm` |
| ASO | growth-agents (new) | A1 | nothing | `cc-ga` |
| Packs | agent-packs (new) | LC1, JS1, LG1 (three branches, one at a time or as worktrees) | the agent pack kit | `cc-packs` |
| Learning plan | none (a Claude chat) | P1 | nothing | |

Specs for every wave 1 milestone are in `tracks/<repo>/docs/milestones/`.

## Later waves: what unlocks what

| Wave | Milestones | Unlocked by |
| --- | --- | --- |
| 2 | R2 (guard), F3, Y1 to Y3, S2, S3, J8 (sessions), PA1, M1, LC2, IS1, JS2, B1 | R1 merged (R2, B1); F2 (F3); Y0 (Y1 to Y3); S1 (S2, S3); J1 (J8, PA1); S2 or S3 plus J1 (M1); LC1 plus a Knucklebop launch date (LC2); S2 or S3 data (IS1); the first P2 case study (JS2) |
| 3 | R3, R4, J2 to J4, F4, A2 to A4, LC3, M2, JS3, LG2, H1, PA2, E1, E2, Y4 | R2 (R3, R4, PA2); J1 (J2); R3 (J4); F3 (F4); A1 and S2/S3 (A2 to A4); LC2 (LC3); J8 (M2, H1); LG1 (LG2) |
| 4 | R5, P3, J5 to J7, F5, F6, Y5, Y6, E3, E4, H2, M3, IS2, B2, B3, A5 | L1 plus each system's base (F5, Y5, A4, E4); R2 and R3 before anything unattended (Y6, J7); P3 in May with the learning plan |

Ask for the next spec in the chat when a milestone merges. Each one is written against the code as it is then.

## Fixed dates

- Knucklebop launch kit (LC1) in January, launch in February (LC2).
- Glancio listing (A1) in January, launch in March (LC3).
- Job applications from 1 April 2027. JS1 runs weekly from February.

If something has to give, IS2, H2 and B3 move first, then the J screens. The launches and the job crew keep their place.

## Rules for parallel sessions

1. One session per repo. Two sessions in one repo only in separate git worktrees (`git worktree add ../agentkit-l1 agentkit-l1`).
2. A session never edits another repo. If it needs something from one, it writes the request into its PR description and stops.
3. `contracts/` is read-only in every repo. Changes go through one small PR to the contracts source, then get copied everywhere before the next milestone.
4. At most three PRs waiting on you. A session that finishes while three are waiting parks (`mc save`, or just leave it) until you've reviewed one. This is the rule that keeps "all at once" from turning into a pile of unreviewed code.
5. Opus for plan mode and reviews, Sonnet for implementation. Start the heavy planning sessions at different times of day so they don't all land in the same usage window. If the Max limit is hit, sessions wait; nothing switches to the API credit for interactive work.
6. Every review is a fresh session against the spec, not the session that wrote the code.
7. Merge order when two PRs touch the same contract: the contracts PR first, then the others rebased.

## Your daily loop (about 1.5 hours across all tracks)

1. Morning: `tmux ls` (or the Sessions screen once J8 exists). Answer any plan-mode questions first; those block whole tracks.
2. Review at most two PRs in fresh sessions. Merge or send back.
3. Kick off the next milestone in any track whose PR just merged.
4. Evening: one pass over gates (a launch draft, a lane review), then leave the sessions running.

## Before J8: sessions that survive a restart

J8 builds the real session manager. Until then, `scripts/start-sessions.sh` opens one tmux session per repo and resumes each repo's last Claude Code conversation with `claude --continue`. Run it after a restart.
