#!/usr/bin/env python3
"""Run the project's build, test and lint commands and record what happened.
Standard library only.

Usage:
  python3 run_checks.py --task-dir .context/tasks/<task> [--project .]
  python3 run_checks.py --task-dir .context/tasks/<task> [--project .] --wait

The /flok orchestrator runs this after every coder wave. It reads the commands
from <project>/.flok/profile.json and keeps one record per wave in the
`checks` list of <task-dir>/status.json:

  {"wave": 1, "state": "finished", "at": "...", "stack": "node", "pid": 123,
   "build": {"status": "failed", "exit_code": 1, "command": "...",
             "seconds": 0.4, "log": "checks/wave-1-build.log"},
   "test":  {"status": "not_run", ...},
   "lint":  {"status": "not_run", ...}}

The record is written with state `running` before the first command starts,
and updated after each command. The commands run in a separate runner process
(build, then test, then lint, each under its own timeout), so a run that takes
longer than the caller can wait is not lost: this script returns with exit
code 3 after --max-wait seconds, and `--wait` picks the same wave up again.

`state` is one of:
  running      the runner is still working; not a result
  finished     every check below has its final status
  interrupted  the run was stopped (or its runner died); not a result

A check's status is one of:
  passed       exit code 0
  failed       any other exit code
  timeout      killed after the profile's timeout
  skipped      nothing to run: the profile has no command for this check, or
               the command is tied to a package.json script that is not there
               (`only_if_package_script`). The record says which in `reason`.
  not_run      an earlier check in this wave failed, timed out or was stopped
  pending, running, interrupted   only in a wave that did not finish

The full output of each command goes to the log file (path relative to the
task folder). The end of a failing log is also printed, so whoever ran the
script can pass it on.

Exit codes:
  0  the wave finished and nothing failed or timed out
  1  the wave finished and a check failed or timed out
  2  the checks could not be run at all (nothing is recorded)
  3  the wave is still running; run the same command again with --wait
  4  status.json's `checks` list is malformed (nothing is recorded)
  5  the wave was interrupted; run the checks again

On SIGTERM or SIGINT the runner kills the command it started (the whole
process group), records the wave as interrupted and stops.

Whether a wave's runner is still alive is read from a lock, not from its pid:
the runner holds a lock on checks/wave-<n>-runner.lock for as long as it
lives, and the system drops it when the runner ends, however it ends. A pid
can belong to another process after a reboot.
"""
import argparse
import fcntl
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
# The Bash tool stops a call after at most 600 seconds. Hand back before that.
MAX_WAIT = 540
POLL = 0.2

EXIT_OK, EXIT_FAILED, EXIT_CANNOT_RUN, EXIT_RUNNING, EXIT_MALFORMED, EXIT_INTERRUPTED = range(6)


class Stop(Exception):
    """The script ends with this exit code and message."""

    def __init__(self, code, message):
        Exception.__init__(self, message)
        self.code = code


class Interrupted(BaseException):
    """SIGTERM or SIGINT arrived."""


def on_signal(signum, frame):
    raise Interrupted()


def listen_for_signals():
    signal.signal(signal.SIGTERM, on_signal)
    signal.signal(signal.SIGINT, on_signal)


def ignore_signals():
    signal.signal(signal.SIGTERM, signal.SIG_IGN)
    signal.signal(signal.SIGINT, signal.SIG_IGN)


# ------------------------------------------------------------------ the files

def read_json(path, what):
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except OSError as error:
        raise Stop(EXIT_CANNOT_RUN, "cannot read %s at %s: %s" % (what, path, error))
    except ValueError as error:
        raise Stop(EXIT_CANNOT_RUN, "%s at %s is not valid JSON: %s" % (what, path, error))
    if not isinstance(data, dict):
        raise Stop(EXIT_CANNOT_RUN, "%s at %s is not a JSON object" % (what, path))
    return data


def read_checks(status, status_path):
    """The `checks` list, or exit code 4 if a record in it has no usable wave
    number or lacks one of its build, test and lint entries."""
    checks = status.get("checks")
    if checks is None:
        return []
    problem = None
    if not isinstance(checks, list):
        problem = "`checks` is not a list"
    else:
        for index, record in enumerate(checks):
            if not isinstance(record, dict):
                problem = "checks[%d] is not an object" % index
            elif isinstance(record.get("wave"), bool) or not isinstance(record.get("wave"), int):
                problem = "checks[%d] has no whole-number `wave` (found %r)" % (
                    index, record.get("wave"))
            elif record["wave"] < 1:
                problem = "checks[%d] has wave %d" % (index, record["wave"])
            else:
                for name in CHECKS:
                    entry = record.get(name)
                    if not isinstance(entry, dict) or not isinstance(entry.get("status"), str):
                        problem = "checks[%d] has no `%s` check with a `status`" % (index, name)
                        break
            if problem:
                break
    if problem:
        raise Stop(
            EXIT_MALFORMED,
            "the checks in %s are malformed: %s. Nothing was run and nothing was recorded. "
            "Each entry must be a record this script wrote; restore the list (or set it to [] "
            "if the records are lost) and run the checks again." % (status_path, problem),
        )
    return checks


