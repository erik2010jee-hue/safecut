#!/usr/bin/env python3
"""safecut MCP server (stdio transport).

    pip install -r mcp/requirements.txt
    python mcp/server.py

Exposes the runner as three tools -- ``prune_init``, ``prune_step``,
``prune_report`` -- plus a ``safecut_workflow`` prompt with the full
protocol. The agent still edits files with its own tools; these tools only
verify, commit, roll back and report. All logic lives in ``prune_tools.py``
(standard library only); this file is the thin MCP layer.
"""

import sys
from pathlib import Path
from typing import Any, Dict, List, Optional

sys.path.insert(0, str(Path(__file__).resolve().parent))
import prune_tools  # noqa: E402

INSTRUCTIONS = (
    "safecut removes dead code one verified commit at a time. Protocol: "
    "1) prune_init with the repo path and a verification command (tests/lint/build); "
    "2) audit read-only and get the user's approval for a plan with LOW/MEDIUM/HIGH risk; "
    "3) for each approved candidate: edit ONLY that candidate, then call prune_step -- "
    "COMMITTED means continue, REVERTED means the change was rolled back: record it and "
    "move on, never fix forward; 4) prune_report. Never batch edits, never push."
)


def create_server() -> Any:
    try:
        from mcp.server.fastmcp import FastMCP
    except ImportError as exc:  # pragma: no cover - exercised only without the dependency
        raise SystemExit(
            "safecut MCP server needs the `mcp` package: pip install -r mcp/requirements.txt"
        ) from exc

    server = FastMCP("safecut", instructions=INSTRUCTIONS)

    @server.tool()
    def prune_init(repo: str, verify: str, verify_cwd: str = ".", branch: Optional[str] = None,
                   timeout_s: float = prune_tools.DEFAULT_TIMEOUT) -> Dict[str, Any]:
        """Start a cleanup session in `repo` (absolute path).

        Requires a clean working tree and a passing `verify` command (run in
        `verify_cwd`, relative to the repo). Creates and checks out
        prune/cleanup-<YYYY-MM-DD>. Returns status READY or ERROR.
        """
        return prune_tools.prune_init(repo, verify, verify_cwd, branch, timeout_s)

    @server.tool()
    def prune_step(repo: str, verify: str, message: str, risk: Optional[str] = None,
                   candidate_id: Optional[str] = None, note: Optional[str] = None,
                   approved: bool = False, verify_cwd: str = ".",
                   timeout_s: float = prune_tools.DEFAULT_TIMEOUT,
                   max_files: Optional[int] = None) -> Dict[str, Any]:
        """Verify the single pending edit in `repo`; commit it or roll it back.

        Call after editing exactly ONE plan candidate. `risk` is LOW, MEDIUM or
        HIGH; HIGH needs `approved=true`, which you may set only after the user
        explicitly approved that item. Status: COMMITTED, REVERTED (rolled
        back -- read `reason`, move on), REJECTED (rolled back by a guard: too
        many files, unapproved HIGH, fewer tests ran than before, or a removed
        name is still used in code -- read `reason`),
        BLOCKED_SECRET (rolled back: the change adds something that looks like
        a secret -- tell the user, do not retry), NO_CHANGES or ERROR (nothing
        touched).
        """
        return prune_tools.prune_step(repo, verify, message, risk, candidate_id, note, approved,
                                      verify_cwd, timeout_s, max_files)

    @server.tool()
    def prune_report(repo: str, files_scanned: Optional[int] = None,
                     candidates: Optional[int] = None, commit: bool = False,
                     security_warnings: Optional[List[str]] = None) -> Dict[str, Any]:
        """Render PRUNE_REPORT.md for the current prune/ branch of `repo`.

        Pass the number of files audited and plan candidates; `commit=true`
        also commits the report on the prune branch. `security_warnings` lists
        risky patterns found in the audit and left untouched, each as
        "path:line | pattern | note" (eval/exec, shell=True, verify=False,
        pickle.loads, yaml.load without SafeLoader, SQL concatenation,
        hardcoded credentials); they are reported as HIGH for manual review.
        """
        return prune_tools.prune_report(repo, files_scanned, candidates, commit, security_warnings)

    @server.prompt()
    def safecut_workflow() -> str:
        """The full safecut cleanup workflow (audit, plan, atomic loop, report)."""
        return prune_tools.workflow_text()

    return server


def main() -> None:
    create_server().run()


if __name__ == "__main__":
    main()
