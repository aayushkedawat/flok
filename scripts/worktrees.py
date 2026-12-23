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
        worktree or anywhere in the main repo, submodules and other repos
        inside it included; worktrees of this repo that flok did not make
        belong to other sessions and are left out. --mine accepts a change there that the developer
        made, by the path the message prints; --mine-git does so for
        branches, tags, commits, index, stash and git config.
merge   Puts the checked results into the main tree: all of them or none.
        --without leaves a blocked task out.
clean   Removes the worktrees and the snapshots flok made. Refuses if that
        would drop unmerged work, unless --discard names the task. A change in
        the main tree that check would refuse is kept, and the next start is
        refused until it is put back or accepted with check --mine.
status  Says where the wave is and which command comes next. Changes nothing.

Exit codes:
  0  done
  1  refused: the check failed, the results do not apply, work would be lost, or
     the last wave left a change nobody accepted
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
import unicodedata
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import tasks as breakdown  # noqa: E402

OK, REFUSED, WRONG, NOT_HERE = range(4)
# The Bash tool stops a call after at most 600 seconds.
INSTALL_LIMIT = 540
AGAIN = "\nThe disk is full. Free some space, then run the same command again."
LINK, REPO_IN_REPO = "120000", "160000"
# What editors, gh and the like note down for themselves in the git config.
EDITOR_KEY = re.compile(r"^(branch|remote)\..+\.(vscode|gk|gh|github-pr)-[^.]*$")


class Stop(Exception):
    def __init__(self, code, message):
        Exception.__init__(self, message)
        self.code = code


class GitError(Exception):
    pass


class SymbolicRef(GitError):
    pass


def disk_full(error, place=None):
    """With `place`, also if hardly anything is free there: git does not always
    say why it could not write."""
    if "No space left on device" in str(error) or "Disk quota exceeded" in str(error):
        return True
    return place is not None and shutil.disk_usage(str(place)).free < 16 * 1024 * 1024


def step(name):
    """Called between any two steps that change something. Does nothing; the
    tests replace it to kill the process there."""


# ----------------------------------------------------------------------- git

def git(cwd, *args, **options):
    """Output (bytes) of a git command that ignores the developer's hooks."""
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    # A sandbox that cannot read ~/.gitconfig switches it off with these two;
    # without them every git call fails. They only switch configuration off.
    if os.environ.get("GIT_CONFIG_GLOBAL") == os.devnull:
        env["GIT_CONFIG_GLOBAL"] = os.devnull
    if "GIT_CONFIG_NOSYSTEM" in os.environ:
        env["GIT_CONFIG_NOSYSTEM"] = os.environ["GIT_CONFIG_NOSYSTEM"]
    for who in ("AUTHOR", "COMMITTER"):
        env["GIT_%s_NAME" % who] = "flok"
        env["GIT_%s_EMAIL" % who] = "flok@localhost"
    env.update(options.get("env") or {})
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
        said = os.fsdecode(proc.stderr).strip().splitlines()
        if len(said) > 12:  # one line per file, sometimes
            said = said[:6] + ["..."] + said[-5:]
        raise GitError("git %s failed: %s" % (args[0], "\n".join(said)))
    return proc.stdout


def line(cwd, *args, **options):
    return os.fsdecode(git(cwd, *args, **options)).strip("\n")


def in_repository(path):
    """True if `path` or a folder above it holds .git, which is where git looks
    for a repository (git() leaves GIT_DIR out)."""
    path = Path(os.path.abspath(str(path)))
    return any(os.path.lexists(str(place / ".git")) for place in [path] + list(path.parents))


def toplevel(project):
    """(top, prefix) of the working tree `project` is in, or (None, "") if it
    is in no git repository. If it is in one and git fails, GitError with git's
    own message: never a silent run without git."""
    try:
        return Path(line(project, "rev-parse", "--show-toplevel")), line(project, "rev-parse", "--show-prefix")
    except GitError:
        if in_repository(project):
            raise
        return None, ""


FLOK_REFS = "refs/flok/"


def git_dirs(top):
    """The git folder and, in a linked worktree, the common one, where refs/flok/ lives."""
    found = []
    for option in ("--git-common-dir", "--git-dir"):
        place = maybe(top, "rev-parse", option)
        if place:
            place = os.path.join(str(top), place)
            if place not in found:
                found.append(place)
    return found


def linked_part(top, ref):
    """The first symbolic link from refs/flok/ (itself included) down to `ref`,
    or None. A reftable repo keeps no ref in a file, so there is none to find."""
    if maybe(top, "rev-parse", "--show-ref-format") == "reftable":
        return None
    parts = ref.rstrip("/").split("/")
    for place in git_dirs(top):
        for depth in range(2, len(parts) + 1):
            path = os.path.join(place, *parts[:depth])
            if os.path.islink(path):
                return path
    return None


def ref_problem(top, ref):
    """Why flok must not set, delete or list `ref`, or None."""
    if not ref.startswith(FLOK_REFS):
        return "%s is not under refs/flok/; flok sets no other ref" % ref
    link = linked_part(top, ref)
    if link:
        return ("%s is a symbolic link (to %s), and flok keeps only plain folders and refs under refs/flok/: "
                "through it, git would change refs elsewhere" % (link, os.readlink(link)))
    target = maybe(top, "symbolic-ref", "-q", ref.rstrip("/")) if not ref.endswith("/") else ""
    if target:
        return ("%s is a symbolic ref to %s, and flok keeps only plain refs under refs/flok/"
                % (ref, target))
    return None


def flok_refs_safe(top, prefix):
    """Before a command changes anything: the folders from refs/flok/ down to
    `prefix`, and every ref under it, are plain. The refs it lists are those
    git lists and the files in each git folder, so a symbolic ref to a
    branch that does not exist is found too."""
    problem = ref_problem(top, prefix)
    names = set()
    if problem is None:
        names.update(maybe(top, "for-each-ref", "--format=%(refname)", prefix).split())
        for place in git_dirs(top):
            folder = os.path.join(place, *prefix.rstrip("/").split("/"))
            for here, folders, files in os.walk(folder):
                names.update("%s/%s" % (os.path.relpath(here, place).replace(os.sep, "/"), name)
                             for name in files + [d for d in folders if os.path.islink(os.path.join(here, d))])
        problem = next(filter(None, (ref_problem(top, name) for name in sorted(names))), None)
    if problem:
        raise SymbolicRef("%s. Nothing was changed. If you did not make it, look at how it got there, then "
                          "remove it (a link with rm, a symbolic ref with git symbolic-ref --delete)." % problem)


