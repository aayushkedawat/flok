#!/usr/bin/env python3
"""Check a task breakdown and work out the next wave. Standard library only.

Usage:
  python3 tasks.py --file <02-architecture.draft.md or 03-tasks.md> [--project .]
                   [--against <other file>]

Reads the table with this header from a markdown file:

  | # | Task | Files | Depends on | Status | Notes |

`Files` holds every path the task adds, changes or deletes, each in backticks,
separated by commas: a file, or a folder ending in `/`. Paths are relative to
the project folder.

It is an error if a task has no files, if two tasks' files overlap (names that
differ only in letter case or Unicode form are the same file), if a path leads
out of the project (a symlink counts), is under .context/, .flok/ or .git/, or
is ignored by git, and if a dependency is unknown or circular.

Nothing is dropped or weakened in silence: rows that a blank line or a comment
cuts off from the table, a second task table, a header that looks like `Files`
but is not, a folder written without its `/` and a row with too many cells are
errors too.

--against also checks that the other file's table has the same tasks, files
and dependencies.

Prints JSON: `wave` is the `todo` tasks whose dependencies are done, at most 3
(`max_parallel` in .flok/profile.json can lower that). A table without a
`Files` column (flok before F3) is accepted: one task at a time, with
`ownership` false.

Exit codes: 0 fine, 1 the breakdown has errors (all are listed on stderr),
2 a file could not be read.
"""
import argparse
import json
import os
import re
import subprocess
import sys
import unicodedata
from pathlib import Path

MAX_PARALLEL = 3
STATUSES = ("todo", "in_progress", "done", "blocked")
NONE = ("", "-", "\u2013", "\u2014", "none")


class Bad(Exception):
    """The breakdown has errors; `problems` lists them all."""

    def __init__(self, problems):
        Exception.__init__(self, "\n".join(problems))
        self.problems = problems


class Unreadable(Exception):
    pass


def git_runs(project):
    try:
        return subprocess.run(["git", "-C", str(project), "rev-parse", "--git-dir"], stdout=subprocess.DEVNULL,
                              stderr=subprocess.DEVNULL, timeout=60).returncode == 0
    except (OSError, subprocess.SubprocessError):
        return False


def is_repository_entry(git):
    """True if `git` (a path ending in .git) is one git takes for a repository:
    a .git file (a linked worktree or a submodule points through it), or a .git
    folder holding HEAD, objects/ and refs/. git passes over anything else,
    an empty .git folder included, and looks further up."""
    if os.path.isfile(git):
        return True
    return (os.path.isdir(git) and os.path.isfile(os.path.join(git, "HEAD"))
            and os.path.isdir(os.path.join(git, "objects")) and os.path.isdir(os.path.join(git, "refs")))


def in_repository(path):
    """True if `path` or a folder above it holds such a .git, which is where
    git looks for a repository (flok's git calls leave GIT_DIR out)."""
    path = os.path.abspath(str(path))
    while True:
        if is_repository_entry(os.path.join(path, ".git")):
            return True
        parent = os.path.dirname(path)
        if parent == path:
            return False
        path = parent


def fold(text):
    """Equal for names that a file system may treat as the same."""
    return unicodedata.normalize("NFC", unicodedata.normalize("NFC", text).casefold())


def pieces(path):
    return tuple(fold(p) for p in path.split("/") if p not in ("", "."))


class Entry(object):
    """One owned path: `text` as shown, `keys` to compare with."""

    def __init__(self, text, keys):
        self.text = text
        self.folder = text.endswith("/")
        self.keys = keys

    def overlaps(self, other):
        for a in self.keys:
            for b in other.keys:
                short = min(len(a), len(b))
                if a[:short] == b[:short]:
                    return True
        return False

    def covers(self, path):
        key = pieces(path)
        return any(key[:len(k)] == k if self.folder else key == k for k in self.keys)


class Task(object):
    def __init__(self, number, title, depends, status):
        self.number = number
        self.title = title
        self.depends = depends
        self.status = status
        self.entries = []

    def files(self):
        return [e.text for e in self.entries]

    def owns(self, path):
        return any(e.covers(path) for e in self.entries)


def owner_of(tasks, path):
    for task in tasks:
        if task.owns(path):
            return task
    return None


# ----------------------------------------------------------------- the table

