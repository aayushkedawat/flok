"""Follow-ups to milestone F4 (after PR #5). Each has its normal side tested too.

  1  runner_config keys that were missed: jest preset, moduleNameMapper,
     testRunner, projects, snapshotSerializers, and vitest's alias;
  2  scripts called as `npm run -s x`, `run-s x`, `npm run x&&jest`, and
     the pre/post scripts of a called script;
  3  in config files, a value after a nested key (transform: {ts: './x.js'})
     or a reporter after reporter options;
  4  an unmatched apostrophe in a test script does not crash verify;
  5  git+https://git@host/... is a git remote, not an email.
After the review of PR #6: quoted words with brackets, comments in config
files, npm run -w, run-s patterns, and a large nested config read quickly.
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


class Followups(round3.prior.Repro):
    # The helpers of the round 3 and 4 tests, borrowed rather than inherited,
    # so that their tests do not run again in every class here.
    lock_with = round3.RunnerConfig.lock_with
    change_and_verify = round3.RunnerConfig.change_and_verify
    package = round4.ConfigKeys.package
    code_of = round4.ConfigKeys.code_of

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


# ------------------------------------------------------------ review of PR #6

class QuotedWords(Followups):
    def test_a_quoted_path_with_brackets(self):
        self.counts({"tests/(e2e)/run.js": "x\n", "package.json": self.package(
            {"test": "jest \"tests/(e2e)/run.js\""})}, "tests/(e2e)/run.js")

    def test_a_quoted_option_value_with_brackets(self):
        self.counts({"my (x)/s.js": "x\n", "package.json": self.package(
            {"test": "jest --setupFiles=\"./my (x)/s.js\""})}, "my (x)/s.js")

    def test_unquoted_operators_are_still_split(self):
        self.counts({"tools/e.js": "x\n", "package.json": self.package(
            {"test": "(npm run unite)&&jest", "unite": "node tools/e.js"})}, "tools/e.js")


class Comments(Followups):
    VITE = ("export default {\n  test: { setupFiles: [\n    './tools/s1.ts', // don't remove\n"
            "    /* it's here too */ './tools/s2.ts',\n    // './tools/old.ts',\n  ] },\n"
            "  server: { proxy: { '/api': 'http://localhost:3000' } },\n"
            "  build: { lib: { entry: 'src/main.ts' } },\n};\n")
    FILES = {"tools/s1.ts": "x\n", "tools/s2.ts": "x\n", "tools/old.ts": "x\n", "tools/old2.ts": "x\n",
             "src/main.ts": "x\n"}

    def test_an_apostrophe_in_a_comment_does_not_make_the_entry_count(self):
        self.does_not_count(dict(self.FILES, **{"vite.config.ts": self.VITE}), "src/main.ts", "tools/old.ts")

    def test_the_setup_files_around_the_comments_count(self):
        self.counts(dict(self.FILES, **{"vite.config.ts": self.VITE}), "tools/s1.ts", "tools/s2.ts")


class ScanDoubts(Followups):
    """The last review of PR #6: regex literals, JSX text and a commented-out
    key. A doubt may raise a false alarm, never cause a silent miss."""
    PREFIX = ("const trim = (u) => u.replace(/\\/*$/, '');\n"
              "const unquote = (s) => s.replace(/'/g, '');\n"
              "const quotes = /['\"]/;\n"
              "const Note = () => <p>Don't</p>;\n")

    def test_regex_literals_and_jsx_before_the_keys(self):
        text = self.PREFIX + "module.exports = {\n  setupFiles: ['./tools/s.js'],\n};\n"
        self.counts({"jest.config.js": text, "tools/s.js": "x\n"}, "tools/s.js")

    def test_a_regex_with_the_key_on_the_same_line(self):
        text = "const isUrl = (u) => /^https?:\\/\\//.test(u); module.exports = { setupFiles: ['./tools/t.js'] };\n"
        self.counts({"jest.config.js": text, "tools/t.js": "x\n"}, "tools/t.js")

    def test_a_commented_out_key_falls_back_to_the_plain_scan(self):
        # The plain search finds the key and the scan does not: a doubt, so the
        # file is also read as 5f11dfb read it. A false alarm here is accepted.
        text = "module.exports = {\n  // setupFiles: ['./tools/old2.ts'],\n  testTimeout: 5000,\n};\n"
        self.counts({"jest.config.js": text, "tools/old2.ts": "x\n"}, "tools/old2.ts")

    def test_a_hash_in_a_test_script_is_not_a_comment(self):
        self.counts({"tools/e.js": "x\n", "package.json": self.package(
            {"test": "echo a#b && node tools/e.js"})}, "tools/e.js")


class NothingMainFindsIsMissed(unittest.TestCase):
    """Property: with lines that trip a JS scanner put before the keys, every
    string main (2bd6d40) finds in a configuration key's value is still found."""
    CONFIGS = [
        "module.exports = {\n  moduleFileExtensions: ['js', 'json', 'ts'],\n  rootDir: 'src',\n"
        "  testRegex: '.*\\\\.spec\\\\.ts$',\n  transform: { '^.+\\\\.(t|j)s$': 'ts-jest' },\n"
        "  setupFilesAfterEnv: ['<rootDir>/../test/setup.ts'],\n  testEnvironment: 'node',\n};\n",
        "export default defineConfig({\n  plugins: [react()],\n  build: { lib: { entry: 'src/main.ts' } },\n"
        "  test: {\n    environment: 'jsdom',\n    setupFiles: ['./src/setupTests.ts'],\n"
        "    alias: { '@db': './test/db-mock.ts' },\n    reporters: ['default', './tools/rep.js'],\n  },\n});\n",
        "const config = {\n  preset: './tools/preset.js',\n  globalSetup: './tools/global-setup.js',\n"
        "  moduleNameMapper: { '\\\\.css$': '<rootDir>/tools/style-mock.js' },\n"
        "  snapshotSerializers: ['./tools/ser.js'],\n};\nmodule.exports = config;\n",
    ]
    LINES = ["const trim = (u) => u.replace(/\\/*$/, '');",
             "const unquote = (s) => s.replace(/'/g, '');",
             "const quotes = /['\"]/;",
             "const Note = () => <p>Don't</p>;",
             "const isUrl = (u) => /^https?:\\/\\//.test(u);",
             "function f(x) { return /[/]/.test(x) ? x / 2 : x; }",
             "const s = 'it\\'s', d = \"say \\\"hi\\\"\";"]

    @staticmethod
    def main_finds(text, repro):
        """main's reading: each configuration key's text up to the next key."""
        import re
        keys, found = list(repro.CONFIG_FILE_KEY.finditer(text)), set()
        for n, key in enumerate(keys):
            if repro.CONFIG_KEY.match(key.group(1)):
                segment = text[key.end():keys[n + 1].start() if n + 1 < len(keys) else len(text)]
                found |= set(re.findall(r"['\"`]([^'\"`\s]+)['\"`]", segment))
        return found

    def test_everything_main_finds_is_still_found(self):
        import itertools
        sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))
        import repro
        prefixes = [[line] for line in self.LINES] + [self.LINES] + [list(c) for c in
                                                                     itertools.combinations(self.LINES, 2)]
        for config in self.CONFIGS:
            for lines in prefixes:
                for joint in ("\n", " "):
                    text = joint.join(lines) + "\n" + config
                    with self.subTest(lines=lines, joint=joint, config=config[:40]):
                        missed = self.main_finds(text, repro) - set(repro.config_strings(text))
                        self.assertEqual(missed, set())


