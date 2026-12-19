#!/usr/bin/env python3
"""Run the project's build, test and lint commands and record what happened.
Standard library only.

Usage:
  python3 run_checks.py --task-dir .context/tasks/<task> [--project .]

The /flok orchestrator runs this after every coder wave. It reads the commands
from <project>/.flok/profile.json, runs build, then test, then lint in the
project folder, each under its own timeout, and appends one record to the
`checks` list in <task-dir>/status.json:

  {"wave": 1, "at": "...", "stack": "node",
   "build": {"status": "failed", "exit_code": 1, "command": "...",
             "seconds": 0.4, "log": "checks/wave-1-build.log"},
   "test":  {"status": "not_run", ...},
   "lint":  {"status": "not_run", ...}}

Status is one of:
  passed    exit code 0
  failed    any other exit code
  timeout   killed after the profile's timeout
  skipped   the profile has no command for this check
  not_run   an earlier check in this wave failed or timed out

The full output of each command goes to the log file (path relative to the
task folder). The end of a failing log is also printed, so whoever ran the
script can pass it on. Exit code: 0 if nothing failed or timed out, 1 if
something did, 2 if the checks could not be run at all (nothing is recorded).
"""
import argparse
import json
import os
import signal
import subprocess
import sys
import time
from datetime import datetime
from pathlib import Path

CHECKS = ["build", "test", "lint"]
TAIL_LINES = 60
TAIL_CHARS = 6000


def read_json(path, what):
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except OSError as error:
        raise SystemExit2("cannot read %s at %s: %s" % (what, path, error))
    except ValueError as error:
        raise SystemExit2("%s at %s is not valid JSON: %s" % (what, path, error))
    if not isinstance(data, dict):
        raise SystemExit2("%s at %s is not a JSON object" % (what, path))
    return data


class SystemExit2(Exception):
    """The checks cannot be run; exit code 2."""


def run_one(command, timeout, cwd, log_path):
    """Run one shell command. Returns (status, exit_code, seconds)."""
    started = time.monotonic()
    with open(log_path, "wb") as log:
        log.write(("$ %s\n" % command).encode("utf-8"))
        log.flush()
        proc = subprocess.Popen(
            command,
            shell=True,
            cwd=str(cwd),
            stdin=subprocess.DEVNULL,
            stdout=log,
            stderr=subprocess.STDOUT,
            start_new_session=True,
        )
        try:
            code = proc.wait(timeout=timeout)
            status = "passed" if code == 0 else "failed"
        except subprocess.TimeoutExpired:
            # The command runs in its own process group, so that whatever it
            # started is stopped with it.
            try:
                os.killpg(proc.pid, signal.SIGKILL)
            except OSError:
                proc.kill()
            proc.wait()
            code, status = None, "timeout"
            log.write(("\n[flok] stopped after the %ss timeout\n" % timeout).encode("utf-8"))
    return status, code, round(time.monotonic() - started, 1)


def tail(log_path):
    text = log_path.read_text(encoding="utf-8", errors="replace")
    lines = text.splitlines()[-TAIL_LINES:]
    return "\n".join(lines)[-TAIL_CHARS:]


def run(project, task_dir):
    profile_path = project / ".flok" / "profile.json"
    status_path = task_dir / "status.json"
    if not profile_path.is_file():
        raise SystemExit2(
            "no profile at %s. Run /flok-init (or the profile step of /flok) first."
            % profile_path
        )
    profile = read_json(profile_path, "the profile")
    commands = profile.get("commands")
    if not isinstance(commands, dict):
        raise SystemExit2("the profile at %s has no commands" % profile_path)
    status = read_json(status_path, "status.json")
    previous = status.get("checks")
    if not isinstance(previous, list):
        previous = []
    wave = max([c.get("wave", 0) for c in previous if isinstance(c, dict)] + [len(previous)]) + 1

    log_dir = task_dir / "checks"
    log_dir.mkdir(exist_ok=True)

    record = {
        "wave": wave,
        "at": datetime.now().astimezone().isoformat(timespec="seconds"),
        "stack": str(profile.get("stack", "")),
    }
    broken = False
    for name in CHECKS:
        entry = commands.get(name) if isinstance(commands.get(name), dict) else {}
        command = str(entry.get("run") or "").strip()
        timeout = entry.get("timeout")
        if not isinstance(timeout, (int, float)) or isinstance(timeout, bool) or timeout <= 0:
            timeout = 600
        if not command:
            record[name] = {"status": "skipped", "exit_code": None, "command": ""}
            continue
        if broken:
            record[name] = {"status": "not_run", "exit_code": None, "command": command}
            continue
        log_rel = "checks/wave-%d-%s.log" % (wave, name)
        result, code, seconds = run_one(command, timeout, project, task_dir / log_rel)
        record[name] = {
            "status": result,
            "exit_code": code,
            "command": command,
            "seconds": seconds,
            "log": log_rel,
        }
        if result != "passed":
            broken = True

    # Read status.json again: only the checks list is ours to change.
    status = read_json(status_path, "status.json")
    if isinstance(status.get("checks"), list):
        status["checks"].append(record)
    else:
        status["checks"] = [record]
    tmp = status_path.with_name("status.json.tmp")
    tmp.write_text(json.dumps(status, indent=2) + "\n", encoding="utf-8")
    os.replace(str(tmp), str(status_path))
    return record, broken


def report(record, task_dir):
    parts = []
    for name in CHECKS:
        entry = record[name]
        text = "%s %s" % (name, entry["status"].upper().replace("_", " "))
        if entry["status"] == "failed":
            text += " (exit code %s)" % entry["exit_code"]
        parts.append(text)
    print("flok checks, wave %d: %s" % (record["wave"], "; ".join(parts)))
    for name in CHECKS:
        entry = record[name]
        if entry["status"] in ("failed", "timeout"):
            log_path = task_dir / entry["log"]
            print("")
            print("--- %s: `%s` %s. Full output: %s" % (name, entry["command"], entry["status"], log_path))
            print("--- last lines:")
            print(tail(log_path))
    skipped = [name for name in CHECKS if record[name]["status"] == "skipped"]
    if skipped:
        print("")
        print(
            "No command in .flok/profile.json for: %s. That is not a pass; nothing was verified there."
            % ", ".join(skipped)
        )


def main(argv):
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--project", default=".", help="project root (default: current folder)")
    parser.add_argument("--task-dir", required=True, help="the task folder holding status.json")
    args = parser.parse_args(argv)
    project = Path(args.project).expanduser().resolve()
    task_dir = Path(args.task_dir).expanduser()
    if not task_dir.is_absolute():
        task_dir = Path.cwd() / task_dir
    task_dir = task_dir.resolve()
    try:
        record, broken = run(project, task_dir)
    except SystemExit2 as error:
        print("flok checks could not run: %s" % error, file=sys.stderr)
        return 2
    report(record, task_dir)
    return 1 if broken else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
