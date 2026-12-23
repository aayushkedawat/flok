#!/usr/bin/env python3
"""Pattern scan over what a change adds, run before the security agent.
Standard library only.

Usage (run by the /flok orchestrator from the project folder):
  python3 security_scan.py --task-dir .context/tasks/<task> [--base <rev>] [--project .]

Reads the lines a change adds, from the merge-base of <rev> (default HEAD) and
HEAD to the working tree as it is now (uncommitted and untracked files
included, files git ignores left out, and never .context/ or .flok/), and
looks in each added line for:

  - secrets: keys, tokens, private keys, passwords written into code
    (scripts/security_patterns.json, "secrets");
  - card and PAN numbers (the same file, "personal", where in_scan is true);
  - the stack's own patterns: always those of the plugin's profile for the
    stack the project's profile names and for the stack detected from the
    project's files, plus any extra ones in the `security` list of
    .flok/profile.json (which cannot take the plugin's away): logging a
    request body, a token in SharedPreferences, pickle.loads, a shell command
    built from input, ...;
  - dependencies added without a pinned version (package.json, pubspec.yaml,
    requirements*.txt).

Prints JSON and writes the same to <task>/review/round-<n>-scan.json, n
counting up from 1:

  {"round": n, "base": "<commit>", "tree": "<the tree scanned>", "hits": [{"id": "H1", "rule": "...",
   "severity": "BLOCKER", "file": "src/a.ts", "line": 4, "message": "...",
   "match": "sk_l…0000"}]}

`tree` is the tree id of what was scanned, `head` the commit HEAD named and
`flok` a digest of the project's .flok/ folder (null if none); review_gate.py
checks that the project still has all three, so that nothing changes during
a review. Files git ignores (other than .flok/) and git hooks are not in
any of them.

`match` never holds a secret whole: the middle is cut out. The security agent
gets this file, and must answer every hit in the log: as a finding at the same
file and line, or dismissed with a reason (scripts/review_gate.py checks).

Exit codes:
  0  the scan ran (with or without hits)
  2  it could not run: not a git repo, an unknown base, no task folder
"""
import argparse
import fnmatch
import json
import os
import re
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import worktrees  # noqa: E402

PLUGIN = Path(__file__).resolve().parent.parent
PATTERNS = Path(__file__).resolve().parent / "security_patterns.json"
SEVERITIES = ("BLOCKER", "MAJOR", "MINOR", "NIT")
EMPTY_TREE = "4b825dc642cb6eb9a060e54bf8d69288fbee4904"
EXACT_NPM = re.compile(r"^(?:\d+\.\d+\.\d+(?:-[0-9A-Za-z.-]+)?(?:\+[0-9A-Za-z.-]+)?|(?:file|link|workspace):.*"
                       r"|git\+.*#[0-9a-f]{7,40}|.*\.tgz)$")


class Stop(Exception):
    pass


# -------------------------------------------------------------- the patterns

def luhn(digits):
    total, double = 0, False
    for ch in reversed(digits):
        n = int(ch)
        if double:
            n = n * 2 - 9 if n > 4 else n * 2
        total += n
        double = not double
    return total % 10 == 0


def load_shared():
    data = json.loads(PATTERNS.read_text(encoding="utf-8"))
    rules = list(data["secrets"]) + [r for r in data["personal"] if r.get("in_scan")]
    return [dict(rule, regex=re.compile(rule["pattern"])) for rule in rules]


def detected_stack(project):
    try:
        out = subprocess.run([sys.executable, str(Path(__file__).resolve().parent / "detect_profile.py"),
                              str(project)], capture_output=True, text=True, timeout=30).stdout
        return json.loads(out)["stack"]
    except (OSError, ValueError, KeyError, TypeError, subprocess.SubprocessError):
        return None


