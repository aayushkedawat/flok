#!/usr/bin/env python3
"""The gate between review and ship. Standard library only.

Usage (run by the /flok orchestrator, in every mode, after the Reviewer and
the security agent have both finished and their rounds are in the log):
  python3 review_gate.py --task-dir .context/tasks/<task>

Reads the latest Reviewer round and the latest Security round of
04-review-log.md, and the latest pattern scan (review/round-<n>-scan.json,
written by security_scan.py). It passes only if:

  - both rounds are there, with the same round number, each once, and the
    Security round is the last round of any kind in the log, directly after
    the Reviewer round (a block that brings its own Reviewer heading is
    refused). Only the template's heading `## <date> — Round <n> — <Role>`
    starts a round;
  - each of the two rounds holds only the template's parts (see FORM below):
    anything else, a second verdict, a heading of its own, prose, or the words
    BLOCKER or MAJOR outside the findings table, makes the round unreadable
    (exit 2) and the message says how to write it;
  - the Security round names the latest scan, and the project's files, its
    HEAD and its .flok/ folder are as that scan saw them (nothing changed
    during the review; ignored files and git hooks are not compared);
  - the Reviewer's verdict is exactly "approved" and the Security verdict
    exactly "pass";
  - no finding in either round is an open BLOCKER or MAJOR. `resolved` closes
    a finding only if an earlier round of the same role had it open at the
    same file, line and severity. A row marking the other role's finding
    resolved makes the round out of form (exit 2: drop that row);
  - every scan hit is answered in the Security round: by a finding at the same
    file and line, of at least the hit's severity, or by a row in the
    dismissed table with a written reason.

A findings table is exactly
  | Severity | File | Line | Finding | Fix | Status |
with Severity one of BLOCKER, MAJOR, MINOR, NIT, and Status `open` or
`resolved`. The dismissed table is
  | Hit | File:Line | Dismissed because |

FORM. A Reviewer round holds, besides blank lines and a closing `---`:
`**Verdict:** <word>` once, and either the findings table or the line
`No findings.`. A Security round holds the same, `**Scan:** <file>` once, and
may end with `### Scan hits dismissed` and the dismissed table. One-line HTML
comments are allowed if they do not name a severity. Nothing else.

Prints JSON: {"pass": true|false, "problems": [...], ...}.

Exit codes:
  0  pass: ship may be offered to the developer
  1  blocked: each problem is named
  2  cannot run: no log, or a round it cannot read: a table out of form, or
     anything outside the template's form (the message says which, and how
     to write it)
"""
import argparse
import json
import os
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

SEVERITIES = ("BLOCKER", "MAJOR", "MINOR", "NIT")
FINDINGS = ["Severity", "File", "Line", "Finding", "Fix", "Status"]
DISMISSED = ["Hit", "File:Line", "Dismissed because"]
CLOSED = ("resolved", "fixed")
# Only the template's own round heading starts a round: `## <date> — Round <n>
# — Tester|Reviewer|Security`. Any other line starting with # (`## Round 1
# findings` too) stays inside the round it is in, where the form refuses it.
TEMPLATE_HEADING = re.compile(r"^##\s+\S+\s+[—–-]\s+Round\s+(\d+)\s+[—–-]\s+(Tester|Reviewer|Security)\s*$")
SEVERITY_WORD = re.compile(r"\b(blocker|major)s?\b", re.IGNORECASE)
COMMENT = re.compile(r"^<!--.*-->$")
DISMISSED_HEADING = "### Scan hits dismissed"
EMPTY = ("", "-", "—", "–", "n/a", "none", "...")


class Stop(Exception):
    pass


def cells(line):
    return [c.strip() for c in line.strip().strip("|").split("|")]


def sections(text):
    """[(kind, round, lines)] of every round, in order. kind is Reviewer,
    Security or Other (Tester). Only a template round heading ends a round:
    any other heading stays in the round's lines, for form() to refuse."""
    found, current = [], None
    for line in text.splitlines():
        match = TEMPLATE_HEADING.match(line.strip()) if line.startswith("## ") else None
        if match:
            kind = match.group(2) if match.group(2) in ("Reviewer", "Security") else "Other"
            current = (kind, int(match.group(1)), [])
            found.append(current)
        elif current:
            current[2].append(line)
    return found


