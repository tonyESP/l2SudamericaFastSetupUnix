#!/usr/bin/env python3
"""Test quality gates: coverage in CI (.coveragerc, scripts/dev/coverage.sh) and mutation testing (scripts/dev/mutation.py)."""
import configparser
import json
import os
import subprocess
import sys
import tempfile
import unittest

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, os.path.join(ROOT, "scripts", "dev"))
import mutation  # noqa: E402


def _dump_line(path, row, operator, outcome, worker="normal"):
    item = {"job_id": f"{row}{operator}", "mutations": [
        {"module_path": path, "operator_name": f"core/{operator}", "occurrence": 0,
         "start_pos": [row, 4], "end_pos": [row, 5], "operator_args": {}, "definition_name": "f"}]}
    result = {"worker_outcome": worker, "output": "", "test_outcome": outcome,
              "diff": f"--- a/{path}\n+++ b/{path}\n-x = a + b\n+x = a - b\n"}
    return json.dumps([item, result])


class TestCoverageGate(unittest.TestCase):
    def setUp(self):
        self.cfg = configparser.ConfigParser()
        self.cfg.read(os.path.join(ROOT, ".coveragerc"))

    def test_config_measures_branches_of_scripts_and_their_subprocesses(self):
        self.assertEqual(self.cfg.get("run", "branch"), "True")
        # unimported files count as 0 %: coverage finds them only in the listed dirs (and in packages below them),
        # so a plain folder of scripts left out would stay invisible until its first test (browser_check did)
        listed = set(self.cfg.get("run", "source_dirs").split())
        dirs = {os.path.relpath(d, ROOT) for d, _, files in os.walk(os.path.join(ROOT, "scripts"))
                if "__pycache__" not in d and any(f.endswith(".py") for f in files)
                and not os.path.exists(os.path.join(d, "__init__.py"))}
        self.assertEqual(dirs - listed, set())
        self.assertIn("subprocess", self.cfg.get("run", "patch"))  # tests run many scripts as python3 subprocesses
        self.assertGreaterEqual(self.cfg.getfloat("report", "fail_under"), 75)

    def test_ci_runs_the_suite_under_coverage_once(self):
        with open(os.path.join(ROOT, "scripts", "dev", "ci_verify.sh"), encoding="utf-8") as f:
            ci = f.read()
        self.assertIn("scripts/dev/coverage.sh", ci)
        self.assertNotIn("python3 -m unittest discover", ci)  # one run of the suite, not two

    def test_ci_replay_shows_the_coverage_total_and_why_it_failed(self):
        with open(os.path.join(ROOT, "scripts", "dev", "ci_replay.sh"), encoding="utf-8") as f:
            replay = f.read()
        self.assertIn("^TOTAL", replay)
        self.assertIn("Coverage failure", replay)

    def test_coverage_data_never_reaches_git(self):
        with open(os.path.join(ROOT, ".gitignore"), encoding="utf-8") as f:
            ignored = f.read().split()
        self.assertIn(".coverage*", ignored)
        self.assertIn("htmlcov/", ignored)

    def test_requirements_pin_both_tools(self):
        with open(os.path.join(ROOT, "requirements-dev.txt"), encoding="utf-8") as f:
            reqs = f.read()
        self.assertRegex(reqs, r"(?m)^coverage==\d")
        with open(os.path.join(ROOT, "requirements-mutation.txt"), encoding="utf-8") as f:
            self.assertRegex(f.read(), r"(?m)^cosmic-ray==\d")


