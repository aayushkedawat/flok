"""Where git would find a repository, as flok decides it everywhere (the
scripts and the guard hook). Standard library only, and no other flok module."""
import os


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