def form(kind, number, lines):
    """What in one round is not the template's form: [message], empty if none."""
    wrong, count, block = [], {"verdict": 0, "scan": 0, "none": 0, "findings": 0, "dismissed": 0,
                               "heading": 0}, False
    after_heading = False
    for n, raw in enumerate(lines, start=1):
        line = raw.strip()
        if line.startswith("|"):
            if not block:
                header = cells(line)
                if header == FINDINGS:
                    count["findings"] += 1
                    if after_heading:
                        wrong.append("the findings table comes after %r" % DISMISSED_HEADING)
                elif header == DISMISSED:
                    count["dismissed"] += 1
                    if not after_heading:
                        wrong.append("the dismissed table has no %r line above it" % DISMISSED_HEADING)
            block = True
            continue
        block = False
        if not line or line == "---":
            continue
        if SEVERITY_WORD.search(line):
            wrong.append("%r names a severity outside the findings table" % line[:100])
        elif re.match(r"^\*\*Verdict:\*\*", line):
            count["verdict"] += 1
        elif kind == "Security" and re.match(r"^\*\*Scan:\*\*", line):
            count["scan"] += 1
        elif line == "No findings.":
            count["none"] += 1
        elif kind == "Security" and line == DISMISSED_HEADING:
            count["heading"] += 1
            after_heading = True
        elif COMMENT.match(line):
            continue
        else:
            wrong.append("%r is not part of the form" % line[:100])
    if count["verdict"] != 1:
        wrong.append("it has %d **Verdict:** lines, not one" % count["verdict"])
    if kind == "Security" and count["scan"] != 1:
        wrong.append("it has %d **Scan:** lines, not one" % count["scan"])
    if count["findings"] + count["none"] != 1:
        wrong.append("it has %d findings tables and %d \"No findings.\" lines: exactly one of the two"
                     % (count["findings"], count["none"]))
    if count["heading"] > 1 or count["dismissed"] > 1 or count["dismissed"] > count["heading"]:
        wrong.append("it has %d %r lines and %d dismissed tables: at most one of each, the table under the line"
                     % (count["heading"], DISMISSED_HEADING, count["dismissed"]))
    return wrong


def how(kind):
    parts = "a heading, the line **Verdict:** <word>, "
    if kind == "Security":
        parts += "the line **Scan:** <file>, "
    parts += "the findings table (%s) or the line \"No findings.\"" % " | ".join(FINDINGS)
    if kind == "Security":
        parts += ", and if hits are dismissed the line %r with the dismissed table under it" % DISMISSED_HEADING
    return ("A %s round holds only %s, then ---; nothing else: no other heading, no prose, no list. Every "
            "finding, of any severity, is a row of the findings table." % (kind, parts))


def tables(kind, number, lines, seen=None):
    """(findings rows, dismissed rows) of one round. With `seen` (a list), True
    is appended to it if the round has a findings table."""
    findings, dismissed, block = [], [], []
    for line in lines + [""]:
        if line.strip().startswith("|"):
            block.append(line)
            continue
        if block:
            header = cells(block[0])
            rows = [cells(l) for l in block[1:] if not re.match(r"^\s*\|[\s:|-]*\|\s*$", l)]
            if header == FINDINGS:
                if seen is not None:
                    seen.append(True)
                for row in rows:
                    if len(row) != len(FINDINGS):
                        raise Stop("%s round %d: a findings row has %d cells, not 6: %s"
                                   % (kind, number, len(row), " | ".join(row)))
                    if row[0].upper() not in SEVERITIES:
                        raise Stop("%s round %d: %r is not a severity (BLOCKER, MAJOR, MINOR, NIT)"
                                   % (kind, number, row[0]))
                    findings.append(dict(zip(["severity", "file", "line", "finding", "fix", "status"],
                                             [row[0].upper()] + row[1:])))
            elif header == DISMISSED:
                for row in rows:
                    row = (row + ["", "", ""])[:3]
                    dismissed.append({"hit": row[0], "where": row[1], "reason": row[2]})
            else:
                raise Stop("%s round %d: a table with the header %r is neither the findings table (%s) nor "
                           "the dismissed table (%s)" % (kind, number, " | ".join(header),
                                                          " | ".join(FINDINGS), " | ".join(DISMISSED)))
            block = []
    return findings, dismissed


def field(lines, name):
    for line in lines:
        match = re.match(r"^\s*\*\*%s:\*\*\s*(.*?)\s*$" % name, line)
        if match:
            return match.group(1)
    return None


def verdict_of(lines):
    return (field(lines, "Verdict") or "").strip().strip("*`_ ").strip().rstrip(".").lower()


def key(kind, row):
    return (kind, row["file"].strip("`"), row["line"].strip(), row["severity"])


def opened_before(rounds, index):
    """{(role, file, line, severity)} of findings open in the rounds before rounds[index]."""
    found = set()
    for kind, number, lines in rounds[:index]:
        if kind not in ("Reviewer", "Security"):
            continue
        try:
            rows, _ = tables(kind, number, lines)
        except Stop:
            continue
        found |= {key(kind, r) for r in rows if r["status"].lower() not in CLOSED}
    return found


def closed(kind, row, earlier):
    return row["status"].lower() in CLOSED and key(kind, row) in earlier


