#!/usr/bin/env python3
"""One git worktree per coder, an ownership check, and an all-or-nothing merge.
Standard library only.

Usage (run by the /flok orchestrator from the project folder):
  python3 worktrees.py start  --task-dir .context/tasks/<task> --tasks 1,2 [--in-place]
  python3 worktrees.py check  --task-dir ... [--mine <path>]... [--mine-git]
  python3 worktrees.py merge  --task-dir ... [--without <n>]...
  python3 worktrees.py clean  --task-dir ... [--discard <n>]...
  python3 worktrees.py status --task-dir ...

start   Takes a snapshot of the developer's working tree, uncommitted and
        untracked files included, and makes a worktree of it per task at
        .flok/worktrees/<task>/t<n>. Runs the profile's install command in
        each (not for python, see below). Prints JSON with the folders. With
        one task, or --in-place, no worktree is made: the coder works in the
        main tree, and only the check below applies.
check   Compares what changed, read from git, with the Files column of
        03-tasks.md. A change to a file the task does not own fails, in its
        worktree or in the main tree. --mine accepts a change in the main tree
        that the developer made; --mine-git does so for the branch, index,
        commits and stash.
merge   Puts the checked results into the main tree: all of them or none.
        --without leaves a blocked task out.
clean   Removes the worktrees and the snapshots flok made. Refuses if that
        would drop unmerged work, unless --discard names the task.
status  Says where the wave is and which command comes next. Changes nothing.

Exit codes:
  0  done
  1  refused: the check failed, the results do not apply, or work would be lost
  2  wrong use: wrong order, unknown task, something unreadable or a full disk;
     the message says what to do, then the same command can be run again
  3  worktrees (or, for one task, the check) are not possible here, or git
     refused to make them; the message says what to do instead

The developer's branch, commits, index and stash are never written. A snapshot
is made with a temporary index and held by a ref under refs/flok/<task>/. It
can hold untracked files that git does not ignore (a .env, say), so it must
never be pushed; `clean` deletes the refs. .context/ and .flok/ are never in it.

Where a wave is, is kept in .flok/worktrees/<task>/wave.json, written before
each step that changes something, so any command can be run again after a kill.

The install command is not run in worktrees of python projects: `pip install
-e .` there would point the developer's environment at a folder that is about
to be deleted.
"""
import argparse
import contextlib
import fcntl
import hashlib
import json
import os
import re
import shlex
import shutil
import signal
import subprocess
import sys
import tempfile
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import tasks as breakdown  # noqa: E402

OK, REFUSED, WRONG, NOT_HERE = range(4)
# The Bash tool stops a call after at most 600 seconds.
INSTALL_LIMIT = 540
AGAIN = "\nThe disk is full. Free some space, then run the same command again."
LINK, REPO_IN_REPO = "120000", "160000"


class Stop(Exception):
    def __init__(self, code, message):
        Exception.__init__(self, message)
        self.code = code


class GitError(Exception):
    pass


def disk_full(error):
    return "No space left on device" in str(error) or "Disk quota exceeded" in str(error)


def step(name):
    """Called between any two steps that change something. Does nothing; the
    tests replace it to kill the process there."""


# ----------------------------------------------------------------------- git

