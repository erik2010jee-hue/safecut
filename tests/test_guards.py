"""Verification-strength and "still referenced" guards of scripts/atomic_step.py."""

from __future__ import annotations

import importlib.util
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

RUNNER = Path(__file__).resolve().parent.parent / "scripts" / "atomic_step.py"
GIT = os.environ.get("SAFECUT_GIT", "git")
PY = f'"{sys.executable}"'
PASS = f'{PY} -c "import sys; sys.exit(0)"'
UNITTEST = f"{PY} -m unittest discover -s tests"


def load_runner():
    spec = importlib.util.spec_from_file_location("atomic_step_guards", RUNNER)
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


atomic_step = load_runner()


def git_available() -> bool:
    return shutil.which(GIT) is not None or Path(GIT).is_file()


class CountTestsTests(unittest.TestCase):
    def check(self, output, ran, skipped):
        self.assertEqual(atomic_step.count_tests(output), {"ran": ran, "skipped": skipped})

    def test_unittest(self):
        self.check("....s\n------\nRan 5 tests in 0.012s\n\nOK (skipped=1)\n", 5, 1)
        self.check("Ran 1 test in 0.001s\r\n\r\nFAILED (failures=1)\r\n", 1, 0)

    def test_several_summaries_are_summed(self):
        self.check("Ran 3 tests in 0.1s\n\nOK\nRan 2 tests in 0.1s\n\nOK (skipped=2)\n", 5, 2)

    def test_pytest(self):
        self.check("===== 10 passed, 2 skipped, 1 xfailed, 3 warnings in 1.20s =====\n", 13, 2)
        self.check("============ no tests ran in 0.01s ============\n", 0, 0)

    def test_jest_vitest_mocha_cargo(self):
        self.check("Tests:       1 skipped, 5 passed, 6 total\n", 6, 1)
        self.check("      Tests  4 passed | 1 skipped (5)\n", 5, 1)
        self.check("  7 passing (20ms)\n  2 pending\n", 9, 2)
        self.check("test result: ok. 3 passed; 0 failed; 1 ignored; 0 measured\n", 4, 1)

    def test_unknown_output(self):
        self.assertIsNone(atomic_step.count_tests("build finished\n"))

    def test_count_problems(self):
        problem = atomic_step.test_count_problem
        self.assertIsNone(problem(None, {"ran": 1, "skipped": 0}))
        self.assertIsNone(problem({"ran": 5, "skipped": 0}, {"ran": 6, "skipped": 0}))
        self.assertIn("fewer tests", problem({"ran": 5, "skipped": 0}, {"ran": 4, "skipped": 0}))
        self.assertIn("skipped", problem({"ran": 5, "skipped": 0}, {"ran": 5, "skipped": 1}))
        self.assertIn("no test summary", problem({"ran": 5, "skipped": 0}, None))


class VerificationWarningTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp(prefix="safecut-ci-"))
        self.addCleanup(shutil.rmtree, self.root, ignore_errors=True)

    def write_ci(self, text):
        path = self.root / ".github" / "workflows" / "ci.yml"
        path.parent.mkdir(parents=True)
        path.write_bytes(text.encode("utf-8"))

    def test_ci_commands_inline_and_block(self):
        self.write_ci("jobs:\n  t:\n    steps:\n      - run: pip install -e .\n"
                      "      - name: test\n        run: |\n          ruff check .\n\n"
                      "          pytest -q\n      - uses: x/y@v1\n")
        self.assertEqual(atomic_step.ci_commands(self.root),
                         ["pip install -e .", "ruff check .", "pytest -q"])

    def test_warns_about_tools_missing_from_verify(self):
        self.write_ci("steps:\n  - run: pytest -q && ruff check .\n")
        warnings = atomic_step.verification_warnings("pytest -q", {"ran": 3, "skipped": 0}, self.root)
        self.assertEqual(len(warnings), 1)
        self.assertIn("CI runs ruff", warnings[0])

    def test_warns_about_weak_runs(self):
        warn = atomic_step.verification_warnings
        self.assertIn("no test summary", warn("make", None, self.root)[0])
        self.assertIn("ran 0 tests", warn("pytest", {"ran": 0, "skipped": 0}, self.root)[0])
        self.assertIn("2 test(s) were skipped", warn("pytest", {"ran": 5, "skipped": 2}, self.root)[0])
        self.assertEqual(warn("pytest", {"ran": 5, "skipped": 0}, self.root), [])


