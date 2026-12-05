#!/usr/bin/env python3
"""prune-guard: apply one verified, atomic cleanup step -- or roll it back.

Subcommands
-----------
  init    Check that the working tree is clean and the verification command
          passes (baseline), then create ``prune/cleanup-<YYYY-MM-DD>``.
  step    Verify the current uncommitted change. If verification passes, commit
          it; otherwise roll the working tree back to HEAD.  (default command)
  report  Render PRUNE_REPORT.md from the session journal.

Exit codes
----------
  0  COMMITTED / READY / REPORTED
  1  REVERTED     verification (or the commit hook) failed, change rolled back
  2  ERROR        a precondition failed; nothing in the repository was touched
  3  NO_CHANGES   there was nothing to verify
  4  REJECTED     a guard refused the change (too many files, unapproved HIGH
                  risk); the change was rolled back
  5  BLOCKED_SECRET  the staged diff adds something that looks like a secret
                  (private key, API token, .env file); nothing was committed
                  and the change was rolled back

Every ``step`` that gets past its preconditions ends with a clean working tree.
The session journal lives in ``.git/prune-guard/<branch>/`` so it is never
committed and never removed by ``git clean``. The runner only works inside a
git work tree and never writes outside the repository root.

Only the Python 3.8+ standard library is used.
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import re
import signal
import subprocess
import sys
import time
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

__version__ = "0.1.0"

GIT = os.environ.get("PRUNE_GUARD_GIT", "git")
BRANCH_PREFIX = "prune/"
DEFAULT_REPORT = "PRUNE_REPORT.md"
DEFAULT_TIMEOUT = 900
DEFAULT_MAX_FILES = 10
DEFAULT_TAIL_LINES = 40
RISK_LEVELS = ("LOW", "MEDIUM", "HIGH")

EXIT = {
    "COMMITTED": 0,
    "READY": 0,
    "REPORTED": 0,
    "REVERTED": 1,
    "ERROR": 2,
    "NO_CHANGES": 3,
    "REJECTED": 4,
    "BLOCKED_SECRET": 5,
}

Change = Tuple[str, str]  # (porcelain XY status, repo-relative path)

# Conservative, high-signal patterns: a false negative is possible, a noisy
# false positive would block legitimate cleanups.
SECRET_PATTERNS: Tuple[Tuple[str, "re.Pattern[str]"], ...] = (
    ("private key", re.compile(r"-----BEGIN (?:[A-Z0-9]+ )*PRIVATE KEY(?: BLOCK)?-----")),
    ("AWS access key ID", re.compile(r"\b(?:AKIA|ASIA)[0-9A-Z]{16}\b")),
    ("AWS secret access key",
     re.compile(r"(?i)aws_secret_access_key\s*[:=]\s*['\"]?[A-Za-z0-9/+=]{40}(?![A-Za-z0-9/+=])")),
    ("GitHub token", re.compile(r"\b(?:gh[pousr]_[A-Za-z0-9]{36,}|github_pat_[A-Za-z0-9_]{22,})")),
    ("Anthropic API key", re.compile(r"\bsk-ant-[A-Za-z0-9_\-]{20,}")),
    ("OpenAI API key",
     re.compile(r"\bsk-(?!ant-)(?:proj-|svcacct-|admin-)?(?=[A-Za-z0-9_\-]*\d)[A-Za-z0-9_\-]{20,}")),
    ("Slack token", re.compile(r"\bxox[abposr]-[A-Za-z0-9-]{10,}")),
    ("Google API key", re.compile(r"\bAIza[0-9A-Za-z_\-]{35}")),
    ("Stripe live key", re.compile(r"\b[rs]k_live_[0-9A-Za-z]{20,}")),
)
_ENV_FILE = re.compile(r"(?:^|/)\.env(?:\.[^/]+)?$")
_ENV_TEMPLATE = re.compile(r"\.(?:example|sample|template|dist|defaults?)$")
_HUNK = re.compile(r"^@@ -\S+ \+(\d+)")


class GuardError(Exception):
    """A precondition failed. Raised before anything in the repository is modified."""


# --------------------------------------------------------------------------- #
# small helpers
# --------------------------------------------------------------------------- #


def _now() -> str:
    return dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")


def _decode(data: Optional[bytes]) -> str:
    return (data or b"").decode("utf-8", errors="replace")


def _tail(text: str, lines: int) -> str:
    return "\n".join(text.rstrip().splitlines()[-lines:]) if lines > 0 else ""


_EXCEPTION_LINE = re.compile(r"^[\w.]*(Error|Exception|Exit)\b.*")
_FAILURE_HINT = re.compile(r"(error|fail|exception|traceback|panic)", re.IGNORECASE)


def failure_headline(output: str) -> str:
    """Pick the single most informative line out of a failing command's output."""
    lines = [line.strip() for line in output.splitlines() if line.strip()]
    for line in reversed(lines):
        if _EXCEPTION_LINE.match(line):
            return line[:240]
    for line in reversed(lines):
        if _FAILURE_HINT.search(line):
            return line[:240]
    return lines[-1][:240] if lines else ""


