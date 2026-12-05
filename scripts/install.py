#!/usr/bin/env python3
"""Install prune-guard into another git repository, for one or more AI agents.

    python scripts/install.py /path/to/repo                      # --target agents
    python scripts/install.py /path/to/repo --target claude --target cursor
    python scripts/install.py /path/to/repo --target all --agents-md

Always installs the runner once, at ``.prune-guard/atomic_step.py``. Per target:

    claude  -> .claude/skills/prune-guard/SKILL.md   (Claude Code)
    gemini  -> .gemini/skills/prune-guard/SKILL.md   (Gemini CLI)
    agents  -> .agents/skills/prune-guard/SKILL.md   (universal path: Codex, Copilot, ...)
    cursor  -> .cursor/rules/prune-guard.mdc         (Cursor rule, "agent requested")

``--agents-md`` adds (or refreshes) a short pointer block in the repo's
AGENTS.md, which Codex CLI, Copilot, Cursor, Windsurf and others read.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path
from typing import Dict, List, Sequence, Tuple

PROJECT_ROOT = Path(__file__).resolve().parent.parent
SKILL_SOURCE = PROJECT_ROOT / ".claude" / "skills" / "prune-guard" / "SKILL.md"
RUNNER_SOURCE = PROJECT_ROOT / "scripts" / "atomic_step.py"

RUNNER_DEST = ".prune-guard/atomic_step.py"
TARGETS: Dict[str, str] = {
    "claude": ".claude/skills/prune-guard/SKILL.md",
    "gemini": ".gemini/skills/prune-guard/SKILL.md",
    "agents": ".agents/skills/prune-guard/SKILL.md",
    "cursor": ".cursor/rules/prune-guard.mdc",
}
DEFAULT_TARGET = "agents"
BLOCK_BEGIN = "<!-- prune-guard:begin -->"
BLOCK_END = "<!-- prune-guard:end -->"


class InstallError(Exception):
    pass


def parse_frontmatter(text: str) -> Tuple[Dict[str, str], str]:
    """Split a ``---``-delimited YAML-ish header (flat ``key: value`` lines) from the body."""
    lines = text.splitlines(keepends=True)
    if not lines or lines[0].strip() != "---":
        return {}, text
    for end in range(1, len(lines)):
        if lines[end].strip() == "---":
            meta: Dict[str, str] = {}
            for line in lines[1:end]:
                key, sep, value = line.partition(":")
                if sep and key.strip():
                    meta[key.strip()] = value.strip()
            return meta, "".join(lines[end + 1:])
    return {}, text


def cursor_rule(skill_text: str) -> str:
    """Convert SKILL.md into a Cursor ``.mdc`` rule the agent pulls in on demand."""
    meta, body = parse_frontmatter(skill_text)
    return (
        "---\n"
        f"description: {meta.get('description', 'prune-guard cleanup workflow')}\n"
        "globs:\n"
        "alwaysApply: false\n"
        "---\n\n"
        "<!-- Generated from prune-guard's SKILL.md by scripts/install.py; reinstall to update. -->\n"
        + body
    )


def expand_targets(targets: Sequence[str]) -> List[str]:
    chosen: List[str] = []
    for target in targets or [DEFAULT_TARGET]:
        names = list(TARGETS) if target == "all" else [target]
        for name in names:
            if name not in TARGETS:
                raise InstallError(f"unknown target {name!r}; choose from {', '.join(TARGETS)} or all")
            if name not in chosen:
                chosen.append(name)
    return chosen


def agents_md_block(pointer: str) -> str:
    return (
        f"{BLOCK_BEGIN}\n"
        "## Dead-code cleanup (prune-guard)\n\n"
        "For any cleanup, dead-code or de-duplication task, follow the workflow in\n"
        f"`{pointer}`. Every edit must go through `python {RUNNER_DEST} step`\n"
        "(verify -> commit, or automatic rollback); never batch edits, never work on\n"
        "the default branch, never push.\n"
        f"{BLOCK_END}\n"
    )


def update_agents_md(repo: Path, pointer: str) -> Path:
    path = repo / "AGENTS.md"
    block = agents_md_block(pointer)
    text = path.read_text(encoding="utf-8") if path.exists() else ""
    if BLOCK_BEGIN in text and BLOCK_END in text:
        head, _, rest = text.partition(BLOCK_BEGIN)
        _, _, tail = rest.partition(BLOCK_END)
        text = head + block.rstrip("\n") + tail
    else:
        text = (text.rstrip("\n") + "\n\n" if text.strip() else "") + block
    path.write_text(text, encoding="utf-8", newline="\n")
    return path


def install(repo: Path, targets: Sequence[str] = (DEFAULT_TARGET,), force: bool = False,
            agents_md: bool = False) -> List[Path]:
    """Install the runner and the per-target instructions; return every managed path."""
    repo = repo.resolve()
    if not (repo / ".git").exists():
        raise InstallError(f"{repo} is not the root of a git repository")
    names = expand_targets(targets)

    skill_text = SKILL_SOURCE.read_text(encoding="utf-8")
    plan: List[Tuple[Path, str]] = [(repo / RUNNER_DEST, RUNNER_SOURCE.read_text(encoding="utf-8"))]
    for name in names:
        content = cursor_rule(skill_text) if name == "cursor" else skill_text
        plan.append((repo / TARGETS[name], content))

    for dest, content in plan:
        if dest.exists() and not force and dest.read_text(encoding="utf-8") != content:
            raise InstallError(f"{dest} already exists with different content (use --force)")
    for dest, content in plan:
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_text(content, encoding="utf-8", newline="\n")

    written = [dest for dest, _ in plan]
    if agents_md:
        skill_names = [n for n in ("agents", "claude", "gemini", "cursor") if n in names]
        written.append(update_agents_md(repo, TARGETS[skill_names[0]]))
    return written


def main(argv: Sequence[str] = ()) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("repo", type=Path, help="root of the repository to install into")
    parser.add_argument("--target", action="append", choices=[*TARGETS, "all"],
                        help=f"agent to install for; repeatable (default: {DEFAULT_TARGET})")
    parser.add_argument("--agents-md", action="store_true",
                        help="add a prune-guard pointer block to the repo's AGENTS.md")
    parser.add_argument("--force", action="store_true", help="overwrite files that differ")
    args = parser.parse_args(list(argv) or None)

    try:
        written = install(args.repo, args.target or [DEFAULT_TARGET], args.force, args.agents_md)
    except InstallError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2

    repo = args.repo.resolve()
    rel = [p.relative_to(repo).as_posix() for p in written]
    for path in rel:
        print(f"installed {path}")
    print(
        "\nNext: commit these files before the first cleanup -- a rollback runs\n"
        "`git clean -fd`, which deletes untracked, non-ignored files:\n\n"
        f"  git add {' '.join(rel)}\n"
        '  git commit -m "chore: add prune-guard"\n'
    )
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