def flok_ref(top, ref, commit=None, check_only=False):
    """Point a ref under refs/flok/ at `commit`, or delete it when `commit` is
    None, or with `check_only` only make sure it may be. Never through a
    symbolic ref or a symbolic link: those are refused, and --no-deref keeps
    git from following a symbolic ref that appears in between. Every command
    runs flok_refs_safe first; this is the check at the moment of change."""
    problem = ref_problem(top, ref)
    if problem:
        raise SymbolicRef("%s. It appeared while this command ran, after flok had checked every ref at the "
                          "start, so flok stopped before changing it; what the command did before this point "
                          "stays, and `status` shows where things are." % problem)
    if check_only:
        return
    if commit is None:
        git(top, "update-ref", "--no-deref", "-d", ref)
    else:
        git(top, "update-ref", "--no-deref", ref, commit)


def flok_refs(top, prefix):
    """The refs under `prefix`, listed only once flok_refs_safe passed."""
    flok_refs_safe(top, prefix)
    return line(top, "for-each-ref", "--format=%(refname)", prefix).split()


def maybe(cwd, *args):
    try:
        return line(cwd, *args)
    except GitError:
        return ""


def listing(top, tree, env=None):
    """{path: (mode, sha)} of everything in a tree."""
    found = {}
    for entry in git(top, "ls-tree", "-r", "-z", "--full-tree", tree, env=env).split(b"\0"):
        if entry:
            about, _, path = entry.partition(b"\t")
            mode, _, sha = os.fsdecode(about).split(" ")
            found[os.fsdecode(path)] = (mode, sha)
    return found


def changes(top, old, new, env=None):
    """{path: (old mode, old sha, new mode, new sha)} between two trees."""
    fields = git(top, "diff-tree", "-r", "-z", "--raw", "--no-renames", "--full-index", old, new,
                 env=env).split(b"\0")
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


def tree_with(top, tree, entries, env=None):
    """`tree` with some entries replaced: {path: (mode, sha)}; mode 000000 removes."""
    with temporary_index() as index:
        git(top, "read-tree", tree, index=index, env=env)
        # Removals first: a file may make room for a folder of the same name.
        ordered = sorted(entries.items(), key=lambda e: int(e[1][0]) != 0)
        data = b"".join(os.fsencode("%s %s\t%s\0" % (mode, sha, path)) for path, (mode, sha) in ordered)
        git(top, "update-index", "-z", "--index-info", index=index, data=data, env=env)
        return line(top, "write-tree", index=index, env=env)


def case_renames(top, wanted):
    """{old path: new path} of the changes that only rename a file to another
    letter case, where that is the same file on disk."""
    if maybe(top, "config", "--type=bool", "core.ignorecase") != "true":
        return {}
    gone = {breakdown.pieces(p): p for p, entry in wanted.items() if int(entry[2]) == 0}
    return {gone[breakdown.pieces(p)]: p for p, entry in wanted.items()
            if int(entry[0]) == 0 and breakdown.pieces(p) in gone}


def rename_case(top, old, new):
    """(from, to) of the one rename on disk that turns `old` into `new`: of the
    file, or of the first folder above it that is written differently."""
    a, b = old.split("/"), new.split("/")
    n = next(i for i in range(len(b)) if a[i] != b[i])
    return os.path.join(str(top), *(b[:n] + [a[n]])), os.path.join(str(top), *b[:n + 1])


def rename_on_disk(top, old, new):
    a, b = old.split("/"), new.split("/")
    for n in range(len(b)):
        folder = os.path.join(str(top), *b[:n])
        if a[n] != b[n] and b[n] not in map(composed, os.listdir(folder)):
            os.rename(os.path.join(folder, a[n]), os.path.join(folder, b[n]))


def patch(top, old, new):
    return git(top, "diff-tree", "-r", "-p", "--binary", "--full-index", "--no-renames", "--no-ext-diff",
               "--no-textconv", "--no-color", "--src-prefix=a/", "--dst-prefix=b/", old, new)


def composed(name):
    return unicodedata.normalize("NFC", name)


def names_on_disk(top, index, env):
    """Correct an index to the letter case the files have on disk. Where
    a.txt and A.txt are one file, git keeps the old name after a rename."""
    if maybe(top, "config", "--type=bool", "core.ignorecase") != "true":
        return
    paths = [os.fsdecode(p) for p in git(top, "ls-files", "-z", index=index, env=env).split(b"\0") if p]
    there, folders, fixed = set(paths), {}, {}

    def look(folder):
        """({name as git writes it}, {its folded form: name})"""
        if folder not in folders:
            try:
                names = os.listdir(os.path.join(str(top), folder))
            except OSError:
                names = []
            folders[folder] = (set(names) | {composed(n) for n in names},
                               {breakdown.fold(n): composed(n) for n in names})
        return folders[folder]

    for path in paths:
        folder, parts = "", []
        for part in path.split("/"):
            exact, folded = look(folder)
            parts.append(part if part in exact else folded.get(breakdown.fold(part), part))
            folder = "/".join(parts)
        if folder != path and folder not in there:
            fixed[path] = folder
    if fixed:
        wanted, about = {}, ""
        for entry in [e for e in git(top, "ls-files", "--stage", "-z", index=index, env=env).split(b"\0") if e]:
            about, _, path = os.fsdecode(entry).partition("\t")
            if path in fixed:
                wanted[fixed[path]] = about
        data = ["0 %s\t%s\0" % ("0" * len(about.split(" ")[1]), path) for path in fixed]
        data += ["%s\t%s\0" % (about, path) for path, about in wanted.items()]
        git(top, "update-index", "-z", "--index-info", index=index, env=env,
            data=b"".join(os.fsencode(d) for d in data))