# --------------------------------------------------------------------------- #
# git
# --------------------------------------------------------------------------- #


class Git:
    """Thin wrapper around the git CLI. Every command runs from the repository root."""

    def __init__(self, start: Path) -> None:
        code, out, err = self._exec(["rev-parse", "--is-inside-work-tree"], start)
        if code != 0 or out.strip() != "true":
            raise GuardError(f"not inside a git work tree: {err.strip() or start}")
        code, out, err = self._exec(["rev-parse", "--show-toplevel"], start)
        if code != 0 or not out.strip():
            raise GuardError(f"cannot determine the repository root: {err.strip() or start}")
        self.root = Path(out.strip()).resolve()
        git_dir = Path(self.run("rev-parse", "--absolute-git-dir").strip())
        self.state_root = git_dir / "prune-guard"

    # -- plumbing ----------------------------------------------------------- #

    @staticmethod
    def _exec(args: Sequence[str], cwd: Path) -> Tuple[int, str, str]:
        cmd = [GIT, "-c", "core.quotepath=off", *args]
        try:
            proc = subprocess.run(
                cmd,
                cwd=str(cwd),
                stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
            )
        except FileNotFoundError:
            raise GuardError(
                f"git executable not found ({GIT!r}); install git or set PRUNE_GUARD_GIT"
            ) from None
        return proc.returncode, _decode(proc.stdout), _decode(proc.stderr)

    def run(self, *args: str) -> str:
        code, out, err = self._exec(args, self.root)
        if code != 0:
            detail = (err.strip() or out.strip()).splitlines()
            raise GuardError(f"`git {' '.join(args)}` failed: {' / '.join(detail[-3:])}")
        return out

    def ok(self, *args: str) -> bool:
        return self._exec(args, self.root)[0] == 0

    # -- queries ------------------------------------------------------------ #

    def head(self) -> Optional[str]:
        code, out, _ = self._exec(["rev-parse", "--verify", "--quiet", "HEAD"], self.root)
        return out.strip() if code == 0 else None

    def current_branch(self) -> Optional[str]:
        code, out, _ = self._exec(["symbolic-ref", "--quiet", "--short", "HEAD"], self.root)
        return out.strip() if code == 0 else None

    def branch_exists(self, name: str) -> bool:
        return self.ok("rev-parse", "--verify", "--quiet", f"refs/heads/{name}")

    def has_identity(self) -> bool:
        return self.ok("var", "GIT_AUTHOR_IDENT") and self.ok("var", "GIT_COMMITTER_IDENT")

    @staticmethod
    def pathspec(excludes: Sequence[str]) -> List[str]:
        return ["--", ".", *(f":(exclude,literal){path}" for path in excludes)]

    def changes(self, excludes: Sequence[str]) -> List[Change]:
        """Uncommitted changes (tracked and untracked, not ignored), minus *excludes*."""
        raw = self.run(
            "status", "--porcelain=v1", "-z", "--untracked-files=all", *self.pathspec(excludes)
        )
        tokens = raw.split("\0")
        result: List[Change] = []
        i = 0
        while i < len(tokens):
            token = tokens[i]
            i += 1
            if len(token) < 4:
                continue
            xy, path = token[:2], token[3:]
            if "R" in xy or "C" in xy:
                i += 1  # skip the rename/copy source path
            result.append((xy, path))
        return result

    def numstat(self, *diff_args: str, excludes: Sequence[str] = ()) -> List[Dict[str, Any]]:
        out = self.run("diff", "--numstat", "--no-renames", *diff_args, *self.pathspec(excludes))
        rows = []
        for line in out.splitlines():
            parts = line.split("\t", 2)
            if len(parts) != 3:
                continue
            added, deleted, path = parts
            rows.append(
                {
                    "path": path,
                    "added": int(added) if added.isdigit() else 0,
                    "deleted": int(deleted) if deleted.isdigit() else 0,
                    "binary": added == "-",
                }
            )
        return rows

    def staged_diff(self, excludes: Sequence[str]) -> str:
        """The staged patch with fixed ``a/``/``b/`` prefixes and no context lines."""
        return self.run("diff", "--cached", "--no-color", "--no-ext-diff", "--no-renames", "-U0",
                        "--src-prefix=a/", "--dst-prefix=b/", *self.pathspec(excludes))

    def staged_paths(self, excludes: Sequence[str]) -> List[str]:
        out = self.run("diff", "--cached", "--name-only", "--no-renames", "--diff-filter=ACM", "-z",
                       *self.pathspec(excludes))
        return [p for p in out.split("\0") if p]

    # -- mutations ---------------------------------------------------------- #

    def stage_all(self, excludes: Sequence[str]) -> None:
        self.run("add", "-A", *self.pathspec(excludes))

    def commit(self, message: str) -> str:
        self.run("commit", "--quiet", "-m", message)
        return self.head() or ""

    def rollback(self, excludes: Sequence[str], preserve: Sequence[Path]) -> None:
        """``git reset --hard HEAD && git clean -fd`` while keeping *preserve* files intact."""
        saved = {path: path.read_bytes() for path in preserve if path.is_file()}
        try:
            self.run("reset", "--hard", "--quiet", "HEAD")
            clean_args = ["clean", "-fd", "--quiet"]
            for rel in excludes:
                clean_args += ["-e", "/" + rel]
            self.run(*clean_args)
        finally:
            for path, data in saved.items():
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes(data)