class RemovedDefinitionTests(unittest.TestCase):
    def test_finds_removed_definitions_across_languages(self):
        diff = (
            "diff --git a/a.py b/a.py\n--- a/a.py\n+++ b/a.py\n@@ -10,2 +9,0 @@\n"
            "-def legacy_helper(x):\n-    return x\n"
            "diff --git a/web.js b/web.js\n--- a/web.js\n+++ b/web.js\n@@ -3 +2,0 @@\n"
            "-export const formatDate = (d) => d.toISOString();\n"
            "diff --git a/m.go b/m.go\n--- a/m.go\n+++ /dev/null\n@@ -1 +0,0 @@\n"
            "-func (s *Server) handleLegacy(w http.ResponseWriter) {\n"
        )
        found = atomic_step.removed_definitions(diff)
        self.assertEqual([(d["name"], d["path"], d["line"]) for d in found],
                         [("legacy_helper", "a.py", 10), ("formatDate", "web.js", 3),
                          ("handleLegacy", "m.go", 1)])

    def test_renamed_short_and_dunder_names_are_skipped(self):
        diff = ("diff --git a/a.py b/a.py\n--- a/a.py\n+++ b/a.py\n@@ -1,3 +1 @@\n"
                "-def compute(a):\n-def run():\n-    def __repr__(self):\n+def compute(a, b):\n")
        self.assertEqual(atomic_step.removed_definitions(diff), [])