def save_record(status_path, record):
    """Put the record in status.json, in place of the one for the same wave."""
    status = read_json(status_path, "status.json")
    checks = status.get("checks")
    if not isinstance(checks, list):
        checks = []
    for index, old in enumerate(checks):
        if isinstance(old, dict) and old.get("wave") == record["wave"]:
            checks[index] = record
            break
    else:
        checks.append(record)
    status["checks"] = checks
    tmp = status_path.with_name("status.json.tmp")
    tmp.write_text(json.dumps(status, indent=2) + "\n", encoding="utf-8")
    os.replace(str(tmp), str(status_path))


def find_record(status_path, wave):
    for record in read_checks(read_json(status_path, "status.json"), status_path):
        if record["wave"] == wave:
            return record
    return None


def alive(pid):
    if isinstance(pid, bool) or not isinstance(pid, int) or pid <= 0:
        return False
    try:
        os.kill(pid, 0)
    except PermissionError:
        return True
    except OSError:
        return False
    return True


def lock_path(task_dir, wave):
    return task_dir / "checks" / ("wave-%d-runner.lock" % wave)


def runner_alive(task_dir, wave):
    """True while the wave's runner lives: it holds the lock on its lock file
    from before the record is written until the process ends."""
    try:
        handle = open(lock_path(task_dir, wave), "rb")
    except OSError:
        return False
    with handle:
        try:
            fcntl.flock(handle, fcntl.LOCK_SH | fcntl.LOCK_NB)
        except OSError:
            return True
        fcntl.flock(handle, fcntl.LOCK_UN)
    return False


def mark_interrupted(record):
    record["state"] = "interrupted"
    for name in CHECKS:
        entry = record.get(name)
        if not isinstance(entry, dict):
            continue
        if entry.get("status") == "running":
            entry["status"] = "interrupted"
        elif entry.get("status") == "pending":
            entry["status"] = "not_run"


# ------------------------------------------------------------------ the plan

