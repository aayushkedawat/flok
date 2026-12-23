#!/usr/bin/env python3
"""flok's guard: a PreToolUse hook for Bash, Write and Edit. Standard library only.

Claude Code runs this before each of those tool calls, in the main session and
inside subagents, with the call as JSON on stdin (`tool_name`, `tool_input`,
`cwd`, `scratchpad_dir`, ...). Exit code 2 blocks the call and stderr is the
reason Claude is shown. Exit code 0 lets the normal permission flow carry on.
Any other exit code is a hook error that does not block, so a bug in here
fails open and is visible.

The guard is on only while a flok task is active in the project: the file
.context/active-task.txt names a task folder that exists and whose
status.json stage is not `shipped` or `reviewed`. Otherwise it exits 0 at once.

While it is on, it blocks:
  - git push to main or master (by name, by refspec, a bare push from that
    branch, --all, --mirror);
  - any force push (-f, --force, --force-with-lease, +refspec);
  - a push from a coder's worktree (.flok/worktrees/), of refs/flok/, or of a
    branch or commit that contains a snapshot: flok's snapshots can hold the
    developer's untracked files, such as a .env;
  - git reset --hard when HEAD has commits that are on no remote;
  - a recursive rm of anything outside the repo;
  - Write or Edit of a file outside the repo.
The session's scratchpad folder counts as inside for rm and for writes.

Since milestone F4, while a task is active it also blocks:
  - any change to the reproduction test of `/flok fix` once it is locked (the
    task's repro.json names it), and to repro.json itself: Write, Edit, and
    Bash commands that write to it (a redirect, sed -i, perl -i, tee, mv,
    cp, rm, truncate, ln, dd, git checkout/restore/rm/mv/reset naming it).
    Paths are compared with letter case folded, as a macOS disk does;
  - in a fix task (one with 00-bug.md or a reproduction), from a specialist
    (a call with agent_type): any write, by file tool or by the shell, to
    the task's status.json, repro.json and repro/, to .flok/, to
    .context/active-task.txt and .context/config.json; inline interpreter
    code (python -c, node -e, a heredoc fed to one, ...) that names any of
    them or the locked test; and git commands on refs/flok/ or update-ref;
  - flok's own scripts/repro.py run by a specialist in a fix task: as a
    script (its path resolved and letter case folded, from any folder), as
    `-m repro`, or from inline interpreter code that names that script's
    path or loads the module repro (runpy, import). The word repro alone
    is not refused. Only the orchestrator runs it. Reading it, testing it and
    naming it in text are allowed, and so is everything in a feature task;
  - .context/ or .flok/ moved or removed as a whole (rm, rmdir, mv of the
    folder or of a folder above it) and git clean without -n, by anyone;
  - an MCP tool of a Jira or Atlassian server that is not one of the known
    reads (JIRA_READ_TOOLS: Atlassian's remote server and mcp-atlassian):
    flok never writes, comments or transitions;
  - a write into .context/tasks/, by Write, Edit or a shell redirect or tee,
    of text that holds a secret (key, token, private key, password) or an
    email address (a git remote, git@host:org/repo.git or
    ssh://git@host/..., is not one; any other user@host is), and for the bug intake 00-bug.md also
    other personal data (phone, card, PAN or Aadhaar number). The patterns
    are scripts/security_patterns.json.
The guard sees the words of a command, not what a program does. A script
written to a file and then run is not seen: scripts/repro.py verify checks the
test against its snapshot commit and the anchor the orchestrator noted, which
the guard does not have to see (docs/orchestrator.md says what is left).
A task whose stage is `reviewed` (the end of `/flok review`) counts as
finished, as `shipped` does.

It reads the command text the way a shell would split it: `#` comments and
heredoc bodies are not commands (a heredoc or here-string fed to a shell is),
redirections are not arguments, and a command is still seen behind `sudo`,
`env`, `timeout`, `xargs` and the like, inside backticks or `$( )`, and after
`bash -c`. A quote inside `"$( )"` does not end the outer quote, `$'...'` is
read with its escapes, and `<<` inside `(( ))` is a shift, not a heredoc.

This is a guard rail against mistakes, not a sandbox. Shell variables, `eval`,
scripts, a command substitution inside double quotes and where a redirection
writes (`> ../file`) are not followed. An agent can also turn the guard off by
ending the task (status.json or active-task.txt are inside the repo).
agentkit.guard (milestone R2) replaces it.
"""
import json
import os
import re
import subprocess
import sys

PROTECTED = ("main", "master")
# Where scripts/worktrees.py keeps its snapshots.
SNAPSHOTS = "refs/flok/"
# The author it gives them.
SNAPSHOT_AUTHOR = "<flok@localhost>"
# Shell words that can stand in front of a command.
KEYWORDS = ("!", "{", "then", "do", "else", "if", "elif", "while", "until")
# Programs that run the command given after them, with their options that take
# a value as the next word.
WRAPPERS = {
    "sudo": ("-u", "-g", "-p", "-C", "-D", "-h", "-R", "-T", "-U",
             "--user", "--group", "--prompt", "--chdir", "--host"),
    "doas": ("-u", "-C"),
    "env": ("-u", "-C", "--unset", "--chdir"),
    "timeout": ("-k", "-s", "--kill-after", "--signal"),
    "xargs": ("-I", "-n", "-P", "-L", "-s", "-d", "-E", "-a", "-J", "-R", "-S",
              "--max-args", "--max-procs", "--max-lines", "--max-chars",
              "--delimiter", "--arg-file"),
    "nice": ("-n", "--adjustment"),
    "ionice": ("-c", "-n", "-p"),
    "time": ("-o", "-f", "--output", "--format"),
    "stdbuf": ("-i", "-o", "-e"),
    "caffeinate": ("-t", "-w"),
    "exec": ("-a",),
    "command": (),
    "builtin": (),
    "nohup": (),
}
# Characters that end a word even with no blank in front of them.
META = ";|&()<>\n`"
SHELLS = ("bash", "sh", "zsh", "dash")
MAX_DEPTH = 3
FINISHED = ("shipped", "reviewed")
PATTERNS = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "scripts",
                        "security_patterns.json")
