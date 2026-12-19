#!/usr/bin/env python3
"""Tell the shared event stream about flok's approval stops. Standard library only.

Usage (run by the /flok orchestrator, never by a specialist):
  python3 events.py opened  --task <slug> --artifact 01-prd.draft.md --hash <sha256>
  python3 events.py decided --task <slug> --artifact 01-prd.draft.md --hash <sha256> \
                            --decision approved|rejected

If ~/.agentkit/ exists, this appends one line to ~/.agentkit/events.jsonl in
the shape of contracts/schemas/event.schema.json: `gate.opened` when a draft
is put in front of the developer, `gate.decided` when they approve it or ask
for changes. If the folder does not exist it does nothing and creates nothing.

It never fails the caller: a problem is reported on stderr and the exit code
stays 0, because a missing event must not stop a flok task.

Rules from contracts/README.md that this follows: `"v": 1`, a time with a
timezone, no free text in the event (the task slug, the artifact's file name
and the hash are reduced to [a-z0-9._-]), an exclusive lock on the file, one
whole line in a single write, and lines under 4 KB.
"""
import argparse
import json
import os
import re
import sys
from datetime import datetime
from pathlib import Path

try:
    import fcntl
except ImportError:  # not on Windows; append without the lock
    fcntl = None

MAX_SLUG = 48
MAX_STEM = 16


def clean(text, limit):
    text = re.sub(r"[^a-z0-9._-]+", "-", str(text).lower()).strip("-.")
    return text[:limit].rstrip("-.") or "x"


def artifact_stem(artifact):
    name = os.path.basename(str(artifact))
    for suffix in (".draft.md", ".md"):
        if name.endswith(suffix):
            name = name[: -len(suffix)]
            break
    return clean(name, MAX_STEM)


def gate_ref(task, artifact, content_hash):
    """One id per surfaced version of a draft; fits the contracts' gate id pattern."""
    digest = str(content_hash).lower()
    if digest.startswith("sha256:"):
        digest = digest[len("sha256:"):]
    return "flok:%s:%s:%s" % (clean(task, MAX_SLUG), artifact_stem(artifact), clean(digest, 8))


def build_event(kind, args):
    data = {
        "kind": "approve_draft",
        "task": clean(args.task, MAX_SLUG),
        "artifact": clean(os.path.basename(args.artifact), 60),
    }
    if kind == "decided":
        data["decision"] = args.decision
    return {
        "v": 1,
        "ts": datetime.now().astimezone().isoformat(timespec="seconds"),
        "source": "flok",
        "type": "gate." + kind,
        "system": "flok",
        "ref": gate_ref(args.task, args.artifact, args.hash),
        "data": data,
    }


def append(path, event):
    line = json.dumps(event, separators=(", ", ": "))
    fd = os.open(str(path), os.O_WRONLY | os.O_APPEND | os.O_CREAT, 0o644)
    try:
        if fcntl is not None:
            fcntl.flock(fd, fcntl.LOCK_EX)
        # If an earlier writer died mid-line, start on a fresh line so that
        # this event still parses.
        lead = ""
        size = os.fstat(fd).st_size
        if size:
            with open(str(path), "rb") as existing:
                existing.seek(size - 1)
                if existing.read(1) != b"\n":
                    lead = "\n"
        os.write(fd, (lead + line + "\n").encode("utf-8"))
    finally:
        os.close(fd)


def main(argv):
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    sub = parser.add_subparsers(dest="kind", required=True)
    for kind in ("opened", "decided"):
        p = sub.add_parser(kind)
        p.add_argument("--task", required=True, help="task folder name")
        p.add_argument("--artifact", required=True, help="the draft's file name")
        p.add_argument("--hash", required=True, help="the draft's content hash")
        if kind == "decided":
            p.add_argument("--decision", required=True, choices=["approved", "rejected"])
    args = parser.parse_args(argv)

    state = Path.home() / ".agentkit"
    if not state.is_dir():
        return 0
    try:
        append(state / "events.jsonl", build_event(args.kind, args))
    except OSError as error:
        print("flok: could not write the gate event: %s" % error, file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
