#!/usr/bin/env python3
"""Check state files against the shared contracts. Standard library only.

Usage:
  python3 check_contracts.py                     # check contracts/examples
  python3 check_contracts.py --state ~/.agentkit # check live state files
  python3 check_contracts.py FILE SCHEMA_NAME    # check one file

Supports the JSON Schema keywords these schemas use: type (one name, or
a list of types), properties, required, additionalProperties, enum, const, pattern,
minimum, maximum, exclusiveMinimum, minLength, maxLength, items, minItems, maxItems,
allOf with if/then. It also verifies the audit log's hash chain. Exit code 1 on any
error.

Mission Control checks the same schemas in Node, so this file answers as a
JavaScript validator does:

- true is not 1.
- A whole number written as a float (78.0, 1e3) is an integer.
- NaN and Infinity are not JSON: a file that holds one cannot be read. A number
  too big for JavaScript (1e400) is not a number.
- In a pattern, $ is the very end of the text, a digit is 0 to 9 only, and
  whitespace (\\s, \\S) is JavaScript's list, which is not Python's.
- A .jsonl file is split on a newline only. U+2028, U+2029 and U+0085 are legal
  inside a JSON string and do not end a line, as str.splitlines would have it.

A schema must not use a keyword outside KEYWORDS; this checker would skip it
without a word. A pattern must not use \\w, \\W, \\b, \\B, a bare dot, or \\S and
\\D inside [ ]: Python and JavaScript read those differently, so they are refused.
"""
import functools
import hashlib
import json
import math
import re
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
SCHEMAS = HERE / "schemas"

# file name (in examples/ or a state folder) -> schema name
FILES = {
    "events.jsonl": "event", "event.jsonl": "event",
    "job.json": "job", "span.jsonl": "span", "gate.json": "gate",
    "sessions.json": "session", "lesson.jsonl": "lesson", "lessons.jsonl": "lesson",
    "spend.jsonl": "spend", "income.jsonl": "income", "audit.jsonl": "audit", "config.json": "config",
    "mc.json": "mc",
    "gate-job-error.json": "gate", "runs.jsonl": "run", "experiments.jsonl": "experiment",
    "usage.json": "learn-usage", "openings.jsonl": "opening",
}
STATE_GLOBS = {"jobs/*.json": "job", "gates/*.json": "gate", "traces/*.jsonl": "span",
               "learn/global/lessons.jsonl": "lesson", "learn/global/runs.jsonl": "run",
               "learn/global/experiments.jsonl": "experiment", "learn/global/usage.json": "learn-usage"}

TYPES = {"object": dict, "array": list, "string": str, "boolean": bool, "null": type(None)}

# Every keyword validate() acts on, plus the ones that only describe.
KEYWORDS = ("type", "properties", "required", "additionalProperties", "enum", "const", "pattern",
            "minimum", "maximum", "exclusiveMinimum", "minLength", "maxLength", "items", "minItems",
            "maxItems", "allOf", "if", "then", "$schema", "$id", "title", "description")


