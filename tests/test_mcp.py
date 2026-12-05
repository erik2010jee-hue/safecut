"""Tests for the MCP layer: the stdlib bridge always, the FastMCP server when `mcp` is installed."""

from __future__ import annotations

import asyncio
import importlib.util
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
GIT = os.environ.get("PRUNE_GUARD_GIT", "git")


def load(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)  # type: ignore[union-attr]
    return module


prune_tools = load("prune_tools", ROOT / "mcp" / "prune_tools.py")


def mcp_installed() -> bool:
    try:
        return importlib.util.find_spec("mcp.server.fastmcp") is not None
    except ModuleNotFoundError:
        return False


class ArgumentBuilderTests(unittest.TestCase):
    def test_init_args(self):
        self.assertEqual(
            prune_tools.build_init_args("pytest -q", "sub", "prune/x", 30),
            ["init", "--verify", "pytest -q", "--cwd", "sub", "--timeout", "30.0", "--branch", "prune/x"],
        )

    def test_init_rejects_non_prune_branch(self):
        with self.assertRaises(prune_tools.ToolInputError):
            prune_tools.build_init_args("pytest", branch="main")

    def test_step_args(self):
        args = prune_tools.build_step_args("npm test", "prune: x", risk="high", candidate_id="C9",
                                           approved=True, max_files=3)
        self.assertEqual(args[:3], ["step", "--verify", "npm test"])
        self.assertIn("--approved", args)
        self.assertEqual(args[args.index("--risk") + 1], "HIGH")
        self.assertEqual(args[args.index("--max-files") + 1], "3")
        self.assertEqual(args[args.index("--id") + 1], "C9")

    def test_step_validation(self):
        bad = [
            dict(verify="", message="m"),
            dict(verify="t", message="  "),
            dict(verify="t", message="m", risk="CRITICAL"),
            dict(verify="t", message="m", max_files=-1),
            dict(verify="t", message="m", timeout_s=0),
        ]
        for kwargs in bad:
            with self.subTest(**kwargs), self.assertRaises(prune_tools.ToolInputError):
                prune_tools.build_step_args(**kwargs)

    def test_report_args(self):
        self.assertEqual(prune_tools.build_report_args(5, 2, True),
                         ["report", "--files-scanned", "5", "--candidates", "2", "--commit"])
        with self.assertRaises(prune_tools.ToolInputError):
            prune_tools.build_report_args(files_scanned=-3)

    def test_report_args_with_security_warnings(self):
        warning = "app/db.py:42 | SQL string concatenation | user input"
        self.assertEqual(prune_tools.build_report_args(security_warnings=[warning]),
                         ["report", "--security", warning])
        with self.assertRaises(prune_tools.ToolInputError):
            prune_tools.build_report_args(security_warnings=["no separator"])

    def test_bad_input_returns_structured_error(self):
        for result in (
            prune_tools.prune_init("relative/path", "pytest"),
            prune_tools.prune_step(str(ROOT / "does-not-exist"), "pytest", "m"),
            prune_tools.prune_report(str(ROOT), files_scanned=-1),
        ):
            self.assertEqual(result["status"], "ERROR")
            self.assertEqual(result["exit_code"], 2)

    def test_missing_runner_is_reported(self):
        os.environ["PRUNE_GUARD_RUNNER"] = str(ROOT / "nope.py")
        self.addCleanup(os.environ.pop, "PRUNE_GUARD_RUNNER")
        result = prune_tools.prune_report(str(ROOT))
        self.assertEqual(result["status"], "ERROR")
        self.assertIn("runner not found", result["reason"])

    def test_workflow_text_has_no_frontmatter(self):
        text = prune_tools.workflow_text()
        self.assertTrue(text.startswith("# prune-guard"))
        self.assertIn("Phase 3", text)


@unittest.skipUnless(shutil.which(GIT), "git is not installed")
class BridgeEndToEndTests(unittest.TestCase):
    def setUp(self) -> None:
        self.repo = Path(tempfile.mkdtemp(prefix="prune-guard-mcp-")).resolve()
        self.addCleanup(shutil.rmtree, self.repo, ignore_errors=True)
        for args in (["init", "--quiet"], ["symbolic-ref", "HEAD", "refs/heads/main"],
                     ["config", "user.name", "t"], ["config", "user.email", "t@prune-guard.invalid"],
                     ["config", "commit.gpgsign", "false"], ["config", "core.autocrlf", "false"]):
            self.git(*args)
        (self.repo / ".gitignore").write_text("__pycache__/\n", encoding="utf-8")
        (self.repo / "lib.py").write_text("import os\n\n\ndef keep():\n    return 1\n", encoding="utf-8")
        self.git("add", "-A")
        self.git("commit", "--quiet", "-m", "init")
        self.verify = f'"{sys.executable}" -c "import lib; lib.keep()"'

    def git(self, *args: str) -> None:
        subprocess.run([GIT, *args], cwd=self.repo, check=True, stdout=subprocess.DEVNULL)

    def test_init_step_report_round_trip(self):
        ready = prune_tools.prune_init(str(self.repo), self.verify)
        self.assertEqual(ready["status"], "READY", ready)

        (self.repo / "lib.py").write_text("def keep():\n    return 1\n", encoding="utf-8")
        ok = prune_tools.prune_step(str(self.repo), self.verify, "prune: drop os", risk="low")
        self.assertEqual((ok["status"], ok["exit_code"]), ("COMMITTED", 0), ok)

        (self.repo / "lib.py").write_text("", encoding="utf-8")
        bad = prune_tools.prune_step(str(self.repo), self.verify, "prune: drop keep", risk="MEDIUM")
        self.assertEqual((bad["status"], bad["exit_code"]), ("REVERTED", 1), bad)
        self.assertIn("keep", (self.repo / "lib.py").read_text(encoding="utf-8"))

        report = prune_tools.prune_report(str(self.repo), files_scanned=1, candidates=2, commit=True)
        self.assertEqual(report["status"], "REPORTED", report)
        self.assertEqual((report["stats"]["committed"], report["stats"]["reverted"]), (1, 1))


@unittest.skipUnless(mcp_installed(), "the optional `mcp` package is not installed")
class FastMCPServerTests(unittest.TestCase):
    def test_tools_and_prompt_are_registered(self):
        server = load("prune_guard_server", ROOT / "mcp" / "server.py").create_server()
        tools = {tool.name: tool for tool in asyncio.run(server.list_tools())}
        self.assertEqual(set(tools), {"prune_init", "prune_step", "prune_report"})
        step_schema = json.dumps(tools["prune_step"].inputSchema)
        for field in ("repo", "verify", "message", "risk", "approved"):
            self.assertIn(field, step_schema)
        self.assertEqual(set(tools["prune_step"].inputSchema["required"]), {"repo", "verify", "message"})
        prompts = {p.name for p in asyncio.run(server.list_prompts())}
        self.assertIn("prune_guard_workflow", prompts)


if __name__ == "__main__":
    unittest.main()
