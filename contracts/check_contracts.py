#!/usr/bin/env python3
"""Check state files against the shared contracts. Standard library only.

Usage:
  python3 check_contracts.py                     # check contracts/examples
  python3 check_contracts.py --state ~/.agentkit # check live state files
  python3 check_contracts.py FILE SCHEMA_NAME    # check one file

Supports the JSON Schema keywords these schemas use: type, properties, required,
additionalProperties, enum, const, pattern, minimum, maximum, exclusiveMinimum,
maxLength, items, minItems, maxItems, allOf with if/then. It also verifies the
audit log's hash chain. Exit code 1 on any error.
"""
import hashlib
import json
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
}
STATE_GLOBS = {"jobs/*.json": "job", "gates/*.json": "gate", "traces/*.jsonl": "span",
               "learn/global/lessons.jsonl": "lesson"}

TYPES = {"object": dict, "array": list, "string": str, "boolean": bool, "null": type(None)}


def _type_ok(value, t):
    if t == "integer":
        return isinstance(value, int) and not isinstance(value, bool)
    if t == "number":
        return isinstance(value, (int, float)) and not isinstance(value, bool)
    return isinstance(value, TYPES[t])


def validate(value, schema, path="$"):
    errs = []
    if schema is True or schema == {}:
        return errs
    if "const" in schema and value != schema["const"]:
        errs.append(f"{path}: must be {schema['const']!r}")
    if "enum" in schema and value not in schema["enum"]:
        errs.append(f"{path}: {value!r} is not one of {schema['enum']}")
    t = schema.get("type")
    if t and not _type_ok(value, t):
        return errs + [f"{path}: expected {t}"]
    if isinstance(value, str):
        if "pattern" in schema and not re.search(schema["pattern"], value):
            errs.append(f"{path}: does not match {schema['pattern']}")
        if "maxLength" in schema and len(value) > schema["maxLength"]:
            errs.append(f"{path}: longer than {schema['maxLength']}")
    if _type_ok(value, "number"):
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


def rows_of(path):
    text = Path(path).read_text()
    if str(path).endswith(".jsonl"):
        return [(i + 1, json.loads(line)) for i, line in enumerate(text.splitlines()) if line.strip()]
    return [(1, json.loads(text))]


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
    except (OSError, json.JSONDecodeError) as e:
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
