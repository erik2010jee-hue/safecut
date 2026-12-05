"""End-to-end tests for scripts/atomic_step.py against throwaway git repositories."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

RUNNER = Path(__file__).resolve().parent.parent / "scripts" / "atomic_step.py"
GIT = os.environ.get("PRUNE_GUARD_GIT", "git")
PY = f'"{sys.executable}"'
PASS = f'{PY} -c "import sys; sys.exit(0)"'
FAIL = f'{PY} -c "import sys; print(\'AssertionError: boom\'); sys.exit(1)"'
CHECK_LIB = f'{PY} -c "import lib; lib.keep()"'


def git_available() -> bool:
    return shutil.which(GIT) is not None or Path(GIT).is_file()


@unittest.skipUnless(git_available(), "git is not installed")
class AtomicStepTests(unittest.TestCase):
    def setUp(self) -> None:
        self.repo = Path(tempfile.mkdtemp(prefix="prune-guard-test-"))
        self.addCleanup(shutil.rmtree, self.repo, ignore_errors=True)
        self.git("init", "--quiet")
        self.git("symbolic-ref", "HEAD", "refs/heads/main")
        self.git("config", "user.name", "prune-guard test")
        self.git("config", "user.email", "test@prune-guard.invalid")
        self.git("config", "commit.gpgsign", "false")
        self.git("config", "core.autocrlf", "false")
        self.write(".gitignore", "__pycache__/\n")
        self.write("lib.py", "import os\n\n\ndef keep():\n    return 1\n\n\ndef unused():\n    return 2\n")
        self.git("add", "-A")
        self.git("commit", "--quiet", "-m", "initial")

    # -- helpers -------------------------------------------------------------

    def git(self, *args: str) -> str:
        return subprocess.run([GIT, *args], cwd=self.repo, check=True,
                              stdout=subprocess.PIPE, text=True).stdout.strip()

    def write(self, rel: str, text: str) -> None:
        path = self.repo / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8", newline="\n")

    def read(self, rel: str) -> str:
        return (self.repo / rel).read_text(encoding="utf-8")

    def run_tool(self, *args: str):
        proc = subprocess.run([sys.executable, str(RUNNER), *args], cwd=self.repo,
                              stdout=subprocess.PIPE, text=True, encoding="utf-8")
        return proc.returncode, json.loads(proc.stdout)

    def init(self):
        code, out = self.run_tool("init", "--verify", PASS)
        self.assertEqual((code, out["status"]), (0, "READY"), out)
        return out

    def status(self) -> str:
        return self.git("status", "--porcelain")

    # -- init ----------------------------------------------------------------

    def test_init_creates_dated_branch(self):
        out = self.init()
        self.assertTrue(out["branch"].startswith("prune/cleanup-"))
        self.assertEqual(self.git("branch", "--show-current"), out["branch"])
        self.assertTrue(out["baseline"]["passed"])

    def test_init_refuses_dirty_tree(self):
        self.write("scratch.txt", "user work")
        code, out = self.run_tool("init", "--verify", PASS)
        self.assertEqual((code, out["status"]), (2, "ERROR"))
        self.assertEqual(self.git("branch", "--show-current"), "main")
        self.assertTrue((self.repo / "scratch.txt").exists())

    def test_init_refuses_red_baseline(self):
        code, out = self.run_tool("init", "--verify", FAIL)
        self.assertEqual((code, out["status"]), (2, "ERROR"))
        self.assertIn("baseline", out["reason"])
        self.assertEqual(self.git("branch", "--show-current"), "main")

    def test_init_twice_on_same_day_creates_suffixed_branch(self):
        first = self.init()
        self.git("checkout", "--quiet", "main")
        second = self.init()
        self.assertEqual(second["branch"], first["branch"] + "-2")

    # -- step ----------------------------------------------------------------

    def test_step_commits_when_verification_passes(self):
        self.init()
        before = self.git("rev-parse", "HEAD")
        self.write("lib.py", "def keep():\n    return 1\n")
        code, out = self.run_tool("step", "--verify", CHECK_LIB, "-m", "prune: drop unused", "--risk", "LOW")
        self.assertEqual((code, out["status"]), (0, "COMMITTED"), out)
        self.assertEqual(self.git("rev-parse", "HEAD"), out["commit"])
        self.assertEqual(self.git("rev-parse", "HEAD~1"), before)
        self.assertEqual(self.git("log", "-1", "--format=%s"), "prune: drop unused")
        self.assertEqual(out["deletions"], 7)
        self.assertEqual(self.status(), "?? PRUNE_REPORT.md")

    def test_step_rolls_back_when_verification_fails(self):
        self.init()
        head = self.git("rev-parse", "HEAD")
        original = self.read("lib.py")
        self.write("lib.py", "def unused():\n    return 2\n")  # removes keep()
        self.write("new_module.py", "x = 1\n")
        self.write("pkg/deep/file.py", "y = 2\n")
        code, out = self.run_tool("step", "--verify", CHECK_LIB, "-m", "prune: oops")
        self.assertEqual((code, out["status"]), (1, "REVERTED"), out)
        self.assertIn("AttributeError", out["reason"])
        self.assertEqual(self.git("rev-parse", "HEAD"), head)
        self.assertEqual(self.read("lib.py"), original)
        self.assertFalse((self.repo / "new_module.py").exists())
        self.assertFalse((self.repo / "pkg").exists())

    def test_rollback_preserves_the_report(self):
        self.init()
        self.write("lib.py", "def keep():\n    return 1\n")
        self.run_tool("step", "--verify", CHECK_LIB, "-m", "prune: good")
        self.write("lib.py", "")
        code, _ = self.run_tool("step", "--verify", CHECK_LIB, "-m", "prune: bad")
        self.assertEqual(code, 1)
        report = self.read("PRUNE_REPORT.md")
        self.assertIn("prune: good", report)
        self.assertIn("prune: bad", report)

    def test_step_timeout_rolls_back(self):
        self.init()
        self.write("lib.py", "def keep():\n    return 1\n")
        slow = f'{PY} -c "import time; time.sleep(30)"'
        code, out = self.run_tool("step", "--verify", slow, "-m", "prune: slow", "--timeout", "1")
        self.assertEqual((code, out["status"]), (1, "REVERTED"))
        self.assertTrue(out["verify"]["timed_out"])
        self.assertIn("timed out", out["reason"])
        self.assertEqual(self.status(), "?? PRUNE_REPORT.md")

    def test_ignored_report_path_works(self):
        self.write(".gitignore", "__pycache__/\nPRUNE_REPORT.md\n")
        self.git("commit", "--quiet", "-am", "ignore report")
        self.init()
        self.write("lib.py", "def keep():\n    return 1\n")
        code, out = self.run_tool("step", "--verify", CHECK_LIB, "-m", "prune: ok")
        self.assertEqual((code, out["status"]), (0, "COMMITTED"), out)
        self.write("lib.py", "")
        code, out = self.run_tool("step", "--verify", CHECK_LIB, "-m", "prune: bad")
        self.assertEqual((code, out["status"]), (1, "REVERTED"), out)
        self.assertIn("prune: bad", self.read("PRUNE_REPORT.md"))
        self.assertEqual(self.status(), "")

    def test_step_without_changes(self):
        self.init()
        code, out = self.run_tool("step", "--verify", PASS, "-m", "nothing")
        self.assertEqual((code, out["status"]), (3, "NO_CHANGES"))

    def test_step_refuses_non_prune_branch_and_touches_nothing(self):
        self.write("lib.py", "user edit on main\n")
        code, out = self.run_tool("step", "--verify", FAIL, "-m", "x")
        self.assertEqual((code, out["status"]), (2, "ERROR"))
        self.assertEqual(self.read("lib.py"), "user edit on main\n")

    def test_step_rejects_too_many_files(self):
        self.init()
        for i in range(3):
            self.write(f"f{i}.py", "pass\n")
        code, out = self.run_tool("step", "--verify", PASS, "-m", "bulk", "--max-files", "2")
        self.assertEqual((code, out["status"]), (4, "REJECTED"))
        self.assertEqual(self.status(), "?? PRUNE_REPORT.md")

    def test_high_risk_needs_approval(self):
        self.init()
        self.write("lib.py", "def keep():\n    return 1\n")
        code, out = self.run_tool("step", "--verify", CHECK_LIB, "-m", "api", "--risk", "HIGH")
        self.assertEqual((code, out["status"]), (4, "REJECTED"))
        self.write("lib.py", "def keep():\n    return 1\n")
        code, out = self.run_tool("step", "--verify", CHECK_LIB, "-m", "api", "--risk", "HIGH", "--approved")
        self.assertEqual((code, out["status"]), (0, "COMMITTED"))

    def test_bare_flags_default_to_step(self):
        self.init()
        self.write("lib.py", "def keep():\n    return 1\n")
        code, out = self.run_tool("--verify", CHECK_LIB, "-m", "prune: implicit step")
        self.assertEqual((code, out["status"]), (0, "COMMITTED"))

    # -- report ----------------------------------------------------------------

    def test_report_statistics_and_commit(self):
        self.init()
        self.write("lib.py", "def keep():\n    return 1\n")
        self.run_tool("step", "--verify", CHECK_LIB, "-m", "prune: drop unused", "--id", "C1")
        self.write("lib.py", "")
        self.run_tool("step", "--verify", CHECK_LIB, "-m", "prune: too far", "--id", "C2")
        code, out = self.run_tool("report", "--files-scanned", "4", "--candidates", "2", "--commit")
        self.assertEqual((code, out["status"]), (0, "REPORTED"))
        stats = out["stats"]
        self.assertEqual((stats["committed"], stats["reverted"]), (1, 1))
        self.assertEqual((stats["lines_removed"], stats["files_scanned"]), (7, 4))
        self.assertEqual(self.status(), "")
        report = self.read("PRUNE_REPORT.md")
        self.assertIn("| Files audited | 4 |", report)
        self.assertIn("**C2** prune: too far", report)
        self.assertEqual(self.git("log", "-1", "--format=%s"), "prune: add PRUNE_REPORT.md")


if __name__ == "__main__":
    unittest.main()