def _is_number(value):
    """A number as JavaScript holds one: not a boolean, and finite once it is a double."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return False
    try:
        return math.isfinite(float(value))
    except OverflowError:
        return False


def _type_ok(value, t):
    if isinstance(t, list):
        return any(_type_ok(value, one) for one in t)
    if t == "integer":
        return _is_number(value) and (isinstance(value, int) or value.is_integer())
    if t == "number":
        return _is_number(value)
    return isinstance(value, TYPES[t])


def _same(a, b):
    """Equal as JSON values: Python says True == 1, JSON does not."""
    return isinstance(a, bool) == isinstance(b, bool) and a == b


# What \\s matches in JavaScript. Python's own list differs: it has U+001C to U+001F and
# U+0085, and it lacks U+FEFF.
JS_SPACE = "\\t\\n\\x0b\\x0c\\r \\xa0\\u1680\\u2000-\\u200a\\u2028\\u2029\\u202f\\u205f\\u3000\\ufeff"
_CLASSES = {"d": "0-9", "s": JS_SPACE}             # the same inside [ ] and outside
_NEGATED = {"D": "0-9", "S": JS_SPACE}             # only outside [ ]
_REFUSED = "wWbB"                                  # Unicode in Python, ASCII in JavaScript


@functools.lru_cache(maxsize=None)
def _regex(pattern):
    """The pattern as JavaScript reads it. Python's $ also matches before a last
    newline, its \\d takes any Unicode digit and its \\s is another list of characters.
    Raises ValueError for a pattern this cannot translate."""
    out, i, in_class = [], 0, False
    while i < len(pattern):
        ch = pattern[i]
        if ch == "\\" and i + 1 < len(pattern):
            nxt = pattern[i + 1]
            if nxt in _CLASSES:
                out.append(_CLASSES[nxt] if in_class else f"[{_CLASSES[nxt]}]")
            elif nxt in _NEGATED and not in_class:
                out.append(f"[^{_NEGATED[nxt]}]")
            elif nxt in _NEGATED or nxt in _REFUSED:
                raise ValueError(f"pattern {pattern!r}: \\\\{nxt} here is read differently by Python and JavaScript")
            else:
                out.append(pattern[i:i + 2])
            i += 2
            continue
        if ch == "[" and not in_class:
            in_class = True
        elif ch == "]" and in_class:
            in_class = False
        elif ch == "$" and not in_class:
            ch = "\\Z"
        elif ch == "." and not in_class:
            raise ValueError(f"pattern {pattern!r}: a bare dot is read differently by Python and JavaScript")
        out.append(ch)
        i += 1
    return re.compile("".join(out))


def validate(value, schema, path="$"):
    errs = []
    if schema is True or schema == {}:
        return errs
    if "const" in schema and not _same(value, schema["const"]):
        errs.append(f"{path}: must be {schema['const']!r}")
    if "enum" in schema and not any(_same(value, item) for item in schema["enum"]):
        errs.append(f"{path}: {value!r} is not one of {schema['enum']}")
    t = schema.get("type")
    if t and not _type_ok(value, t):
        return errs + [f"{path}: expected {t}"]
    if isinstance(value, str):
        if "pattern" in schema and not _regex(schema["pattern"]).search(value):
            errs.append(f"{path}: does not match {schema['pattern']}")
        if "minLength" in schema and len(value) < schema["minLength"]:
            errs.append(f"{path}: shorter than {schema['minLength']}")
        if "maxLength" in schema and len(value) > schema["maxLength"]:
            errs.append(f"{path}: longer than {schema['maxLength']}")
    if _is_number(value):
        if "minimum" in schema and value < schema["minimum"]:
            errs.append(f"{path}: below {schema['minimum']}")
        if "maximum" in schema and value > schema["maximum"]:
            errs.append(f"{path}: above {schema['maximum']}")
        if "exclusiveMinimum" in schema and value <= schema["exclusiveMinimum"]:
            errs.append(f"{path}: must be above {schema['exclusiveMinimum']}")
    if isinstance(value, list):
        if "minItems" in schema and len(value) < schema["minItems"]:
            errs.append(f"{path}: fewer than {schema['minItems']} items")
        if "maxItems" in schema and len(value) > schema["maxItems"]:
            errs.append(f"{path}: more than {schema['maxItems']} items")
        if "items" in schema:
            for i, item in enumerate(value):
                errs += validate(item, schema["items"], f"{path}[{i}]")
    if isinstance(value, dict):
        props = schema.get("properties", {})
        for key in schema.get("required", []):
            if key not in value:
                errs.append(f"{path}: {key} is missing")
        extra = schema.get("additionalProperties", True)
        for key, item in value.items():
            if key in props:
                errs += validate(item, props[key], f"{path}.{key}")
            elif extra is False:
                errs.append(f"{path}: unexpected key {key}")
            elif isinstance(extra, dict):
                errs += validate(item, extra, f"{path}.{key}")
    for sub in schema.get("allOf", []):
        if "if" in sub:
            if not validate(value, sub["if"], path):
                errs += validate(value, sub.get("then", {}), path)
        else:
            errs += validate(value, sub, path)
    return errs


def load_schema(name):
    return json.loads((SCHEMAS / f"{name}.schema.json").read_text())


def _not_json(word):
    raise ValueError(f"{word} is not JSON")


def loads(text):
    """json.loads, minus the NaN and Infinity that Python reads and JavaScript does not."""
    return json.loads(text, parse_constant=_not_json)


def rows_of(path):
    with open(path, newline="") as f:  # as written: no \r turned into \n on the way in
        text = f.read()
    if str(path).endswith(".jsonl"):
        return [(i + 1, loads(line)) for i, line in enumerate(text.split("\n")) if line.strip()]
    return [(1, loads(text))]


def check_audit(rows):
    errs, prev = [], "genesis"
    for line, row in rows:
        body = {k: v for k, v in row.items() if k != "hash"}
        if row.get("prev_hash") != prev:
            errs.append(f"line {line}: prev_hash breaks the chain")
        canon = json.dumps(body, sort_keys=True, separators=(",", ":"))
        h = hashlib.sha256((prev + canon).encode()).hexdigest()
        if row.get("hash") != h:
            errs.append(f"line {line}: hash does not match its content")
        prev = row.get("hash", "")
    return errs


def check_file(path, schema_name):
    schema = load_schema(schema_name)
    errs = []
    try:
        rows = rows_of(path)
    except (OSError, ValueError) as e:
        return [f"{path}: cannot read ({e})"]
    for line, row in rows:
        errs += [f"{path}:{line}: {e}" for e in validate(row, schema)]
    if schema_name == "audit":
        errs += [f"{path}: {e}" for e in check_audit(rows)]
    return errs


def main(argv):
    targets = []
    if len(argv) == 2 and argv[0] != "--state":
        targets = [(Path(argv[0]), argv[1])]
    else:
        root = Path(argv[1]).expanduser() if argv[:1] == ["--state"] else HERE / "examples"
        for name, schema in FILES.items():
            if (root / name).exists():
                targets.append((root / name, schema))
        for pattern, schema in STATE_GLOBS.items():
            targets += [(p, schema) for p in sorted(root.glob(pattern))]
    if not targets:
        print("nothing to check")
        return 1
    errors = []
    for path, schema in targets:
        errs = check_file(path, schema)
        errors += errs
        print(("FAIL " if errs else "ok   ") + str(path))
    for e in errors:
        print("  " + e)
    return 1 if errors else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