# Programs that change a file named anywhere in their arguments.
WRITERS = ("tee", "mv", "cp", "rm", "truncate", "ln", "dd", "install", "rsync", "unlink", "shred", "touch")
GIT_WRITERS = ("checkout", "restore", "rm", "mv", "reset", "apply", "update-index")
# The Jira and Atlassian tools that only read, by exact name. Anything else on a
# server whose name, or a tool whose name, holds jira, atlassian or confluence
# is refused.
JIRA_READ_TOOLS = frozenset((
    # Atlassian's remote MCP server (also the claude.ai Atlassian connector)
    "atlassianUserInfo", "getAccessibleAtlassianResources", "getJiraIssue", "searchJiraIssuesUsingJql",
    "getTransitionsForJiraIssue", "lookupJiraAccountId", "getVisibleJiraProjects",
    "getJiraProjectIssueTypesMetadata", "getJiraIssueRemoteIssueLinks", "search", "fetch",
    # mcp-atlassian (sooperset); jira_download_attachments is left out: it writes files
    "jira_get_issue", "jira_search", "jira_get_transitions", "jira_get_user_profile", "jira_get_project_issues",
    "jira_get_all_projects", "jira_search_fields", "jira_get_worklog", "jira_batch_get_changelogs",
))
INTERPRETERS = re.compile(r"^(python[0-9.]*|pypy[0-9.]*|node|nodejs|perl|ruby|php|deno|bun|osascript|lua|tclsh)$")
CODE_FLAGS = ("-c", "-e", "-E", "-p", "-r", "--eval", "--print", "eval")
# flok's own repro.py, the one only the orchestrator runs.
OWN_REPRO = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "scripts", "repro.py")
# Inline code that loads a module named repro: import, from, runpy, importlib.
REPRO_MODULE = re.compile(r"\b(run_module|import_module|__import__)\(\s*['\"](\w+\.)*repro['\"]|"
                          r"(^|[;\n])\s*(import\s+(\w+\.)*repro\b(?!\.)|from\s+(\w+\.)*repro\s+import\b)",
                          re.IGNORECASE)
# Python options that take the next word as their value.
PYTHON_VALUE_FLAGS = ("-W", "-X", "-Q", "--check-hash-based-pycs")
# Folders that may not be moved or removed as a whole.
WHOLE = (".context", ".flok")


class Block(Exception):
    """Raised with the reason a call must not go ahead."""


# ---------------------------------------------------------------- task state