def package_scripts(project):
    try:
        data = json.loads((project / "package.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    scripts = data.get("scripts") if isinstance(data, dict) else None
    return scripts if isinstance(scripts, dict) else {}


def plan(project, commands):
    """One entry per check: what will run, or why nothing will."""
    entries, timeouts = {}, {}
    for name in CHECKS:
        entry = commands.get(name) if isinstance(commands.get(name), dict) else {}
        command = str(entry.get("run") or "").strip()
        timeout = entry.get("timeout")
        if not isinstance(timeout, (int, float)) or isinstance(timeout, bool) or timeout <= 0:
            timeout = 600
        timeouts[name] = timeout
        script = entry.get("only_if_package_script")
        if not command:
            entries[name] = {
                "status": "skipped", "exit_code": None, "command": "",
                "reason": "no command in .flok/profile.json",
            }
        elif isinstance(script, str) and script and script not in package_scripts(project):
            entries[name] = {
                "status": "skipped", "exit_code": None, "command": command,
                "reason": 'package.json has no "%s" script' % script,
            }
        else:
            entries[name] = {"status": "pending", "exit_code": None, "command": command}
    return entries, timeouts


def load(project, task_dir):
    profile_path = project / ".flok" / "profile.json"
    status_path = task_dir / "status.json"
    if not profile_path.is_file():
        raise Stop(
            EXIT_CANNOT_RUN,
            "no profile at %s. Run /flok-init (or the profile step of /flok) first." % profile_path,
        )
    profile = read_json(profile_path, "the profile")
    if not isinstance(profile.get("commands"), dict):
        raise Stop(EXIT_CANNOT_RUN, "the profile at %s has no commands" % profile_path)
    return profile, status_path


# ---------------------------------------------------------------- the runner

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

        def kill():
            # The command runs in its own process group, so that whatever it
            # started is stopped with it.
            try:
                os.killpg(proc.pid, signal.SIGKILL)
            except OSError:
                proc.kill()
            proc.wait()

        try:
            code = proc.wait(timeout=timeout)
            status = "passed" if code == 0 else "failed"
        except subprocess.TimeoutExpired:
            kill()
            code, status = None, "timeout"
            log.write(("\n[flok] stopped after the %ss timeout\n" % timeout).encode("utf-8"))
        except Interrupted:
            ignore_signals()
            kill()
            log.write(b"\n[flok] stopped: the check run was interrupted\n")
            raise
    return status, code, round(time.monotonic() - started, 1)


def runner(project, task_dir, wave):
    """The separate process that runs the commands for one wave."""
    listen_for_signals()
    record = None
    status_path = task_dir / "status.json"
    try:
        sys.stdin.readline()  # the starter says go once the record is written
        profile, status_path = load(project, task_dir)
        record = find_record(status_path, wave)
        if record is None or record.get("state") != "running":
            print("no running record for wave %d; nothing to do" % wave)
            return EXIT_CANNOT_RUN
        _, timeouts = plan(project, profile["commands"])
        broken = False
        for name in CHECKS:
            entry = record[name]
            if entry["status"] != "pending":
                continue
            if broken:
                entry["status"] = "not_run"
                continue
            entry["status"] = "running"
            entry["log"] = "checks/wave-%d-%s.log" % (wave, name)
            save_record(status_path, record)
            result, code, seconds = run_one(
                entry["command"], timeouts[name], project, task_dir / entry["log"]
            )
            entry.update({"status": result, "exit_code": code, "seconds": seconds})
            if result != "passed":
                broken = True
            save_record(status_path, record)
        record["state"] = "finished"
        save_record(status_path, record)
        return EXIT_FAILED if broken else EXIT_OK
    except Interrupted:
        ignore_signals()
        if record is not None:
            mark_interrupted(record)
            save_record(status_path, record)
        print("interrupted by a signal")
        return EXIT_INTERRUPTED


# ---------------------------------------------------------------- the caller

def start(project, task_dir, max_wait):
    profile, status_path = load(project, task_dir)
    checks = read_checks(read_json(status_path, "status.json"), status_path)

    for record in checks:
        if record.get("state") != "running":
            continue
        if runner_alive(task_dir, record["wave"]):
            print(
                "flok checks, wave %d: still running from an earlier call. This is not a "
                "result, and no new wave was started. Run the same command with --wait "
                "added to collect it." % record["wave"]
            )
            return EXIT_RUNNING
        mark_interrupted(record)
        save_record(status_path, record)

    wave = max([record["wave"] for record in checks] + [len(checks)]) + 1
    entries, _ = plan(project, profile["commands"])
    record = {
        "wave": wave,
        "state": "running",
        "at": datetime.now().astimezone().isoformat(timespec="seconds"),
        "stack": str(profile.get("stack", "")),
        "pid": None,
    }
    record.update(entries)

    log_dir = task_dir / "checks"
    log_dir.mkdir(exist_ok=True)
    # The lock is taken here and handed to the runner as an open file, so it
    # is held from before the record exists until the runner ends.
    with open(lock_path(task_dir, wave), "wb") as lock, \
            open(log_dir / ("wave-%d-runner.log" % wave), "wb") as runner_log:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        proc = subprocess.Popen(
            [
                sys.executable, str(Path(__file__).resolve()),
                "--project", str(project), "--task-dir", str(task_dir),
                "--runner", str(wave),
            ],
            stdin=subprocess.PIPE,
            stdout=runner_log,
            stderr=subprocess.STDOUT,
            start_new_session=True,
            pass_fds=(lock.fileno(),),
        )
    try:
        record["pid"] = proc.pid
        save_record(status_path, record)
        proc.stdin.write(b"go\n")
        proc.stdin.close()
    except BaseException:
        proc.kill()
        proc.wait()
        raise
    print("flok checks, wave %d: started" % wave)
    sys.stdout.flush()
    return follow(task_dir, status_path, wave, max_wait, proc)


def wait(project, task_dir, max_wait):
    _, status_path = load(project, task_dir)
    checks = read_checks(read_json(status_path, "status.json"), status_path)
    if not checks:
        raise Stop(
            EXIT_CANNOT_RUN,
            "--wait: no check run is recorded in %s. Run the checks without --wait." % status_path,
        )
    return follow(task_dir, status_path, checks[-1]["wave"], max_wait, None)


def follow(task_dir, status_path, wave, max_wait, proc):
    """Wait for the wave's runner, then report. `proc` is the runner if we started it."""
    deadline = time.monotonic() + max_wait
    record = find_record(status_path, wave)
    try:
        while record is not None and record.get("state") == "running":
            if proc is not None:
                try:
                    proc.wait(timeout=POLL)
                    gone = True
                except subprocess.TimeoutExpired:
                    gone = False
            else:
                gone = not runner_alive(task_dir, wave)
                if not gone:
                    time.sleep(POLL)
            record = find_record(status_path, wave)
            if record is None or record.get("state") != "running":
                break
            if gone:
                # The runner died without finishing the record.
                mark_interrupted(record)
                save_record(status_path, record)
                break
            if time.monotonic() >= deadline:
                print(
                    "flok checks, wave %d: still running after %d seconds. This is not a "
                    "result. Run the same command with --wait added to collect it."
                    % (wave, max_wait)
                )
                return EXIT_RUNNING
    except Interrupted:
        ignore_signals()
        return stop_runner(task_dir, status_path, wave, proc)

    if record is None:
        raise Stop(EXIT_CANNOT_RUN, "the record for wave %d is gone from %s" % (wave, status_path))
    if record.get("state") == "interrupted":
        print(
            "flok checks, wave %d: INTERRUPTED. The run was stopped before it finished, so "
            "this is not a result. Run the checks again. (Runner log: %s)"
            % (wave, task_dir / "checks" / ("wave-%d-runner.log" % wave))
        )
        return EXIT_INTERRUPTED
    return report(record, task_dir)


def stop_runner(task_dir, status_path, wave, proc):
    """We were told to stop: stop the runner, which kills its command."""
    record = find_record(status_path, wave)
    if proc is not None:
        pid = proc.pid
    elif runner_alive(task_dir, wave):
        pid = (record or {}).get("pid")
    else:
        pid = None  # the runner is gone; the pid may now be another process
    if alive(pid):
        try:
            os.kill(pid, signal.SIGTERM)
        except OSError:
            pass
    deadline = time.monotonic() + 10
    while time.monotonic() < deadline:
        if proc is not None:
            if proc.poll() is not None:
                break
        elif not alive(pid):
            break
        time.sleep(0.05)
    record = find_record(status_path, wave)
    if record is not None and record.get("state") == "running":
        mark_interrupted(record)
        save_record(status_path, record)
    print(
        "flok checks, wave %d: INTERRUPTED by a signal. The command that was running was "
        "stopped. This is not a result. Run the checks again." % wave
    )
    return EXIT_INTERRUPTED


def tail(log_path):
    try:
        text = log_path.read_text(encoding="utf-8", errors="replace")
    except OSError as error:
        return "(the log could not be read: %s)" % error
    lines = text.splitlines()[-TAIL_LINES:]
    return "\n".join(lines)[-TAIL_CHARS:]


def report(record, task_dir):
    """Print a finished wave. Returns the exit code."""
    parts = []
    broken = False
    for name in CHECKS:
        entry = record[name]
        text = "%s %s" % (name, str(entry["status"]).upper().replace("_", " "))
        if entry["status"] == "failed":
            text += " (exit code %s)" % entry.get("exit_code")
        if entry["status"] in ("failed", "timeout"):
            broken = True
        parts.append(text)
    print("flok checks, wave %d: %s" % (record["wave"], "; ".join(parts)))
    for name in CHECKS:
        entry = record[name]
        if entry["status"] in ("failed", "timeout"):
            log = entry.get("log")
            log_path = task_dir / log if isinstance(log, str) and log else None
            print("")
            print("--- %s: `%s` %s. Full output: %s" % (
                name, entry.get("command"), entry["status"], log_path or "not recorded"))
            print("--- last lines:")
            print(tail(log_path) if log_path else "(no log is recorded for this check)")
    skipped = [
        "%s (%s)" % (name, record[name].get("reason") or "no command in .flok/profile.json")
        for name in CHECKS
        if record[name]["status"] == "skipped"
    ]
    if skipped:
        print("")
        print("Skipped: %s. That is not a pass; nothing was verified there." % ", ".join(skipped))
    return EXIT_FAILED if broken else EXIT_OK


def main(argv):
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--project", default=".", help="project root (default: current folder)")
    parser.add_argument("--task-dir", required=True, help="the task folder holding status.json")
    parser.add_argument(
        "--wait", action="store_true",
        help="do not start a run: wait for the last recorded wave and report it",
    )
    parser.add_argument(
        "--max-wait", type=float, default=MAX_WAIT,
        help="seconds to wait before handing back with exit code 3 (default: %d)" % MAX_WAIT,
    )
    parser.add_argument("--runner", type=int, help=argparse.SUPPRESS)
    args = parser.parse_args(argv)
    project = Path(args.project).expanduser().resolve()
    task_dir = Path(args.task_dir).expanduser()
    if not task_dir.is_absolute():
        task_dir = Path.cwd() / task_dir
    task_dir = task_dir.resolve()
    try:
        if args.runner is not None:
            return runner(project, task_dir, args.runner)
        listen_for_signals()
        if args.wait:
            return wait(project, task_dir, args.max_wait)
        return start(project, task_dir, args.max_wait)
    except Stop as stop:
        print("flok checks could not run: %s" % stop, file=sys.stderr)
        return stop.code
    except Interrupted:
        print("flok checks: interrupted before a run was started.", file=sys.stderr)
        return EXIT_INTERRUPTED


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
