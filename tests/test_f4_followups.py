"""Follow-ups to milestone F4 (after PR #5). Each has its normal side tested too.

  1  runner_config keys that were missed: jest preset, moduleNameMapper,
     testRunner, projects, snapshotSerializers, and vitest's alias;
  2  scripts called as `npm run -s x`, `run-s x`, `npm run x&&jest`, and
     the pre/post scripts of a called script;
  3  in config files, a value after a nested key (transform: {ts: './x.js'})
     or a reporter after reporter options;
  4  an unmatched apostrophe in a test script does not crash verify;
  5  git+https://git@host/... is a git remote, not an email.
Still not counted: start, dev, lint, build, coverage and entry paths.

Run with: python3 -m unittest tests.test_f4_followups
"""
import json
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import test_f4_round3 as round3  # noqa: E402
import test_f4_round4 as round4  # noqa: E402


class Followups(round4.ConfigKeys):
    def counts(self, files, *paths):
        self.lock_with(files)
        for path in paths:
            with self.subTest(path=path):
                proc = self.change_and_verify(path)
                self.assertEqual(proc.returncode, 5, proc.stdout + proc.stderr)
                self.assertIn(path, json.loads(proc.stdout)["runner_config"])

    def does_not_count(self, files, *paths):
        self.lock_with(files)
        for path in paths:
            with self.subTest(path=path):
                proc = self.change_and_verify(path)
                self.assertEqual(self.code_of(proc), (0, []), proc.stdout + proc.stderr)


class MissedKeys(Followups):
    TOOLS = {"tools/preset.js": "x\n", "tools/style-mock.js": "x\n", "tools/runner.js": "x\n",
             "tools/proj.config.js": "x\n", "tools/ser.js": "x\n"}

    def test_the_keys_in_package_json(self):
        jest = {"preset": "./tools/preset.js", "moduleNameMapper": {"\\.css$": "<rootDir>/tools/style-mock.js"},
                "testRunner": "./tools/runner.js", "projects": ["<rootDir>/tools/proj.config.js"],
                "snapshotSerializers": ["./tools/ser.js"]}
        self.counts(dict(self.TOOLS, **{"package.json": self.package({"test": "jest"}, jest)}), *self.TOOLS)

    def test_the_keys_in_a_jest_config(self):
        text = ("module.exports = {\n  preset: './tools/preset.js',\n"
                "  moduleNameMapper: { '\\\\.css$': '<rootDir>/tools/style-mock.js' },\n"
                "  testRunner: './tools/runner.js',\n  projects: ['<rootDir>/tools/proj.config.js'],\n"
                "  snapshotSerializers: ['./tools/ser.js'],\n};\n")
        self.counts(dict(self.TOOLS, **{"jest.config.js": text}), *self.TOOLS)

    def test_vitest_alias(self):
        text = "export default {\n  test: { alias: { '@db': './tools/db-mock.ts' } },\n};\n"
        self.counts({"vitest.config.ts": text, "tools/db-mock.ts": "x\n"}, "tools/db-mock.ts")

    def test_the_other_side_with_those_keys_present(self):
        files = {"server.js": "x\n", "tools/dev.js": "x\n", "tools/build.js": "x\n", "tools/lint.js": "x\n",
                 "tools/cov.js": "x\n", "src/main.ts": "x\n", "src/orders/helpers.ts": "x\n",
                 "tools/preset.js": "x\n"}
        package = self.package({"start": "node server.js", "dev": "node tools/dev.js", "build": "node tools/build.js",
                                "lint": "node tools/lint.js", "test:cov": "node tools/cov.js", "test": "jest"},
                               {"preset": "./tools/preset.js", "collectCoverageFrom": ["src/orders/helpers.ts"]})
        vite = "export default {\n  build: { rollupOptions: { input: 'src/main.ts' } },\n};\n"
        self.does_not_count(dict(files, **{"package.json": package, "vite.config.ts": vite}),
                            "server.js", "tools/dev.js", "tools/build.js", "tools/lint.js", "tools/cov.js",
                            "src/main.ts", "src/orders/helpers.ts")


class CalledScripts(Followups):
    def test_npm_run_with_a_flag(self):
        self.counts({"config/a.json": "{}\n", "package.json": self.package(
            {"test": "npm run -s unit", "unit": "jest -c config/a.json"})}, "config/a.json")

    def test_run_s(self):
        self.counts({"config/b.json": "{}\n", "package.json": self.package(
            {"test": "run-s unit2", "unit2": "jest -c config/b.json"})}, "config/b.json")

    def test_npm_run_joined_to_the_next_command(self):
        self.counts({"tools/c.js": "x\n", "package.json": self.package(
            {"test": "npm run unitc&&jest", "unitc": "node tools/c.js"})}, "tools/c.js")

    def test_pre_and_post_scripts_of_a_called_script(self):
        self.counts({"tools/pre-d.js": "x\n", "tools/post-d.js": "x\n", "package.json": self.package(
            {"test": "npm run unitd", "unitd": "jest", "preunitd": "node tools/pre-d.js",
             "postunitd": "node tools/post-d.js"})}, "tools/pre-d.js", "tools/post-d.js")

    def test_scripts_not_called_still_do_not_count(self):
        self.does_not_count({"tools/lint.js": "x\n", "tools/prelint.js": "x\n", "package.json": self.package(
            {"test": "npm run -s unit", "unit": "jest", "lint": "node tools/lint.js",
             "prelint": "node tools/prelint.js"})}, "tools/lint.js", "tools/prelint.js")


class NestedValues(Followups):
    def test_a_value_after_a_nested_key_and_a_reporter_after_options(self):
        text = ("module.exports = {\n  transform: { ts: './tools/tx2.js' },\n"
                "  reporters: [['jest-junit', { outputDirectory: 'out' }], './tools/rep2.js'],\n"
                "  collectCoverageFrom: ['src/orders/helpers.ts'],\n};\n")
        self.counts({"jest.config.js": text, "tools/tx2.js": "x\n", "tools/rep2.js": "x\n",
                     "src/orders/helpers.ts": "x\n"}, "tools/tx2.js", "tools/rep2.js")

    def test_the_coverage_key_after_them_still_does_not_count(self):
        text = ("module.exports = {\n  transform: { ts: './tools/tx2.js' },\n"
                "  collectCoverageFrom: ['src/orders/helpers.ts'],\n};\n")
        self.does_not_count({"jest.config.js": text, "tools/tx2.js": "x\n", "src/orders/helpers.ts": "x\n"},
                            "src/orders/helpers.ts")


class Apostrophe(Followups):
    def test_an_unmatched_apostrophe_does_not_crash(self):
        package = self.package({"test": "jest --testNamePattern=it's -c config/q.json"})
        self.counts({"config/q.json": "{}\n", "package.json": package}, "config/q.json")

    def test_and_other_files_still_pass(self):
        package = self.package({"test": "jest --testNamePattern=it's"})
        self.does_not_count({"src/orders/helpers.ts": "x\n", "package.json": package}, "src/orders/helpers.ts")


class GitHttpsRemote(round3.Remotes):
    def test_git_plus_https_is_a_remote(self):
        self.write("allow", "pip install git+https://git@github.com/org/pkg.git")

    def test_other_users_and_plain_https_are_emails(self):
        self.write("block", "git+https://jane@corp.com/org/pkg.git")
        self.write("block", "https://jane@corp.com/x")


if __name__ == "__main__":
    unittest.main()