def cells(line):
    line = line.strip()
    if not line.startswith("|"):
        return None
    parts = [c.replace("\\|", "|").strip() for c in re.split(r"(?<!\\)\|", line[1:])]
    if parts and parts[-1] == "":
        parts.pop()
    return parts


def is_task_header(found):
    return {"#", "task", "depends on", "status"} <= {c.lower() for c in found or []}


def is_divider(found):
    return bool(found) and all(re.match(r"^:?-+:?$", c) for c in found)


def find_table(text):
    """(header cells, rows, numbers of later lines that look like cut-off rows)
    of the first task table."""
    lines = text.splitlines()
    for i, line in enumerate(lines):
        names = cells(line)
        if not is_task_header(names):
            continue
        rows, end = [], len(lines)
        for n in range(i + 1, len(lines)):
            found = cells(lines[n])
            if found is None:
                end = n
                break
            if not is_divider(found):
                rows.append(found + [""] * (len(names) - len(found)))
        return names, rows, cut_off(lines, end)
    return None, [], []


def cut_off(lines, start):
    """Line numbers (from 1) after the task table that look like its rows: they
    are in no table of their own, or in a second task table."""
    found, fenced, own = [], False, False
    for n in range(start, len(lines)):
        text = lines[n].strip()
        if text.startswith(("```", "~~~")):
            fenced = not fenced
        row = None if fenced else cells(text)
        if row is None:
            own = False
            if not fenced and re.match(r"^[0-9]+\s*\|", text):
                found.append(n + 1)
        elif is_task_header(row):
            found.append(n + 1)
        elif n + 1 < len(lines) and is_divider(cells(lines[n + 1])):
            own = True  # the header of some other table
        elif not own and not is_divider(row) and re.match(r"^[0-9]+$", row[0] if row else ""):
            found.append(n + 1)
    return found


def looks_like_files(name):
    """True for a header that was probably meant to be `Files`."""
    name = name.lower()
    if re.search(r"(?<![a-z])(file|path)([ _-]?(name|path))?s?(?![a-z])", name):
        return True
    want = "files"
    return name != want and (sorted(name) == sorted(want) or any(
        name in (want[:i] + want[i + 1:], want[:i] + name[i:i + 1] + want[i + 1:]) for i in range(len(want))))


def read_path(text, project):
    """An Entry, or a sentence that says what is wrong with the path."""
    if text.startswith(("/", "~")) or ".." in text.split("/") or "\\" in text:
        return "is not a path inside the project"
    if re.search(r"[*?\x00-\x1f]", text):
        return "is a pattern; list exact paths, or a folder ending in /"
    parts = [p for p in text.split("/") if p not in ("", ".")]
    if not parts:
        return "is the whole project; list the files or folders the task needs"
    folded = [fold(p) for p in parts]
    if folded[0] in (".context", ".flok") or ".git" in folded:
        return "is in a folder that no task may own (.context/, .flok/, .git/)"
    clean = "/".join(parts) + ("/" if text.endswith("/") else "")

    # Follow symlinks: git records a change under the real folder's name.
    root = os.path.realpath(str(project))
    full = os.path.join(root, *parts)
    real = os.path.join(os.path.realpath(os.path.dirname(full)), parts[-1])
    for place in (real, os.path.realpath(full)):
        if not place.startswith(root.rstrip(os.sep) + os.sep):
            return "leads out of the project through a symlink"
    keys = {tuple(folded), pieces(os.path.relpath(real, root)),
            pieces(os.path.relpath(os.path.realpath(full), root))}
    return Entry(clean, keys)


def ignored_paths(project, paths):
    """Those of `paths` that git ignores (none if this is not a git repo)."""
    if not paths:
        return []
    try:
        proc = subprocess.run(
            ["git", "-C", str(project), "check-ignore", "-z", "--stdin"],
            input=b"\0".join(os.fsencode(p) for p in paths) + b"\0",
            stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=60)
    except (OSError, subprocess.SubprocessError) as error:
        proc, said = None, str(error)
    else:
        said = os.fsdecode(proc.stderr).strip()
    # check-ignore: 0 some ignored, 1 none, 128 also for a path it will not
    # answer for (beyond a symlink, in a submodule), which other checks name.
    # Only git failing as a whole, in a repository, stops here.
    if proc is None or proc.returncode not in (0, 1):
        if in_repository(project) and (proc is None or not git_runs(project)):
            raise Unreadable("git cannot tell which files it ignores: %s" % (said or "exit code %s" % proc.returncode))
        if proc is None:
            return []
    return [os.fsdecode(p) for p in proc.stdout.split(b"\0") if p]