def worktrees(top):
    """[(real path, branch or None)] of the worktrees git knows about."""
    found = []
    for entry in maybe(top, "worktree", "list", "--porcelain").split("\n\n"):
        about = dict(l.partition(" ")[::2] for l in entry.splitlines())
        if "worktree" in about:
            found.append((os.path.realpath(about["worktree"]), about.get("branch")))
    return found


def below(top, place):
    """The path of `place` from `top`, in the letter case it has on disk, or
    None if it is not in there."""
    parts = []
    while not (os.path.exists(place) and os.path.samefile(place, str(top))):
        place, name = os.path.split(place)
        if not name:
            return None
        with contextlib.suppress(OSError):
            names = os.listdir(place)
            if name not in names and os.path.lexists(os.path.join(place, name)):
                name = next((n for n in names if breakdown.fold(n) == breakdown.fold(name)), name)
        parts.insert(0, composed(name) if sys.platform == "darwin" else name)
    return "/".join(parts) or None


def others_below(top, known=()):
    """The paths in `top` of the repo's other worktrees. One whose folder was
    put to another use since is none, unless it is `known` from before."""
    found = set(known)
    for place, _ in worktrees(top):
        path = below(top, place)
        if path and (os.path.lexists(os.path.join(place, ".git")) or not os.path.exists(place)):
            found.add(path)
    return found


def folder_digest(place):
    """sha256 over the names and bytes of every file below `place` (links by
    their target), or None if there is no such folder. Used by the review
    to see that .flok/ did not change."""
    if not os.path.isdir(place):
        return None
    digest = hashlib.sha256()
    for folder, dirs, files in sorted(os.walk(place)):
        dirs.sort()
        for name in sorted(files):
            path = os.path.join(folder, name)
            digest.update(os.path.relpath(path, place).encode("utf-8", "surrogateescape") + b"\0")
            try:
                if os.path.islink(path):
                    digest.update(b"link:" + os.readlink(path).encode("utf-8", "surrogateescape"))
                else:
                    with open(path, "rb") as handle:
                        digest.update(handle.read())
            except OSError as error:
                digest.update(b"unreadable:" + str(error.errno).encode())
            digest.update(b"\0")
    return digest.hexdigest()


def under(path, places):
    return any(path.rstrip("/") == place or path.startswith(place + "/") for place in places)


def snapshot(top, leave_out=(), env=None, others=()):
    """The tree of everything git does not ignore in a working tree, made
    without touching its index. `others` are not even read."""
    with temporary_index() as index:
        real = os.path.join(str(top), line(top, "rev-parse", "--git-path", "index"))
        if os.path.exists(real):
            shutil.copy2(real, index)
        skip = []
        if others:
            git(top, "rm", "-r", "-q", "-f", "--cached", "--ignore-unmatch", "--",
                *[":(top,literal)" + path for path in others], index=index, env=env)
            # git add fails if it is told to leave out what is ignored anyway.
            try:
                out = git(top, "check-ignore", "--no-index", "-z", "--stdin", index=index, env=env,
                          data=b"".join(os.fsencode(path) + b"\0" for path in others))
            except GitError:  # exit code 1: none is
                out = b""
            ignored = {os.fsdecode(path) for path in out.split(b"\0")}
            skip = [":(top,exclude,literal)" + path for path in sorted(others)
                    if path not in ignored and os.path.isdir(os.path.join(str(top), path))]
        git(top, "add", "-A", *(["--", ":/"] + skip if skip else []), index=index, env=env)
        names_on_disk(top, index, env)
        if leave_out:
            git(top, "rm", "-r", "-q", "-f", "--cached", "--ignore-unmatch", "--",
                *[":(top,literal)" + path for path in leave_out], index=index, env=env)
        return line(top, "write-tree", index=index, env=env)


def head_log(place):
    """[(when, commit, what)]: where HEAD of a worktree has been."""
    found = []
    for entry in maybe(place, "log", "-g", "--date=unix", "--format=%gd%x09%H%x09%gs", "HEAD", "--").splitlines():
        when, sha, said = (entry.split("\t", 2) + ["", ""])[:3]
        found.append((int("0" + re.sub(r"^.*@\{|\}$|\D", "", when)), sha, said))
    return found


