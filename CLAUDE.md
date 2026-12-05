# CLAUDE.md — prune-guard

This repository builds **prune-guard**: a Claude Code skill plus a stdlib-only
Python runner that removes dead and duplicated code one verified commit at a
time. The same rules apply when you use it on any other repository.

## Layout

- `.claude/skills/prune-guard/SKILL.md` — the workflow. Follow it for any cleanup task.
- `scripts/atomic_step.py` — the runner (`init` / `step` / `report`). Python 3.8+, **no third-party imports**.
- `scripts/install.py`, `scripts/run_demo.py` — install into another repo; scripted demo.
- `examples/messy_demo/` — intentionally messy fixture. Its clutter is the point: do not "clean" it.
- `tests/` — unittest suite for the runner.

Verification for this repo: `python -m unittest discover -s tests -v`

## Rules for cleanup work

1. **Read-only first.** Audit and present a plan with risk levels (LOW / MEDIUM / HIGH) before editing anything. Wait for the user's go.
2. **One change at a time.** Never hold more than one candidate's edits uncommitted. No bulk or repo-wide edits in a single step.
3. **Verify every step.** Every change goes through `atomic_step.py step --verify "<cmd>"`. Never commit, reset, clean or stash by hand during a cleanup.
4. **Failures are rolled back, not fixed forward.** On `REVERTED`, record the reason and move to the next candidate. Never edit tests, CI or the verification command to make a step pass.
5. **Public API is HIGH.** Exported names, `__all__`, package exports, CLI flags, routes, config keys, serialized formats and anything reachable by dynamic lookup (`getattr`, registries, string-built names) are HIGH and need the user's explicit approval (`--approved`).
6. **Work on `prune/cleanup-<YYYY-MM-DD>` only.** Never push, merge or touch `main`.
7. **Finish with `PRUNE_REPORT.md`** via `atomic_step.py report`.

## Code style for this repo

- Standard library only; keep `atomic_step.py` a single self-contained file.
- Type hints, small functions, no comments that restate the code.
- Any behaviour change to the runner needs a test in `tests/test_atomic_step.py`.