def wrong_kind(task, project):
    """Problems with folders written as files and the other way round. A task
    that turns one into the other lists both, which is fine."""
    problems = []
    for entry in task.entries:
        place = os.path.join(str(project), entry.text.rstrip("/"))
        if os.path.islink(place) or any(
                e.folder != entry.folder and e.text.rstrip("/") == entry.text.rstrip("/") for e in task.entries):
            continue
        if not entry.folder and os.path.isdir(place):
            problems.append("task %d: %s is a folder; write `%s/` to own everything in it, or list its files"
                            % (task.number, entry.text, entry.text))
        elif entry.folder and os.path.isfile(place):
            problems.append("task %d: %s is a file, not a folder; write `%s`"
                            % (task.number, entry.text, entry.text.rstrip("/")))
    return problems


def parse(text, project, look=True):
    """(tasks, whether there is a Files column). Raises Bad. With `look` false
    it does not matter whether a path is a file or a folder right now: while a
    wave is open, that can be a coder's doing."""
    names, rows, stray = find_table(text)
    if names is None:
        raise Bad(["no task table found. It needs the header: "
                   "| # | Task | Files | Depends on | Status | Notes |"])
    problems = []
    if stray:
        problems.append(
            "line %s: this looks like a row of the task table, but it is not part of it. Keep all tasks in one "
            "table: no blank line, comment or second header between its rows, and a | at the start of each"
            % ", ".join(str(n) for n in stray))
    if not rows:
        raise Bad(problems or ["the task table has no rows"])
    columns = {}
    for n, name in enumerate(names):
        if name.lower() in columns and name:
            problems.append("the header %r is in the task table twice" % name)
        columns.setdefault(name.lower(), n)
    ownership = "files" in columns
    if not ownership:
        close = [name for name in names if looks_like_files(name)]
        if close:
            problems.append("the task table has the header %r; write exactly `Files`, or the files of the "
                            "tasks are not checked" % close[0])
    tasks, by_number = [], {}

    for row in rows:
        number = row[columns["#"]]
        if not re.match(r"^[1-9][0-9]*$", number):
            problems.append("a row has %r as its number; use 1, 2, 3, ..." % number)
            continue
        number = int(number)
        status = row[columns["status"]].strip("`").lower()
        if status not in STATUSES:
            problems.append("task %d has the status %r; use one of: %s"
                            % (number, status, ", ".join(STATUSES)))
        depends = []
        wanted = row[columns["depends on"]]
        if wanted.lower() not in NONE:
            for part in re.split(r"[,;]", wanted):
                match = re.match(r"^#?([0-9]+)$", part.strip())
                if match:
                    depends.append(int(match.group(1)))
                else:
                    problems.append("task %d depends on %r, which is not a task number"
                                    % (number, part.strip()))
        task = Task(number, row[columns["task"]], depends, status)
        if number in by_number:
            problems.append("task %d is in the table twice" % number)
            continue
        by_number[number] = task
        tasks.append(task)
        if not ownership:
            continue
        if len(row) > len(names):
            problems.append("task %d has %d cells, but the header has %d; write a | inside a cell as \\|"
                            % (number, len(row), len(names)))
            continue
        cell = row[columns["files"]]
        found = re.findall(r"`([^`]+)`", cell)
        rest = re.sub(r"`[^`]+`", "", cell)
        if cell.lower() in NONE:
            problems.append("task %d has no files; list every file it adds, changes or deletes" % number)
        elif re.sub(r"<br\s*/?>|[\s,;]", "", rest):
            problems.append("task %d: cannot read its files from %r; put each path in backticks, "
                            "separated by commas" % (number, cell))
        for path in found:
            entry = read_path(path.strip(), project)
            if isinstance(entry, Entry):
                task.entries.append(entry)
            else:
                problems.append("task %d: %s %s" % (number, path, entry))
        if look:
            problems += wrong_kind(task, project)

    for task in tasks:
        for number in task.depends:
            if number not in by_number:
                problems.append("task %d depends on task %d, which does not exist" % (task.number, number))
    problems += circles(tasks, by_number)

    for i, task in enumerate(tasks):
        for other in tasks[i + 1:]:
            for a in task.entries:
                for b in other.entries:
                    if a.overlaps(b):
                        problems.append(
                            "task %d (%s) and task %d (%s) both own the same file or folder; give it "
                            "to one of them and let the other depend on it"
                            % (task.number, a.text, other.number, b.text))

    owners = {}
    for task in tasks:
        for entry in task.entries:
            owners[entry.text] = task.number
    for path in ignored_paths(project, list(owners)):
        problems.append("task %d: %s is ignored by git, so flok cannot check it or carry it over; "
                        "leave it out or stop ignoring it" % (owners.get(path, 0), path))
    if problems:
        raise Bad(problems)
    return tasks, ownership


