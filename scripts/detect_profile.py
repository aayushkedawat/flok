#!/usr/bin/env python3
"""Pick the stack profile for a project folder. Standard library only.

Usage:
  python3 detect_profile.py [PROJECT_DIR]

Reads every profiles/*.json next to this script's folder, keeps the ones whose
`detect` rule matches PROJECT_DIR, and prints the one with the highest
`priority` as JSON:

  {"stack": "...", "commands": {...}, "also_matched": [...],
   "repro": {...}, "fix_max_lines": N, "security": [...]}

The last three (milestone F4) are passed through when the profile has them:
how to run one test file for a reproduction, the size of a fix above which the
developer is told, and the stack's security patterns.

That output is what /flok-init writes to .flok/profile.json once the developer
has confirmed the commands. If nothing matches, the stack is "generic" and
every command is empty, for the developer to fill in.

A detect rule is:
  any_files                at least one of these exists in PROJECT_DIR
  package_json_dependency  (optional) package.json lists this package under
                           dependencies, devDependencies or peerDependencies
"""
import json
import sys
from pathlib import Path

PROFILES = Path(__file__).resolve().parent.parent / "profiles"
COMMANDS = ["install", "build", "test", "lint", "format"]
GENERIC_TIMEOUTS = {"install": 600, "build": 600, "test": 900, "lint": 300, "format": 300}
EXTRA_KEYS = ["repro", "fix_max_lines", "security"]


def package_json_lists(project, package):
    try:
        data = json.loads((project / "package.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return False
    if not isinstance(data, dict):
        return False
    for section in ("dependencies", "devDependencies", "peerDependencies"):
        deps = data.get(section)
        if isinstance(deps, dict) and package in deps:
            return True
    return False


def matches(rule, project):
    files = rule.get("any_files") or []
    if not any((project / name).is_file() for name in files):
        return False
    package = rule.get("package_json_dependency")
    if package and not package_json_lists(project, package):
        return False
    return True


def load_profiles():
    profiles = []
    for path in sorted(PROFILES.glob("*.json")):
        try:
            profile = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError) as error:
            print("skipping %s: %s" % (path.name, error), file=sys.stderr)
            continue
        if isinstance(profile, dict) and isinstance(profile.get("detect"), dict):
            profiles.append(profile)
    return profiles


def detect(project):
    found = [p for p in load_profiles() if matches(p["detect"], project)]
    # Highest priority first; the name breaks a tie so the answer is stable.
    found.sort(key=lambda p: (-int(p.get("priority", 0)), str(p.get("stack"))))
    if not found:
        return {
            "stack": "generic",
            "commands": {
                name: {"run": "", "timeout": GENERIC_TIMEOUTS[name]} for name in COMMANDS
            },
            "also_matched": [],
        }
    best = found[0]
    result = {
        "stack": best["stack"],
        "commands": best["commands"],
        "also_matched": [p["stack"] for p in found[1:]],
    }
    # F4: how to run one test file for a reproduction, the size a fix may
    # reach before the developer is told, and the stack's security patterns.
    for key in EXTRA_KEYS:
        if key in best:
            result[key] = best[key]
    return result


def main(argv):
    project = Path(argv[0] if argv else ".").expanduser()
    if not project.is_dir():
        print("not a folder: %s" % project, file=sys.stderr)
        return 2
    print(json.dumps(detect(project), indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
