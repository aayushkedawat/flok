#!/usr/bin/env python3
"""The gate between review and ship. Standard library only.

Usage (run by the /flok orchestrator, in every mode, after the Reviewer and
the security agent have both finished and their rounds are in the log):
  python3 review_gate.py --task-dir .context/tasks/<task>

Reads the latest Reviewer round and the latest Security round of
04-review-log.md, and the latest pattern scan (review/round-<n>-scan.json,
written by security_scan.py). It passes only if:

  - both rounds are there, and the Security round names the latest scan;
  - the Reviewer's verdict is not "changes requested";
  - no finding in either round is an open BLOCKER or MAJOR;
  - every scan hit is answered in the Security round: by a finding at the same
    file and line, of at least the hit's severity, or by a row in the
    dismissed table with a written reason.

A findings table is exactly
  | Severity | File | Line | Finding | Fix | Status |
with Severity one of BLOCKER, MAJOR, MINOR, NIT, and Status `open` or
`resolved`. The dismissed table is
  | Hit | File:Line | Dismissed because |

Prints JSON: {"pass": true|false, "problems": [...], ...}.

Exit codes:
  0  pass: ship may be offered to the developer
  1  blocked: each problem is named
  2  cannot run: no log, or a table it cannot read (the message says which)
"""
import argparse
import json
import re
import sys
from pathlib import Path

SEVERITIES = ("BLOCKER", "MAJOR", "MINOR", "NIT")
FINDINGS = ["Severity", "File", "Line", "Finding", "Fix", "Status"]
DISMISSED = ["Hit", "File:Line", "Dismissed because"]
CLOSED = ("resolved", "fixed")
HEADING = re.compile(r"^##\s+.*\bRound\s+(\d+)\b.*?\b(Reviewer|Security)\s*$")
EMPTY = ("", "-", "—", "–", "n/a", "none", "...")


class Stop(Exception):
    pass


def cells(line):
    return [c.strip() for c in line.strip().strip("|").split("|")]


def sections(text):
    """[(kind, round, lines)] of the Reviewer and Security rounds, in order."""
    found, current = [], None
    for line in text.splitlines():
        if line.startswith("## ") or line.startswith("##\t"):
            match = HEADING.match(line.strip())
            current = (match.group(2), int(match.group(1)), []) if match else None
            if current:
                found.append(current)
        elif line.startswith("# "):
            current = None
        elif current:
            current[2].append(line)
    return found


def tables(kind, number, lines):
    """(findings rows, dismissed rows) of one round."""
    findings, dismissed, block = [], [], []
    for line in lines + [""]:
        if line.strip().startswith("|"):
            block.append(line)
            continue
        if block:
            header = cells(block[0])
            rows = [cells(l) for l in block[1:] if not re.match(r"^\s*\|[\s:|-]*\|\s*$", l)]
            if header == FINDINGS:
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


def latest_scan(task_dir):
    review = task_dir / "review"
    scans = []
    if review.is_dir():
        scans = [(int(m.group(1)), p) for p in review.iterdir()
                 for m in [re.match(r"^round-(\d+)-scan\.json$", p.name)] if m]
    if not scans:
        return None, None
    n, path = max(scans)
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as error:
        raise Stop("%s cannot be read: %s" % (path, error))
    return path.name, data.get("hits") or []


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

    if not reviewer:
        problems.append("04-review-log.md has no Reviewer round")
    else:
        kind, number, lines = reviewer[-1]
        findings, _ = tables(kind, number, lines)
        verdict = (field(lines, "Verdict") or "").lower()
        if "change" in verdict or not verdict:
            problems.append("the Reviewer's verdict in round %d is %r, not approved" % (number, verdict or "missing"))
        for row in findings:
            if row["severity"] in ("BLOCKER", "MAJOR") and row["status"].lower() not in CLOSED:
                problems.append("Reviewer round %d: open %s at %s: %s" % (number, row["severity"], where(row),
                                                                          row["finding"]))

    scan_name, hits = latest_scan(task_dir)
    result["scan"] = scan_name
    if scan_name is None:
        problems.append("no pattern scan (review/round-<n>-scan.json): run security_scan.py before the "
                        "security agent")
    if not security:
        problems.append("04-review-log.md has no Security round")
        return result, problems
    kind, number, lines = security[-1]
    findings, dismissed = tables(kind, number, lines)
    for row in findings:
        if row["severity"] in ("BLOCKER", "MAJOR") and row["status"].lower() not in CLOSED:
            problems.append("Security round %d: open %s at %s: %s" % (number, row["severity"], where(row),
                                                                      row["finding"]))
    if scan_name is None:
        return result, problems
    named = (field(lines, "Scan") or "").strip("` ")
    if not named.endswith(scan_name):
        problems.append("Security round %d answers %r, but the latest scan is review/%s"
                        % (number, named or "no scan", scan_name))
        return result, problems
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