# --------------------------------------------------------------------------- #
# secret scanning
# --------------------------------------------------------------------------- #


def mask_secret(value: str) -> str:
    """Enough to recognise the finding, never enough to use it."""
    return f"{value[:4]}... ({len(value)} chars)"


def _diff_path(header: str) -> Optional[str]:
    path = header[4:].strip()
    if path.startswith('"') and path.endswith('"'):
        path = path[1:-1]
    return path[2:] if path.startswith("b/") else None  # None for /dev/null


def find_secrets(diff: str, paths: Sequence[str] = ()) -> List[Dict[str, Any]]:
    """Secrets in the *added* lines of a unified diff, plus ``.env`` files among *paths*.

    Removed lines are ignored: deleting a leaked secret is exactly what should happen.
    """
    findings: List[Dict[str, Any]] = []
    for path in paths:
        if _ENV_FILE.search(path) and not _ENV_TEMPLATE.search(path):
            findings.append({"path": path, "line": None, "kind": ".env file", "preview": None})

    current: Optional[str] = None
    in_header = False
    line_no = 0
    for raw in diff.splitlines():
        if raw.startswith("diff --git "):
            in_header, current = True, None
            continue
        if in_header:
            if raw.startswith("+++ "):
                current = _diff_path(raw)
            elif raw.startswith("@@"):
                in_header = False
                match = _HUNK.match(raw)
                line_no = int(match.group(1)) if match else 0
            continue
        if raw.startswith("@@"):
            match = _HUNK.match(raw)
            line_no = int(match.group(1)) if match else 0
            continue
        if not raw.startswith("+") or current is None:
            continue
        text = raw[1:]
        for kind, pattern in SECRET_PATTERNS:
            match = pattern.search(text)
            if match:
                findings.append({"path": current, "line": line_no, "kind": kind,
                                 "preview": mask_secret(match.group(0))})
                break
        line_no += 1
    return findings


def describe_secrets(findings: Sequence[Dict[str, Any]], limit: int = 3) -> str:
    parts = []
    for f in findings[:limit]:
        where = f"{f['path']}:{f['line']}" if f["line"] else f["path"]
        parts.append(f"{f['kind']} in {where}" + (f" ({f['preview']})" if f["preview"] else ""))
    more = f"; +{len(findings) - limit} more" if len(findings) > limit else ""
    return "possible secret in the staged change -- " + "; ".join(parts) + more


# --------------------------------------------------------------------------- #
# session state (kept inside .git so it is never committed or cleaned)
# --------------------------------------------------------------------------- #


class Session:
    def __init__(self, git: Git, branch: str) -> None:
        safe = re.sub(r"[^A-Za-z0-9._-]+", "_", branch)
        self.dir = git.state_root / safe
        self.meta_path = self.dir / "session.json"
        self.journal_path = self.dir / "journal.jsonl"

    def meta(self) -> Dict[str, Any]:
        if self.meta_path.is_file():
            return json.loads(self.meta_path.read_text(encoding="utf-8"))
        return {}

    def save_meta(self, meta: Dict[str, Any]) -> None:
        self.dir.mkdir(parents=True, exist_ok=True)
        self.meta_path.write_text(json.dumps(meta, indent=2, ensure_ascii=False), encoding="utf-8")

    def entries(self) -> List[Dict[str, Any]]:
        if not self.journal_path.is_file():
            return []
        lines = self.journal_path.read_text(encoding="utf-8").splitlines()
        return [json.loads(line) for line in lines if line.strip()]

    def append(self, entry: Dict[str, Any]) -> None:
        self.dir.mkdir(parents=True, exist_ok=True)
        with self.journal_path.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(entry, ensure_ascii=False) + "\n")

    def start_fresh(self) -> None:
        """Archive a previous journal for this branch instead of deleting it."""
        if self.journal_path.is_file():
            stamp = dt.datetime.now().strftime("%Y%m%d-%H%M%S")
            self.journal_path.rename(self.dir / f"journal-{stamp}.jsonl.bak")


# --------------------------------------------------------------------------- #
# verification
# --------------------------------------------------------------------------- #


