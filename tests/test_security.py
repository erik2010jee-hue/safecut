"""Security guardrails of scripts/atomic_step.py: secret blocking and repository boundaries.

Every fake secret below is assembled from pieces so this file never contains a
string that a secret scanner (or prune-guard itself) would flag.
"""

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
GIT = os.environ.get("PRUNE_GUARD_GIT", "git")
PY = f'"{sys.executable}"'
PASS = f'{PY} -c "import sys; sys.exit(0)"'

FAKE = {
    "AWS access key ID": "AKIA" + "Q7" * 8,
    "private key": "-----BEGIN " + "RSA PRIVATE KEY-----",
    "GitHub token": "ghp_" + "a1B2" * 9,
    "Anthropic API key": "sk-" + "ant-" + "api03-" + "x9Y" * 10,
    "OpenAI API key": "sk-" + "proj-" + "abc123" * 5,
}


def load_runner():
    spec = importlib.util.spec_from_file_location("atomic_step_under_test", RUNNER)
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module  # dataclasses need the module registered
    spec.loader.exec_module(module)
    return module


atomic_step = load_runner()


def git_available() -> bool:
    return shutil.which(GIT) is not None or Path(GIT).is_file()


def added_diff(path: str, *lines: str) -> str:
    body = "".join(f"+{line}\n" for line in lines)
    return (f"diff --git a/{path} b/{path}\nindex 000..111 100644\n--- a/{path}\n+++ b/{path}\n"
            f"@@ -1,0 +5,{len(lines)} @@\n{body}")


class FindSecretsTests(unittest.TestCase):
    def test_detects_each_known_format(self):
        for kind, secret in FAKE.items():
            with self.subTest(kind=kind):
                findings = atomic_step.find_secrets(added_diff("app/config.py", f'KEY = "{secret}"'))
                self.assertEqual(len(findings), 1, findings)
                self.assertEqual(findings[0]["kind"], kind)
                self.assertEqual((findings[0]["path"], findings[0]["line"]), ("app/config.py", 5))
                self.assertNotIn(secret, json.dumps(findings))

    def test_reports_the_right_line_number(self):
        diff = added_diff("a.py", "x = 1", "y = 2", "TOKEN = '" + FAKE["GitHub token"] + "'")
        self.assertEqual([f["line"] for f in atomic_step.find_secrets(diff)], [7])

    def test_removed_and_context_lines_are_ignored(self):
        secret = FAKE["AWS access key ID"]
        diff = ("diff --git a/a.py b/a.py\n--- a/a.py\n+++ b/a.py\n@@ -3,1 +2,0 @@\n"
                f"-KEY = '{secret}'\n")
        self.assertEqual(atomic_step.find_secrets(diff), [])

    def test_added_line_that_looks_like_a_header_is_scanned(self):
        secret = FAKE["AWS access key ID"]
        diff = ("diff --git a/a.txt b/a.txt\n--- a/a.txt\n+++ b/a.txt\n@@ -0,0 +1 @@\n"
                f"+++ {secret}\n")
        self.assertEqual(len(atomic_step.find_secrets(diff)), 1)

    def test_ordinary_code_is_not_flagged(self):
        diff = added_diff("a.py", "import sklearn", "task = 'sk-learn-tutorial'",
                          "AKIA = 'short'", "# -----BEGIN PUBLIC KEY-----")
        self.assertEqual(atomic_step.find_secrets(diff), [])

    def test_env_files_are_flagged_but_templates_are_not(self):
        paths = [".env", "deploy/.env.production", ".env.example", "env.py", ".envrc.sample"]
        flagged = [f["path"] for f in atomic_step.find_secrets("", paths)]
        self.assertEqual(flagged, [".env", "deploy/.env.production"])

    def test_description_is_masked(self):
        secret = FAKE["Anthropic API key"]
        text = atomic_step.describe_secrets(atomic_step.find_secrets(added_diff("k.py", secret)))
        self.assertIn("Anthropic API key in k.py:5", text)
        self.assertNotIn(secret, text)