class MoreCalls(Followups):
    def test_npm_run_with_a_workspace(self):
        self.counts({"config/w.json": "{}\n", "package.json": self.package(
            {"test": "npm run -w api unit", "unit": "jest -c config/w.json", "api": "node tools/api.js"})},
            "config/w.json")

    def test_the_workspace_name_is_not_a_script(self):
        self.does_not_count({"tools/api.js": "x\n", "package.json": self.package(
            {"test": "npm run --workspace api unit", "unit": "jest", "api": "node tools/api.js"})},
            "tools/api.js")

    def test_run_s_with_a_pattern(self):
        files = {"config/ua.json": "{}\n", "config/ubc.json": "{}\n", "tools/la.js": "x\n"}
        package = self.package({"test": "run-s unit:*", "unit:a": "jest -c config/ua.json",
                                "unit:b:c": "jest -c config/ubc.json", "lint:a": "node tools/la.js"})
        self.counts(dict(files, **{"package.json": package}), "config/ua.json")
        self.setUp()
        self.does_not_count(dict(files, **{"package.json": package}), "config/ubc.json", "tools/la.js")

    def test_run_s_with_a_double_star(self):
        self.counts({"config/ubc.json": "{}\n", "package.json": self.package(
            {"test": "run-s unit:**", "unit:b:c": "jest -c config/ubc.json"})}, "config/ubc.json")


class LargeConfig(Followups):
    def test_a_large_nested_config_is_read_quickly(self):
        import time
        depth = 14000
        text = ("module.exports = {\n  setupFiles: ['./tools/big.js'],\n  globals: "
                + "{ k: " * depth + "1" + " }" * depth + ",\n};\n")
        self.assertGreater(len(text), 90000)  # about 100 KB, as in the review
        self.lock_with({"jest.config.js": text, "tools/big.js": "x\n"})
        started = time.monotonic()
        proc = self.change_and_verify("tools/big.js")
        self.assertLess(time.monotonic() - started, 10)
        self.assertEqual(proc.returncode, 5, proc.stdout + proc.stderr)
        self.assertIn("tools/big.js", json.loads(proc.stdout)["runner_config"])


class GitHttpsRemote(round3.Remotes):
    def test_git_plus_https_is_a_remote(self):
        self.write("allow", "pip install git+https://git@github.com/org/pkg.git")

    def test_other_users_and_plain_https_are_emails(self):
        self.write("block", "git+https://jane@corp.com/org/pkg.git")
        self.write("block", "https://jane@corp.com/x")


if __name__ == "__main__":
    unittest.main()
