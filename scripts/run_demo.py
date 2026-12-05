#!/usr/bin/env python3
"""Run a scripted prune-guard session against a sandbox copy of examples/messy_demo.

    python scripts/run_demo.py                 # full scripted run, prints PRUNE_REPORT.md
    python scripts/run_demo.py --setup-only    # only build the sandbox, for /prune-guard in Claude Code

The sandbox is a fresh git repository in a temporary directory (or --dir), so
this repository is never modified. The scripted edits stand in for what the
agent would do; the seventh one deliberately removes a function that is only
reached through ``getattr`` -- verification fails and the runner rolls it back.
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
import tempfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import List, Tuple

sys.path.insert(0, str(Path(__file__).resolve().parent))
from install import install  # noqa: E402

PROJECT_ROOT = Path(__file__).resolve().parent.parent
DEMO_SOURCE = PROJECT_ROOT / "examples" / "messy_demo"
GIT = os.environ.get("PRUNE_GUARD_GIT", "git")
RUNNER = Path(".prune-guard") / "atomic_step.py"

Edit = Tuple[str, str, str]  # (file, old text, new text); old == "<delete>" removes the file


@dataclass
class Step:
    id: str
    risk: str
    message: str
    edits: List[Edit] = field(default_factory=list)


STEPS = [
    Step("C1", "LOW", "prune: drop unused imports in utils.py", [
        ("inventory/utils.py",
         "import json\nimport os\nimport re\nimport sys\nfrom collections import OrderedDict\n",
         "import re\n"),
    ]),
    Step("C2", "LOW", "prune: remove unused legacy_parse_csv() and _debug_dump()", [
        ("inventory/utils.py",
         '\n\ndef legacy_parse_csv(raw):\n'
         '    # Old importer from v0.1, superseded by inventory.exporters.\n'
         '    rows = []\n'
         '    for line in raw.splitlines():\n'
         '        if not line.strip():\n'
         '            continue\n'
         '        rows.append([cell.strip() for cell in line.split(",")])\n'
         '    return rows\n'
         '\n\ndef _debug_dump(obj):\n'
         '    print(repr(obj))\n',
         ""),
    ]),
    Step("C3", "MEDIUM", "prune: replace duplicated helpers.py with utils equivalents", [
        ("inventory/service.py",
         "from inventory import helpers\nfrom inventory.models import Item\n",
         "from inventory.models import Item\nfrom inventory.utils import format_price, slugify\n"),
        ("inventory/service.py", "helpers.format_money(", "format_price("),
        ("inventory/service.py", "helpers.make_slug(", "slugify("),
        ("inventory/helpers.py", "<delete>", ""),
    ]),
    Step("C4", "LOW", "prune: remove dead DEBUG flag and branch", [
        ("inventory/service.py", "DEBUG = False\n\n\n", "\n"),
        ("inventory/service.py",
         '        if DEBUG:\n            print(f"[debug] added {item.sku}")\n', ""),
    ]),
    Step("C5", "MEDIUM", "prune: inline private wrapper chain _all_items() -> _get_items_internal()", [
        ("inventory/service.py",
         "    def _all_items(self):\n        return self._get_items_internal()\n\n"
         "    def _get_items_internal(self):\n        return list(self._items.values())\n\n",
         ""),
        ("inventory/service.py", "self._all_items()", "self._items.values()"),
    ]),
    Step("C6", "LOW", "prune: drop comments that merely restate the code", [
        ("inventory/service.py", "        # Create an empty dict to store the items.\n", ""),
        ("inventory/service.py", "        # Add the item to the dict.\n", ""),
        ("inventory/service.py", "        # Return the items sorted by SKU.\n", ""),
        ("inventory/service.py", "        # Loop over the items and add up the subtotals.\n", ""),
    ]),
    Step("C7", "MEDIUM", "prune: remove apparently unused _export_csv()", [
        ("inventory/exporters.py",
         'def _export_csv(items) -> str:\n'
         '    lines = ["sku,name,price,quantity"]\n'
         '    for item in items:\n'
         '        lines.append(f"{item.sku},{item.name},{format_price(item.price_cents)},{item.quantity}")\n'
         '    return "\\n".join(lines)\n\n\n',
         ""),
    ]),
]


def git(cwd: Path, *args: str) -> None:
    subprocess.run([GIT, *args], cwd=str(cwd), check=True, stdout=subprocess.DEVNULL)


def verify_command() -> str:
    for name in ("python", "python3"):
        if shutil.which(name):
            probe = subprocess.run([name, "-c", "import sys; print(sys.version_info[0])"],
                                   stdout=subprocess.PIPE, text=True)
            if probe.stdout.strip() == "3":
                return f"{name} -m unittest discover -s tests"
    return f'"{sys.executable}" -m unittest discover -s tests'


def build_sandbox(target: Path) -> Path:
    if target.exists() and any(target.iterdir()):
        raise SystemExit(f"error: {target} exists and is not empty")
    shutil.copytree(DEMO_SOURCE, target, dirs_exist_ok=True,
                    ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
    (target / ".gitignore").write_text("__pycache__/\n*.pyc\n", encoding="utf-8")
    git(target, "init", "--quiet")
    git(target, "symbolic-ref", "HEAD", "refs/heads/main")
    git(target, "config", "user.name", "prune-guard demo")
    git(target, "config", "user.email", "demo@prune-guard.invalid")
    git(target, "config", "commit.gpgsign", "false")
    git(target, "config", "core.autocrlf", "false")
    install(target, ["all"], agents_md=True)
    git(target, "add", "-A")
    git(target, "commit", "--quiet", "-m", "messy demo: initial state")
    return target


def apply(sandbox: Path, step: Step) -> None:
    for rel, old, new in step.edits:
        path = sandbox / rel
        if old == "<delete>":
            path.unlink()
            continue
        text = path.read_text(encoding="utf-8")
        if old not in text:
            raise SystemExit(f"demo script out of date: {rel!r} has no {old[:40]!r}")
        path.write_text(text.replace(old, new), encoding="utf-8", newline="\n")


def runner(sandbox: Path, *args: str) -> dict:
    proc = subprocess.run([sys.executable, str(RUNNER), *args], cwd=str(sandbox),
                          stdout=subprocess.PIPE, text=True, encoding="utf-8")
    return json.loads(proc.stdout)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--dir", type=Path, help="sandbox directory (default: a new temp dir)")
    parser.add_argument("--setup-only", action="store_true",
                        help="only create the sandbox repository, then stop")
    args = parser.parse_args()
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")

    sandbox = build_sandbox((args.dir or Path(tempfile.mkdtemp(prefix="prune-guard-demo-"))).resolve())
    verify = verify_command()
    print(f"sandbox: {sandbox}")

    if args.setup_only:
        print(f"\nThe sandbox is a git repo with prune-guard installed for every agent\n"
              f"(Claude Code, Gemini CLI, Cursor, and AGENTS.md for Codex/Copilot/Windsurf).\n"
              f"  cd \"{sandbox}\"\n"
              f"  claude    # or: gemini / codex / open the folder in Cursor\n"
              f"  > prune dead code in this repo   (verification: {verify})")
        return 0

    ready = runner(sandbox, "init", "--verify", verify)
    if ready["status"] != "READY":
        print(json.dumps(ready, indent=2))
        return 1
    print(f"branch:  {ready['branch']}  (baseline green in {ready['baseline']['duration_s']}s)\n")

    for step in STEPS:
        apply(sandbox, step)
        result = runner(sandbox, "step", "--verify", verify, "--message", step.message,
                        "--risk", step.risk, "--id", step.id)
        mark = {"COMMITTED": "+", "REVERTED": "x"}.get(result["status"], "!")
        detail = (result.get("commit") or "")[:7] if result["status"] == "COMMITTED" else result.get("reason", "")
        print(f"  [{mark}] {step.id} {result['status']:<9} {step.message}")
        if detail:
            print(f"          {detail}")

    py_files = sum(1 for p in DEMO_SOURCE.rglob("*.py") if "__pycache__" not in p.parts)
    report = runner(sandbox, "report", "--files-scanned", str(py_files), "--candidates", str(len(STEPS)))
    print("\n" + "=" * 72 + "\n")
    print(Path(report["path"]).read_text(encoding="utf-8"))
    print(f"Sandbox kept at {sandbox} -- inspect it with `git log --oneline`.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
