#!/usr/bin/env python3
"""Install the prune-guard skill and runner into another git repository.

    python scripts/install.py /path/to/your/repo

Copies:
    .claude/skills/prune-guard/SKILL.md
    .claude/skills/prune-guard/scripts/atomic_step.py
"""

from __future__ import annotations

import argparse
import shutil
import sys
from pathlib import Path
from typing import List

PROJECT_ROOT = Path(__file__).resolve().parent.parent
SKILL_SOURCE = PROJECT_ROOT / ".claude" / "skills" / "prune-guard" / "SKILL.md"
RUNNER_SOURCE = PROJECT_ROOT / "scripts" / "atomic_step.py"


def install(target: Path, force: bool = False) -> List[Path]:
    """Copy the skill and the runner into *target*; return the written paths."""
    if not (target / ".git").exists():
        raise SystemExit(f"error: {target} is not the root of a git repository")
    skill_dir = target / ".claude" / "skills" / "prune-guard"
    plan = [
        (SKILL_SOURCE, skill_dir / "SKILL.md"),
        (RUNNER_SOURCE, skill_dir / "scripts" / "atomic_step.py"),
    ]
    for _, dest in plan:
        if dest.exists() and not force:
            raise SystemExit(f"error: {dest} already exists (use --force to overwrite)")
    for src, dest in plan:
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(src, dest)
    return [dest for _, dest in plan]


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("target", type=Path, help="root of the repository to install into")
    parser.add_argument("--force", action="store_true", help="overwrite an existing install")
    args = parser.parse_args()

    written = install(args.target.resolve(), args.force)
    for path in written:
        print(f"installed {path}")
    print(
        "\nNext: commit these files (or list .claude/skills/prune-guard/ in .git/info/exclude)\n"
        "before running the skill -- a rollback runs `git clean -fd`, which deletes\n"
        "untracked, non-ignored files. Then open Claude Code in the repo and run /prune-guard."
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