class TestMutationPlan(unittest.TestCase):
    def test_default_targets_are_the_pure_logic_modules_and_exist(self):
        self.assertIn("scripts/l2items/craft.py", mutation.DEFAULT_MODULES)
        for path in mutation.DEFAULT_MODULES:
            self.assertTrue(os.path.isfile(os.path.join(ROOT, path)), path)

    def test_each_module_runs_the_tests_that_import_or_name_it(self):
        tests = {"test_a": "from l2items import craft\n", "test_b": "import l2config\n", "test_c": "craft.py\n"}
        self.assertEqual(mutation.tests_for("scripts/l2items/craft.py", tests), ["test_a", "test_c"])
        with self.assertRaises(mutation.MutationError):
            mutation.tests_for("scripts/nadie.py", tests)  # mutants with no test would all survive: refuse

    def test_config_runs_unittest_with_the_given_python(self):
        text = mutation.config_text("scripts/l2items/craft.py", ["test_a", "test_c"], "/venv/bin/python", 30.0)
        self.assertIn('module-path = "scripts/l2items/craft.py"', text)
        self.assertIn('test-command = "/venv/bin/python -m unittest -q tests.test_a tests.test_c"', text)
        self.assertIn("timeout = 30.0", text)
        self.assertIn('name = "local"', text)

    def test_the_copy_is_the_repo_without_game_or_private_data(self):
        # tests read repo files (.coveragerc, docs/...): a copy of only scripts/ and tests/ failed its baseline
        files = mutation.copy_list(["scripts/a.py", "tests/test_a.py", "mypy.ini", ".coveragerc", "docs/x.md",
                                    "data/l2items.db", "clients/.gitkeep", "prefixes/.gitkeep", "downloads/x", ".env"])
        self.assertEqual(files, ["scripts/a.py", "tests/test_a.py", "mypy.ini", ".coveragerc", "docs/x.md"])

    def test_slowest_modules_start_first(self):
        tests = {"test_big": "x" * 5000, "test_small": "x", "test_mid": "x" * 100}
        plan = [("a.py", ["test_small"]), ("b.py", ["test_big"]), ("c.py", ["test_mid", "test_small"])]
        self.assertEqual([m for m, _ in mutation.by_cost(plan, tests)], ["b.py", "c.py", "a.py"])

    def test_one_failing_module_keeps_the_results_of_the_others(self):
        def run(module, tests):
            if module == "bad.py":
                raise mutation.MutationError("bad.py: los tests fallan sin mutar nada")
            return mutation.Summary(module, killed=1)

        summaries, errors = mutation.run_all([("ok.py", ["t"]), ("bad.py", ["t"]), ("ok2.py", ["t"])], run, jobs=2)
        self.assertEqual([s.module for s in summaries], ["ok.py", "ok2.py"])
        self.assertEqual(len(errors), 1)
        self.assertIn("bad.py", errors[0])

    def test_copy_tree_never_touches_the_source(self):
        with tempfile.TemporaryDirectory() as src, tempfile.TemporaryDirectory() as dst:
            os.makedirs(os.path.join(src, "scripts"))
            with open(os.path.join(src, "scripts", "a.py"), "w", encoding="utf-8") as f:
                f.write("x = 1\n")
            mutation.copy_tree(src, ["scripts/a.py"], dst)
            with open(os.path.join(dst, "scripts", "a.py"), "a", encoding="utf-8") as f:
                f.write("y = 2\n")
            with open(os.path.join(src, "scripts", "a.py"), encoding="utf-8") as f:
                self.assertEqual(f.read(), "x = 1\n")


class TestMutationReport(unittest.TestCase):
    def test_dump_is_summarised_with_the_survivors(self):
        lines = [_dump_line("scripts/m.py", 10, "ReplaceBinaryOperator_Add_Sub", "killed"),
                 _dump_line("scripts/m.py", 12, "NumberReplacer", "survived"),
                 _dump_line("scripts/m.py", 14, "NumberReplacer", "incompetent"),
                 _dump_line("scripts/m.py", 16, "NumberReplacer", "killed", worker="timeout"),
                 ""]
        s = mutation.summarise("scripts/m.py", lines)
        self.assertEqual((s.killed, s.survived, s.incompetent, s.timeouts), (1, 1, 1, 1))
        self.assertAlmostEqual(s.survival, 1 / 3)  # timeouts count as killed: the mutant hung the tests
        self.assertEqual([(m.line, m.operator) for m in s.survivors], [(12, "NumberReplacer")])
        self.assertIn("+x = a - b", s.survivors[0].diff)

    def test_unfinished_work_items_are_not_counted(self):
        item = json.loads(_dump_line("scripts/m.py", 10, "NumberReplacer", "killed"))[0]
        s = mutation.summarise("scripts/m.py", [json.dumps([item, None])])
        self.assertEqual((s.killed, s.survived, s.pending), (0, 0, 1))

    def test_report_lists_scores_then_survivors_by_line(self):
        lines = [_dump_line("scripts/m.py", 20, "NumberReplacer", "survived"),
                 _dump_line("scripts/m.py", 12, "ReplaceTrueWithFalse", "survived"),
                 _dump_line("scripts/m.py", 10, "NumberReplacer", "killed")]
        text = mutation.report([mutation.summarise("scripts/m.py", lines)], diffs=False)
        self.assertIn("scripts/m.py", text)
        self.assertIn("67 %", text)
        self.assertLess(text.index("scripts/m.py:12 ReplaceTrueWithFalse"), text.index("scripts/m.py:20 NumberReplacer"))

    def test_gate_fails_only_above_the_threshold(self):
        s = mutation.summarise("scripts/m.py", [_dump_line("scripts/m.py", 1, "NumberReplacer", "survived"),
                                                _dump_line("scripts/m.py", 2, "NumberReplacer", "killed")])
        self.assertEqual(mutation.over_threshold([s], None), [])
        self.assertEqual(mutation.over_threshold([s], 60.0), [])
        self.assertEqual(mutation.over_threshold([s], 40.0), ["scripts/m.py"])


class TestMutationCli(unittest.TestCase):
    def test_list_prints_the_plan_and_runs_nothing(self):
        out = subprocess.run([sys.executable, os.path.join(ROOT, "scripts", "dev", "mutation.py"), "--list",
                              "scripts/l2items/craft.py"], capture_output=True, text=True, cwd=ROOT, check=True)
        self.assertIn("scripts/l2items/craft.py", out.stdout)
        self.assertIn("test_l2items_craft", out.stdout)


if __name__ == "__main__":
    unittest.main()