def git_state(top):
    """What else of the developer's could change: {what: value}, or {what:
    {name: value}} where a message can say which one it was."""
    index = git(top, "ls-files", "--stage", "-v", "-z")
    config = {}
    for setting in git(top, "config", "--local", "--list", "-z").split(b"\0"):
        key, _, value = setting.partition(b"\n")
        if key:  # hashed: a value can be a password
            name = os.fsdecode(key)
            config[name] = hashlib.sha256(config.get(name, "").encode() + value).hexdigest()
    refs = line(top, "for-each-ref", "--format=%(objectname) %(refname)", "refs/heads", "refs/tags")
    return {
        "a branch or tag": {name: sha for sha, _, name in (l.partition(" ") for l in refs.splitlines())},
        "the git config": config,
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
        self.left_out = None  # see others()
        try:
            self.data = json.loads(self.file.read_text(encoding="utf-8"))
        except FileNotFoundError:
            pass
        except (OSError, ValueError) as error:
            raise Stop(WRONG, "cannot read %s: %s. The coders' folders are next to it; look at them "
                              "before you delete anything." % (self.file, error))
        top = toplevel(self.project)[0]
        self.top = top.resolve() if top else None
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
        flok_ref(self.top, self.refs + name, commit)
        return commit

    def main_tree(self):
        # Another session can add or remove a worktree at any moment, so the
        # list must be the same before and after, and no repo in the snapshot may
        # be gone already, or it is made again.
        for attempt in range(5):
            listed, tree, error = self.look_for_others(), None, None
            try:
                tree = snapshot(self.top, [self.prefix + ".context", self.prefix + ".flok"], others=self.left_out)
            except GitError as refused:
                error = refused
            if self.look_for_others() == listed and (tree is None or all(
                    (self.top / path).is_dir() for path, entry in listing(self.top, tree).items()
                    if entry[0] == REPO_IN_REPO)):
                break
        if tree is None:
            raise error
        return tree

    def look_for_others(self):
        known = self.left_out or (self.data or {}).get("others", {}).get("paths", ())
        self.left_out = others_below(self.top, known)
        return worktrees(self.top), set(self.left_out)

    def others(self):
        """The paths in this checkout where other sessions have a worktree, now
        or when the wave started."""
        if self.left_out is None:
            self.look_for_others()
        return self.left_out

    def theirs(self, path):
        """True if a path is in another session's worktree. Asks the folder too:
        no command may be printed that deletes or overwrites one."""
        if under(path, self.others()):
            return True
        place, common = self.top / path, maybe(self.top, "rev-parse", "--git-common-dir")
        with contextlib.suppress(OSError, ValueError):
            points = (place / ".git").read_text(encoding="utf-8").strip()
            admin = os.path.realpath(os.path.join(str(place), points[len("gitdir: "):]))
            return points.startswith("gitdir: ") and os.path.dirname(admin) == os.path.realpath(
                os.path.join(str(self.top), common, "worktrees"))
        return False

    def ours(self, place):
        """True for this checkout and the worktrees of this wave."""
        return place == os.path.realpath(str(self.top)) or os.path.dirname(place) == os.path.realpath(str(self.folder))

    def elsewhere(self):
        """The branches other sessions have been on since the wave started, and
        the other worktrees there are now."""
        seen = self.data.get("others", {}) if self.data else {}
        names, places, since = set(seen.get("branches", ())), [], (self.data or {}).get("since", 0)
        for place, branch in worktrees(self.top):
            if self.ours(place):
                continue
            places.append((place, branch))
            if branch:
                names.add(branch)
            if self.data and "since" in self.data:
                for when, _, said in head_log(place):
                    if when >= since and said.startswith("checkout: moving from "):
                        names.update("refs/heads/" + n for n in said[len("checkout: moving from "):].split(" to "))
        return names, places

    def meet_others(self, branches=()):
        """What to record about the other worktrees."""
        return {"paths": sorted(self.others()), "branches": sorted(self.elsewhere()[0] | set(branches))}

    def inner_env(self, path):
        """For git in a repo inside this one (a submodule, or a repo of its
        own): what a snapshot of it needs is written to flok's folder, not to
        that repo, and goes away with the wave."""
        place = self.top / path
        theirs = os.path.join(str(place), line(place, "rev-parse", "--git-path", "objects"))
        ours = self.folder / "inner" / hashlib.sha256(os.fsencode(path)).hexdigest()[:12]
        ours.mkdir(parents=True, exist_ok=True)
        if ":" in theirs or theirs.startswith('"'):
            theirs = '"%s"' % theirs.replace("\\", "\\\\").replace('"', '\\"')
        return {"GIT_OBJECT_DIRECTORY": str(ours), "GIT_ALTERNATE_OBJECT_DIRECTORIES": theirs}

    def inner_repos(self, tree):
        """{path: {"tree": its snapshot, None if nothing is checked out there}
        or {"error": why git cannot look into it}} for every repo inside this
        one. The outer snapshot has only the commit each is at."""
        found, todo = {}, [("", self.top, tree, None)]
        while todo:
            before, folder, tree, env = todo.pop()
            for path in [p for p, entry in listing(folder, tree, env).items() if entry[0] == REPO_IN_REPO]:
                full, place = before + path, self.top / (before + path)
                try:
                    if not place.is_dir() or not os.listdir(str(place)):
                        found[full] = {"tree": None}
                        continue
                    if os.path.realpath(line(place, "rev-parse", "--show-toplevel")) != os.path.realpath(str(place)):
                        raise GitError("there are files in it, but no git repo")
                    inner = self.inner_env(full)
                    self.others().update(full + "/" + path for path in others_below(place))
                    found[full] = {"tree": snapshot(place, env=inner, others=[
                        path[len(full) + 1:] for path in self.others() if path.startswith(full + "/")])}
                    todo.append((full + "/", place, found[full]["tree"], inner))
                except (GitError, OSError) as error:
                    if disk_full(error):
                        raise
                    found[full] = {"error": str(error)}
        return found

    def main_changes(self):
        """({path: (entry, command that puts it back)}, the tree now, the inner
        repos now): how the main tree differs from the one the wave started
        from. A path inside an inner repo is written out in full. The entry is
        None for an inner repo that as a whole came, went or became unreadable."""
        tree = self.main_tree()
        inner, before = self.inner_repos(tree), self.data.get("inner", {})
        found = {}
        for path, entry in changes(self.top, self.data["main"], tree).items():
            if not (self.theirs(path) if REPO_IN_REPO in entry else under(path, self.others())):
                found[path] = (entry, self.put_back(path, "main", entry))
        for old, new in case_renames(self.top, {p: f[0] for p, f in found.items()}).items():
            # Putting these back one by one would delete the file.
            first, then = rename_case(self.top, new, old)
            found[new] = (found[new][0], "mv -- %s %s" % (shlex.quote(first), shlex.quote(then)))
        for repo in sorted(set(inner) & set(before)):
            old, new = before[repo], inner[repo]
            if "error" in old or old == new or under(repo, self.others()):
                continue
            if "error" in new or None in (old["tree"], new["tree"]):
                found[repo + "/"] = (None, "")
                continue
            place, env = self.top / repo, self.inner_env(repo)
            for path, entry in changes(place, old["tree"], new["tree"], env).items():
                name = shlex.quote(":(top,literal)" + path)
                if under(repo + "/" + path, self.others()):
                    continue
                found[repo + "/" + path] = (entry, (
                    delete(place / path, entry) if int(entry[0]) == 0 else
                    "GIT_ALTERNATE_OBJECT_DIRECTORIES=%s git -C %s restore --source=%s --worktree -- %s" % (
                        shlex.quote(env["GIT_OBJECT_DIRECTORY"]), shlex.quote(str(place)), old["tree"], name)))
        return found, tree, inner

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

    def shown(self, path):
        """The path as messages print it and --mine takes it: from the project
        folder, with ../ in front if it is elsewhere in the repo."""
        name = self.local(path)
        if name is None:
            name = os.path.relpath(str(self.top / path), str(self.project)) + ("/" if path.endswith("/") else "")
        return "./" + name if name.startswith("-") else name

    def from_top(self, given):
        """A path the developer typed, from the repo's top folder."""
        full = os.path.normpath(os.path.join(str(self.project), os.path.expanduser(given)))
        full = os.path.join(os.path.realpath(os.path.dirname(full)), os.path.basename(full))
        path = os.path.relpath(full, str(self.top))
        if path == "." or path.split(os.sep)[0] == "..":
            raise Stop(WRONG, "--mine %s is %s; name the files or folders that the developer changed" % (
                given, "the whole repo" if path == "." else "outside the repo"))
        return path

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
            return breakdown.load(self.task_dir / "03-tasks.md", self.project,
                                  look=self.phase in (None, "starting"))
        except breakdown.Bad as bad:
            raise Stop(WRONG, "03-tasks.md is not usable:\n  - " + "\n  - ".join(bad.problems))
        except breakdown.Unreadable as error:
            raise Stop(WRONG, str(error))

    def put_back(self, path, ref, entry):
        """The command that gives a file of the main tree the content it has in `ref`."""
        if int(entry[0]) == 0:
            return delete(self.top / path, entry)
        return "git -C %s restore --source=%s --worktree -- %s" % (
            shlex.quote(str(self.top)), self.refs + ref, shlex.quote(":(top,literal)" + path))


def delete(place, entry):
    """The command that removes a file that was added. There is none for a whole
    repo: what is in it may be nowhere else."""
    return "" if entry[2] == REPO_IN_REPO else "rm -- %s" % shlex.quote(str(place))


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
        "unresolved": "put back or accept what the last wave left (check lists it), then run start",
        "cleaning": "clean was interrupted: run clean again to finish it",
    }
    if wave.phase == "unresolved":
        return "No wave is open, but the last one left changes nobody accepted; next: %s." % nexts[wave.phase]
    return "The wave with tasks %s is in phase `%s`; next: %s." % (
        wave.names(), wave.phase, nexts[wave.phase])


