"""Bridge between MCP tool calls and ``scripts/atomic_step.py`` -- standard library only.

Every public function validates its input, runs the runner as a subprocess
inside the target repository and returns the runner's JSON result as a dict,
plus ``exit_code``. Invalid input never raises: it comes back as an ``ERROR``
result, so MCP clients always get structured output.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional

DEFAULT_RUNNER = Path(__file__).resolve().parent.parent / "scripts" / "atomic_step.py"
RISK_LEVELS = ("LOW", "MEDIUM", "HIGH")
DEFAULT_TIMEOUT = 900.0
PROCESS_GRACE_S = 120.0

Result = Dict[str, Any]


class ToolInputError(ValueError):
    """The MCP client sent arguments the runner must not be called with."""


def runner_path() -> Path:
    return Path(os.environ.get("PRUNE_GUARD_RUNNER") or DEFAULT_RUNNER)


# --------------------------------------------------------------------------- #
# validation
# --------------------------------------------------------------------------- #


def _require_text(name: str, value: Optional[str]) -> str:
    if value is None or not str(value).strip():
        raise ToolInputError(f"{name} must be a non-empty string")
    return str(value)


def _repo(path: Optional[str]) -> Path:
    raw = _require_text("repo", path)
    repo = Path(raw).expanduser()
    if not repo.is_absolute():
        raise ToolInputError(f"repo must be an absolute path, got {raw!r}")
    if not repo.is_dir():
        raise ToolInputError(f"repo does not exist or is not a directory: {raw!r}")
    return repo


def _timeout(value: Optional[float]) -> float:
    timeout = DEFAULT_TIMEOUT if value is None else float(value)
    if timeout <= 0:
        raise ToolInputError("timeout_s must be positive")
    return timeout


def _non_negative(name: str, value: Optional[int]) -> Optional[int]:
    if value is not None and int(value) < 0:
        raise ToolInputError(f"{name} must be >= 0")
    return None if value is None else int(value)


# --------------------------------------------------------------------------- #
# argument builders (pure, unit-tested)
# --------------------------------------------------------------------------- #


def build_init_args(verify: str, verify_cwd: str = ".", branch: Optional[str] = None,
                    timeout_s: Optional[float] = None) -> List[str]:
    args = ["init", "--verify", _require_text("verify", verify), "--cwd", verify_cwd or ".",
            "--timeout", str(_timeout(timeout_s))]
    if branch:
        if not branch.startswith("prune/"):
            raise ToolInputError("branch must start with 'prune/'")
        args += ["--branch", branch]
    return args


def build_step_args(verify: str, message: str, risk: Optional[str] = None,
                    candidate_id: Optional[str] = None, note: Optional[str] = None,
                    approved: bool = False, verify_cwd: str = ".",
                    timeout_s: Optional[float] = None, max_files: Optional[int] = None) -> List[str]:
    args = ["step", "--verify", _require_text("verify", verify),
            "--message", _require_text("message", message),
            "--cwd", verify_cwd or ".", "--timeout", str(_timeout(timeout_s))]
    if risk:
        level = risk.strip().upper()
        if level not in RISK_LEVELS:
            raise ToolInputError(f"risk must be one of {', '.join(RISK_LEVELS)}")
        args += ["--risk", level]
    if candidate_id:
        args += ["--id", candidate_id]
    if note:
        args += ["--note", note]
    if approved:
        args.append("--approved")
    limit = _non_negative("max_files", max_files)
    if limit is not None:
        args += ["--max-files", str(limit)]
    return args


def build_report_args(files_scanned: Optional[int] = None, candidates: Optional[int] = None,
                      commit: bool = False,
                      security_warnings: Optional[List[str]] = None) -> List[str]:
    args = ["report"]
    scanned = _non_negative("files_scanned", files_scanned)
    planned = _non_negative("candidates", candidates)
    if scanned is not None:
        args += ["--files-scanned", str(scanned)]
    if planned is not None:
        args += ["--candidates", str(planned)]
    for warning in security_warnings or []:
        if not isinstance(warning, str) or "|" not in warning:
            raise ToolInputError("security_warnings items must look like "
                                 "'LOCATION | PATTERN [| NOTE]'")
        args += ["--security", warning]
    if commit:
        args.append("--commit")
    return args


# --------------------------------------------------------------------------- #
# execution
# --------------------------------------------------------------------------- #


def _error(reason: str) -> Result:
    return {"status": "ERROR", "reason": reason, "exit_code": 2}


def run_runner(repo: Path, args: List[str], timeout_s: float = DEFAULT_TIMEOUT) -> Result:
    runner = runner_path()
    if not runner.is_file():
        return _error(f"runner not found at {runner} (set PRUNE_GUARD_RUNNER)")
    try:
        proc = subprocess.run(
            [sys.executable, str(runner), *args, "--format", "json"],
            cwd=str(repo),
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            timeout=timeout_s + PROCESS_GRACE_S,
        )
    except subprocess.TimeoutExpired:
        return _error("runner did not finish in time")
    stdout = proc.stdout.decode("utf-8", errors="replace")
    try:
        result: Result = json.loads(stdout)
    except json.JSONDecodeError:
        stderr = proc.stderr.decode("utf-8", errors="replace").strip()
        return _error(f"runner returned no JSON (exit {proc.returncode}): {stderr or stdout.strip()}")
    result["exit_code"] = proc.returncode
    return result


def prune_init(repo: str, verify: str, verify_cwd: str = ".", branch: Optional[str] = None,
               timeout_s: Optional[float] = None) -> Result:
    try:
        path = _repo(repo)
        args = build_init_args(verify, verify_cwd, branch, timeout_s)
    except ToolInputError as exc:
        return _error(str(exc))
    return run_runner(path, args, _timeout(timeout_s))


def prune_step(repo: str, verify: str, message: str, risk: Optional[str] = None,
               candidate_id: Optional[str] = None, note: Optional[str] = None,
               approved: bool = False, verify_cwd: str = ".",
               timeout_s: Optional[float] = None, max_files: Optional[int] = None) -> Result:
    try:
        path = _repo(repo)
        args = build_step_args(verify, message, risk, candidate_id, note, approved,
                               verify_cwd, timeout_s, max_files)
    except ToolInputError as exc:
        return _error(str(exc))
    return run_runner(path, args, _timeout(timeout_s))


def prune_report(repo: str, files_scanned: Optional[int] = None, candidates: Optional[int] = None,
                 commit: bool = False, security_warnings: Optional[List[str]] = None) -> Result:
    try:
        path = _repo(repo)
        args = build_report_args(files_scanned, candidates, commit, security_warnings)
    except ToolInputError as exc:
        return _error(str(exc))
    return run_runner(path, args)


def workflow_text() -> str:
    """The SKILL.md workflow without its frontmatter, for the MCP prompt."""
    skill = Path(__file__).resolve().parent.parent / ".claude" / "skills" / "prune-guard" / "SKILL.md"
    text = skill.read_text(encoding="utf-8")
    if text.startswith("---"):
        end = text.find("\n---", 3)
        if end != -1:
            text = text[end + 4:]
    return text.lstrip()