def _kill_tree(proc: "subprocess.Popen[bytes]") -> None:
    try:
        if os.name == "nt":
            subprocess.run(
                ["taskkill", "/F", "/T", "/PID", str(proc.pid)],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
        else:
            os.killpg(proc.pid, signal.SIGKILL)
    except (OSError, ProcessLookupError):
        pass
    try:
        proc.kill()
    except OSError:
        pass


def run_verification(command: str, cwd: Path, timeout: float) -> Dict[str, Any]:
    """Run *command* through the shell; never raises on failure or timeout."""
    started = time.monotonic()
    kwargs: Dict[str, Any] = {
        "cwd": str(cwd),
        "shell": True,
        "stdin": subprocess.DEVNULL,
        "stdout": subprocess.PIPE,
        "stderr": subprocess.STDOUT,
    }
    if os.name == "nt":
        kwargs["creationflags"] = subprocess.CREATE_NEW_PROCESS_GROUP  # type: ignore[attr-defined]
    else:
        kwargs["start_new_session"] = True

    timed_out = False
    try:
        proc = subprocess.Popen(command, **kwargs)
    except OSError as exc:
        return {
            "command": command,
            "cwd": str(cwd),
            "exit_code": None,
            "timed_out": False,
            "duration_s": 0.0,
            "output": f"could not start verification command: {exc}",
        }
    try:
        out, _ = proc.communicate(timeout=timeout)
    except subprocess.TimeoutExpired:
        timed_out = True
        _kill_tree(proc)
        try:
            out, _ = proc.communicate(timeout=15)
        except subprocess.TimeoutExpired:
            out = b""
    return {
        "command": command,
        "cwd": str(cwd),
        "exit_code": None if timed_out else proc.returncode,
        "timed_out": timed_out,
        "duration_s": round(time.monotonic() - started, 2),
        "output": _decode(out),
    }


def verification_passed(result: Dict[str, Any]) -> bool:
    return not result["timed_out"] and result["exit_code"] == 0


def verification_reason(result: Dict[str, Any], timeout: float) -> str:
    if result["timed_out"]:
        return f"verification timed out after {timeout:g}s"
    headline = failure_headline(result["output"])
    reason = f"verification failed (exit {result['exit_code']})"
    return f"{reason}: {headline}" if headline else reason


# --------------------------------------------------------------------------- #
# paths
# --------------------------------------------------------------------------- #


def resolve_report(git: Git, value: Optional[str]) -> Optional[Path]:
    """The report path, relative to the repo root; it must stay inside the work tree."""
    if not value or value.lower() == "none":
        return None
    path = Path(value)
    if not path.is_absolute():
        path = git.root / path
    path = path.resolve()  # follows symlinks, so a link pointing outside is caught too
    rel = repo_relative(git, path)
    if rel is None or rel == "." or rel == ".git" or rel.startswith(".git/"):
        raise GuardError(f"report path must be a file inside the repository work tree: {value!r}")
    return path


def resolve_verify_cwd(git: Git, value: str) -> Path:
    """Directory for the verification command; it must be inside the repository."""
    path = Path(value).resolve()
    if repo_relative(git, path) is None:
        raise GuardError(f"--cwd must be inside the repository ({git.root}): {value!r}")
    if not path.is_dir():
        raise GuardError(f"--cwd is not a directory: {value!r}")
    return path


def repo_relative(git: Git, path: Optional[Path]) -> Optional[str]:
    if path is None:
        return None
    try:
        return path.relative_to(git.root).as_posix()
    except ValueError:
        return None


def protected_paths(git: Git, report: Optional[Path]) -> List[str]:
    """Repo-relative paths every git operation must skip.

    An ignored report needs no exclusion -- git already skips it, and naming an
    ignored path in an ``add`` pathspec makes git fail.
    """
    rel = repo_relative(git, report)
    if not rel or git.ok("check-ignore", "-q", "--no-index", "--", rel):
        return []
    return [rel]


# --------------------------------------------------------------------------- #
# report
# --------------------------------------------------------------------------- #


def collect_stats(
    git: Git, meta: Dict[str, Any], entries: List[Dict[str, Any]], excludes: Sequence[str]
) -> Dict[str, Any]:
    head = git.head() or ""
    base = meta.get("base_commit") or next(
        (e.get("parent") for e in entries if e.get("parent")), head
    )
    rows = git.numstat(base, head, excludes=excludes) if base and head and base != head else []
    by_status: Dict[str, int] = {}
    for entry in entries:
        by_status[entry["status"]] = by_status.get(entry["status"], 0) + 1
    removed = sum(r["deleted"] for r in rows)
    added = sum(r["added"] for r in rows)
    return {
        "base_commit": base,
        "head_commit": head,
        "files_scanned": meta.get("files_scanned"),
        "candidates": meta.get("candidates"),
        "steps_attempted": by_status.get("COMMITTED", 0) + by_status.get("REVERTED", 0),
        "committed": by_status.get("COMMITTED", 0),
        "reverted": by_status.get("REVERTED", 0),
        "rejected": by_status.get("REJECTED", 0),
        "blocked_secret": by_status.get("BLOCKED_SECRET", 0),
        "security_warnings": len(meta.get("security_warnings") or []),
        "files_changed": len(rows),
        "lines_removed": removed,
        "lines_added": added,
        "net_lines": added - removed,
    }


def _md(text: Any) -> str:
    return str(text).replace("|", "\\|").replace("\n", " ").strip()


def render_report(git: Git, branch: str, meta: Dict[str, Any], entries: List[Dict[str, Any]],
                  excludes: Sequence[str]) -> Tuple[str, Dict[str, Any]]:
    stats = collect_stats(git, meta, entries, excludes)
    short = lambda sha: (sha or "")[:7]  # noqa: E731
    na = lambda value: "n/a" if value is None else value  # noqa: E731
    generated = dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%d %H:%M UTC")

    baseline = meta.get("baseline")
    if baseline:
        baseline_text = (
            f"passed in {baseline['duration_s']}s" if baseline.get("passed") else "FAILED"
        )
    else:
        baseline_text = "not run"
    verify_cmds = sorted({e["verify"]["command"] for e in entries if e.get("verify")})
    verify_text = ", ".join(f"`{_md(c)}`" for c in verify_cmds) or (
        f"`{_md(meta['verify'])}`" if meta.get("verify") else "n/a"
    )

    out: List[str] = [
        "# Prune Report",
        "",
        f"> Generated by prune-guard v{__version__} on {generated}.",
        "> Every change below was verified and committed on its own; "
        "every failed step was rolled back automatically.",
        "",
        "| | |",
        "|---|---|",
        f"| Branch | `{branch}` |",
        f"| Base | `{meta.get('base_branch') or 'n/a'}` @ `{short(stats['base_commit'])}` |",
        f"| Verification | {verify_text} |",
        f"| Baseline run | {baseline_text} |",
        "",
        "## Summary",
        "",
        "| Metric | Value |",
        "|---|---:|",
        f"| Files audited | {na(stats['files_scanned'])} |",
        f"| Candidates in plan | {na(stats['candidates'])} |",
        f"| Steps attempted | {stats['steps_attempted']} |",
        f"| Committed | {stats['committed']} |",
        f"| Reverted (verification failed) | {stats['reverted']} |",
        f"| Rejected by guards | {stats['rejected']} |",
        f"| Blocked (possible secret) | {stats['blocked_secret']} |",
        f"| Security warnings (manual review) | {stats['security_warnings']} |",
        f"| Files changed | {stats['files_changed']} |",
        f"| Lines removed | {stats['lines_removed']} |",
        f"| Lines added | {stats['lines_added']} |",
        f"| Net change | {stats['net_lines']:+d} |",
        "",
        "## Applied changes",
        "",
    ]

    committed = [e for e in entries if e["status"] == "COMMITTED"]
    if committed:
        out += ["| # | Commit | Risk | Change | Files | +/- |", "|---:|---|---|---|---:|---:|"]
        for n, e in enumerate(committed, 1):
            label = f"**{_md(e['id'])}** {_md(e['message'])}" if e.get("id") else _md(e["message"])
            out.append(
                f"| {n} | `{short(e.get('commit'))}` | {e.get('risk') or '-'} | {label} | "
                f"{e.get('files_changed', 0)} | +{e.get('insertions', 0)} / -{e.get('deletions', 0)} |"
            )
    else:
        out.append("_No changes were committed._")

    skipped = [e for e in entries if e["status"] in ("REVERTED", "REJECTED", "BLOCKED_SECRET")]
    out += ["", "## Skipped steps", ""]
    if skipped:
        out += ["| # | Status | Risk | Change | Reason |", "|---:|---|---|---|---|"]
        for n, e in enumerate(skipped, 1):
            label = f"**{_md(e['id'])}** {_md(e['message'])}" if e.get("id") else _md(e["message"])
            out.append(
                f"| {n} | {e['status']} | {e.get('risk') or '-'} | {label} | {_md(e.get('reason', ''))} |"
            )
        for n, e in enumerate(skipped, 1):
            tail = (e.get("verify") or {}).get("output_tail")
            if not tail:
                continue
            out += [
                "",
                f"<details><summary>Step {n}: verification output</summary>",
                "",
                "```text",
                tail.replace("```", "'''"),
                "```",
                "",
                "</details>",
            ]
    else:
        out.append("_Nothing was skipped._")

    out += ["", "## Security Warnings (Manual Review)", ""]
    warnings = meta.get("security_warnings") or []
    if warnings:
        out += [
            "Risky patterns found during the audit. prune-guard did **not** change them;",
            "fixing them can alter behaviour, so each one needs a human decision.",
            "",
            "| # | Risk | Location | Pattern | Note |",
            "|---:|---|---|---|---|",
        ]
        for n, w in enumerate(warnings, 1):
            out.append(f"| {n} | HIGH | `{_md(w['location'])}` | {_md(w['pattern'])} | "
                       f"{_md(w.get('note') or '')} |")
    else:
        out.append("_No security warnings were recorded for this session._")

    notes = meta.get("notes")
    if notes:
        out += ["", "## Notes", "", notes.strip()]

    base = short(stats["base_commit"]) or "<base>"
    out += [
        "",
        "## How to review",
        "",
        "```bash",
        "# one commit per verified step",
        f"git log --oneline {base}..{branch}",
        "# overall footprint",
        f"git diff --stat {base}..{branch}",
        "# undo a single step",
        "git revert <sha>",
        "```",
        "",
    ]
    return "\n".join(out), stats


def write_report(git: Git, branch: str, session: Session, report: Optional[Path],
                 excludes: Sequence[str]) -> Optional[Dict[str, Any]]:
    if report is None:
        return None
    text, stats = render_report(git, branch, session.meta(), session.entries(), excludes)
    report.parent.mkdir(parents=True, exist_ok=True)
    report.write_bytes(text.encode("utf-8"))  # LF on every OS; write_text(newline=) needs 3.10
    return stats


# --------------------------------------------------------------------------- #
# commands
# --------------------------------------------------------------------------- #


def _require_repo_ready(git: Git) -> str:
    head = git.head()
    if head is None:
        raise GuardError("the repository has no commits yet; make an initial commit first")
    if not git.has_identity():
        raise GuardError("git user.name / user.email are not configured; commits would fail")
    return head


def _summarize_verification(result: Dict[str, Any], tail_lines: int) -> Dict[str, Any]:
    return {
        "command": result["command"],
        "exit_code": result["exit_code"],
        "timed_out": result["timed_out"],
        "duration_s": result["duration_s"],
        "output_tail": _tail(result["output"], tail_lines),
    }


def cmd_init(args: argparse.Namespace) -> Tuple[Dict[str, Any], int]:
    git = Git(Path.cwd())
    head = _require_repo_ready(git)
    report = resolve_report(git, args.report)
    verify_cwd = resolve_verify_cwd(git, args.cwd)
    excludes = protected_paths(git, report)

    dirty = git.changes(excludes)
    if dirty:
        raise GuardError(
            f"working tree is not clean ({len(dirty)} path(s), e.g. {dirty[0][1]!r}). "
            "Commit, stash or ignore them first: a rollback runs `git clean -fd` "
            "and would delete untracked files."
        )

    baseline = None
    if args.verify:
        result = run_verification(args.verify, verify_cwd, args.timeout)
        baseline = _summarize_verification(result, args.tail_lines)
        baseline["passed"] = verification_passed(result)
        if not baseline["passed"]:
            raise GuardError(
                "baseline verification fails on the untouched tree -- fix the build "
                f"before pruning ({verification_reason(result, args.timeout)})"
            )
        leftovers = git.changes(excludes)
        if leftovers:
            raise GuardError(
                "the verification command leaves untracked artefacts "
                f"(e.g. {leftovers[0][1]!r}); add them to .gitignore first, "
                "otherwise they would be committed with the first step"
            )

    current = git.current_branch()
    target = args.branch or f"{BRANCH_PREFIX}cleanup-{dt.date.today():%Y-%m-%d}"
    if not target.startswith(BRANCH_PREFIX):
        raise GuardError(f"branch name must start with {BRANCH_PREFIX!r}: {target!r}")

    resumed = current == target
    if not resumed:
        if git.branch_exists(target):
            if args.branch:
                raise GuardError(f"branch {target!r} already exists")
            n = 2
            while git.branch_exists(f"{target}-{n}"):
                n += 1
            target = f"{target}-{n}"
        git.run("checkout", "--quiet", "-b", target)

    session = Session(git, target)
    meta = session.meta()
    if not resumed or not meta:
        session.start_fresh()
        meta = {
            "tool_version": __version__,
            "branch": target,
            "base_branch": current,
            "base_commit": head,
            "started_at": _now(),
            "verify": args.verify,
            "baseline": baseline,
            "files_scanned": None,
            "candidates": None,
        }
    elif baseline:
        meta["baseline"] = baseline
    session.save_meta(meta)
    write_report(git, target, session, report, excludes)

    return (
        {
            "status": "READY",
            "branch": target,
            "base_branch": meta.get("base_branch"),
            "base_commit": meta.get("base_commit"),
            "resumed": resumed,
            "baseline": baseline,
            "report": str(report) if report else None,
        },
        EXIT["READY"],
    )


def cmd_step(args: argparse.Namespace) -> Tuple[Dict[str, Any], int]:
    git = Git(Path.cwd())
    parent = _require_repo_ready(git)
    branch = git.current_branch()
    if branch is None:
        raise GuardError("HEAD is detached; run `init` to create a prune/ branch")
    if not branch.startswith(BRANCH_PREFIX) and not args.allow_any_branch:
        raise GuardError(
            f"refusing to work on {branch!r}: steps must run on a {BRANCH_PREFIX}* branch "
            "(run `init` first, or pass --allow-any-branch)"
        )

    report = resolve_report(git, args.report)
    verify_cwd = resolve_verify_cwd(git, args.cwd)
    excludes = protected_paths(git, report)
    preserve = [report] if report else []
    session = Session(git, branch)

    entry: Dict[str, Any] = {
        "timestamp": _now(),
        "id": args.id,
        "message": args.message,
        "risk": args.risk,
        "note": args.note,
        "branch": branch,
        "parent": parent,
        "commit": None,
    }

    changes = git.changes(excludes)
    if not changes:
        entry.update(status="NO_CHANGES", reason="working tree has no uncommitted changes")
        return entry, EXIT["NO_CHANGES"]
    entry["paths"] = [path for _, path in changes]

    def finish(status: str, reason: Optional[str] = None) -> Tuple[Dict[str, Any], int]:
        if status != "COMMITTED":
            git.rollback(excludes, preserve)
            leftover = git.changes(excludes)
            if leftover:
                status = "ERROR"
                reason = f"{reason}; rollback incomplete, still dirty: {leftover[0][1]!r}"
        entry.update(status=status, reason=reason)
        session.append(entry)
        stats = write_report(git, branch, session, report, excludes)
        if stats is not None:
            entry["session"] = stats
        return entry, EXIT[status]

    if args.risk == "HIGH" and not args.approved:
        return finish(
            "REJECTED", "HIGH-risk step without explicit user approval (pass --approved)"
        )
    if args.max_files and len(changes) > args.max_files:
        return finish(
            "REJECTED",
            f"change touches {len(changes)} files (limit {args.max_files}); split it into smaller steps",
        )

    def stage_and_scan(when: str) -> Optional[Tuple[Dict[str, Any], int]]:
        """Stage everything and record diff stats; a finished BLOCKED/REVERTED result, or None."""
        try:
            git.stage_all(excludes)
            rows = git.numstat("--cached", excludes=excludes)
            secrets = find_secrets(git.staged_diff(excludes), git.staged_paths(excludes))
        except GuardError as exc:
            return finish("REVERTED", f"staging failed: {exc}")
        entry.update(
            files_changed=len(rows),
            insertions=sum(r["added"] for r in rows),
            deletions=sum(r["deleted"] for r in rows),
        )
        if not secrets:
            return None
        entry["secrets"] = secrets  # masked previews only
        return finish("BLOCKED_SECRET", describe_secrets(secrets) + when)

    # Scan before verification (cheap; a secret never waits for the test suite) and
    # again after it, because the verification command can create files as well.
    stopped = stage_and_scan("")
    if stopped:
        return stopped
    result = run_verification(args.verify, verify_cwd, args.timeout)
    entry["verify"] = _summarize_verification(result, args.tail_lines)
    stopped = stage_and_scan(" (created during verification)")
    if stopped:
        return stopped

    if not verification_passed(result):
        return finish("REVERTED", verification_reason(result, args.timeout))
    try:
        entry["commit"] = git.commit(args.message)
    except GuardError as exc:
        return finish("REVERTED", f"git commit failed (pre-commit hook?): {exc}")
    return finish("COMMITTED")


def parse_security_warning(raw: str) -> Dict[str, str]:
    """``"path:line | pattern | note"`` -> dict; the note is optional."""
    parts = [part.strip() for part in raw.split("|", 2)]
    if len(parts) < 2 or not parts[0] or not parts[1]:
        raise GuardError(f"--security expects 'LOCATION | PATTERN [| NOTE]', got {raw!r}")
    return {"location": parts[0], "pattern": parts[1], "note": parts[2] if len(parts) > 2 else ""}


def cmd_report(args: argparse.Namespace) -> Tuple[Dict[str, Any], int]:
    git = Git(Path.cwd())
    branch = args.branch or git.current_branch()
    if not branch:
        raise GuardError("HEAD is detached; pass --branch")
    session = Session(git, branch)
    meta = session.meta()
    if args.files_scanned is not None:
        meta["files_scanned"] = args.files_scanned
    if args.candidates is not None:
        meta["candidates"] = args.candidates
    if args.notes:
        meta["notes"] = Path(args.notes).read_text(encoding="utf-8")
    if args.security:
        meta["security_warnings"] = [parse_security_warning(raw) for raw in args.security]
    session.save_meta(meta)

    report = resolve_report(git, args.out)
    if report is None:
        raise GuardError("--out must name a file")
    excludes = protected_paths(git, report)
    stats = write_report(git, branch, session, report, excludes)

    committed_as = None
    if args.commit:
        rel = repo_relative(git, report)
        if rel is None:
            raise GuardError("--commit needs the report to live inside the repository")
        git.run("add", "-f", "--", rel)
        committed_as = git.commit(args.commit_message)

    return (
        {"status": "REPORTED", "branch": branch, "path": str(report), "commit": committed_as,
         "stats": stats},
        EXIT["REPORTED"],
    )


# --------------------------------------------------------------------------- #
# CLI
# --------------------------------------------------------------------------- #


def format_text(result: Dict[str, Any]) -> str:
    status = result.get("status", "?")
    lines = [f"[prune-guard] {status}"]
    if status == "READY":
        lines[0] += f"  branch={result['branch']}  base={str(result.get('base_commit'))[:7]}"
        if result.get("resumed"):
            lines[0] += "  (resumed)"
        if result.get("baseline"):
            lines.append(f"  baseline: passed in {result['baseline']['duration_s']}s")
    elif status == "REPORTED":
        stats = result.get("stats") or {}
        lines[0] += f"  {result['path']}"
        lines.append(
            f"  committed={stats.get('committed')} reverted={stats.get('reverted')} "
            f"rejected={stats.get('rejected')} lines -{stats.get('lines_removed')} "
            f"+{stats.get('lines_added')}"
        )
    else:
        if result.get("commit"):
            lines[0] += f"  {result['commit'][:7]}"
        if result.get("message"):
            lines[0] += f"  {result['message']}"
        if "files_changed" in result:
            lines.append(
                f"  files: {result['files_changed']}  (+{result['insertions']} / -{result['deletions']})"
            )
        verify = result.get("verify")
        if verify:
            lines.append(
                f"  verify: exit {verify['exit_code']} in {verify['duration_s']}s"
                + ("  (timed out)" if verify["timed_out"] else "")
            )
        if result.get("reason"):
            lines.append(f"  reason: {result['reason']}")
        if status == "REVERTED" and verify and verify.get("output_tail"):
            lines.append("  --- output (tail) ---")
            lines += ["  " + line for line in verify["output_tail"].splitlines()[-15:]]
    return "\n".join(lines)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="atomic_step.py",
        description="Apply one verified, atomic cleanup step -- or roll it back.",
    )
    parser.add_argument("--version", action="version", version=f"prune-guard {__version__}")
    sub = parser.add_subparsers(dest="command")

    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--format", choices=("json", "text"), default="json",
                        help="output format (default: json)")

    verify_opts = argparse.ArgumentParser(add_help=False)
    verify_opts.add_argument("--cwd", default=".",
                             help="directory to run the verification command in (default: .)")
    verify_opts.add_argument("--timeout", type=float, default=DEFAULT_TIMEOUT,
                             help=f"verification timeout in seconds (default: {DEFAULT_TIMEOUT})")
    verify_opts.add_argument("--tail-lines", type=int, default=DEFAULT_TAIL_LINES,
                             help="lines of verification output to keep (default: %(default)s)")
    verify_opts.add_argument("--report", default=DEFAULT_REPORT,
                             help="report file, relative to the repo root; 'none' disables "
                                  f"(default: {DEFAULT_REPORT})")

    p_init = sub.add_parser("init", parents=[common, verify_opts],
                            help="create the prune/ branch after a clean, green baseline")
    p_init.add_argument("--verify", help="verification command for the baseline run")
    p_init.add_argument("--branch", help="branch name (default: prune/cleanup-<YYYY-MM-DD>)")
    p_init.set_defaults(handler=cmd_init)

    p_step = sub.add_parser("step", parents=[common, verify_opts],
                            help="verify the pending change; commit it or roll it back")
    p_step.add_argument("--verify", required=True,
                        help='verification command, e.g. "pytest -q" or "npm test"')
    p_step.add_argument("-m", "--message", required=True, help="commit message for this step")
    p_step.add_argument("--risk", type=str.upper, choices=RISK_LEVELS, help="risk level of the step")
    p_step.add_argument("--id", help="candidate id from the plan, e.g. C3")
    p_step.add_argument("--note", help="free-form note stored in the journal")
    p_step.add_argument("--approved", action="store_true",
                        help="the user explicitly approved this HIGH-risk step")
    p_step.add_argument("--max-files", type=int, default=DEFAULT_MAX_FILES,
                        help=f"reject steps touching more files (0 = no limit, default: {DEFAULT_MAX_FILES})")
    p_step.add_argument("--allow-any-branch", action="store_true",
                        help=f"allow running outside a {BRANCH_PREFIX}* branch")
    p_step.set_defaults(handler=cmd_step)

    p_report = sub.add_parser("report", parents=[common], help="render PRUNE_REPORT.md")
    p_report.add_argument("--out", default=DEFAULT_REPORT, help=f"output file (default: {DEFAULT_REPORT})")
    p_report.add_argument("--files-scanned", type=int, help="number of files audited")
    p_report.add_argument("--candidates", type=int, help="number of candidates in the plan")
    p_report.add_argument("--notes", help="markdown file appended as a Notes section")
    p_report.add_argument("--security", action="append", metavar="'LOCATION | PATTERN [| NOTE]'",
                          help="risky pattern for manual review, e.g. "
                               "\"app/db.py:42 | SQL built by string concatenation | user input\"; "
                               "repeatable, replaces the previous list")
    p_report.add_argument("--branch", help="session branch (default: current branch)")
    p_report.add_argument("--commit", action="store_true", help="commit the report file")
    p_report.add_argument("--commit-message", default="prune: add PRUNE_REPORT.md")
    p_report.set_defaults(handler=cmd_report)
    return parser


def main(argv: Optional[Sequence[str]] = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")  # type: ignore[attr-defined]

    args_list = list(sys.argv[1:] if argv is None else argv)
    if args_list and args_list[0] not in {"init", "step", "report", "-h", "--help", "--version"}:
        args_list.insert(0, "step")  # `atomic_step.py --verify ... -m ...` means `step`
    parser = build_parser()
    if not args_list:
        parser.print_help()
        return EXIT["ERROR"]
    args = parser.parse_args(args_list)

    try:
        result, code = args.handler(args)
    except GuardError as exc:
        result, code = {"status": "ERROR", "reason": str(exc)}, EXIT["ERROR"]

    if args.format == "json":
        print(json.dumps(result, indent=2, ensure_ascii=False))
    else:
        print(format_text(result))
    return code


if __name__ == "__main__":
    sys.exit(main())