# --------------------------------------------------------------------- start

def start(wave, numbers, in_place):
    mode = "in-place" if in_place or len(numbers) == 1 else "worktrees"
    if wave.phase == "unresolved":
        problems = settled(wave)
        if problems:
            raise Stop(REFUSED, "the last wave changed files it does not own, and nobody accepted that. No coder was "
                                "started: they would become part of the next wave without a word.\n  - %s"
                       % "\n  - ".join(problems))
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
    for number in numbers if wave.top is not None else []:
        for item in by_number[number].entries:
            theirs = [o for o in wave.others() if wave.local(o) is not None and
                      under("/".join(breakdown.pieces(item.text)), ["/".join(breakdown.pieces(wave.local(o)))])]
            if theirs:
                raise Stop(WRONG, "task %d owns %s, but %s is a worktree of this repo that flok did not make: another "
                                  "session may be working there. Nothing was started. Take the path out of the "
                                  "table, or remove that worktree if nobody needs it."
                           % (number, item.text, wave.local(theirs[0])))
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
        if disk_full(error, wave.project):
            raise Stop(WRONG, "%s%s" % (error, AGAIN))
        remove(wave)
        raise Stop(NOT_HERE, "git refused, so this wave cannot start here: %s\nNo coder was started and the main "
                             "tree is untouched. Fix the cause and run start again, or run the tasks one at a "
                             "time in the main tree. If it was one task already, its files cannot be checked: "
                             "say that its ownership was not checked." % error)
    step("running")
    return print_wave(wave)


def prepare(wave, numbers, mode):
    """Snapshot, worktrees and install. Raises GitError if git refuses one."""
    since, branches = int(time.time()), wave.elsewhere()[0]
    base = wave.main_tree()
    inner = wave.inner_repos(base)
    if mode == "worktrees":
        for task in [t for t in wave.table()[0] if t.number in numbers]:
            for repo in inner:
                local = wave.local(repo)
                if local is not None and any(
                        e.covers(local) or breakdown.pieces(e.text)[:len(breakdown.pieces(local))]
                        == breakdown.pieces(local) for e in task.entries):
                    remove(wave)
                    raise Stop(NOT_HERE, "task %d owns files in %s, which is a git repo of its own, and a worktree "
                                         "does not carry that. No coder was started. Run the tasks one at a time "
                                         "in the main tree." % (task.number, local))
    commit = wave.hold("main", base, maybe(wave.top, "rev-parse", "-q", "--verify", "HEAD") or None)
    flok_ref(wave.top, wave.refs + "base", commit)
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
    wave.save(phase="running", base=base, main=base, inner=inner, started=started,
              git=git_state(wave.top), others=wave.meet_others(branches), since=since, documents=wave.documents(), status=status_fields(wave))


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
    links = [os.fsdecode(entry.partition(b"\t")[2]) for entry in git(
        wave.top, "ls-files", "--stage", "-z").split(b"\0") if entry.startswith(b"160000 ")]
    if any(not under(path, wave.others()) for path in links):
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


def of_another_flok(path):
    """True for what flok itself writes in some project of the repo. (This
    project's own .context/ and .flok/ are not in a snapshot at all.)"""
    parts = path.split("/")
    return ".flok" in parts[:-1] or any(
        part == ".context" and parts[n + 1] in ("tasks", "active-task.txt") for n, part in enumerate(parts[:-1]))


def differing(old, now):
    """The names that are not the same in two {name: value}."""
    return sorted(n for n in set(old) | set(now) if old.get(n) != now.get(n))


def git_changes(wave, only=None):
    """{what changed: its names, if it has any}, without what git can tell was
    done in another worktree, or cannot tell from a fetch or an editor. `only`
    is what an earlier wave left open: those names, judged then."""
    before = wave.elsewhere()[0]  # a worktree can go while this looks
    old, now, found, judge = wave.data["git"], git_state(wave.top), {}, None
    for what in now:
        if what not in old or old[what] == now[what] or only is not None and what not in only:
            continue
        if what == "the stash":
            names = differing(dict.fromkeys(old[what].split(), 1), dict.fromkeys(now[what].split(), 1))
        elif isinstance(now[what], dict):
            names = differing(old[what], now[what])
        else:
            found[what] = []
            continue
        if isinstance(only, dict):
            names = [n for n in names if n in only[what]]
        elif names:
            judge = judge or Elsewhere(wave, now["a branch or tag"], before)
            names = [n for n in names if not judge.did(what, n)]
        if names:
            found[what] = names
    return found