def open_problems(kind, number, findings, earlier, problems):
    for row in findings:
        if row["severity"] not in ("BLOCKER", "MAJOR") or closed(kind, row, earlier):
            continue
        if row["status"].lower() in CLOSED:
            problems.append("%s Round %d: %s at %s is marked %s, but no earlier %s round had a %s open at that "
                            "file and line: %s"
                            % (kind, number, row["severity"], where(row), row["status"], kind, row["severity"],
                               row["finding"]))
        else:
            problems.append("%s Round %d: open %s at %s: %s" % (kind, number, row["severity"], where(row),
                                                              row["finding"]))


def unchanged(task_dir, scan):
    """Paths that changed in the project since the scan, or None if it cannot be told."""
    tree = scan.get("tree")
    task_dir = task_dir.resolve()
    if not tree or task_dir.parent.name != "tasks" or task_dir.parent.parent.name != ".context":
        return None
    import worktrees
    project = task_dir.parent.parent.parent
    try:
        # The same snapshot security_scan.py takes: .context/ and .flok/ left out.
        top = worktrees.line(project, "rev-parse", "--show-toplevel")
        prefix = worktrees.line(project, "rev-parse", "--show-prefix")
        now = worktrees.snapshot(top, [prefix + ".context", prefix + ".flok"], others=worktrees.others_below(top))
        if now == tree:
            return []
        changed = worktrees.changes(top, tree, now)
    except worktrees.GitError as error:
        # The scan took a tree, so this is a repository: do not skip the check.
        raise Stop("the project cannot be compared with the scan: %s" % error)
    return sorted(path[len(prefix):] for path in changed if path.startswith(prefix))


def moved(task_dir, scan):
    """What else changed since the scan: HEAD, .flok/. [message]."""
    task_dir = task_dir.resolve()
    if task_dir.parent.name != "tasks" or task_dir.parent.parent.name != ".context":
        return []
    import worktrees
    project = task_dir.parent.parent.parent
    found = []
    if "head" in scan:
        try:
            worktrees.line(project, "rev-parse", "--git-dir")
        except worktrees.GitError as error:
            raise Stop("HEAD cannot be read: %s" % error)
        head = (worktrees.maybe(project, "rev-parse", "--verify", "-q", "HEAD^{commit}") or "").strip() or None
        if head != scan["head"]:
            found.append("HEAD moved from %s to %s" % ((scan["head"] or "no commit")[:12], (head or "no commit")[:12]))
    if "flok" in scan and worktrees.folder_digest(str(project / ".flok")) != scan["flok"]:
        found.append(".flok/ changed (the profile and the plugin's settings for this project)")
    return found


def latest_scan(task_dir):
    review = task_dir / "review"
    scans = []
    if review.is_dir():
        scans = [(int(m.group(1)), p) for p in review.iterdir()
                 for m in [re.match(r"^round-(\d+)-scan\.json$", p.name)] if m]
    if not scans:
        return None, {}
    n, path = max(scans)
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as error:
        raise Stop("%s cannot be read: %s" % (path, error))
    return path.name, data


def where(row):
    return "%s:%s" % (row["file"].strip("`"), row["line"])


