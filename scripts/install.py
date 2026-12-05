#!/usr/bin/env python3
"""Install prune-guard into any git repository, for one or more AI agents.

    python scripts/install.py /path/to/repo                    # --target agents
    python scripts/install.py /path/to/repo --target all
    python scripts/install.py /path/to/repo --target claude --target cursor

The runner is always installed once, at ``.prune-guard/atomic_step.py``.
Per target:

    agents  -> .agents/skills/prune-guard/SKILL.md  + block in AGENTS.md  (Codex, Copilot, Windsurf, ...)
    claude  -> .claude/skills/prune-guard/SKILL.md  + block in CLAUDE.md  (Claude Code, /prune-guard)
    gemini  -> .gemini/skills/prune-guard/SKILL.md  + block in AGENTS.md  (Gemini CLI)
    cursor  -> .cursor/rules/prune-guard.mdc                              (Cursor, agent-requested rule)
    all     -> everything above

Existing AGENTS.md / CLAUDE.md files are never overwritten: a delimited
prune-guard block is appended at the end, and refreshed in place on later runs
(never duplicated). The file's own line endings are kept. Nothing is written
unless every planned change is valid.

Standard library only.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path
from typing import Dict, List, Optional, Sequence, Tuple

PROJECT_ROOT = Path(__file__).resolve().parent.parent
SKILL_SOURCE = PROJECT_ROOT / ".claude" / "skills" / "prune-guard" / "SKILL.md"
RUNNER_SOURCE = PROJECT_ROOT / "scripts" / "atomic_step.py"

RUNNER_DEST = ".prune-guard/atomic_step.py"
TARGETS: Dict[str, str] = {
    "agents": ".agents/skills/prune-guard/SKILL.md",
    "claude": ".claude/skills/prune-guard/SKILL.md",
    "gemini": ".gemini/skills/prune-guard/SKILL.md",
    "cursor": ".cursor/rules/prune-guard.mdc",
}
CONTEXT_FILE: Dict[str, Optional[str]] = {
    "agents": "AGENTS.md",
    "claude": "CLAUDE.md",
    "gemini": "AGENTS.md",
    "cursor": None,
}
DEFAULT_TARGET = "agents"
BLOCK_BEGIN = "<!-- prune-guard:begin -->"
BLOCK_END = "<!-- prune-guard:end -->"


class InstallError(Exception):
    pass


# --------------------------------------------------------------------------- #
# content
# --------------------------------------------------------------------------- #


def parse_frontmatter(text: str) -> Tuple[Dict[str, str], str]:
    """Split a ``---``-delimited header (flat ``key: value`` lines) from the body."""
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


def context_block(skill_path: str, claude: bool = False) -> str:
    """The prune-guard section appended to AGENTS.md / CLAUDE.md (``\\n`` line endings)."""
    runner = f"python {RUNNER_DEST}"
    lines = [
        BLOCK_BEGIN,
        "## Dead-code cleanup (prune-guard)",
        "",
        f"For any cleanup, dead-code or de-duplication task, follow `{skill_path}`."
        + (" In Claude Code, run `/prune-guard`." if claude else ""),
        "",
        f'1. `{runner} init --verify "<test command>"` -- needs a clean tree and a green',
        "   baseline; creates the `prune/cleanup-<YYYY-MM-DD>` branch.",
        "2. Read-only audit, then a plan with LOW / MEDIUM / HIGH risk. Wait for the user's approval.",
        "3. One candidate at a time: edit it, then",
        f'   `{runner} step --verify "<test command>" -m "prune: ..." --risk <LEVEL> --id <C#>`.',
        "   `COMMITTED` -> next; `REVERTED` -> it was rolled back, record it and move on;",
        "   `BLOCKED_SECRET` -> rolled back because the change adds a likely secret: tell the user.",
        f"4. `{runner} report --files-scanned <N> --candidates <M> --commit` writes `PRUNE_REPORT.md`;",
        "   add `--security \"path:line | pattern | note\"` for each risky pattern found (manual review, HIGH).",
        "",
        "Never batch edits, never edit tests to make a step pass, never push or merge.",
        "Never auto-fix security smells (eval/exec, shell=True, verify=False, pickle/yaml loads,",
        "SQL string building, hardcoded credentials): only report them.",
        BLOCK_END,
    ]
    return "\n".join(lines) + "\n"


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


def context_plan(names: Sequence[str]) -> Dict[str, str]:
    """Map each context file to the block it should contain for the chosen targets."""
    plan: Dict[str, str] = {}
    for name in ("agents", "gemini"):  # the universal skill wins the AGENTS.md pointer
        if name in names and "AGENTS.md" not in plan:
            plan["AGENTS.md"] = context_block(TARGETS[name])
    if "claude" in names:
        plan["CLAUDE.md"] = context_block(TARGETS["claude"], claude=True)
    return plan


# --------------------------------------------------------------------------- #
# file operations
# --------------------------------------------------------------------------- #


def _read_exact(path: Path) -> str:
    """Read text without newline translation, so CRLF files stay CRLF."""
    with path.open("r", encoding="utf-8", newline="") as fh:
        return fh.read()


def _write_exact(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="") as fh:
        fh.write(text)


def merge_block(existing: str, block: str) -> str:
    """Return *existing* with *block* appended, or with its previous copy replaced."""
    nl = "\r\n" if "\r\n" in existing else "\n"
    block = block.replace("\n", nl)
    begins, ends = existing.count(BLOCK_BEGIN), existing.count(BLOCK_END)
    if begins == 0 and ends == 0:
        if not existing:
            return block
        separator = nl if existing.endswith(nl) else nl + nl
        return existing + separator + block
    start = existing.find(BLOCK_BEGIN)
    end = existing.find(BLOCK_END)
    if begins != 1 or ends != 1 or end < start:
        raise InstallError("found a damaged prune-guard block (markers missing or repeated)")
    end += len(BLOCK_END)
    return existing[:start] + block[: -len(nl)] + existing[end:]


def install(repo: Path, targets: Sequence[str] = (DEFAULT_TARGET,), force: bool = False,
            context: bool = True) -> List[Path]:
    """Install the runner, per-target instructions and context blocks; return the managed paths."""
    repo = repo.resolve()
    if not (repo / ".git").exists():
        raise InstallError(f"{repo} is not the root of a git repository")
    names = expand_targets(targets)

    skill_text = SKILL_SOURCE.read_text(encoding="utf-8")
    files: List[Tuple[Path, str]] = [(repo / RUNNER_DEST, RUNNER_SOURCE.read_text(encoding="utf-8"))]
    for name in names:
        files.append((repo / TARGETS[name], cursor_rule(skill_text) if name == "cursor" else skill_text))

    # Plan every change first; write nothing if anything is wrong.
    writes: List[Tuple[Path, str]] = []
    for dest, content in files:
        if dest.exists():
            current = dest.read_text(encoding="utf-8")
            if current == content:
                continue
            if not force:
                raise InstallError(f"{dest} already exists with different content (use --force)")
        writes.append((dest, content))

    managed = [dest for dest, _ in files]
    if context:
        for filename, block in context_plan(names).items():
            path = repo / filename
            current = _read_exact(path) if path.exists() else ""
            try:
                merged = merge_block(current, block)
            except InstallError as exc:
                raise InstallError(f"{path}: {exc}") from None
            if merged != current:
                writes.append((path, merged))
            managed.append(path)

    for path, content in writes:
        _write_exact(path, content)
    return managed


# --------------------------------------------------------------------------- #
# CLI
# --------------------------------------------------------------------------- #


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = argparse.ArgumentParser(
        description="Install prune-guard into a git repository for one or more AI agents.",
        epilog="targets: agents (default), claude, gemini, cursor, all",
    )
    parser.add_argument("repo", type=Path, help="root of the repository to install into")
    parser.add_argument("--target", action="append", choices=[*TARGETS, "all"],
                        help=f"agent to install for; repeatable (default: {DEFAULT_TARGET})")
    parser.add_argument("--no-context", action="store_true",
                        help="do not add the prune-guard block to AGENTS.md / CLAUDE.md")
    parser.add_argument("--force", action="store_true",
                        help="overwrite installed skill/rule/runner files that were edited locally")
    args = parser.parse_args(argv)

    targets = args.target or [DEFAULT_TARGET]
    try:
        managed = install(args.repo, targets, args.force, context=not args.no_context)
    except InstallError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2

    repo = args.repo.resolve()
    rel = [p.relative_to(repo).as_posix() for p in managed]
    for path in rel:
        print(f"  {path}")
    names = expand_targets(targets)
    hints = []
    if "claude" in names:
        hints.append("Claude Code:  run /prune-guard")
    if "gemini" in names:
        hints.append("Gemini CLI:   ask \"prune dead code\" (if it does not load AGENTS.md, add it to\n"
                     "              context.fileName in .gemini/settings.json)")
    if "cursor" in names:
        hints.append("Cursor:       ask the agent \"prune dead code with prune-guard\"")
    if "agents" in names:
        hints.append("Codex / Copilot / Windsurf: ask \"prune dead code\" -- they read AGENTS.md")
    print(
        "\nprune-guard installed. Commit it before the first cleanup -- a rollback runs\n"
        "`git clean -fd`, which deletes untracked, non-ignored files:\n\n"
        f"  git add {' '.join(rel)}\n"
        '  git commit -m "chore: add prune-guard"\n\n' + "\n".join(hints)
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