class Elsewhere(object):
    """Tells what other sessions, a fetch or an editor did to the parts of git
    that all worktrees share. A coder works in this checkout or in a worktree of
    the wave, so what it makes sits on a commit that HEAD was at there."""

    def __init__(self, wave, refs, branches):
        self.wave, self.top, self.refs = wave, wave.top, refs
        self.branches, self.places = wave.elsewhere()
        self.branches |= branches
        self.here = maybe(self.top, "symbolic-ref", "-q", "HEAD")
        since, self.commits = wave.data.get("since", 0), set()
        for place in [self.top] + [wave.root(n) for n in wave.numbers if not wave.in_place]:
            if os.path.isdir(str(place)):
                self.commits.add(maybe(place, "rev-parse", "-q", "--verify", "HEAD"))
                self.commits.update(sha for when, sha, _ in head_log(place) if when >= since)
        flok_refs_safe(self.top, wave.refs)
        self.commits.update(maybe(self.top, "for-each-ref", "--format=%(objectname)", wave.refs).split())
        self.commits.discard("")

    def reached(self, sha, *places):
        """True if a commit is part of the history of `places`."""
        try:
            return not git(self.top, "rev-list", "-1", sha + "^{commit}", "--not", *places)
        except GitError:
            return False

    def fetched(self):
        """True if there was a fetch since the wave started, from any worktree."""
        for place in [str(self.top)] + [place for place, _ in self.places]:
            name = maybe(place, "rev-parse", "--git-path", "FETCH_HEAD")
            with contextlib.suppress(OSError):
                if name and os.stat(os.path.join(place, name)).st_mtime >= self.wave.data.get("since", 0):
                    return True
        return False

    def did(self, what, name):
        if what == "the git config":
            branch = name[len("branch."):].rpartition(".")[0] if name.startswith("branch.") else ""
            return bool(EDITOR_KEY.match(name)) or bool(branch) and self.branch("refs/heads/" + branch)
        if what == "the stash":
            return self.stash(name)
        if name.startswith("refs/heads/"):
            return self.branch(name) or name not in self.refs and self.reached(  # deleted, but nothing is lost
                self.wave.data["git"][what][name], "--branches", "--remotes", *self.commits)
        if name not in self.refs:
            return self.fetched()  # with --prune-tags
        return self.reached(self.refs[name], "--remotes") or not self.reached(self.refs[name], *self.commits)

    def branch(self, name):
        return name != self.here and (
            name in self.branches or name in self.refs and not self.reached(self.refs[name], *self.commits))

    def stash(self, sha):
        """git writes the branch into a stash: `WIP on <branch>: ...`."""
        made = re.match(r"^(?:WIP on|On) (\(no branch\)|[^:]+): ", maybe(self.top, "log", "-1", "--format=%s", sha, "--"))
        if not made:
            return False
        if made.group(1) == "(no branch)":
            return any(branch is None for _, branch in self.places) or not self.reached(sha + "^1", *self.commits)
        mine = {self.here, self.wave.data["git"].get("the checked-out branch")}
        return "refs/heads/" + made.group(1) not in mine


def main_changes(wave, table, only=None):
    """Problems: what changed in the main tree that should not have. `only` is
    what an earlier wave left open: then nothing else counts."""
    problems = []
    when = "while the wave was open" if only is None else "during the last wave, and nobody accepted it"
    numbers = wave.numbers if only is None else only.get("tasks", [])
    allowed = [t for t in table if t.number in numbers] if wave.in_place else []
    found = wave.main_changes()[0]
    renamed = case_renames(wave.top, {p: f[0] for p, f in found.items() if f[0]})
    for path, (entry, command) in sorted(found.items()):
        if path in renamed or only is not None and only["paths"] is not None and path not in only["paths"]:
            continue  # a rename is reported under its new name
        local = wave.local(path)
        owner = breakdown.owner_of(table, local) if local is not None else None
        if local is not None and any(t.owns(local) for t in allowed) or owner is None and of_another_flok(path):
            continue
        text = "main tree: %s changed %s; it belongs to %s.\n" % (wave.shown(path), when, whose(table, local))
        if entry is None:
            text += "    It is a git repo of its own. It was emptied or filled, or git can no longer look into it.\n"
        elif not command:
            text += ("    It is a whole git repo that was not there before. flok does not delete it. If it should not "
                     "be there, the developer can move or remove it themselves.\n")
        else:
            text += "    If a coder did it, this puts it back:\n      %s\n" % command
        if owner and owner.number in wave.numbers:
            text += "    It belongs to a task of this wave, so it cannot be kept as it is."
        else:
            text += "    If the developer did it: check --mine %s" % shlex.quote(wave.shown(path))
        problems.append(text)
    for what, names in sorted(git_changes(wave, None if only is None else only["git"]).items()):
        problems.append("main tree: %s changed %s%s. No coder may do that. If the developer did it: "
                        "check --mine-git" % (what, when, ": " + ", ".join(names) if names else ""))
    return problems


