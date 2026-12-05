"""Tests for scripts/install.py and the portability of the instruction files."""

from __future__ import annotations

import contextlib
import hashlib
import io
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from typing import Dict

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))
import install  # noqa: E402

SKILL = ROOT / ".claude" / "skills" / "prune-guard" / "SKILL.md"
RUNNER = ROOT / "scripts" / "atomic_step.py"

# target -> files that must exist afterwards (besides the shared runner)
EXPECTED = {
    "agents": {".agents/skills/prune-guard/SKILL.md", "AGENTS.md"},
    "claude": {".claude/skills/prune-guard/SKILL.md", "CLAUDE.md"},
    "gemini": {".gemini/skills/prune-guard/SKILL.md", "AGENTS.md"},
    "cursor": {".cursor/rules/prune-guard.mdc"},
}


def snapshot(repo: Path) -> Dict[str, str]:
    """Path -> sha256 of every file outside .git."""
    return {
        p.relative_to(repo).as_posix(): hashlib.sha256(p.read_bytes()).hexdigest()
        for p in sorted(repo.rglob("*"))
        if p.is_file() and ".git" not in p.relative_to(repo).parts
    }


class InstallTestCase(unittest.TestCase):
    def setUp(self) -> None:
        self.repo = self.make_repo()

    def make_repo(self) -> Path:
        repo = Path(tempfile.mkdtemp(prefix="prune-guard-install-")).resolve()
        self.addCleanup(shutil.rmtree, repo, ignore_errors=True)
        (repo / ".git").mkdir()  # install() only needs the repo-root marker
        return repo

    def run_cli(self, *args: str, repo: Path = None) -> int:
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            return install.main([str(repo or self.repo), *args])

    def read(self, rel: str) -> str:
        with (self.repo / rel).open(encoding="utf-8", newline="") as fh:
            return fh.read()


class TargetTests(InstallTestCase):
    def test_default_target_is_agents(self):
        self.assertEqual(self.run_cli(), 0)
        self.assertEqual(set(snapshot(self.repo)), EXPECTED["agents"] | {install.RUNNER_DEST})

    def test_each_target_installs_exactly_its_files(self):
        for target, expected in EXPECTED.items():
            with self.subTest(target=target):
                repo = self.make_repo()
                self.assertEqual(self.run_cli("--target", target, repo=repo), 0)
                self.assertEqual(set(snapshot(repo)), expected | {install.RUNNER_DEST})

    def test_all_installs_every_target_and_a_single_runner(self):
        self.assertEqual(self.run_cli("--target", "all"), 0)
        expected = set().union(*EXPECTED.values()) | {install.RUNNER_DEST}
        self.assertEqual(set(snapshot(self.repo)), expected)
        self.assertEqual(len(list(self.repo.rglob("atomic_step.py"))), 1)

    def test_repeatable_target_flag(self):
        self.assertEqual(self.run_cli("--target", "claude", "--target", "cursor"), 0)
        self.assertEqual(set(snapshot(self.repo)),
                         EXPECTED["claude"] | EXPECTED["cursor"] | {install.RUNNER_DEST})

    def test_runner_copy_is_identical_and_runs(self):
        install.install(self.repo, ["agents"])
        installed = self.repo / install.RUNNER_DEST
        self.assertEqual(installed.read_text(encoding="utf-8"), RUNNER.read_text(encoding="utf-8"))
        out = subprocess.run([sys.executable, str(installed), "--version"],
                             stdout=subprocess.PIPE, text=True, check=True).stdout
        self.assertIn("prune-guard", out)

    def test_skill_targets_get_the_same_skill_md(self):
        install.install(self.repo, ["agents", "claude", "gemini"])
        expected = SKILL.read_text(encoding="utf-8")
        for name in ("agents", "claude", "gemini"):
            self.assertEqual((self.repo / install.TARGETS[name]).read_text(encoding="utf-8"), expected)

    def test_cursor_rule_is_valid_mdc(self):
        install.install(self.repo, ["cursor"])
        meta, body = install.parse_frontmatter(self.read(".cursor/rules/prune-guard.mdc"))
        self.assertEqual(set(meta), {"description", "globs", "alwaysApply"})
        self.assertEqual(meta["alwaysApply"], "false")
        self.assertTrue(meta["description"])
        self.assertIn(install.RUNNER_DEST, body)
        self.assertIn("## Phase 3", body)

    def test_context_blocks_point_at_installed_paths(self):
        install.install(self.repo, ["all"])
        agents, claude = self.read("AGENTS.md"), self.read("CLAUDE.md")
        self.assertIn(install.TARGETS["agents"], agents)   # universal skill wins over .gemini
        self.assertIn(install.TARGETS["claude"], claude)
        self.assertIn("/prune-guard", claude)
        for text in (agents, claude):
            self.assertIn(f"python {install.RUNNER_DEST} init --verify", text)
            self.assertIn(f"python {install.RUNNER_DEST} step --verify", text)
            self.assertIn("PRUNE_REPORT.md", text)

    def test_gemini_only_points_agents_md_at_gemini_skill(self):
        install.install(self.repo, ["gemini"])
        self.assertIn(install.TARGETS["gemini"], self.read("AGENTS.md"))

    def test_no_context_flag(self):
        self.assertEqual(self.run_cli("--target", "all", "--no-context"), 0)
        self.assertFalse((self.repo / "AGENTS.md").exists())
        self.assertFalse((self.repo / "CLAUDE.md").exists())

    def test_rejects_non_repo_and_unknown_target(self):
        shutil.rmtree(self.repo / ".git")
        self.assertEqual(self.run_cli(), 2)
        self.assertEqual(snapshot(self.repo), {})
        with self.assertRaises(install.InstallError):
            install.install(self.make_repo(), ["vim"])
        with self.assertRaises(SystemExit), contextlib.redirect_stderr(io.StringIO()):
            install.main([str(self.repo), "--target", "vim"])