def gate(task_dir):
    log = task_dir / "04-review-log.md"
    try:
        text = log.read_text(encoding="utf-8")
    except OSError as error:
        raise Stop("no review log at %s (%s)" % (log, error.strerror or error))
    rounds = sections(text)
    reviewer = [r for r in rounds if r[0] == "Reviewer"]
    security = [r for r in rounds if r[0] == "Security"]
    problems = []
    result = {"reviewer_round": reviewer[-1][1] if reviewer else None,
              "security_round": security[-1][1] if security else None}

    for kind, found in (("Reviewer", reviewer), ("Security", security)):
        if found:
            twice = [r for r in found if r[1] == found[-1][1]]
            if len(twice) > 1:
                problems.append("Round %d has %d %s entries: one round has one of each (a returned block may "
                                "not bring headings of its own)" % (found[-1][1], len(twice), kind))
    if reviewer and security:
        if reviewer[-1][1] != security[-1][1]:
            problems.append("the latest Reviewer round is Round %d but the latest Security round is Round %d"
                            % (reviewer[-1][1], security[-1][1]))
        if rounds[-1] is not security[-1]:
            problems.append("a %s round comes after the latest Security round (Round %d): the Security "
                            "round is appended last" % (rounds[-1][0].replace("Other", "later"), security[-1][1]))
        elif len(rounds) < 2 or rounds[-2] is not reviewer[-1]:
            problems.append("the latest Security round (Round %d) does not follow the latest Reviewer round "
                            "directly: a %s round is between them" % (security[-1][1],
                                                                     rounds[-2][0].replace("Other", "Tester")))

    unreadable = []
    for found in (reviewer, security):
        if found:
            kind, number, lines = found[-1]
            wrong = form(kind, number, lines)
            if wrong:
                unreadable.append("%s Round %d is not in the form the gate reads: %s. %s"
                                  % (kind, number, "; ".join(wrong), how(kind)))
    # A Reviewer row marking a Security finding resolved: the Reviewer does not
    # judge Security's findings, so the row is dropped, not sent to the Coder.
    for found, other in ((reviewer, "Security"),):
        if found:
            kind, number, lines = found[-1]
            try:
                rows, _ = tables(kind, number, lines)
            except Stop:
                continue
            index = rounds.index(found[-1])
            for row in rows:
                if row["status"].lower() not in CLOSED or closed(kind, row, opened_before(rounds, index)):
                    continue
                if (other,) + key(kind, row)[1:] in opened_before(rounds, index):
                    unreadable.append(
                        "%s Round %d marks the %s finding %s %s at %s as %s. A round lists only its own role's "
                        "findings: drop that row (the %s round says whether its finding is resolved)"
                        % (kind, number, other, row["severity"], row["finding"], where(row), row["status"],
                           other))
    if unreadable:
        raise Stop(" | ".join(unreadable))

    if not reviewer:
        problems.append("04-review-log.md has no Reviewer round")
    else:
        kind, number, lines = reviewer[-1]
        findings, _ = tables(kind, number, lines)
        verdict = verdict_of(lines)
        if verdict != "approved":
            problems.append("the Reviewer's verdict in Round %d is %r, not approved" % (number, verdict or "missing"))
        open_problems(kind, number, findings, opened_before(rounds, rounds.index(reviewer[-1])), problems)

    scan_name, scan = latest_scan(task_dir)
    hits = scan.get("hits") or []
    result["scan"] = scan_name
    if scan_name is None:
        problems.append("no pattern scan (review/round-<n>-scan.json): run security_scan.py before the "
                        "security agent")
    if not security:
        problems.append("04-review-log.md has no Security round")
        return result, problems
    kind, number, lines = security[-1]
    findings, dismissed = tables(kind, number, lines)
    verdict = verdict_of(lines)
    if verdict != "pass":
        problems.append("the Security verdict in Round %d is %r, not pass" % (number, verdict or "missing"))
    earlier = opened_before(rounds, rounds.index(security[-1]))
    open_problems(kind, number, findings, earlier, problems)
    findings = [r for r in findings if r["status"].lower() not in CLOSED or closed(kind, r, earlier)]
    if scan_name is None:
        return result, problems
    named = (field(lines, "Scan") or "").strip("` ")
    if not named.endswith(scan_name):
        problems.append("Security round %d answers %r, but the latest scan is review/%s"
                        % (number, named or "no scan", scan_name))
        return result, problems
    changed = unchanged(task_dir, scan)
    if changed:
        problems.append("the project's files changed after %s, during the review: %s. The review is of the "
                        "scanned tree only: scan and review again" % (scan_name, ", ".join(changed[:20])))
    for what in moved(task_dir, scan):
        problems.append("%s after %s, during the review. The review is of what was scanned only: scan and "
                        "review again" % (what, scan_name))
    ids = {h.get("id") for h in hits}
    reasons = {d["hit"]: d["reason"] for d in dismissed}
    for row in dismissed:
        if row["hit"] not in ids:
            problems.append("the dismissed table names %s, which is not a hit of %s" % (row["hit"], scan_name))
    for hit in hits:
        rank = SEVERITIES.index(hit.get("severity", "NIT")) if hit.get("severity") in SEVERITIES else 3
        at = (str(hit.get("file")), str(hit.get("line")))
        answered = [r for r in findings if (r["file"].strip("`"), r["line"]) == at]
        if any(SEVERITIES.index(r["severity"]) <= rank for r in answered):
            continue
        reason = reasons.get(hit.get("id"))
        if reason is not None and reason.strip().lower() not in EMPTY:
            continue
        if reason is not None:
            why = "is dismissed without a reason"
        elif answered:
            why = "is answered only by a finding of lower severity than the hit's %s" % hit.get("severity")
        else:
            why = "is not answered: no finding at its file and line, and not dismissed with a reason"
        problems.append("scan hit %s (%s) at %s:%s %s" % (hit.get("id"), hit.get("rule"), at[0], at[1], why))
    return result, problems


def main(argv):
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--task-dir", required=True, help="the task folder holding 04-review-log.md")
    args = parser.parse_args(argv)
    try:
        result, problems = gate(Path(args.task_dir))
    except Stop as error:
        print("flok review gate: cannot run: %s" % error, file=sys.stderr)
        return 2
    result = dict({"pass": not problems, "problems": problems}, **result)
    print(json.dumps(result, indent=2))
    if problems:
        print("flok review gate: blocked, %d problem(s). Ship is not offered." % len(problems), file=sys.stderr)
        return 1
    print("flok review gate: passed.", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