def load_stack(project):
    """The plugin's rules for the stack the project's profile names and for the
    stack detected from its files, then the project's own `security` rules as
    extras. The project's profile is the branch's own file, so it can add
    rules but never take the plugin's away."""
    try:
        profile = json.loads((project / ".flok" / "profile.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        profile = {}
    if not isinstance(profile, dict):
        profile = {}
    rules, stacks = [], []
    for stack in (profile.get("stack"), detected_stack(project)):
        if isinstance(stack, str) and re.match(r"^[a-z0-9_-]+$", stack) and stack not in stacks:
            stacks.append(stack)
            try:
                plugin = json.loads((PLUGIN / "profiles" / (stack + ".json")).read_text(encoding="utf-8"))
            except (OSError, ValueError):
                continue
            rules += plugin.get("security") or []
    extra = profile.get("security")
    rules += extra if isinstance(extra, list) else []
    out = []
    for rule in rules:
        try:
            out.append(dict(rule, regex=re.compile(rule["pattern"])))
        except (KeyError, TypeError, re.error) as error:
            raise Stop("a security pattern in the profile is not usable (%r): %s" % (rule, error))
    return out


def masked(text):
    text = text.strip()
    if len(text) <= 8:
        return text[:2] + "…"
    return text[:4] + "…" + text[-4:]


def matches(rule, path, text):
    files = rule.get("files")
    if files and not any(fnmatch.fnmatch(os.path.basename(path), p) for p in files):
        return None
    for found in rule["regex"].finditer(text):
        if rule.get("check") == "luhn" and not luhn(re.sub(r"\D", "", found.group(0))):
            continue
        return found.group(0)
    return None


# ------------------------------------------------------------- dependencies

def unpinned(path, number, text, new_lines):
    """A message if this added line adds a dependency with no pinned version."""
    name = os.path.basename(path)
    if name == "package.json":
        found = re.match(r'^\s*"(@?[A-Za-z0-9._/-]+)"\s*:\s*"([^"]*)"', text)
        if not found or not in_dependencies(new_lines, number):
            return None
        if not EXACT_NPM.match(found.group(2)):
            return "%s is added as \"%s\", not a pinned version." % (found.group(1), found.group(2))
    elif name == "pubspec.yaml":
        found = re.match(r"^\s+([a-z0-9_]+):\s*(any|\^\S+|[<>]=?\S+.*|\"[\^<>].*\"|'[\^<>].*')\s*$", text)
        if found and in_yaml_section(new_lines, number, ("dependencies", "dev_dependencies")):
            return "%s is added as \"%s\", not a pinned version." % (found.group(1), found.group(2))
    elif re.match(r"^requirements.*\.txt$", name):
        line = text.split("#", 1)[0].strip()
        if line and not line.startswith("-") and "==" not in line and "@" not in line:
            return "%s has no pinned version (==)." % line
    return None


def in_dependencies(lines, number):
    """True if line `number` (from 1) of a package.json is inside a dependencies block."""
    depth_key = []
    for i, text in enumerate(lines[:number], start=1):
        opened = re.match(r'^\s*"([^"]+)"\s*:\s*\{', text)
        if opened:
            depth_key.append(opened.group(1))
            if i == number:
                return False
            continue
        if i == number:
            return bool(depth_key) and depth_key[-1] in (
                "dependencies", "devDependencies", "peerDependencies", "optionalDependencies")
        if re.match(r"^\s*\}", text) and depth_key:
            depth_key.pop()
    return False


def in_yaml_section(lines, number, sections):
    for text in reversed(lines[:number - 1]):
        top = re.match(r"^([A-Za-z_][\w-]*):", text)
        if top:
            return top.group(1) in sections
    return False


# ----------------------------------------------------------------- the diff

def unquote(path):
    if path.startswith('"') and path.endswith('"'):
        return bytes(path[1:-1], "utf-8").decode("unicode_escape").encode("latin-1").decode("utf-8", "replace")
    return path


def added_lines(top, base, tree, prefix):
    """{path from the project: [(line number, text)]} of what the change adds."""
    args = ["-c", "core.quotePath=false", "diff-tree", "-r", "-U0", "--no-renames", "--no-ext-diff",
            "--no-textconv", "--no-color", base, tree]
    if prefix:
        args += ["--", ":(top)" + prefix.rstrip("/")]
    out = os.fsdecode(worktrees.git(top, *args))
    found, path, number = {}, None, 0
    for text in out.split("\n"):
        if text.startswith("+++ "):
            name = text[4:]
            path = None if name == "/dev/null" else unquote(name)[2:]
            if path is not None and prefix:
                path = path[len(prefix):] if path.startswith(prefix) else None
        elif text.startswith("@@"):
            hunk = re.match(r"^@@ -\S+ \+(\d+)(?:,\d+)? @@", text)
            number = int(hunk.group(1)) if hunk else 0
        elif text.startswith("+") and path is not None:
            found.setdefault(path, []).append((number, text[1:]))
            number += 1
    return found


def project_files(project, path):
    try:
        return (project / path).read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return []


def tree_of(project):
    """(top, prefix, tree) of the project's working tree as it is now, .context/
    and .flok/ left out."""
    try:
        top = Path(worktrees.line(project, "rev-parse", "--show-toplevel"))
    except worktrees.GitError:
        raise Stop("%s is not in a git repository, so there is no change to scan." % project)
    prefix = worktrees.line(project, "rev-parse", "--show-prefix")
    tree = worktrees.snapshot(top, [prefix + ".context", prefix + ".flok"], others=worktrees.others_below(top))
    return top, prefix, tree


def scan(project, base_rev):
    try:
        top = Path(worktrees.line(project, "rev-parse", "--show-toplevel"))
    except worktrees.GitError:
        raise Stop("%s is not in a git repository, so there is no change to scan." % project)
    prefix = worktrees.line(project, "rev-parse", "--show-prefix")
    if worktrees.maybe(top, "rev-parse", "--verify", "-q", "HEAD^{commit}"):
        try:
            commit = worktrees.line(top, "rev-parse", "--verify", "-q", "%s^{commit}" % base_rev)
        except worktrees.GitError:
            raise Stop("%s names no commit in this repository." % base_rev)
        base = worktrees.maybe(top, "merge-base", commit, "HEAD") or commit
    elif base_rev == "HEAD":
        base = EMPTY_TREE  # no commit yet: everything is new
    else:
        raise Stop("%s names no commit: this repository has none yet." % base_rev)
    _, _, tree = tree_of(project)
    shared, stack = load_shared(), load_stack(project)
    hits, seen = [], set()
    for path, lines in sorted(added_lines(top, base, tree, prefix).items()):
        new_lines = None
        for number, text in lines:
            for rule in shared + stack:
                found = matches(rule, path, text)
                # The same rule can come from two stacks' profiles: one hit per rule and line.
                if found is not None and (rule["id"], path, number) not in seen:
                    seen.add((rule["id"], path, number))
                    hits.append({"rule": rule["id"], "severity": rule["severity"], "file": path, "line": number,
                                 "message": rule["message"], "match": masked(found)})
            if os.path.basename(path) in ("package.json", "pubspec.yaml") or path.endswith(".txt"):
                if new_lines is None:
                    new_lines = project_files(project, path)
                said = unpinned(path, number, text, new_lines)
                if said:
                    hits.append({"rule": "unpinned-dependency", "severity": "MINOR", "file": path, "line": number,
                                 "message": said, "match": masked(text)})
    for i, hit in enumerate(hits, start=1):
        hit["id"] = "H%d" % i
    return base, tree, [{k: h[k] for k in ("id", "rule", "severity", "file", "line", "message", "match")} for h in hits]


def main(argv):
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--project", default=".", help="project folder (default: current folder)")
    parser.add_argument("--task-dir", required=True, help="the task folder")
    parser.add_argument("--base", default="HEAD", help="compare with the merge-base of this and HEAD (default HEAD)")
    args = parser.parse_args(argv)
    project = Path(args.project).resolve()
    task_dir = Path(args.task_dir)
    if not task_dir.is_absolute():
        task_dir = project / task_dir
    try:
        if not task_dir.is_dir():
            raise Stop("no task folder at %s" % task_dir)
        base, tree, hits = scan(project, args.base)
        review = task_dir / "review"
        review.mkdir(exist_ok=True)
        n = 1 + max([int(m.group(1)) for m in (re.match(r"^round-(\d+)-scan\.json$", p.name)
                                                for p in review.iterdir()) if m] or [0])
        head = worktrees.maybe(project, "rev-parse", "--verify", "-q", "HEAD^{commit}")
        result = {"round": n, "base": base, "tree": tree, "head": (head or "").strip() or None,
                  "flok": worktrees.folder_digest(str(project / ".flok")), "hits": hits}
        text = json.dumps(result, indent=2) + "\n"
        (review / ("round-%d-scan.json" % n)).write_text(text, encoding="utf-8")
    except (Stop, worktrees.GitError) as error:
        print("flok security scan: %s" % error, file=sys.stderr)
        return 2
    except OSError as error:
        print("flok security scan: could not read or write: %s" % error, file=sys.stderr)
        return 2
    sys.stdout.write(text)
    by = {}
    for hit in hits:
        by[hit["severity"]] = by.get(hit["severity"], 0) + 1
    print("flok security scan, round %d: %d hit(s) %s, written to %s" % (
        n, len(hits), json.dumps(by), review / ("round-%d-scan.json" % n)), file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