@unittest.skipUnless(git_available(), "git is not installed")
class GuardEndToEndTests(unittest.TestCase):
    def setUp(self):
        self.repo = Path(tempfile.mkdtemp(prefix="safecut-guard-")).resolve()
        self.addCleanup(shutil.rmtree, self.repo, ignore_errors=True)
        for args in (["init", "--quiet"], ["symbolic-ref", "HEAD", "refs/heads/main"],
                     ["config", "user.name", "safecut test"],
                     ["config", "user.email", "test@safecut.invalid"],
                     ["config", "commit.gpgsign", "false"], ["config", "core.autocrlf", "false"]):
            self.git(*args)
        self.write(".gitignore", "__pycache__/\n")
        self.write("lib.py", "def keep():\n    return 1\n\n\ndef legacy_hook():\n    return 2\n")
        self.write("registry.py", 'HOOKS = {"legacy": "legacy_hook"}\n')
        self.write("tests/test_lib.py", "import unittest\nimport lib\n\n\n"
                   "class T(unittest.TestCase):\n    def test_keep(self):\n"
                   "        self.assertEqual(lib.keep(), 1)\n\n"
                   "    def test_more(self):\n        self.assertTrue(lib.keep())\n")
        self.git("add", "-A")
        self.git("commit", "--quiet", "-m", "initial")

    def git(self, *args):
        return subprocess.run([GIT, *args], cwd=str(self.repo), check=True,
                              stdout=subprocess.PIPE, text=True).stdout.strip()

    def write(self, rel, text):
        path = self.repo / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(text.encode("utf-8"))

    def run_tool(self, *args):
        env = dict(os.environ, PYTHONDONTWRITEBYTECODE="1")
        proc = subprocess.run([sys.executable, str(RUNNER), *args], cwd=str(self.repo), env=env,
                              stdout=subprocess.PIPE, text=True, encoding="utf-8")
        return proc.returncode, json.loads(proc.stdout)

    def init(self, verify=UNITTEST):
        code, out = self.run_tool("init", "--verify", verify)
        self.assertEqual((code, out["status"]), (0, "READY"), out)
        return out

    def drop_legacy_hook(self):
        self.write("lib.py", "def keep():\n    return 1\n")

    def test_init_reports_test_count_and_weak_command(self):
        out = self.init()
        self.assertEqual(out["baseline"]["tests"], {"ran": 2, "skipped": 0})
        self.assertEqual(out["warnings"], [])
        self.git("checkout", "--quiet", "main")
        out = self.init(PASS)
        self.assertIsNone(out["baseline"]["tests"])
        self.assertIn("no test summary", out["warnings"][0])

    def test_removed_name_still_used_in_code_is_rejected(self):
        self.init()
        head = self.git("rev-parse", "HEAD")
        self.drop_legacy_hook()
        code, out = self.run_tool("step", "--verify", UNITTEST, "-m", "prune: drop legacy_hook")
        self.assertEqual((code, out["status"]), (4, "REJECTED"), out)
        self.assertIn("legacy_hook", out["reason"])
        self.assertIn("registry.py:1", out["reason"])
        self.assertEqual(self.git("rev-parse", "HEAD"), head)
        self.assertIn("def legacy_hook", (self.repo / "lib.py").read_text(encoding="utf-8"))

    def test_approved_step_commits_and_report_says_so(self):
        self.init()
        self.drop_legacy_hook()
        code, out = self.run_tool("step", "--verify", UNITTEST, "-m", "prune: drop legacy_hook",
                                  "--approved")
        self.assertEqual((code, out["status"]), (0, "COMMITTED"), out)
        self.assertTrue(out["approved_despite"])
        report = (self.repo / "PRUNE_REPORT.md").read_text(encoding="utf-8")
        self.assertIn("approval although a guard objected", report)

    def test_mentions_in_docs_do_not_block(self):
        self.write("registry.py", "HOOKS = {}\n")
        self.write("docs/hooks.md", "Call `legacy_hook()` to migrate.\n")
        self.git("add", "-A")
        self.git("commit", "--quiet", "-m", "docs")
        self.init()
        self.drop_legacy_hook()
        code, out = self.run_tool("step", "--verify", UNITTEST, "-m", "prune: drop legacy_hook")
        self.assertEqual((code, out["status"]), (0, "COMMITTED"), out)
        self.assertEqual([(m["path"], m["line"]) for m in out["stale_mentions"]], [("docs/hooks.md", 1)])
        self.assertIn("Docs that still mention removed code",
                      (self.repo / "PRUNE_REPORT.md").read_text(encoding="utf-8"))

    def test_moved_definition_is_not_a_dangling_reference(self):
        self.init()
        self.drop_legacy_hook()
        self.write("hooks.py", "def legacy_hook():\n    return 2\n")
        code, out = self.run_tool("step", "--verify", UNITTEST, "-m", "prune: move legacy_hook")
        self.assertEqual((code, out["status"]), (0, "COMMITTED"), out)

    def test_step_that_loses_tests_is_rejected(self):
        self.init()
        self.write("tests/test_lib.py", "import unittest\nimport lib\n\n\n"
                   "class T(unittest.TestCase):\n    def test_keep(self):\n"
                   "        self.assertEqual(lib.keep(), 1)\n")
        code, out = self.run_tool("step", "--verify", UNITTEST, "-m", "prune: shrink tests")
        self.assertEqual((code, out["status"]), (4, "REJECTED"), out)
        self.assertIn("fewer tests than before (1 < 2)", out["reason"])
        self.assertIn("test_more", (self.repo / "tests" / "test_lib.py").read_text(encoding="utf-8"))

    def test_test_count_follows_the_last_green_step(self):
        self.init()
        self.write("tests/test_extra.py", "import unittest\n\n\nclass E(unittest.TestCase):\n"
                   "    def test_x(self):\n        pass\n")
        code, out = self.run_tool("step", "--verify", UNITTEST, "-m", "add a test")
        self.assertEqual((code, out["status"]), (0, "COMMITTED"), out)
        (self.repo / "tests" / "test_extra.py").unlink()
        code, out = self.run_tool("step", "--verify", UNITTEST, "-m", "drop it again")
        self.assertEqual((code, out["status"]), (4, "REJECTED"), out)
        self.assertIn("(2 < 3)", out["reason"])


if __name__ == "__main__":
    unittest.main()