def circles(tasks, by_number):
    problems, finished = [], set()

    def visit(number, trail):
        if number in trail:
            circle = trail[trail.index(number):] + [number]
            problems.append("circular dependency: " + " needs ".join("task %d" % n for n in circle))
            return
        if number in finished or number not in by_number:
            return
        for needed in by_number[number].depends:
            visit(needed, trail + [number])
        finished.add(number)

    for task in tasks:
        visit(task.number, [])
    return problems


def differences(tasks, approved):
    problems = []
    mine = {t.number: t for t in tasks}
    theirs = {t.number: t for t in approved}
    for number in sorted(set(mine) | set(theirs)):
        a, b = mine.get(number), theirs.get(number)
        if a is None or b is None:
            problems.append("task %d is %s" % (
                number, "missing from this table" if a is None else "not in the approved table"))
        elif sorted(a.files()) != sorted(b.files()):
            problems.append("task %d has other files than in the approved table: %s, not %s"
                            % (number, ", ".join(a.files()), ", ".join(b.files())))
        elif sorted(a.depends) != sorted(b.depends):
            problems.append("task %d has other dependencies than in the approved table" % number)
    return problems


# ------------------------------------------------------------------ the wave

def max_parallel(project):
    path = Path(project) / ".flok" / "profile.json"
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return MAX_PARALLEL
    except (OSError, ValueError) as error:
        raise Unreadable("cannot read %s: %s" % (path, error))
    value = data.get("max_parallel", MAX_PARALLEL) if isinstance(data, dict) else MAX_PARALLEL
    if isinstance(value, bool) or not isinstance(value, int) or value < 1:
        raise Bad(["max_parallel in %s is %r; use 1, 2 or 3" % (path, value)])
    return min(value, MAX_PARALLEL)


def next_wave(tasks, limit):
    done = {t.number for t in tasks if t.status == "done"}
    ready, waiting = [], []
    for task in sorted(tasks, key=lambda t: t.number):
        if task.status != "todo":
            continue
        missing = [n for n in task.depends if n not in done]
        if missing:
            waiting.append({"task": task.number, "on": missing})
        else:
            ready.append(task)
    return ready[:limit], waiting


def load(path, project, look=True):
    try:
        text = Path(path).read_text(encoding="utf-8")
    except (OSError, ValueError) as error:
        raise Unreadable("cannot read %s: %s" % (path, error))
    return parse(text, project, look)


def main(argv):
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--file", required=True, help="markdown file with the task table")
    parser.add_argument("--project", default=".", help="project folder (default: current folder)")
    parser.add_argument("--against", help="file whose table must have the same tasks")
    args = parser.parse_args(argv)
    try:
        tasks, ownership = load(args.file, args.project)
        if args.against:
            problems = differences(tasks, load(args.against, args.project)[0])
            if problems:
                raise Bad(problems)
        limit = max_parallel(args.project) if ownership else 1
    except Bad as bad:
        print("flok tasks: %s is not usable:" % args.file, file=sys.stderr)
        for problem in bad.problems:
            print("  - " + problem, file=sys.stderr)
        return 1
    except Unreadable as error:
        print("flok tasks: %s" % error, file=sys.stderr)
        return 2
    wave, waiting = next_wave(tasks, limit)
    out = {
        "total": len(tasks),
        "ownership": ownership,
        "max_parallel": limit,
        "wave": [{"task": t.number, "title": t.title, "files": t.files()} for t in wave],
        "waiting": waiting,
    }
    for status in ("in_progress", "blocked", "done"):
        out[status] = [t.number for t in tasks if t.status == status]
    print(json.dumps(out, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