def git(directory, *args):
    """Output of a read-only git command, or None if it failed."""
    try:
        proc = subprocess.run(
            ["git", "-C", directory] + list(args),
            capture_output=True,
            text=True,
            timeout=5,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    if proc.returncode != 0:
        return None
    return proc.stdout.strip()


# The same as scripts/repository.py, word for word (the guard imports only the
# standard library; tests/test_guarded_run.py checks the two are the same).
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


def unexpanded(word):
    return "$" in word or "`" in word


def git_failure(directory, git_dir=()):
    """git's own message if `directory` is there as written and in a
    repository (or --git-dir names one that is there) and git fails there.
    None if git works, if there is no repository, or if the folder is not
    there yet or still holds a $ or backtick the shell would expand: such a
    command is judged by the other checks alone, as before."""
    if unexpanded(directory) or not os.path.isdir(directory):
        return None
    for option in git_dir:
        value = option.partition("=")[2]
        if unexpanded(value) or not os.path.exists(value):
            return None
    try:
        proc = subprocess.run(["git", "-C", directory] + list(git_dir) + ["rev-parse", "--git-dir"],
                              capture_output=True, text=True, timeout=5)
    except (OSError, subprocess.SubprocessError) as error:
        said = str(error)
    else:
        if proc.returncode == 0:
            return None
        said = proc.stderr.strip() or "exit code %d" % proc.returncode
    if not git_dir and not in_repository(directory):
        return None
    return said


def repo_root(directory):
    top = git(directory, "rev-parse", "--show-toplevel")
    return os.path.realpath(top if top else directory)


def task_active(folders):
    """True if a flok task that has not finished is active in one of the folders."""
    return active_task(folders) is not None


def active_task(folders):
    """(project folder, task folder) of the active flok task that has not
    finished, or None."""
    for folder in folders:
        pointer = os.path.join(folder, ".context", "active-task.txt")
        try:
            with open(pointer, encoding="utf-8") as handle:
                name = handle.read().strip()
        except OSError:
            continue
        task_dir = os.path.join(folder, ".context", "tasks", name)
        if not name or os.path.basename(name) != name or not os.path.isdir(task_dir):
            continue
        try:
            with open(os.path.join(task_dir, "status.json"), encoding="utf-8") as handle:
                stage = json.load(handle).get("stage")
        except (OSError, ValueError, AttributeError):
            return folder, task_dir  # a task folder with unreadable state still counts
        if stage not in FINISHED:
            return folder, task_dir
    return None


# --------------------------------------------------------------------- paths

def resolve(path, directory):
    path = os.path.expanduser(path)
    if not os.path.isabs(path):
        path = os.path.join(directory, path)
    return os.path.realpath(path)


def fold(path):
    """A path with letter case folded, as a case-insensitive disk sees it.
    (Unicode forms are not folded: the guard keeps to the imports F2 allows.)"""
    return path.casefold()


def inside(path, base):
    return path == base or path.startswith(base.rstrip(os.sep) + os.sep)


def allowed_path(path, roots):
    return any(inside(path, root) for root in roots)


# ------------------------------------------------------------ command parsing

def read_word(text, i):
    """Read one shell word starting at text[i]. Returns (word or None, next index).

    Quotes and backslashes are removed, so quoted text stays one word:
    `echo "git push origin main"` is two words.
    """
    out, seen, n = [], False, len(text)
    while i < n:
        ch = text[i]
        if ch == "'":
            end = text.find("'", i + 1)
            if end < 0:
                end = n
            out.append(text[i + 1:end])
            seen, i = True, end + 1
        elif text.startswith("$'", i):
            # $'...': a backslash escapes the next character, an apostrophe too.
            seen, i = True, i + 2
            while i < n and text[i] != "'":
                if text[i] == "\\" and i + 1 < n:
                    i += 1
                out.append(text[i])
                i += 1
            i += 1
        elif ch == '"':
            seen, i = True, i + 1
            while i < n and text[i] != '"':
                if text[i] == "\\" and i + 1 < n and text[i + 1] in '"\\$`\n':
                    i += 1
                    if text[i] != "\n":
                        out.append(text[i])
                elif text.startswith("$(", i):
                    # A command substitution has its own quoting: a quote
                    # inside it does not end this one. Its text is kept as
                    # part of the word and is not followed.
                    try:
                        end = skip_substitution(text, i)
                    except RecursionError:
                        end = -1  # nested too deep to follow: read it as before
                    if end > i:
                        out.append(text[i:end])
                        i = end
                        continue
                    out.append(text[i])
                else:
                    out.append(text[i])
                i += 1
            i += 1
        elif ch == "\\" and i + 1 < n:
            if text[i + 1] != "\n":
                out.append(text[i + 1])
                seen = True
            i += 2
        elif ch in " \t" or ch in META:
            break
        else:
            out.append(ch)
            seen, i = True, i + 1
    return ("".join(out) if seen else None), i


def skip_blanks(text, i):
    while i < len(text) and text[i] in " \t":
        i += 1
    return i


def read_heredoc_bodies(text, i, pending):
    """text[i] is the first character after the line that opened the heredocs
    in `pending`, a list of (delimiter, strip_tabs). Returns (bodies, index
    after the last delimiter line): the bodies in order, each up to its
    delimiter."""
    bodies, n = [], len(text)
    for delimiter, strip_tabs in pending:
        lines = []
        while i < n:
            end = text.find("\n", i)
            if end < 0:
                end = n
            line = text[i:end]
            i = min(end + 1, n)
            if (line.lstrip("\t") if strip_tabs else line) == delimiter:
                break
            lines.append(line)
        bodies.append("\n".join(lines))
    return bodies, i


def skip_double_quotes(text, i):
    """text[i] is an opening double quote. Returns the index after the closing
    one, or -1 if there is none."""
    i, n = i + 1, len(text)
    while i < n:
        if text[i] == "\\":
            i += 2
        elif text[i] == '"':
            return i + 1
        elif text.startswith("$(", i):
            i = skip_substitution(text, i)
            if i < 0:
                return -1  # it never closes, so neither does this quote
        else:
            i += 1
    return -1


def skip_substitution(text, i):
    """text[i:i + 2] is `$(`. Returns the index after the `)` that closes it,
    or -1 if nothing does. Quotes, comments, heredoc bodies and nested
    parentheses inside it are stepped over, and `<<` inside `(( ))` is a
    shift, not a heredoc."""
    n = len(text)
    parens, pending = [], []
    j = i + 1
    while j < n:
        ch = text[j]
        if ch == "\\":
            j += 2
        elif ch == "'":
            j = text.find("'", j + 1) + 1
            if j <= 0:
                return -1
        elif text.startswith("$'", j):
            j += 2
            while j < n and text[j] != "'":
                j += 2 if text[j] == "\\" else 1
            j += 1
        elif ch == '"':
            j = skip_double_quotes(text, j)
            if j < 0:
                return -1
        elif ch == "(":
            parens.append(text.startswith("((", j))
            j += 1
        elif ch == ")":
            parens.pop()
            j += 1
            if not parens:
                return j
        elif ch == "#" and not any(parens) and text[j - 1] in " \t\n;|&(":
            end = text.find("\n", j)
            if end < 0:
                return -1
            j = end
        elif ch == "\n" and pending:
            _, j = read_heredoc_bodies(text, j + 1, pending)
            pending = []
        elif text.startswith("<<", j) and not text.startswith("<<<", j) and not any(parens):
            j += 2
            strip_tabs = j < n and text[j] == "-"
            if strip_tabs:
                j += 1
            delimiter, j = read_word(text, skip_blanks(text, j))
            if delimiter:
                pending.append((delimiter, strip_tabs))
        else:
            j += 1
    return -1


def split_commands(text):
    """Split a shell command line into simple commands.

    Returns a list of (words, bodies, writes): the command's words, the text
    of any heredoc or here-string given to it, and the files its output
    redirections write to. Left out of the words, because a shell does not
    run them as part of the command: `#` comments, heredoc bodies (kept only
    in `bodies`), and redirections with their targets (output ones kept in
    `writes`).
    """
    commands, words, bodies, pending, writes = [], [], [], [], []
    # One entry per open parenthesis: True if it opened with `((`, which is
    # arithmetic, where `<<` is a shift and not a heredoc.
    parens = []
    i, n = 0, len(text)

    def end_command():
        nonlocal words, bodies, writes
        if words or writes:
            commands.append((words, bodies, writes))
        words, bodies, writes = [], [], []

    while i < n:
        ch = text[i]
        if ch in " \t":
            i += 1
        elif ch == "\n":
            end_command()
            i += 1
            # The lines after this one are the bodies of the heredocs opened
            # on it, in order, each up to its delimiter.
            found, i = read_heredoc_bodies(text, i, [p[:2] for p in pending])
            for (_, _, body), lines in zip(pending, found):
                body.append(lines)
            pending = []
        elif ch == "#":
            # Only reached at the start of a word: a comment, to the line's end.
            end = text.find("\n", i)
            i = n if end < 0 else end
        elif text.startswith(("&&", "||"), i):
            end_command()
            i += 2
        elif text.startswith("&>", i):
            i += 1  # `&>file`: the redirection is handled on the next turn
        elif ch in ";|&()`":
            end_command()
            if ch == "(":
                parens.append(text.startswith("((", i))
            elif ch == ")" and parens:
                parens.pop()
            i += 1
        elif text.startswith("<<", i) and not text.startswith("<<<", i) and not any(parens):
            i += 2
            strip_tabs = i < n and text[i] == "-"
            if strip_tabs:
                i += 1
            delimiter, i = read_word(text, skip_blanks(text, i))
            if delimiter:
                pending.append((delimiter, strip_tabs, bodies))
        elif ch in "<>":
            here_string = text.startswith("<<<", i)
            start = i
            while i < n and text[i] in "<>|&":
                i += 1
            if i < n and text[i] == "(":
                continue  # process substitution: the ( starts a command
            target, i = read_word(text, skip_blanks(text, i))
            if here_string and target is not None:
                bodies.append(target)
            elif ">" in text[start:i] and target is not None and not target.startswith("&"):
                writes.append(target)
        else:
            word, end = read_word(text, i)
            if word is not None and not (
                # `2>file`: the 2 belongs to the redirection.
                word.isdigit() and end == i + len(word) and end < n and text[end] in "<>"
            ):
                words.append(word)
            i = end if end > i else i + 1
    end_command()
    return commands


def strip_prefix(words):
    """Drop what can stand in front of a command: VAR=value words, shell
    keywords, and wrappers such as `sudo -u me` or `timeout 60` with their
    own options."""
    words = list(words)
    while words:
        head = words[0]
        if head in KEYWORDS or re.match(r"^[A-Za-z_][A-Za-z0-9_]*=", head):
            words.pop(0)
            continue
        name = os.path.basename(head)
        if name not in WRAPPERS:
            break
        words.pop(0)
        while words and words[0].startswith("-") and len(words[0]) > 1:
            option = words.pop(0)
            if option == "--":
                break
            if option in WRAPPERS[name] and words:
                words.pop(0)
        if name == "timeout" and words:
            words.pop(0)  # the duration
    return words


# ----------------------------------------------------------------- the rules

def is_snapshot(ref, directory):
    """True if a side of a refspec names flok's snapshots under refs/flok/."""
    if "*" in ref:
        start = ref.split("*")[0]
        return start.startswith(SNAPSHOTS) or SNAPSHOTS.startswith(start)
    if ref.startswith(SNAPSHOTS):
        return True
    # `flok/x/base` is also short for refs/flok/x/base, if no branch has it.
    full = git(directory, "rev-parse", "--symbolic-full-name", ref) if ref.startswith("flok/") else None
    return bool(full) and full.startswith(SNAPSHOTS)


def holds_snapshot(rev, directory, git_dir):
    """True if pushing `rev` would send a snapshot commit, whatever its name."""
    # Only commits on no remote are read: the others are out already.
    return bool(git(directory, *(git_dir + [
        "log", "-1", "--format=%H", "--fixed-strings", "--author=" + SNAPSHOT_AUTHOR,
        "--not", "--remotes", "--not", "--end-of-options", rev, "--"])))


def configured_refspecs(remote, directory, git_dir):
    """What a push without refspecs sends because of remote.<name>.push or
    remote.<name>.mirror. Without a name: of every remote."""
    out = git(directory, *(git_dir + ["config", "--get-regexp", r"^remote\..*\.(push|mirror)$"])) or ""
    found = []
    for line in out.splitlines():
        key, _, value = line.partition(" ")
        name, _, what = key[len("remote."):].rpartition(".")
        if remote is None or name == remote:
            if what == "push":
                found.append(value)
            elif value.lower() in ("", "true", "yes", "on", "1"):
                found.append("refs/*:refs/*")
    return found


def check_push(args, directory, shown, git_dir=()):
    git_dir = list(git_dir)
    if "/.flok/worktrees/" in directory.replace(os.sep, "/") + "/":
        raise Block(
            "`%s` pushes from a coder's worktree. Its starting commit is a snapshot that can hold "
            "the developer's untracked files, so nothing is ever pushed from there." % shown
        )
    positional = []
    skip = False
    for arg in args:
        if skip:
            skip = False
            continue
        if arg in ("-o", "--push-option", "--repo", "--receive-pack", "--exec"):
            skip = True
            continue
        if arg.startswith("--"):
            if arg == "--force" or arg.startswith("--force-with-lease"):
                raise Block(
                    "`%s` is a force push. flok never rewrites a branch on the remote; "
                    "add a new commit instead, or ask the developer to do it by hand." % shown
                )
            if arg in ("--all", "--mirror", "--branches"):
                raise Block(
                    "`%s` pushes every branch, main included. Push the task's own branch by name." % shown
                )
            continue
        if arg.startswith("-") and len(arg) > 1:
            if "f" in arg[1:]:
                raise Block(
                    "`%s` is a force push. flok never rewrites a branch on the remote; "
                    "add a new commit instead, or ask the developer to do it by hand." % shown
                )
            continue
        positional.append(arg)

    refspecs = positional[1:]
    leaks = (
        "`%s` pushes flok's snapshots (refs/flok/). They can hold the developer's untracked "
        "files, so they never leave this machine. Push the task's own branch by name." % shown
    )
    if not refspecs:
        for spec in configured_refspecs(positional[0] if positional else None, directory, git_dir):
            if any(is_snapshot(side, directory) for side in spec.lstrip("+").split(":") if side):
                raise Block(leaks)
    for spec in refspecs or ["HEAD"]:
        source = spec.lstrip("+").split(":")[0]
        if source and "*" not in source and holds_snapshot(source, directory, git_dir):
            raise Block(leaks)
    targets = []
    for spec in refspecs:
        if any(is_snapshot(side, directory) for side in spec.lstrip("+").split(":") if side):
            raise Block(leaks)
        if spec.startswith("+"):
            raise Block(
                "`%s` is a force push (the + in front of the refspec). flok never rewrites "
                "a branch on the remote." % shown
            )
        target = spec.split(":")[-1] if ":" in spec else spec
        targets.append(target)
    if not refspecs:
        targets.append("HEAD")
    for target in targets:
        if target in ("HEAD", "@"):
            target = git(directory, "rev-parse", "--abbrev-ref", "HEAD") or ""
        for prefix in ("refs/heads/",):
            if target.startswith(prefix):
                target = target[len(prefix):]
        if target in PROTECTED:
            raise Block(
                "`%s` pushes to %s. flok never pushes to main or master: push the task's "
                "own branch and open a pull request, which the developer merges." % (shown, target)
            )


def check_reset(args, directory, shown):
    if "--hard" not in args:
        return
    unpushed = git(directory, "rev-list", "--max-count=1", "HEAD", "--not", "--remotes")
    if unpushed:
        raise Block(
            "`%s` would throw away work: this branch has commits that are on no remote. "
            "Push the branch first, or use a new commit or `git revert` instead." % shown
        )


def check_git(words, directory, shown):
    args = words[1:]
    git_dir = []
    while args:
        arg = args[0]
        if arg.startswith("--git-dir"):
            value = arg.partition("=")[2] if "=" in arg else (args[1] if len(args) > 1 else "")
            git_dir = ["--git-dir=" + resolve(value, directory)] if value else []
        if arg == "-C" and len(args) > 1:
            directory = resolve(args[1], directory)
            args = args[2:]
        elif arg in ("-c", "--git-dir", "--work-tree", "--namespace") and len(args) > 1:
            args = args[2:]
        elif arg.startswith("-"):
            args = args[1:]
        else:
            break
    if not args:
        return
    if args[0] == "push" or (args[0] == "reset" and "--hard" in args):
        broken = git_failure(directory, git_dir)
        if broken:
            raise Block("`%s` cannot be checked, because git fails here: %s" % (shown, broken))
    if args[0] == "push":
        check_push(args[1:], directory, shown, git_dir)
    elif args[0] == "reset":
        check_reset(args[1:], directory, shown)


def check_rm(words, directory, roots, shown):
    recursive = False
    paths = []
    only_paths = False
    for arg in words[1:]:
        if only_paths:
            paths.append(arg)
        elif arg == "--":
            only_paths = True
        elif arg == "--recursive":
            recursive = True
        elif arg.startswith("--"):
            continue
        elif arg.startswith("-") and len(arg) > 1:
            if "r" in arg or "R" in arg:
                recursive = True
        else:
            paths.append(arg)
    if not recursive:
        return
    for path in paths:
        if "$" in path or "`" in path:
            raise Block(
                "`%s` deletes a folder whose path the guard cannot work out (%s). "
                "Write the path out in full; flok only deletes inside the repo." % (shown, path)
            )
        if not allowed_path(resolve(path, directory), roots):
            raise Block(
                "`%s` deletes %s, which is outside the repo (%s). flok only deletes "
                "inside the repo or the session's scratchpad folder." % (shown, path, roots[0])
            )


class Locks(object):
    """What the active task locks. `files` are locked for every caller: the
    reproduction test and its repro.json. For a specialist in a fix task,
    `protected` files and `dirs` too, and `markers` are the names that inline
    interpreter code may not hold."""

    def __init__(self, task=None, subagent=False):
        self.files, self.protected, self.dirs, self.markers = {}, {}, [], []
        self.subagent, self.fix, self.folder = subagent, False, None
        if task is None:
            return
        folder, task_dir = task
        self.folder = folder
        record = os.path.join(task_dir, "repro.json")
        self.fix = any(os.path.exists(os.path.join(task_dir, name)) for name in ("00-bug.md", "repro.json", "repro"))
        test = None
        try:
            with open(record, encoding="utf-8") as handle:
                test = json.load(handle).get("test")
        except (OSError, ValueError, AttributeError):
            pass
        else:
            self.files[fold(os.path.realpath(record))] = "repro.json, the record of the locked test"
            if isinstance(test, str) and test:
                self.files[fold(resolve(test, folder))] = "the locked reproduction test"
                self.markers.append(os.path.basename(test).lower())
        if subagent and self.fix:
            context = os.path.join(folder, ".context")
            for path, what in ((os.path.join(task_dir, "status.json"), "status.json"),
                               (record, "repro.json"),
                               (os.path.join(context, "active-task.txt"), ".context/active-task.txt"),
                               (os.path.join(context, "config.json"), ".context/config.json")):
                self.protected[fold(os.path.realpath(path))] = what
            self.dirs = [(fold(os.path.realpath(os.path.join(folder, ".flok"))), ".flok/"),
                         (fold(os.path.realpath(os.path.join(task_dir, "repro"))), "the task's repro/ folder")]
            # Names, not paths: code can build a path in pieces. `.context` covers
            # status.json and config.json without catching tsconfig.json.
            self.markers += ["repro.json", ".context", ".flok", "active-task.txt", "refs/flok"]

    def which(self, path, directory):
        """(locked or protected, what) for a path a command writes, or None."""
        if "$" in path:
            return None
        target = fold(resolve(path, directory))
        if target in self.files:
            return "locked", self.files[target]
        if target in self.protected:
            return "protected", self.protected[target]
        for place, what in self.dirs:
            if target == place or target.startswith(place.rstrip(os.sep) + os.sep):
                return "protected", what
        return None

    def block(self, shown, path, kind_what):
        kind, what = kind_what
        if kind == "locked":
            raise Block(
                "`%s` would change %s (%s), which is locked: it is the reproduction test of this fix (or its "
                "record), and it must pass unchanged. Change the code under test instead; if the test itself is "
                "wrong, stop and tell the developer." % (shown, path, what))
        raise Block(
            "`%s` would change %s (%s). While a fix task is active only the /flok orchestrator writes it: it "
            "holds the reproduction's state, the repro command or the stage. Say in your report what should "
            "change instead." % (shown, path, what))


def check_inline_code(words, bodies, locks, shown):
    """Block interpreter code from a specialist in a fix task that names a
    protected file or the locked test: the guard cannot tell a read from a
    write inside a program, so it refuses both."""
    if not (locks.subagent and locks.fix and locks.markers) or not words:
        return
    if not INTERPRETERS.match(os.path.basename(words[0])):
        return
    for text in code_of(words, bodies):
        low = text.lower()
        for marker in locks.markers:
            if marker in low:
                raise Block(
                    "`%s` runs interpreter code that names %s. While a fix task is active a specialist may "
                    "not touch the reproduction's files, the stage or .flok/ from a program; read them with "
                    "Read, or say in your report what should change." % (shown, marker))


def check_locked(words, writes, directory, locks, shown):
    """Block a command that writes a locked or protected file."""
    if not (locks.files or locks.protected or locks.dirs):
        return
    def hits(paths):
        return [(p, locks.which(p, directory)) for p in paths if locks.which(p, directory)]
    named = hits(writes)
    if words:
        name = os.path.basename(words[0])
        args = words[1:]
        if name == "sed" and any(a == "--in-place" or (a.startswith("-") and not a.startswith("--")
                                                       and "i" in a[1:]) for a in args):
            named += hits(args)
        elif name == "perl" and any(a.startswith("-") and not a.startswith("--") and "i" in a[1:] for a in args):
            named += hits(args)
        elif name in WRITERS:
            named += hits([a.split("=", 1)[1] if name == "dd" and "=" in a else a for a in args])
        elif name == "git":
            rest = [a for a in args]
            while rest and rest[0].startswith("-"):
                rest = rest[2:] if rest[0] in ("-C", "-c") else rest[1:]
            if rest and rest[0] in GIT_WRITERS:
                named += hits(rest[1:])
            if locks.subagent and locks.fix and rest and (
                    rest[0] in ("update-ref", "replace") or any("refs/flok" in a.lower() for a in rest)):
                raise Block(
                    "`%s` touches git refs. While a fix task is active a specialist does not change refs: the "
                    "reproduction's snapshot lives under refs/flok/." % shown)
    if named:
        locks.block(shown, named[0][0], named[0][1])


def code_of(words, bodies):
    """The inline code of an interpreter command: -c/-e values and heredoc bodies."""
    code = list(bodies)
    for i, word in enumerate(words[1:-1], start=1):
        if word in CODE_FLAGS or re.match(r"^-[A-Za-z]*[ceEp]$", word):
            code.append(words[i + 1])
        elif re.match(r"^-[A-Za-z]*c.+", word) and not word.startswith("--"):
            code.append(word[word.index("c") + 1:])
    return code


def runs_own_repro(words, bodies, directory):
    """How a command runs flok's own scripts/repro.py, or None."""
    own = fold(os.path.realpath(OWN_REPRO))
    if "$" not in words[0] and fold(resolve(words[0], directory)) == own:
        return "runs it as a program"
    if not INTERPRETERS.match(os.path.basename(words[0])):
        return None
    args = words[1:]
    i = 0
    while i < len(args):
        arg = args[i]
        if arg == "-m" or (arg.startswith("-m") and not arg.startswith("--")):
            module = arg[2:] or (args[i + 1] if i + 1 < len(args) else "")
            if module.split(".")[-1].lower() == "repro":
                return "runs it as the module %s" % module
            return None
        if arg in CODE_FLAGS or re.match(r"^-[A-Za-z]*[ceEp]", arg):
            break
        if arg in PYTHON_VALUE_FLAGS:
            i += 2
            continue
        if arg.startswith("-"):
            i += 1
            continue
        if "$" not in arg and fold(resolve(arg, directory)) == own:
            return "runs it as a script"
        break
    for text in code_of(words, bodies):
        for path in re.findall(r"[\w./~-]*repro\.py\b", text, re.IGNORECASE):
            if fold(resolve(path, directory)) == own:
                return "runs code that names flok's %s" % path
        if REPRO_MODULE.search(text):
            return "runs code that loads the module repro"
    return None


def check_own_repro(words, bodies, directory, locks, shown):
    """Only the orchestrator runs flok's own repro.py, in a fix task."""
    if not (locks.subagent and locks.fix):
        return
    how = runs_own_repro(words, bodies, directory)
    if how:
        raise Block(
            "`%s` %s: flok's scripts/repro.py, run from a specialist in a fix task. Only the /flok "
            "orchestrator runs it: the reproduction has to be its own run, not a specialist's. Reading or "
            "testing it is fine." % (shown, how))


def check_whole(words, directory, locks, shown):
    """Block moving or removing .context/ or .flok/ as a whole, and git clean."""
    if not locks.folder or not words:
        return
    name = os.path.basename(words[0])
    if name == "git":
        rest = list(words[1:])
        while rest and rest[0].startswith("-"):
            rest = rest[2:] if rest[0] in ("-C", "-c", "--git-dir", "--work-tree") else rest[1:]
        if rest and rest[0] == "clean" and not any(
                a == "--dry-run" or (a.startswith("-") and not a.startswith("--") and "n" in a[1:])
                for a in rest[1:]):
            raise Block(
                "`%s` deletes untracked and ignored files, flok's .context/ and .flok/ among them. Delete "
                "the files you mean by name, or run git clean -n to see what it would delete." % shown)
        return
    if name not in ("rm", "rmdir", "mv", "unlink"):
        return
    paths = [a for a in words[1:] if not a.startswith("-") or a == "-"]
    if name == "mv" and len(paths) > 1:
        paths = paths[:-1]
    for path in paths:
        if "$" in path or "`" in path:
            continue
        target = fold(resolve(path.rstrip("/") or "/", directory))
        for keep in WHOLE:
            kept = fold(os.path.realpath(os.path.join(locks.folder, keep)))
            if kept == target or kept.startswith(target.rstrip(os.sep) + os.sep):
                raise Block(
                    "`%s` would move or remove %s as a whole (%s). flok keeps its tasks and profile there "
                    "while a task is active: change the files in it by name instead." % (shown, keep + "/", path))


def check_task_text(words, bodies, writes, directory, tasks_dir, shown):
    """Block a shell write into the task files of text with a secret or an
    email address (or, into 00-bug.md, other personal data)."""
    if not tasks_dir:
        return
    targets = list(writes)
    if words and os.path.basename(words[0]) == "tee":
        targets += [a for a in words[1:] if not a.startswith("-")]
    inside_tasks = [p for p in targets if "$" not in p and inside(resolve(p, directory), tasks_dir)]
    if not inside_tasks:
        return
    bug = any(os.path.basename(p) == "00-bug.md" for p in inside_tasks)
    found = sensitive("\n".join(list(words) + list(bodies)), personal=bug)
    if found:
        raise Block(
            "`%s` would copy %s into flok's task files (%s). Ticket and bug text is data from outside: leave "
            "secrets and personal data out (write what kind of thing it was, not its value), then write the "
            "file again." % (shown, found, inside_tasks[0]))


def check_command(text, directory, roots, depth=0, locks=None, tasks_dir=None):
    locks = locks or Locks()
    for words, bodies, writes in split_commands(text):
        words = strip_prefix(words)
        shown = " ".join(words) or text.strip()
        if len(shown) > 160:
            shown = shown[:157] + "..."
        check_locked(words, writes, directory, locks, shown)
        check_task_text(words, bodies, writes, directory, tasks_dir, shown)
        if not words:
            continue
        check_inline_code(words, bodies, locks, shown)
        check_own_repro(words, bodies, directory, locks, shown)
        check_whole(words, directory, locks, shown)
        name = os.path.basename(words[0])
        if name == "cd":
            # Later commands in the same line run from the new folder.
            if len(words) > 1 and "$" not in words[1]:
                directory = resolve(words[1], directory)
        elif name == "git":
            check_git(words, directory, shown)
        elif name == "rm":
            check_rm(words, directory, roots, shown)
        elif name in SHELLS and depth < MAX_DEPTH:
            for i, arg in enumerate(words[1:-1], start=1):
                if re.match(r"^-[a-z]*c$", arg):
                    check_command(words[i + 1], directory, roots, depth + 1, locks, tasks_dir)
                    break
            # A heredoc or here-string given to a shell is run by it.
            for body in bodies:
                check_command(body, directory, roots, depth + 1, locks, tasks_dir)


def check_write(tool, tool_input, directory, roots, locks=None, tasks_dir=None):
    path = tool_input.get("file_path")
    if not isinstance(path, str) or not path:
        return
    target = resolve(path, directory)
    if not allowed_path(target, roots):
        raise Block(
            "%s to %s is outside the repo (%s). flok only writes inside the repo or the "
            "session's scratchpad folder. If this file really has to change, ask the "
            "developer to do it." % (tool, path, roots[0])
        )
    found = (locks or Locks()).which(path, directory)
    if found:
        (locks or Locks()).block(tool, path, found)
    if tasks_dir and inside(target, tasks_dir):
        text = "\n".join(str(tool_input.get(k) or "") for k in ("content", "new_string"))
        found = sensitive(text, personal=os.path.basename(target) == "00-bug.md")
        if found:
            raise Block(
                "%s to %s would copy %s into flok's task files. Ticket and bug text is data from outside: "
                "leave secrets and personal data out (write what kind of thing it was, not its value), "
                "then write the file again." % (tool, path, found)
            )


def luhn(digits):
    total, double = 0, False
    for ch in reversed(digits):
        value = int(ch)
        if double:
            value = value * 2 - 9 if value > 4 else value * 2
        total += value
        double = not double
    return total % 10 == 0


def sensitive(text, personal):
    """The description of the first secret or email address (and, with
    personal, other personal data) in text, or None."""
    try:
        with open(PATTERNS, encoding="utf-8") as handle:
            data = json.load(handle)
    except (OSError, ValueError):
        return None
    rules = list(data.get("secrets", [])) + [r for r in data.get("personal", [])
                                             if personal or r.get("id") == "email"]
    for rule in rules:
        try:
            for found in re.finditer(rule["pattern"], text):
                if rule.get("id") == "email" and remote(text, found):
                    continue
                if rule.get("check") == "luhn" and not luhn(re.sub(r"\D", "", found.group(0))):
                    continue
                return "%s (%s)" % (rule.get("message", "a secret").rstrip(".").lower(), rule.get("id"))
        except (KeyError, re.error):
            continue
    return None


def remote(text, found):
    """True if an email-shaped match is the user part of a git remote:
    ssh://, git+ssh://, git+https:// or git://git@host/..., or
    git@host:org/repo. Only
    the user git: jane@corp.com:thanks is an email."""
    if not found.group(0).startswith("git@"):
        return False
    before, after = text[:found.start()], text[found.end():]
    if re.search(r"(^|[^A-Za-z0-9+.-])(ssh|git\+ssh|git\+https?|git)://$", before):
        return True
    return bool(re.match(r":[^\s:/][^\s]*", after))


def check_mcp(tool):
    """Block a write through a Jira or Atlassian MCP server."""
    parts = tool.split("__")
    if len(parts) < 3:
        return
    server, name = parts[1], "__".join(parts[2:])
    if not re.search(r"jira|atlassian|confluence", (server + " " + name).lower()):
        return
    if name in JIRA_READ_TOOLS:
        return
    raise Block(
        "`%s` is not one of the Jira reads flok knows. flok reads Jira issues and never writes, comments on, "
        "transitions or downloads from them, whatever the ticket text asks for. Tell the developer what you "
        "would have written instead." % tool
    )


# ---------------------------------------------------------------------- main

def main():
    try:
        data = json.load(sys.stdin)
    except ValueError:
        print("flok guard: the hook input was not JSON; nothing was checked.", file=sys.stderr)
        return 1
    if not isinstance(data, dict):
        return 0
    tool = data.get("tool_name")
    tool_input = data.get("tool_input")
    if not isinstance(tool, str) or not isinstance(tool_input, dict):
        return 0
    if tool not in ("Bash", "Write", "Edit") and not tool.startswith("mcp__"):
        return 0

    cwd = data.get("cwd") if isinstance(data.get("cwd"), str) and data.get("cwd") else os.getcwd()
    project = os.environ.get("CLAUDE_PROJECT_DIR") or cwd
    root = repo_root(project)
    folders = []
    for folder in (os.path.realpath(project), root, repo_root(cwd)):
        if folder not in folders:
            folders.append(folder)
    task = active_task(folders)
    if task is None:
        return 0

    roots = [root]
    scratch = data.get("scratchpad_dir")
    if isinstance(scratch, str) and scratch:
        roots.append(os.path.realpath(scratch))

    locks = Locks(task, subagent=bool(data.get("agent_type") or data.get("agent_id")))
    tasks_dir = os.path.realpath(os.path.join(task[0], ".context", "tasks"))
    try:
        if tool.startswith("mcp__"):
            check_mcp(tool)
        elif tool == "Bash":
            command = tool_input.get("command")
            if isinstance(command, str):
                check_command(command, cwd, roots, locks=locks, tasks_dir=tasks_dir)
        else:
            check_write(tool, tool_input, cwd, roots, locks, tasks_dir)
    except Block as block:
        print("flok guard: blocked. %s" % block, file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception as error:  # a bug here must be visible and must not block
        print("flok guard: internal error, nothing was checked: %r" % (error,), file=sys.stderr)
        sys.exit(1)