class UserFileProtectionTests(InstallTestCase):
    USER_AGENTS = "# My project\n\nUse tabs. Never touch vendor/.\n"
    USER_CLAUDE = "# Claude notes\n\n- Run `make check` before committing."  # no trailing newline

    def test_existing_context_files_are_kept_and_appended_to(self):
        (self.repo / "AGENTS.md").write_bytes(self.USER_AGENTS.encode())
        (self.repo / "CLAUDE.md").write_bytes(self.USER_CLAUDE.encode())
        install.install(self.repo, ["all"])
        agents, claude = self.read("AGENTS.md"), self.read("CLAUDE.md")
        self.assertTrue(agents.startswith(self.USER_AGENTS + "\n" + install.BLOCK_BEGIN))
        self.assertTrue(claude.startswith(self.USER_CLAUDE + "\n\n" + install.BLOCK_BEGIN))
        self.assertTrue(agents.endswith(install.BLOCK_END + "\n"))

    def test_crlf_files_stay_crlf(self):
        (self.repo / "AGENTS.md").write_bytes(b"# Rules\r\n\r\nBe nice.\r\n")
        install.install(self.repo, ["agents"])
        data = (self.repo / "AGENTS.md").read_bytes()
        self.assertTrue(data.startswith(b"# Rules\r\n\r\nBe nice.\r\n"))
        self.assertEqual(data.count(b"\n"), data.count(b"\r\n"))

    def test_rerun_is_idempotent_byte_for_byte(self):
        (self.repo / "AGENTS.md").write_bytes(self.USER_AGENTS.encode())
        install.install(self.repo, ["all"])
        first = snapshot(self.repo)
        for _ in range(2):
            self.assertEqual(self.run_cli("--target", "all"), 0)
        self.assertEqual(snapshot(self.repo), first)
        self.assertEqual(self.read("AGENTS.md").count(install.BLOCK_BEGIN), 1)
        self.assertEqual(self.read("CLAUDE.md").count(install.BLOCK_BEGIN), 1)

    def test_adding_a_target_later_keeps_one_block(self):
        install.install(self.repo, ["gemini"])
        install.install(self.repo, ["agents"])
        agents = self.read("AGENTS.md")
        self.assertEqual(agents.count(install.BLOCK_BEGIN), 1)
        self.assertIn(install.TARGETS["agents"], agents)

    def test_outdated_block_is_refreshed_in_place(self):
        text = (self.USER_AGENTS + "\n" + install.BLOCK_BEGIN + "\nold text\n"
                + install.BLOCK_END + "\n\n## Notes written after the block\n")
        (self.repo / "AGENTS.md").write_bytes(text.encode())
        install.install(self.repo, ["agents"])
        agents = self.read("AGENTS.md")
        self.assertNotIn("old text", agents)
        self.assertTrue(agents.startswith(self.USER_AGENTS))
        self.assertTrue(agents.endswith(install.BLOCK_END + "\n\n## Notes written after the block\n"))
        self.assertEqual(agents.count(install.BLOCK_BEGIN), 1)

    def test_damaged_block_aborts_without_writing_anything(self):
        damaged = self.USER_AGENTS + install.BLOCK_BEGIN + "\nno end marker\n"
        (self.repo / "AGENTS.md").write_bytes(damaged.encode())
        before = snapshot(self.repo)
        with self.assertRaises(install.InstallError):
            install.install(self.repo, ["all"])
        self.assertEqual(snapshot(self.repo), before)
        self.assertEqual(self.run_cli("--target", "all"), 2)

    def test_locally_edited_skill_is_not_overwritten_without_force(self):
        install.install(self.repo, ["claude"])
        skill = self.repo / install.TARGETS["claude"]
        skill.write_text("my local tweaks", encoding="utf-8")
        before = snapshot(self.repo)
        self.assertEqual(self.run_cli("--target", "all"), 2)
        self.assertEqual(snapshot(self.repo), before)  # nothing at all was written
        self.assertEqual(self.run_cli("--target", "claude", "--force"), 0)
        self.assertEqual(skill.read_text(encoding="utf-8"), SKILL.read_text(encoding="utf-8"))

    def test_force_never_touches_user_text_in_context_files(self):
        (self.repo / "CLAUDE.md").write_bytes(self.USER_CLAUDE.encode())
        install.install(self.repo, ["claude"], force=True)
        self.assertTrue(self.read("CLAUDE.md").startswith(self.USER_CLAUDE))