def status_fields(wave):
    """What status.json says, or None if it cannot be read."""
    try:
        data = json.loads((wave.task_dir / "status.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def status_changes(wave):
    """Problems: what changed in status.json. The orchestrator may count a retry,
    add to the history, and set the stage and the progress while a wave is open."""
    old, now = wave.data.get("status"), status_fields(wave)
    if old is None or old == now:
        return []
    names = ["it can no longer be read"]
    if now is not None:
        names = []
        for name in sorted(set(old) | set(now)):
            a, b = old.get(name), now.get(name)
            fine = a == b or name == "stage" and b == "coding_in_progress"
            if name == "retry_count" and isinstance(a, int) and isinstance(b, int):
                fine = b >= a or b == 0  # 0: the developer stepped in
            if name == "coder_progress":
                fine = fine or (isinstance(b, dict) and set(b) == {"total", "done"} and all(
                    type(n) is int for n in b.values()) and 0 <= b["done"] <= b["total"])
            if name == "history" and isinstance(a, list) and isinstance(b, list):
                fine = b[:len(a)] == a
            if not fine:
                names.append(name)
    return ["%s changed while the wave was open: %s. Only the orchestrator writes it. If a coder did it, put it "
            "back. If the orchestrator or the developer did it: check --mine %s" % (
                status_name(wave), ", ".join(names), shlex.quote(status_name(wave)))] if names else []


def status_name(wave):
    return os.path.relpath(str(wave.task_dir / "status.json"), str(wave.project))


def take_over(wave, take, inner):
    """Make these changes part of what the wave compares the main tree with."""
    before = dict(wave.data.get("inner", {}))
    parts = {}
    for path, entry in take.items():
        repo = max([r for r in before if path.startswith(r + "/")] or [""], key=len)
        if entry is None:
            before[repo] = inner[repo]
        else:
            parts.setdefault(repo, {})[path[len(repo) + 1:] if repo else path] = entry[2:]
    tree = wave.data["main"]
    for repo, entries in parts.items():
        if repo:
            before[repo] = {"tree": tree_with(wave.top / repo, before[repo]["tree"], entries, wave.inner_env(repo))}
        else:
            tree = tree_with(wave.top, tree, entries)
    for repo in inner:
        if repo in take:  # new, or at another commit
            before.setdefault(repo, inner[repo])
    if take:
        wave.hold("main", tree)
        step("accepted")
        wave.save(main=tree, inner=before)


def accept(wave, table, mine, mine_git):
    """Take changes the developer says are theirs into the starting point."""
    if status_name(wave) in mine:
        mine = [given for given in mine if given != status_name(wave)]
        wave.save(status=status_fields(wave))
    if mine:
        found, _, inner = wave.main_changes()
        printed = {wave.shown(path): path for path in found}
        take = set()
        for given in mine:
            if given in printed:
                chosen = [printed[given]]
            else:
                key = breakdown.pieces(wave.from_top(given))
                chosen = [path for path in found if breakdown.pieces(path) == key
                          or given.endswith("/") and breakdown.pieces(path)[:len(key)] == key]
            if not chosen:
                print("note: --mine %s: nothing changed there" % given)
            for path in chosen:
                local = wave.local(path)
                owner = breakdown.owner_of(table, local) if local is not None else None
                if owner and owner.number in wave.numbers:
                    raise Stop(REFUSED, "--mine: %s belongs to task %d, which is in this wave. Its coder's "
                                        "version and the one in the main tree cannot both stay: save the "
                                        "main tree's version elsewhere and put the file back."
                               % (local, owner.number))
                take.add(path)
        for old, new in case_renames(wave.top, {p: f[0] for p, f in found.items() if f[0]}).items():
            if new in take:
                take.add(old)
        take_over(wave, {path: found[path][0] for path in take}, inner)
    if mine_git:
        since, branches = int(time.time()), wave.elsewhere()[0]
        wave.save(git=git_state(wave.top), others=wave.meet_others(branches), since=since)


def task_changes(wave, table, number, result):
    """(problems, {path: (mode, sha)} that the task's owned files end up with)"""
    task = next(t for t in table if t.number == number)
    problems = []
    for path, entry in sorted(changes(wave.top, wave.data["started"][str(number)], result).items()):
        local = wave.local(path)
        if local is None or not task.owns(local):
            problems.append("task %d changed %s in its worktree, which belongs to %s."
                            % (number, wave.shown(path), whose(table, local)))
    for repo in sorted(set(wave.data.get("inner", {})) | wave.others()):
        hole = wave.root(number) / repo
        for base, _, files in os.walk(str(hole)):
            for name in files:
                problems.append(
                    "task %d wrote %s in its worktree. %s is a git repo or worktree of its own, which a coder's "
                    "worktree does not carry, so that cannot be merged." % (
                        number, wave.shown(os.path.relpath(os.path.join(base, name), str(wave.root(number)))),
                        wave.shown(repo)))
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
    names = [wave.local(path) for path in listing(wave.top, result)]
    for item in task.entries:
        place = self_path(wave, number, item)
        if item.folder or not os.path.lexists(place) or os.path.isdir(place) and not os.path.islink(place):
            continue
        if not any(name is not None and item.covers(name) for name in names):
            problems.append("task %d: %s is there but git ignores it, so it would not be merged."
                            % (number, item.text))
    return problems, owned


def self_path(wave, number, item):
    return os.path.join(str(wave.work(number)), item.text)


def settled(wave):
    """Problems that the last wave left open. If there are none any more, its
    record is removed."""
    problems = main_changes(wave, owners(wave), wave.data["open"])
    if not problems:
        remove_record(wave)
    return problems


def remove_record(wave):
    wave.save(open=None)
    remove(wave)


def owners(wave):
    """The task table, or nobody owning anything if it is not usable now."""
    try:
        return wave.table()[0]
    except Stop:
        return []


def check(wave, mine, mine_git):
    need(wave, "check", "running", "checked", "unresolved")
    if wave.phase == "unresolved":
        accept(wave, owners(wave), mine, mine_git)
        problems = settled(wave)
        if problems:
            print("flok check: FAILED. The last wave left these changes:\n  - " + "\n  - ".join(problems))
            return REFUSED
        print("flok check: nothing is left open from the last wave. Run start for the next one.")
        return OK
    if wave.phase == "checked":
        wave.save(phase="running", results={})
        step("reopened")
    table, _ = wave.table()
    accept(wave, table, mine, mine_git)
    met = wave.meet_others()
    if wave.data.get("others") not in (None, met):
        wave.save(others=met)  # a branch seen there once stays theirs
    step("looking")
    problems = main_changes(wave, table) + status_changes(wave)
    for place, digest in sorted(wave.documents().items()):
        if digest != wave.data["documents"].get(place):
            problems.append("%s changed while the wave was open. It is the approved input of every coder; "
                            "put it back before you go on." % place)
    results = {}
    for number in [] if wave.in_place else wave.numbers:
        try:
            results[str(number)] = wave.task_tree(number)
        except (Stop, GitError) as error:
            if disk_full(error):
                raise
            problems.append(str(error) if isinstance(error, Stop) else
                            "task %d: git cannot read its worktree: %s" % (number, error))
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
    unseen = {repo: state["error"] for repo, state in wave.data.get("inner", {}).items() if "error" in state}
    if unseen:
        print("flok check: no change to an unowned file was found, but git could not look into these repos inside "
              "the project, so a change in there would not be seen. Tell the developer:")
        for repo in sorted(unseen):
            print("  - %s: %s" % (wave.shown(repo), unseen[repo]))
        print(describe(wave))
    else:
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
        change = patch(wave.top, main, to_write(wave, main, listing(wave.top, main), wanted)[0])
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
    for old, new in case_renames(wave.top, wanted).items():
        if wanted[old][0].startswith("100"):
            found.update(modes(wave, {new: (wanted[old][0], "", wanted[new][2], "")}))
    return found


def to_write(wave, tree, now, wanted, missing=None):
    """(the tree to patch `tree` into, [(old, new)] to rename afterwards). A file
    that changes its letter case is written under the name it has now first: for
    git apply the new name is taken."""
    entries = {p: wanted[p][2:] for p in (wanted if missing is None else missing)}
    renames = []
    for old, new in case_renames(wave.top, wanted).items():
        if old in entries or new in entries:
            entries.pop(old, None), entries.pop(new, None)
            entries[new if new in now else old] = wanted[new][2:]
            renames.append((old, new))
    return tree_with(wave.top, tree, entries), renames


def write_result(wave):
    """Bring the main tree from `main` to `target`. Also finishes a merge that
    was killed: each file then has its old or its new content."""
    main, target = wave.data["main"], wave.data["target"]
    wanted = changes(wave.top, main, target)

    renamed = case_renames(wave.top, wanted)
    nothing = ("000000", "0" * len(main))

    def look():
        """(the tree now, its files, files still to write, files that are
        neither old nor new)"""
        tree = wave.main_tree()
        now = listing(wave.top, tree)
        missing, broken = [], []
        for path, entry in wanted.items():
            is_now = now.get(path, nothing)
            if path in renamed:
                continue
            if path in renamed.values():
                old = next(o for o in renamed if renamed[o] == path)
                if is_now == entry[2:] and old not in now:
                    continue
                either = now.get(old, is_now)
                (missing if either in (entry[2:], wanted[old][:2]) else broken).append(path)
            elif is_now != entry[2:]:
                (missing if is_now == entry[:2] else broken).append(path)
        return tree, now, missing, broken

    tree, now, missing, broken = look()
    if broken:
        raise Stop(REFUSED, "the merge was interrupted and these files are neither as they were nor as the "
                            "coders left them. Someone edited them since, or they were cut off while being "
                            "written. Save what you need from them, run the command for each, then merge "
                            "again:\n" + "\n".join("  - %s\n      %s" % (
                                wave.local(p) or p, wave.put_back(p, "target", wanted[p][2:])) for p in sorted(broken)))
    if missing:
        full, renames = to_write(wave, tree, now, wanted, missing)
        change = patch(wave.top, tree, full)
        try:
            if change:
                git(wave.top, "apply", "--check", "--binary", "-", data=change)
                git(wave.top, "apply", "--binary", "-", data=change)
            step("patched")
            for old, new in renames:
                rename_on_disk(wave.top, old, new)
        except GitError as error:
            raise Stop(REFUSED, "the merge could not be finished: %s\nFix that and run merge again. The "
                                "coders' work is still in %s." % (error, wave.folder))
        step("written")
        _, _, missing, broken = look()
        missing += broken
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
    for path in sorted(set(wanted) - set(renamed)):
        print("  " + path)
    for old, new in sorted(renamed.items()):
        print("note: %s is now %s. git here does not notice a change of letter case: `git mv` records it." % (old, new))
    print(describe(wave))
    return OK


# --------------------------------------------------------------------- clean

def registered(wave):
    """The worktrees git knows about."""
    return {place for place, _ in worktrees(wave.top)}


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
    left = wave.data.get("open")  # then what it takes to settle that stays
    if wave.top is not None:
        for ref in flok_refs(wave.top, wave.refs):
            if left and ref == wave.refs + "main":
                continue
            flok_ref(wave.top, ref)
    step("refs removed")
    if left:
        wave.save(phase="unresolved", tasks=[])
        step("left open")
        return
    if (wave.folder / "inner").is_dir():
        shutil.rmtree(str(wave.folder / "inner"))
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
    if wave.phase == "unresolved":
        try:
            problems = settled(wave)
        except GitError as error:
            print(not_looked(error))
            return OK
        print("flok clean: %s" % ("these changes are still open:\n  - " + "\n  - ".join(problems)
                                  if problems else "nothing is left open"))
        return OK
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
    left = None
    if wave.phase in ("running", "checked"):
        # A stray edit must not slip into the next wave's starting point.
        table = owners(wave)
        allowed = wave.numbers if wave.in_place else []
        left = {"git": git_changes(wave), "tasks": allowed}
        try:
            left["paths"] = sorted(p for p in wave.main_changes()[0] if not (wave.local(p) is not None and any(
                t.owns(wave.local(p)) for t in table if t.number in allowed)))
            if not main_changes(wave, table):
                left = None
        except GitError as error:
            if disk_full(error):
                raise
            left["paths"] = None  # not known: everything counts, once git can look
    wave.save(phase="cleaning", open=left)
    step("cleaning")
    return finish_clean(wave)


def not_looked(error):
    return ("flok clean: the wave is closed, but git could not look at the main tree, so nobody knows whether a "
            "coder changed something there: %s\nNothing in it was touched. Once the cause is gone, the next start "
            "looks first, and lists what changed since the wave began." % error)


def finish_clean(wave):
    left = wave.data.get("open")
    remove(wave)
    if left:
        try:
            problems = main_changes(wave, owners(wave), left)
        except GitError as error:
            print(not_looked(error))
            return OK
        if not problems:  # put back since, or nothing was there
            remove_record(wave)
            print("flok clean: the worktrees and snapshots of this wave are removed")
            return OK
        print("flok clean: the wave is closed. These changes in the main tree are kept as they are, but nobody has "
              "accepted them, and the next start is refused until that is settled:\n  - " + "\n  - ".join(problems))
        return OK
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
                                 help="the developer changed branches, tags, commits, index, stash or config")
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
        if wave.top is not None:  # every ref this command may touch, before it changes anything
            flok_refs_safe(wave.top, wave.refs)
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
    sys.stdout.reconfigure(errors="backslashreplace")
    sys.exit(main(sys.argv[1:]))