@unittest.skipUnless(git_available(), "git is not installed")
class GuardrailTests(unittest.TestCase):
    def setUp(self) -> None:
        self.base = Path(tempfile.mkdtemp(prefix="prune-guard-sec-")).resolve()
        self.addCleanup(shutil.rmtree, self.base, ignore_errors=True)
        self.repo = self.base / "repo"
        self.repo.mkdir()
        self.git("init", "--quiet")
        self.git("symbolic-ref", "HEAD", "refs/heads/main")
        self.git("config", "user.name", "prune-guard test")
        self.git("config", "user.email", "test@prune-guard.invalid")
        self.git("config", "commit.gpgsign", "false")
        self.git("config", "core.autocrlf", "false")
        self.write(".gitignore", "__pycache__/\n")
        self.write("app.py", "def keep():\n    return 1\n\n\ndef unused():\n    return 2\n")
        self.git("add", "-A")
        self.git("commit", "--quiet", "-m", "initial")

    def git(self, *args: str) -> str:
        return subprocess.run([GIT, *args], cwd=str(self.repo), check=True,
                              stdout=subprocess.PIPE, text=True).stdout.strip()

    def write(self, rel: str, text: str) -> None:
        path = self.repo / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(text.encode("utf-8"))

    def read(self, rel: str) -> str:
        return (self.repo / rel).read_text(encoding="utf-8")

    def run_tool(self, *args: str, cwd: Path = None):
        proc = subprocess.run([sys.executable, str(RUNNER), *args], cwd=str(cwd or self.repo),
                              stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                              text=True, encoding="utf-8")
        return proc.returncode, json.loads(proc.stdout), proc.stdout

    def init(self) -> None:
        code, out, _ = self.run_tool("init", "--verify", PASS)
        self.assertEqual((code, out["status"]), (0, "READY"), out)

    # -- secret blocking -------------------------------------------------------

    def test_step_with_secret_is_blocked_and_rolled_back(self):
        for kind, secret in FAKE.items():
            with self.subTest(kind=kind):
                self.init()
                head = self.git("rev-parse", "HEAD")
                original = self.read("app.py")
                self.write("app.py", f'SECRET = "{secret}"\n\n\ndef keep():\n    return 1\n')
                self.write("settings/local.py", "x = 1\n")
                code, out, stdout = self.run_tool("step", "--verify", PASS, "-m", "prune: tidy")
                self.assertEqual((code, out["status"]), (5, "BLOCKED_SECRET"), out)
                self.assertIn(kind, out["reason"])
                self.assertIn("app.py:1", out["reason"])
                self.assertEqual(self.git("rev-parse", "HEAD"), head)
                self.assertEqual(self.read("app.py"), original)
                self.assertFalse((self.repo / "settings").exists())
                self.assertNotIn(secret, stdout)
                self.assertNotIn(secret, self.read("PRUNE_REPORT.md"))
                self.assertIn("Blocked (possible secret)", self.read("PRUNE_REPORT.md"))
                self.git("checkout", "--quiet", "main")
                (self.repo / "PRUNE_REPORT.md").unlink()

    def test_secret_blocked_even_when_verification_would_fail(self):
        self.init()
        self.write("app.py", "KEY = '" + FAKE["GitHub token"] + "'\n")
        fail = f'{PY} -c "import sys; sys.exit(1)"'
        code, out, _ = self.run_tool("step", "--verify", fail, "-m", "prune: x")
        self.assertEqual((code, out["status"]), (5, "BLOCKED_SECRET"))
        self.assertNotIn("verify", out)  # blocked before the tests ever ran

    def test_secret_created_by_verification_is_blocked(self):
        self.init()
        head = self.git("rev-parse", "HEAD")
        self.write("app.py", "def keep():\n    return 1\n")
        leak = f"{PY} -c \"open('leak.txt', 'w').write('AKIA' + 'Q7' * 8)\""
        code, out, _ = self.run_tool("step", "--verify", leak, "-m", "prune: drop unused")
        self.assertEqual((code, out["status"]), (5, "BLOCKED_SECRET"), out)
        self.assertIn("created during verification", out["reason"])
        self.assertEqual(self.git("rev-parse", "HEAD"), head)
        self.assertFalse((self.repo / "leak.txt").exists())

    def test_env_file_is_blocked_and_template_is_committed(self):
        self.init()
        self.write(".env", "DEBUG=1\n")
        code, out, _ = self.run_tool("step", "--verify", PASS, "-m", "prune: x")
        self.assertEqual((code, out["status"]), (5, "BLOCKED_SECRET"))
        self.assertIn(".env file in .env", out["reason"])
        self.assertFalse((self.repo / ".env").exists())
        self.write(".env.example", "DEBUG=\n")
        code, out, _ = self.run_tool("step", "--verify", PASS, "-m", "docs: env template")
        self.assertEqual((code, out["status"]), (0, "COMMITTED"), out)

    def test_removing_an_existing_secret_is_allowed(self):
        self.write("config.py", "A = 1\nKEY = '" + FAKE["AWS access key ID"] + "'\n")
        self.git("add", "-A")
        self.git("commit", "--quiet", "-m", "legacy config")
        self.init()
        self.write("config.py", "A = 1\n")
        code, out, _ = self.run_tool("step", "--verify", PASS, "-m", "prune: drop stale key")
        self.assertEqual((code, out["status"]), (0, "COMMITTED"), out)

    # -- repository boundaries ---------------------------------------------------

    def test_refuses_to_run_outside_a_git_work_tree(self):
        outside = self.base / "plain"
        outside.mkdir()
        code, out, _ = self.run_tool("init", "--verify", PASS, cwd=outside)
        self.assertEqual((code, out["status"]), (2, "ERROR"))
        code, out, _ = self.run_tool("init", "--verify", PASS, cwd=self.repo / ".git")
        self.assertEqual((code, out["status"]), (2, "ERROR"))
        self.assertIn("work tree", out["reason"])

    def test_report_path_outside_the_repo_is_refused(self):
        for target in (str(self.base / "elsewhere.md"), "../elsewhere.md", ".git/report.md"):
            with self.subTest(target=target):
                code, out, _ = self.run_tool("init", "--verify", PASS, "--report", target)
                self.assertEqual((code, out["status"]), (2, "ERROR"), out)
                self.assertEqual(self.git("branch", "--show-current"), "main")
        self.assertFalse((self.base / "elsewhere.md").exists())
        self.assertFalse((self.repo / ".git" / "report.md").exists())

    def test_verify_cwd_outside_the_repo_is_refused(self):
        code, out, _ = self.run_tool("init", "--verify", PASS, "--cwd", str(self.base))
        self.assertEqual((code, out["status"]), (2, "ERROR"))
        self.assertEqual(self.git("branch", "--show-current"), "main")
        self.init()
        self.write("app.py", "def keep():\n    return 1\n")
        code, out, _ = self.run_tool("step", "--verify", PASS, "-m", "x", "--cwd", "..")
        self.assertEqual((code, out["status"]), (2, "ERROR"))
        self.assertEqual(self.read("app.py"), "def keep():\n    return 1\n")  # untouched

    # -- security warnings in the report -------------------------------------

    def test_report_lists_security_warnings_as_high(self):
        self.init()
        code, out, _ = self.run_tool(
            "report",
            "--security", "app/db.py:42 | SQL built by string concatenation | user input",
            "--security", "tools/run.py:7 | subprocess shell=True",
        )
        self.assertEqual((code, out["status"]), (0, "REPORTED"), out)
        self.assertEqual(out["stats"]["security_warnings"], 2)
        report = self.read("PRUNE_REPORT.md")
        self.assertIn("## Security Warnings (Manual Review)", report)
        self.assertIn("| HIGH | `app/db.py:42` | SQL built by string concatenation | user input |", report)
        self.assertIn("`tools/run.py:7`", report)

    def test_report_without_warnings_says_so(self):
        self.init()
        self.run_tool("report")
        self.assertIn("_No security warnings were recorded for this session._",
                      self.read("PRUNE_REPORT.md"))

    def test_malformed_security_warning_is_an_error(self):
        self.init()
        code, out, _ = self.run_tool("report", "--security", "just text")
        self.assertEqual((code, out["status"]), (2, "ERROR"))


if __name__ == "__main__":
    unittest.main()