def git(cwd, *args, **options):
    """Output (bytes) of a git command that ignores the developer's hooks."""
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    for who in ("AUTHOR", "COMMITTER"):
        env["GIT_%s_NAME" % who] = "flok"
        env["GIT_%s_EMAIL" % who] = "flok@localhost"
    if options.get("index"):
        env["GIT_INDEX_FILE"] = str(options["index"])
    command = ["git", "-C", str(cwd), "-c", "core.hooksPath=/dev/null", "-c", "core.fsmonitor=false",
               "-c", "advice.addEmbeddedRepo=false", "-c", "apply.whitespace=nowarn",
               "-c", "apply.ignoreWhitespace=no"] + [str(a) for a in args]
    try:
        proc = subprocess.run(command, input=options.get("data", b""), env=env,
                              stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    except OSError as error:
        raise GitError("git could not be run: %s" % error)
    if proc.returncode != 0:
        raise GitError("git %s failed: %s" % (args[0], os.fsdecode(proc.stderr).strip()))
    return proc.stdout


def line(cwd, *args, **options):
    return os.fsdecode(git(cwd, *args, **options)).strip("\n")


def maybe(cwd, *args):
    try:
        return line(cwd, *args)
    except GitError:
        return ""


def changes(top, old, new):
    """{path: (old mode, old sha, new mode, new sha)} between two trees."""
    fields = git(top, "diff-tree", "-r", "-z", "--raw", "--no-renames", "--full-index", old, new).split(b"\0")
    found = {}
    for i in range(0, len(fields) - 1, 2):
        old_mode, new_mode, old_sha, new_sha, _ = os.fsdecode(fields[i]).lstrip(":").split(" ")
        found[os.fsdecode(fields[i + 1])] = (old_mode, old_sha, new_mode, new_sha)
    return found


@contextlib.contextmanager
def temporary_index():
    folder = tempfile.mkdtemp(prefix="flok-index-")
    try:
        yield os.path.join(folder, "index")
    finally:
        shutil.rmtree(folder, ignore_errors=True)


def tree_with(top, tree, entries):
    """`tree` with some entries replaced: {path: (mode, sha)}; mode 000000 removes."""
    with temporary_index() as index:
        git(top, "read-tree", tree, index=index)
        # Removals first: a file may make room for a folder of the same name.
        ordered = sorted(entries.items(), key=lambda e: int(e[1][0]) != 0)
        data = b"".join(os.fsencode("%s %s\t%s\0" % (mode, sha, path)) for path, (mode, sha) in ordered)
        git(top, "update-index", "-z", "--index-info", index=index, data=data)
        return line(top, "write-tree", index=index)


def patch(top, old, new):
    return git(top, "diff-tree", "-r", "-p", "--binary", "--full-index", "--no-renames", "--no-ext-diff",
               "--no-textconv", "--no-color", "--src-prefix=a/", "--dst-prefix=b/", old, new)


def snapshot(top, leave_out=()):
    """The tree of everything git does not ignore in a working tree, made
    without touching its index."""
    with temporary_index() as index:
        real = os.path.join(str(top), line(top, "rev-parse", "--git-path", "index"))
        if os.path.exists(real):
            shutil.copy2(real, index)
        git(top, "add", "-A", index=index)
        if leave_out:
            git(top, "rm", "-r", "-q", "-f", "--cached", "--ignore-unmatch", "--",
                *[":(top,literal)" + path for path in leave_out], index=index)
        return line(top, "write-tree", index=index)


def git_state(top):
    """What else of the developer's could change: {what: value}."""
    index = git(top, "ls-files", "--stage", "-v", "-z")
    return {
        "the checked-out branch": maybe(top, "symbolic-ref", "-q", "HEAD"),
        "the current commit (HEAD)": maybe(top, "rev-parse", "-q", "--verify", "HEAD"),
        "the index (staged changes)": hashlib.sha256(index).hexdigest(),
        "the stash": maybe(top, "stash", "list", "--format=%H"),
    }


# ------------------------------------------------------------------ the wave

class Wave(object):
    """The project, the task, and what wave.json says about the open wave."""

    def __init__(self, project, task_dir):
        self.project = Path(project).expanduser().resolve()
        self.task_dir = Path(os.path.abspath(os.path.expanduser(str(task_dir))))
        if not self.task_dir.is_dir():
            raise Stop(WRONG, "there is no task folder at %s" % self.task_dir)
        self.all = self.project / ".flok" / "worktrees"
        self.folder = self.all / self.task_dir.name
        self.file = self.folder / "wave.json"
        slug = re.sub(r"[^A-Za-z0-9_-]+", "-", self.task_dir.name).strip("-")
        if slug != self.task_dir.name:
            slug += "-" + hashlib.sha256(os.fsencode(self.task_dir.name)).hexdigest()[:8]
        self.data = None
        try:
            self.data = json.loads(self.file.read_text(encoding="utf-8"))
        except FileNotFoundError:
            pass
        except (OSError, ValueError) as error:
            raise Stop(WRONG, "cannot read %s: %s. The coders' folders are next to it; look at them "
                              "before you delete anything." % (self.file, error))
        top = maybe(self.project, "rev-parse", "--show-toplevel")
        self.top = Path(top).resolve() if top else None
        self.prefix = ""
        if self.top and self.top != self.project:
            self.prefix = str(self.project.relative_to(self.top)) + "/"
        # Linked worktrees share their refs, and two projects in one repo do
        # too: a task folder of the same name there must not meet this one.
        place = [self.prefix]
        if self.top:
            own, common = (os.path.realpath(os.path.join(str(self.top), maybe(self.top, "rev-parse", option)))
                           for option in ("--git-dir", "--git-common-dir"))
            place.append("" if own == common else os.path.basename(own))
        if any(place):
            slug += "-" + hashlib.sha256(os.fsencode("\0".join(place))).hexdigest()[:8]
        self.refs = "refs/flok/%s/" % slug.lstrip("-")

    def save(self, **keys):
        self.data = dict(self.data or {}, **keys)
        tmp = self.file.with_name("wave.json.tmp")
        with open(str(tmp), "w", encoding="utf-8") as handle:
            json.dump(self.data, handle, indent=2)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(str(tmp), str(self.file))

    # -- what is in wave.json

    @property
    def phase(self):
        return self.data["phase"] if self.data else None

    @property
    def in_place(self):
        return self.data["mode"] == "in-place"

    @property
    def numbers(self):
        return self.data["tasks"]

    def names(self):
        return ", ".join(str(n) for n in self.numbers)

    def root(self, number):
        """The worktree's top folder."""
        return self.folder / ("t%d" % number)

    def work(self, number):
        """The project folder inside the worktree: where the coder works."""
        return self.root(number) / self.prefix if self.prefix else self.root(number)

    # -- helpers

    def hold(self, name, tree, parent=None):
        """Keep a tree from being garbage collected, under refs/flok/."""
        commit = line(self.top, "commit-tree", tree, "-m", "flok snapshot: do not push",
                      *(["-p", parent] if parent else []))
        git(self.top, "update-ref", self.refs + name, commit)
        return commit

    def main_tree(self):
        return snapshot(self.top, [self.prefix + ".context", self.prefix + ".flok"])

    def task_tree(self, number):
        root = self.root(number)
        if not root.is_dir() or os.path.realpath(maybe(root, "rev-parse", "--show-toplevel")) != str(root):
            raise Stop(REFUSED, "task %d: its worktree %s is gone or is no longer a git worktree. Nothing "
                                "was merged. Run clean, then start the wave again." % (number, self.work(number)))
        return snapshot(root)

    def local(self, path):
        """A path from git as the task table writes it, or None outside the project."""
        if not self.prefix:
            return path
        return path[len(self.prefix):] if path.startswith(self.prefix) else None

    def documents(self):
        """Hashes of the approved files the coders work from."""
        names = ["01-prd.md", "02-architecture.md"] + ([] if self.in_place else ["03-tasks.md"])
        places = [self.task_dir / n for n in names] + [self.project / ".flok" / "profile.json"]
        found = {}
        for place in places:
            try:
                found[str(place)] = hashlib.sha256(place.read_bytes()).hexdigest()
            except OSError:
                found[str(place)] = None
        return found

    def table(self):
        try:
            return breakdown.load(self.task_dir / "03-tasks.md", self.project)
        except breakdown.Bad as bad:
            raise Stop(WRONG, "03-tasks.md is not usable:\n  - " + "\n  - ".join(bad.problems))
        except breakdown.Unreadable as error:
            raise Stop(WRONG, str(error))

    def put_back(self, path, ref, entry):
        """The command that gives a file of the main tree the content it has in `ref`."""
        if int(entry[0]) == 0:
            return "rm -- %s" % shlex.quote(str(self.top / path))
        return "git -C %s restore --source=%s --worktree -- %s" % (
            shlex.quote(str(self.top)), self.refs + ref, shlex.quote(":(top,literal)" + path))


def need(wave, command, *phases):
    if wave.data is None:
        raise Stop(WRONG, "%s: no wave is open for this task. Run start first." % command)
    if wave.phase not in phases:
        raise Stop(WRONG, "%s is not possible now. %s" % (command, describe(wave)))


def describe(wave):
    nexts = {
        "starting": "start was interrupted: run start again (or clean)",
        "running": "wait for every coder, then run check",
        "checked": "run clean" if wave.data["mode"] == "in-place" else "run merge",
        "merging": "merge was interrupted: run merge again to finish it",
        "merged": "run clean",
        "cleaning": "clean was interrupted: run clean again to finish it",
    }
    return "The wave with tasks %s is in phase `%s`; next: %s." % (
        wave.names(), wave.phase, nexts[wave.phase])


# --------------------------------------------------------------------- start

def start(wave, numbers, in_place):
    mode = "in-place" if in_place or len(numbers) == 1 else "worktrees"
    if wave.data is not None and wave.phase != "starting":
        if wave.phase in ("running", "checked") and (numbers, mode) == (wave.numbers, wave.data["mode"]):
            return print_wave(wave, resumed=True)
        raise Stop(WRONG, "a wave is still open. " + describe(wave))

    table, ownership = wave.table()
    by_number = {t.number: t for t in table}
    for number in numbers:
        if number not in by_number:
            raise Stop(WRONG, "there is no task %d in 03-tasks.md" % number)
    if not in_place:
        done = {t.number for t in table if t.status == "done"}
        for number in numbers:
            missing = [n for n in by_number[number].depends if n not in done]
            if missing:
                raise Stop(WRONG, "task %d cannot start: it depends on %s, not done yet"
                           % (number, ", ".join("task %d" % n for n in missing)))
            if by_number[number].status not in ("todo", "in_progress"):
                raise Stop(WRONG, "task %d is `%s`" % (number, by_number[number].status))

    possible(wave, mode, ownership)
    if wave.data is not None:
        remove(wave)  # a start that was killed: no coder has run yet
    for number in numbers if mode == "worktrees" else []:
        if os.path.lexists(str(wave.root(number))):
            raise Stop(WRONG, "%s is in the way and flok has no record of making it. Move or delete it."
                       % wave.root(number))

    wave.folder.mkdir(parents=True, exist_ok=True)
    ignore = wave.all / ".gitignore"
    if not ignore.exists() or ignore.read_text() != "*\n":
        ignore.write_text("*\n")
    step("folder")
    wave.save(v=1, phase="starting", mode=mode, tasks=numbers, started={}, results={})
    step("recorded")
    try:
        prepare(wave, numbers, mode)
    except GitError as error:
        if disk_full(error):
            raise
        remove(wave)
        raise Stop(NOT_HERE, "git refused, so this wave cannot start here: %s\nNo coder was started and the main "
                             "tree is untouched. Fix the cause and run start again, or run the tasks one at a "
                             "time in the main tree. If it was one task already, its files cannot be checked: "
                             "say that its ownership was not checked." % error)
    step("running")
    return print_wave(wave)


def prepare(wave, numbers, mode):
    """Snapshot, worktrees and install. Raises GitError if git refuses one."""
    base = wave.main_tree()
    commit = wave.hold("main", base, maybe(wave.top, "rev-parse", "-q", "--verify", "HEAD") or None)
    git(wave.top, "update-ref", wave.refs + "base", commit)
    step("snapshot")
    if mode == "worktrees":
        flagged = [f for f in hidden(wave) if any(
            t.owns(wave.local(f)) for t in wave.table()[0] if t.number in numbers and wave.local(f) is not None)]
        if flagged:
            remove(wave)
            raise Stop(NOT_HERE, hidden_message(wave, flagged) + "\nNo coder was started. Or run the tasks one "
                                                                 "at a time in the main tree.")
        known = registered(wave)
        for number in numbers:
            if os.path.realpath(str(wave.root(number))) in known:  # its folder was deleted by hand
                git(wave.top, "worktree", "remove", "--force", "--force", wave.root(number))
            git(wave.top, "worktree", "add", "-q", "--detach", wave.root(number), commit)
            step("worktree")
        install(wave)
        step("installed")
    started = {}
    for number in numbers if mode == "worktrees" else []:
        started[str(number)] = wave.task_tree(number)
        wave.hold("t%d-start" % number, started[str(number)])
    step("held")
    wave.save(phase="running", base=base, main=base, started=started,
              git=git_state(wave.top), documents=wave.documents())


def hidden(wave):
    """{path: flag} of files that git was told not to look at: their content is
    not in a snapshot, so a result cannot be merged into them."""
    found = {}
    for entry in git(wave.top, "ls-files", "-v", "-z").split(b"\0"):
        tag, path = os.fsdecode(entry[:1]), os.fsdecode(entry[2:])
        if (tag.upper() == "S" or tag.islower()) and os.path.lexists(os.path.join(str(wave.top), path)):
            found[path] = "skip-worktree" if tag.upper() == "S" else "assume-unchanged"
    return found


def hidden_message(wave, paths):
    flags = hidden(wave)
    return "git was told to ignore changes in these files, so flok cannot see what is in them:\n" + "\n".join(
        "  - %s\n      git -C %s update-index --no-%s -- %s"
        % (path, shlex.quote(str(wave.top)), flags[path], shlex.quote(path)) for path in sorted(paths)) + (
        "\nThe developer can run the command for each and try again.")


def possible(wave, mode, ownership):
    """Stop with exit code 3 if git cannot carry this wave."""
    alone = "Run the tasks one at a time in the main tree."
    if not ownership:
        raise Stop(NOT_HERE, "03-tasks.md has no Files column (it was made before F3), so there is nothing "
                             "to check ownership against. " + alone)
    if wave.top is None:
        raise Stop(NOT_HERE, "this is not a git working tree, so neither worktrees nor the ownership check "
                             "are possible. " + alone)
    if mode == "in-place":
        return
    if not maybe(wave.top, "rev-parse", "-q", "--verify", "HEAD"):
        raise Stop(NOT_HERE, "the repo has no commit yet, so worktrees are not possible. " + alone)
    for name, what in (("MERGE_HEAD", "merge"), ("rebase-merge", "rebase"), ("rebase-apply", "rebase"),
                       ("CHERRY_PICK_HEAD", "cherry-pick"), ("REVERT_HEAD", "revert")):
        if os.path.exists(os.path.join(str(wave.top), line(wave.top, "rev-parse", "--git-path", name))):
            raise Stop(NOT_HERE, "a %s is in progress in this repo. Finish it first, or: %s" % (what, alone))
    if any(entry.startswith(b"160000 ") for entry in git(wave.top, "ls-files", "--stage", "-z").split(b"\0")):
        raise Stop(NOT_HERE, "the repo has submodules, which a worktree does not carry. " + alone)


def install(wave):
    """Run the profile's install command in every worktree, at the same time:
    what git ignores (node_modules, .dart_tool) is not in the snapshot."""
    try:
        profile = json.loads((wave.project / ".flok" / "profile.json").read_text(encoding="utf-8"))
        entry = profile["commands"]["install"]
        command = str(entry.get("run") or "").strip()
        limit = entry.get("timeout")
        stack = profile.get("stack")
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        return
    if not command or stack == "python":
        return
    if isinstance(limit, bool) or not isinstance(limit, (int, float)) or limit <= 0:
        limit = INSTALL_LIMIT
    deadline = time.monotonic() + min(limit, INSTALL_LIMIT)
    running = []
    for number in wave.numbers:
        log = wave.folder / ("install-t%d.log" % number)
        with open(str(log), "wb") as out:
            running.append((number, log, subprocess.Popen(
                command, shell=True, cwd=str(wave.work(number)), stdin=subprocess.DEVNULL,
                stdout=out, stderr=subprocess.STDOUT, start_new_session=True)))
    failed = None
    for number, log, proc in running:
        try:
            code = proc.wait(timeout=max(0.1, deadline - time.monotonic()))
        except subprocess.TimeoutExpired:
            code = "none, it ran out of time"
        if code != 0 and failed is None:
            tail = log.read_text(encoding="utf-8", errors="replace").splitlines()[-20:]
            failed = "`%s` failed in the worktree for task %d (exit code %s):\n%s" % (
                command, number, code, "\n".join(tail))
    for _, _, proc in running:
        if proc.poll() is None:
            try:
                os.killpg(proc.pid, signal.SIGKILL)
            except OSError:
                pass
            proc.wait()
    if failed:
        remove(wave)
        raise Stop(NOT_HERE, failed + "\nNo coder was started and the worktrees are removed. Fix the "
                                      "install command, or run the tasks one at a time in the main tree.")


def print_wave(wave, resumed=False):
    owned = {t.number: t.files() for t in wave.table()[0]}
    print(json.dumps({
        "mode": wave.data["mode"], "phase": wave.phase, "resumed": resumed, "tasks": wave.numbers,
        "worktrees": {} if wave.in_place else {str(n): str(wave.work(n)) for n in wave.numbers},
        "files": {str(n): owned.get(n, []) for n in wave.numbers},
        "task_files": str(wave.task_dir),
    }, indent=2))
    return OK


# --------------------------------------------------------------------- check

def whose(table, path):
    owner = breakdown.owner_of(table, path) if path is not None else None
    return "task %d" % owner.number if owner else "nobody"


def main_changes(wave, table):
    """Problems: what changed in the main tree that should not have."""
    problems = []
    allowed = [t for t in table if t.number in wave.numbers] if wave.in_place else []
    for path, entry in sorted(changes(wave.top, wave.data["main"], wave.main_tree()).items()):
        local = wave.local(path)
        if local is not None and any(t.owns(local) for t in allowed):
            continue
        text = "main tree: %s changed while the wave was open; it belongs to %s.\n" % (
            local or path, whose(table, local))
        text += "    If a coder did it, this puts it back:\n      %s\n" % wave.put_back(path, "main", entry)
        owner = breakdown.owner_of(table, local) if local is not None else None
        if owner and owner.number in wave.numbers:
            text += "    It belongs to a task of this wave, so it cannot be kept as it is."
        else:
            text += "    If the developer did it: check --mine %s" % shlex.quote(local or path)
        problems.append(text)
    now = git_state(wave.top)
    for what in sorted(now):
        if now[what] != wave.data["git"][what]:
            problems.append("main tree: %s changed while the wave was open. No coder may do that. If the "
                            "developer did it: check --mine-git" % what)
    return problems


def accept(wave, table, mine, mine_git):
    """Take changes the developer says are theirs into the starting point."""
    if mine:
        found = changes(wave.top, wave.data["main"], wave.main_tree())
        take = {}
        for given in mine:
            entry = breakdown.read_path(given, wave.project)
            if not isinstance(entry, breakdown.Entry):
                raise Stop(WRONG, "--mine %s %s" % (given, entry))
            for path in found:
                local = wave.local(path)
                if local is None or not entry.covers(local):
                    continue
                owner = breakdown.owner_of(table, local)
                if owner and owner.number in wave.numbers:
                    raise Stop(REFUSED, "--mine: %s belongs to task %d, which is in this wave. Its coder's "
                                        "version and the one in the main tree cannot both stay: save the "
                                        "main tree's version elsewhere and put the file back."
                               % (local, owner.number))
                take[path] = found[path][2:]
        if take:
            tree = tree_with(wave.top, wave.data["main"], take)
            wave.hold("main", tree)
            step("accepted")
            wave.save(main=tree)
    if mine_git:
        wave.save(git=git_state(wave.top))


def task_changes(wave, table, number, result):
    """(problems, {path: (mode, sha)} that the task's owned files end up with)"""
    task = next(t for t in table if t.number == number)
    problems = []
    for path, entry in sorted(changes(wave.top, wave.data["started"][str(number)], result).items()):
        local = wave.local(path)
        if local is None or not task.owns(local):
            problems.append("task %d changed %s in its worktree, which belongs to %s."
                            % (number, local or path, whose(table, local)))
    owned = {}
    for path, entry in changes(wave.top, wave.data["base"], result).items():
        local = wave.local(path)
        if local is None or not task.owns(local):
            continue
        owned[path] = entry[2:]
        if entry[2] == REPO_IN_REPO:
            problems.append("task %d: %s is a git repo of its own; it cannot be merged." % (number, local))
        elif entry[2] == LINK:
            target = os.fsdecode(git(wave.top, "cat-file", "blob", entry[3]))
            place = os.path.normpath(os.path.join(os.path.dirname(path), target))
            if os.path.isabs(target) or place.split("/")[0] == "..":
                problems.append("task %d: %s is a symlink that leads out of the repo (%s)."
                                % (number, local, target))
    for item in task.entries:
        place = self_path(wave, number, item)
        if not item.folder and os.path.lexists(place) and not maybe(
                wave.top, "ls-tree", result, "--", ":(literal)" + wave.prefix + item.text):
            problems.append("task %d: %s is there but git ignores it, so it would not be merged."
                            % (number, item.text))
    return problems, owned


def self_path(wave, number, item):
    return os.path.join(str(wave.work(number)), item.text)


def check(wave, mine, mine_git):
    need(wave, "check", "running", "checked")
    if wave.phase == "checked":
        wave.save(phase="running", results={})
        step("reopened")
    table, _ = wave.table()
    accept(wave, table, mine, mine_git)
    step("looking")
    problems = main_changes(wave, table)
    for place, digest in sorted(wave.documents().items()):
        if digest != wave.data["documents"].get(place):
            problems.append("%s changed while the wave was open. It is the approved input of every coder; "
                            "put it back before you go on." % place)
    results = {}
    for number in [] if wave.in_place else wave.numbers:
        try:
            results[str(number)] = wave.task_tree(number)
        except Stop as stop:
            problems.append(str(stop))
            continue
        found, owned = task_changes(wave, table, number, results[str(number)])
        problems += found
        if not owned:
            print("note: task %d changed none of its files" % number)
    if problems:
        print("flok check: FAILED. Nothing was merged.")
        for problem in problems:
            print("  - " + problem)
        return REFUSED
    for number in results:
        wave.hold("t%s" % number, results[number])
    step("held")
    wave.save(phase="checked", results=results)
    step("checked")
    print("flok check: passed. Every change is in a file its task owns. " + describe(wave))
    return OK


# --------------------------------------------------------------------- merge

def merge(wave, without):
    if wave.data is not None and wave.phase == "merged":
        print("already merged. " + describe(wave))
        return OK
    need(wave, "merge", "checked", "merging")
    if wave.in_place:
        print("nothing to merge: this wave ran in the main tree. " + describe(wave))
        return OK
    if wave.phase == "merging":
        return write_result(wave)
    for number in without:
        if number not in wave.numbers:
            raise Stop(WRONG, "--without %d: that task is not in this wave" % number)

    table, _ = wave.table()
    kept = "Nothing was merged. The worktrees are kept:\n" + "\n".join(
        "    task %d: %s" % (n, wave.work(n)) for n in wave.numbers)
    for number in wave.numbers:
        if number not in without and wave.task_tree(number) != wave.data["results"][str(number)]:
            raise Stop(REFUSED, "task %d: its worktree changed after the check. Run check again.\n%s"
                       % (number, kept))
    problems = main_changes(wave, table)
    if problems:
        raise Stop(REFUSED, "the main tree changed after the check:\n  - %s\n%s" % ("\n  - ".join(problems), kept))

    # All patches together in a temporary index, then against the real files.
    base, main = wave.data["base"], wave.data["main"]
    with temporary_index() as index:
        git(wave.top, "read-tree", main, index=index)
        for number in wave.numbers:
            if number in without:
                continue
            _, owned = task_changes(wave, table, number, wave.data["results"][str(number)])
            change = patch(wave.top, base, tree_with(wave.top, base, owned))
            try:
                if change:
                    git(wave.top, "apply", "--cached", "--binary", "-", index=index, data=change)
            except GitError as error:
                raise Stop(REFUSED, "the result of task %d does not apply: %s\n%s" % (number, error, kept))
        target = line(wave.top, "write-tree", index=index)
    wanted = changes(wave.top, main, target)
    flagged = set(hidden(wave)) & set(wanted)
    if flagged:
        raise Stop(REFUSED, "%s\n%s" % (hidden_message(wave, flagged), kept))
    try:
        change = patch(wave.top, main, target)
        if change:
            git(wave.top, "apply", "--check", "--binary", "-", data=change)
    except GitError as error:
        raise Stop(REFUSED, "the results do not apply to the main tree: %s\n%s" % (error, kept))
    wave.hold("target", target)
    step("tested")
    wave.save(phase="merging", target=target, without=without, modes=modes(wave, wanted))
    step("merging")
    return write_result(wave)


def modes(wave, wanted):
    """{path: permissions} for the files a merge changes: git rewrites a file,
    and knows only whether it is executable."""
    found = {}
    for path, (old_mode, _, new_mode, _) in wanted.items():
        if old_mode.startswith("100") and new_mode.startswith("100"):
            with contextlib.suppress(OSError):
                mode = os.lstat(os.path.join(str(wave.top), path)).st_mode & 0o777
                if old_mode != new_mode:
                    mode = mode | (mode & 0o444) >> 2 if new_mode == "100755" else mode & ~0o111
                found[path] = mode
    return found


def write_result(wave):
    """Bring the main tree from `main` to `target`. Also finishes a merge that
    was killed: each file then has its old or its new content."""
    main, target = wave.data["main"], wave.data["target"]
    wanted = changes(wave.top, main, target)

    def look():
        """(the tree now, files still to write, files that are neither old nor new)"""
        now = wave.main_tree()
        away = changes(wave.top, target, now)
        moved = changes(wave.top, main, now)
        return now, [p for p in wanted if p in away], [p for p in wanted if p in away and p in moved]

    now, missing, broken = look()
    if broken:
        raise Stop(REFUSED, "the merge was interrupted and these files are neither as they were nor as the "
                            "coders left them. Someone edited them since, or they were cut off while being "
                            "written. Save what you need from them, run the command for each, then merge "
                            "again:\n" + "\n".join("  - %s\n      %s" % (
                                wave.local(p) or p, wave.put_back(p, "target", wanted[p][2:])) for p in sorted(broken)))
    if missing:
        full = tree_with(wave.top, now, {p: wanted[p][2:] for p in missing})
        change = patch(wave.top, now, full)
        try:
            git(wave.top, "apply", "--check", "--binary", "-", data=change)
            git(wave.top, "apply", "--binary", "-", data=change)
        except GitError as error:
            raise Stop(REFUSED, "the merge could not be finished: %s\nFix that and run merge again. The "
                                "coders' work is still in %s." % (error, wave.folder))
        step("written")
        _, missing, _ = look()
        if missing:
            raise Stop(REFUSED, "after the merge these files are not as the coders left them: %s. Look at "
                                "them and run merge again." % ", ".join(sorted(missing)))
    for path, mode in wave.data.get("modes", {}).items():
        place = os.path.join(str(wave.top), path)
        if not os.path.islink(place) and os.stat(place).st_mode & 0o777 != mode:
            os.chmod(place, mode)
    wave.save(phase="merged")
    step("merged")
    merged = [n for n in wave.numbers if n not in wave.data["without"]]
    print("flok merge: the results of tasks %s are in the main tree, not staged and not committed."
          % ", ".join(str(n) for n in merged))
    for path in sorted(wanted):
        print("  " + path)
    print(describe(wave))
    return OK


# --------------------------------------------------------------------- clean

def registered(wave):
    """The worktrees git knows about."""
    out = maybe(wave.top, "worktree", "list", "--porcelain")
    return {os.path.realpath(l[len("worktree "):]) for l in out.splitlines() if l.startswith("worktree ")}


def remove(wave):
    """Delete what the wave made, and nothing else. wave.json goes last."""
    for number in [] if wave.in_place else wave.numbers:
        root = wave.root(number)
        if os.path.realpath(str(root)) in registered(wave):
            try:
                git(wave.top, "worktree", "remove", "--force", "--force", root)
            except GitError:
                pass  # half made or half deleted; the next lines finish it
        if os.path.lexists(str(root)):
            shutil.rmtree(str(root))
            if os.path.realpath(str(root)) in registered(wave):
                git(wave.top, "worktree", "remove", "--force", "--force", root)
        step("worktree removed")
        with contextlib.suppress(FileNotFoundError):
            (wave.folder / ("install-t%d.log" % number)).unlink()
    if wave.top is not None:
        for ref in line(wave.top, "for-each-ref", "--format=%(refname)", wave.refs).split():
            git(wave.top, "update-ref", "-d", ref)
    step("refs removed")
    with contextlib.suppress(FileNotFoundError):
        wave.file.unlink()
    wave.data = None
    step("record removed")
    tidy(wave)


def tidy(wave):
    """Remove flok's own folders if nothing else is in them."""
    with contextlib.suppress(FileNotFoundError):
        wave.file.with_name("wave.json.tmp").unlink()
    with contextlib.suppress(OSError):
        wave.folder.rmdir()
    with contextlib.suppress(OSError):
        if os.listdir(str(wave.all)) == [".gitignore"]:
            (wave.all / ".gitignore").unlink()
            wave.all.rmdir()


def clean(wave, discard):
    if wave.data is None:
        tidy(wave)
        print("nothing to clean")
        return OK
    if wave.phase == "merging":
        raise Stop(REFUSED, "a merge was interrupted. " + describe(wave))
    if wave.phase == "cleaning":
        return finish_clean(wave)
    for number in discard:
        if number not in wave.numbers:
            raise Stop(WRONG, "--discard %d: that task is not in this wave" % number)
    if not wave.in_place and wave.phase != "starting":
        lost = []
        for number in wave.numbers:
            if number in discard or not os.path.lexists(str(wave.root(number))):
                continue
            try:
                now = wave.task_tree(number)
            except (Stop, GitError):
                now = None
            merged = wave.phase == "merged" and number not in wave.data["without"]
            if now is None or now != (wave.data["results"] if merged else wave.data["started"])[str(number)]:
                lost.append("  - task %d: %s (to drop it: clean --discard %d)" % (number, wave.work(number), number))
        if lost:
            raise Stop(REFUSED, "these worktrees hold work that is not in the main tree. Nothing was "
                                "removed:\n" + "\n".join(lost))
    # From here on a half-deleted worktree is not work that could be lost.
    wave.save(phase="cleaning")
    step("cleaning")
    return finish_clean(wave)


def finish_clean(wave):
    remove(wave)
    print("flok clean: the worktrees and snapshots of this wave are removed")
    return OK


def status(wave):
    if wave.data is None:
        out = {"phase": None, "next": "no wave is open: run tasks.py for the next one"}
    else:
        out = {
            "phase": wave.phase, "mode": wave.data["mode"], "tasks": wave.numbers, "next": describe(wave),
            "worktrees": {} if wave.in_place else {str(n): str(wave.work(n)) for n in wave.numbers},
            "without": wave.data.get("without", []),
        }
    print(json.dumps(out, indent=2))
    return OK


# ---------------------------------------------------------------------- main

def numbers(text):
    try:
        found = sorted({int(part) for part in text.split(",")})
    except ValueError:
        raise argparse.ArgumentTypeError("give task numbers, like 1,2")
    return found


def main(argv):
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    sub = parser.add_subparsers(dest="command", required=True)
    for name in ("start", "check", "merge", "clean", "status"):
        command = sub.add_parser(name)
        command.add_argument("--project", default=".", help="project folder (default: current folder)")
        command.add_argument("--task-dir", required=True, help="the task folder holding 03-tasks.md")
        if name == "start":
            command.add_argument("--tasks", required=True, type=numbers, help="task numbers, like 1,2")
            command.add_argument("--in-place", action="store_true",
                                 help="one coder in the main tree for all these tasks (a fix round)")
        elif name == "check":
            command.add_argument("--mine", action="append", default=[], metavar="PATH",
                                 help="the developer changed this file in the main tree")
            command.add_argument("--mine-git", action="store_true",
                                 help="the developer changed the branch, index, commits or stash")
        elif name == "merge":
            command.add_argument("--without", action="append", default=[], type=int, metavar="N")
        elif name == "clean":
            command.add_argument("--discard", action="append", default=[], type=int, metavar="N")
    args = parser.parse_args(argv)
    lock = None
    try:
        wave = Wave(args.project, args.task_dir)
        if args.command == "status":
            return status(wave)
        # One command at a time. The lock is on the project folder itself, so
        # that no lock file is left behind; it ends with this process.
        lock = os.open(str(wave.project), os.O_RDONLY)
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            raise Stop(WRONG, "another worktrees.py command is running for this project; wait for it")
        wave = Wave(args.project, args.task_dir)
        if args.command == "start":
            return start(wave, args.tasks, args.in_place)
        if args.command == "check":
            return check(wave, args.mine, args.mine_git)
        if args.command == "merge":
            return merge(wave, args.without)
        return clean(wave, args.discard)
    except Stop as stop:
        print("flok %s: %s" % (args.command, stop))
        return stop.code
    except GitError as error:
        print("flok %s: %s%s" % (args.command, error, AGAIN if disk_full(error) else ""))
        return WRONG
    except OSError as error:
        print("flok %s: a file could not be read or written: %s%s" % (
            args.command, error, AGAIN if disk_full(error) else ""))
        return WRONG
    finally:
        if lock is not None:
            os.close(lock)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
