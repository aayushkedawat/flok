#!/usr/bin/env python3
"""Stand-in for a test runner, for tests/test_repro.py.

  python3 standin.py <recorded report> <where the report goes> <exit code> [--sleep N] [--stdout]

Copies a report recorded from a real runner (jest, pytest, node --test,
flutter test) to where the profile's command says the report goes, with the
recorded project folder (/work) replaced by the folder it runs in, then exits
with the given code. With --stdout it also prints the report. A missing
report file ("-") writes nothing, as a runner that crashed would.
"""
import os
import sys
import time


def main(argv):
    source, target, code = argv[0], argv[1], int(argv[2])
    rest = argv[3:]
    if "--sleep" in rest:
        time.sleep(float(rest[rest.index("--sleep") + 1]))
    if source != "-":
        with open(source, encoding="utf-8") as handle:
            text = handle.read().replace("/work", os.getcwd())
        with open(target, "w", encoding="utf-8") as handle:
            handle.write(text)
        if "--stdout" in rest:
            sys.stdout.write(text)
    print("stand-in runner: exit %d" % code)
    return code


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
