"""Tests for scripts/install.py and the portability of the instruction files."""

from __future__ import annotations

import contextlib
import io
import re
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))
import install  # noqa: E402

SKILL = ROOT / ".claude" / "skills" / "prune-guard" / "SKILL.md"


class InstallTests(unittest.TestCase):
    def setUp(self) -> None:
        self.repo = Path(tempfile.mkdtemp(prefix="prune-guard-install-"))
        self.addCleanup(shutil.rmtree, self.repo, ignore_errors=True)
        (self.repo / ".git").mkdir()  # install() only needs a repo root marker

    def run_cli(self, *args: str) -> int:
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            return install.main([str(self.repo), *args])

    def test_default_target_is_universal_agents_path(self):
        self.assertEqual(self.run_cli(), 0)
        self.assertTrue((self.repo / ".agents/skills/prune-guard/SKILL.md").is_file())
        self.assertTrue((self.repo / ".prune-guard/atomic_step.py").is_file())
        self.assertFalse((self.repo / ".claude").exists())

    def test_each_single_target(self):
        for target, rel in install.TARGETS.items():
            with self.subTest(target=target):
                repo = Path(tempfile.mkdtemp(prefix=f"pg-{target}-"))
                self.addCleanup(shutil.rmtree, repo, ignore_errors=True)
                (repo / ".git").mkdir()
                written = install.install(repo, [target])
                self.assertEqual(
                    sorted(p.relative_to(repo.resolve()).as_posix() for p in written),
                    sorted([install.RUNNER_DEST, rel]),
                )

    def test_skill_targets_get_identical_skill_md(self):
        install.install(self.repo, ["claude", "gemini", "agents"])
        expected = SKILL.read_text(encoding="utf-8")
        for name in ("claude", "gemini", "agents"):
            self.assertEqual((self.repo / install.TARGETS[name]).read_text(encoding="utf-8"), expected)

    def test_all_installs_every_target_and_one_runner(self):
        self.assertEqual(self.run_cli("--target", "all"), 0)
        for rel in install.TARGETS.values():
            self.assertTrue((self.repo / rel).is_file(), rel)
        runners = [p for p in self.repo.rglob("atomic_step.py")]
        self.assertEqual(len(runners), 1)
        self.assertEqual(runners[0].read_bytes().replace(b"\r\n", b"\n"),
                         (ROOT / "scripts/atomic_step.py").read_bytes().replace(b"\r\n", b"\n"))

    def test_cursor_rule_is_valid_mdc(self):
        install.install(self.repo, ["cursor"])
        text = (self.repo / ".cursor/rules/prune-guard.mdc").read_text(encoding="utf-8")
        meta, body = install.parse_frontmatter(text)
        self.assertEqual(set(meta), {"description", "globs", "alwaysApply"})
        self.assertEqual(meta["alwaysApply"], "false")
        self.assertTrue(meta["description"])
        self.assertNotIn("name:", text.split("---")[1])
        self.assertIn(".prune-guard/atomic_step.py", body)
        self.assertIn("## Phase 3", body)

    def test_repeat_install_of_same_content_is_fine(self):
        install.install(self.repo, ["claude"])
        install.install(self.repo, ["claude", "gemini"])  # runner already identical

    def test_refuses_to_overwrite_modified_files_without_force(self):
        install.install(self.repo, ["claude"])
        skill = self.repo / install.TARGETS["claude"]
        skill.write_text("local edits", encoding="utf-8")
        with self.assertRaises(install.InstallError):
            install.install(self.repo, ["claude"])
        self.assertEqual(skill.read_text(encoding="utf-8"), "local edits")
        self.assertEqual(self.run_cli("--target", "claude"), 2)
        install.install(self.repo, ["claude"], force=True)
        self.assertNotEqual(skill.read_text(encoding="utf-8"), "local edits")

    def test_rejects_non_repo(self):
        shutil.rmtree(self.repo / ".git")
        with self.assertRaises(install.InstallError):
            install.install(self.repo, ["agents"])

    def test_unknown_target(self):
        with self.assertRaises(install.InstallError):
            install.install(self.repo, ["vim"])
        with self.assertRaises(SystemExit), contextlib.redirect_stderr(io.StringIO()):
            install.main([str(self.repo), "--target", "vim"])

    def test_agents_md_block_is_added_once_and_keeps_user_content(self):
        (self.repo / "AGENTS.md").write_text("# My project\n\nUse tabs.\n", encoding="utf-8")
        install.install(self.repo, ["agents"], agents_md=True)
        install.install(self.repo, ["agents", "cursor"], agents_md=True)
        text = (self.repo / "AGENTS.md").read_text(encoding="utf-8")
        self.assertTrue(text.startswith("# My project\n\nUse tabs.\n"))
        self.assertEqual(text.count(install.BLOCK_BEGIN), 1)
        self.assertIn(".agents/skills/prune-guard/SKILL.md", text)

    def test_agents_md_points_to_cursor_rule_when_only_cursor(self):
        install.install(self.repo, ["cursor"], agents_md=True)
        self.assertIn(".cursor/rules/prune-guard.mdc", (self.repo / "AGENTS.md").read_text(encoding="utf-8"))


class InstructionFileTests(unittest.TestCase):
    def test_skill_frontmatter_is_portable(self):
        meta, body = install.parse_frontmatter(SKILL.read_text(encoding="utf-8"))
        self.assertEqual(set(meta), {"name", "description"})
        self.assertRegex(meta["name"], r"^[a-z0-9]+(-[a-z0-9]+)*$")
        self.assertLessEqual(len(meta["name"]), 64)
        self.assertTrue(20 <= len(meta["description"]) <= 1024)
        self.assertNotRegex(meta["description"], r"[<>]")
        self.assertIn(".prune-guard/atomic_step.py", body)

    def test_agents_md_holds_the_protocol(self):
        text = (ROOT / "AGENTS.md").read_text(encoding="utf-8")
        for needle in ("prune/cleanup-", "atomic_step.py", "PRUNE_REPORT.md", "HIGH",
                       "init --verify", "step --verify", "report --files-scanned",
                       "prune_init", "prune_step", "prune_report"):
            self.assertIn(needle, text)

    def test_claude_md_defers_to_agents_md(self):
        text = (ROOT / "CLAUDE.md").read_text(encoding="utf-8")
        self.assertIn("@AGENTS.md", text)
        self.assertLess(len(text.splitlines()), 40)
        self.assertNotRegex(text, re.compile(r"report --files-scanned"))


if __name__ == "__main__":
    unittest.main()