class InstructionFileTests(unittest.TestCase):
    def test_skill_frontmatter_is_portable(self):
        meta, body = install.parse_frontmatter(SKILL.read_text(encoding="utf-8"))
        self.assertEqual(set(meta), {"name", "description"})
        self.assertRegex(meta["name"], r"^[a-z0-9]+(-[a-z0-9]+)*$")
        self.assertLessEqual(len(meta["name"]), 64)
        self.assertTrue(20 <= len(meta["description"]) <= 1024)
        self.assertNotRegex(meta["description"], r"[<>]")
        self.assertIn(install.RUNNER_DEST, body)

    def test_agents_md_holds_the_protocol(self):
        text = (ROOT / "AGENTS.md").read_text(encoding="utf-8")
        for needle in ("prune/cleanup-", install.RUNNER_DEST, "scripts/atomic_step.py",
                       "PRUNE_REPORT.md", "HIGH", "init --verify", "step --verify",
                       "report --files-scanned"):
            self.assertIn(needle, text)

    def test_claude_md_defers_to_agents_md(self):
        text = (ROOT / "CLAUDE.md").read_text(encoding="utf-8")
        self.assertIn("@AGENTS.md", text)
        self.assertLess(len(text.splitlines()), 40)
        self.assertNotIn("report --files-scanned", text)

    def test_web_prompt_covers_every_phase(self):
        text = (ROOT / "PROMPT.md").read_text(encoding="utf-8")
        for needle in ("PHASE 1", "PHASE 2", "PHASE 3", "PHASE 4", "LOW", "MEDIUM", "HIGH",
                       "PASS", "FAIL", "REVERTED", "PRUNE_REPORT.md", "getattr"):
            self.assertIn(needle, text)


if __name__ == "__main__":
    unittest.main()
