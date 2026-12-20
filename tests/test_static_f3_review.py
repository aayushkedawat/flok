"""Static tests for the findings of the F3 review: commands/flok.md says what to
do where an orchestrator would have had to guess.

Run with: python3 -m unittest discover tests
"""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import test_static_f3 as first  # noqa: E402

read = first.read


class Procedure(first.Case):
    def setUp(self):
        self.text = read("commands", "flok.md")
        self.waves = self.text.split("## 8.", 1)[1]

    def test_row_of_a_task_left_out(self):
        merge = self.waves.split("6. **Merge", 1)[1].split("### NEEDS_CHANGE", 1)[0]
        self.has(merge, "left out", "back to `todo`")

    def test_coding_done_needs_every_row_done(self):
        section = self.text.split("## 7.", 1)[1].split("## 8.", 1)[0]
        self.has(section, "every row in `03-tasks.md` is `done`", "`in_progress` or `blocked`")

    def test_every_code_of_start(self):
        start = self.waves.split("2. **Start", 1)[1].split("3. **Dispatch", 1)[0]
        self.has(start, "code 0", "code 1", "code 2", "code 3", "ownership was not checked", "disk")

    def test_partial_work_in_a_wave_of_one(self):
        section = self.waves.split("### One coder in the main tree", 1)[1].split("### Resuming", 1)[0]
        self.has(section, "partial work", "NEEDS_CHANGE")

    def test_ownership_off_in_a_draft(self):
        self.has(self.waves.split("### A wave", 1)[0], "`ownership`", "false")

    def test_resuming_knows_every_phase(self):
        self.has(self.waves.split("### Resuming", 1)[1], "`cleaning`", "`unresolved`")

    def test_coder_leaves_the_rest_of_git_alone(self):
        self.has(read("agents", "flok-coder.md"), "tag", "git config", "status.json")

    def test_smoke_script_mentions_approval_hooks(self):
        self.has(read("tests", "smoke_f3.sh").split("set -u", 1)[0], "590", "approval hook")


if __name__ == "__main__":
    unittest.main()
