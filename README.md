# prune-guard

**Atomic, self-verifying dead-code cleanup for Claude Code.**
Every change is verified and committed on its own. Every change that breaks
the build is rolled back automatically — and written down.

[![ci](https://img.shields.io/badge/ci-github%20actions-blue)](.github/workflows/ci.yml)
![python](https://img.shields.io/badge/python-3.8%2B-blue)
![deps](https://img.shields.io/badge/dependencies-none-brightgreen)
![license](https://img.shields.io/badge/license-MIT-green)

---

## The problem

Ask an AI agent to "clean up this repo" and you usually get one giant diff:
forty files touched, a handful of imports removed, a helper deleted that was
actually called through `getattr`, tests red, and no easy way to tell which of
the forty edits caused it. You either revert everything or spend an afternoon
bisecting by hand.

Dead code is still worth removing — it slows down reading, reviewing and
refactoring. The removal just has to be **boring and safe**.

## The idea

prune-guard turns cleanup into a sequence of tiny, independently verified
transactions:

```text
            ┌──────────────────────────── read-only audit ────────────────────────────┐
            │ unused imports · dead branches · duplicate helpers · wrappers · comments │
            └──────────────────────────────────┬──────────────────────────────────────┘
                                               ▼
                           plan with risk levels (LOW / MEDIUM / HIGH)
                                    user approves the plan
                                               ▼
   ┌───────────────────────────────── for each candidate ──────────────────────────────────┐
   │                                                                                        │
   │   edit ONE candidate ──► atomic_step.py ──► run verify command (tests / lint / build)  │
   │                                                   │                                    │
   │                              exit 0 ◄─────────────┴─────────────► exit ≠ 0 / timeout   │
   │                                 │                                       │              │
   │                   git add -A && git commit              git reset --hard HEAD          │
   │                        status: COMMITTED                git clean -fd                  │
   │                                                         status: REVERTED + reason      │
   └────────────────────────────────────────────────────────────────────────────────────────┘
                                               ▼
                                     PRUNE_REPORT.md
```

1. **Isolated branch.** All work happens on `prune/cleanup-<YYYY-MM-DD>`, created
   only from a clean tree with a green baseline.
2. **Audit before touching anything.** The agent builds a plan of candidates
   with a risk level each and waits for your approval.
3. **One change, one verification, one commit.** The runner — not the agent —
   owns git. A failed check means an instant rollback, a journal entry, and on
   to the next candidate. No "fixing forward", no editing tests to make it pass.
4. **A readable report.** `PRUNE_REPORT.md` lists what was removed, what was
   skipped and exactly why.

The result is a branch where `git log` reads like a checklist and any single
step can be dropped with `git revert <sha>`.

## Quick start

Requirements: `git`, Python 3.8+ (standard library only), and
[Claude Code](https://claude.com/claude-code) for the agent workflow.

### 1. Watch the guard work (no agent needed)

```bash
git clone https://github.com/<you>/prune-guard.git
cd prune-guard
python scripts/run_demo.py
```

This copies [`examples/messy_demo`](examples/messy_demo) into a temporary git
repository and replays a scripted cleanup: six real fixes get committed, and
one "obviously unused" function — which is actually called through `getattr` —
breaks the tests and is rolled back automatically.

### 2. Let Claude Code prune the demo

```bash
python scripts/run_demo.py --setup-only     # prints the sandbox path
cd <sandbox path>
claude
```

Then type `/prune-guard` (or just ask *"prune dead code in this repo"*).

### 3. Use it on your own repository

```bash
python scripts/install.py /path/to/your/repo
cd /path/to/your/repo
git add .claude/skills/prune-guard && git commit -m "chore: add prune-guard skill"
claude          # then: /prune-guard
```

> **Why commit the skill first?** A rollback runs `git clean -fd`, which removes
> untracked, non-ignored files. `init` refuses to start on a dirty tree for the
> same reason, so nothing of yours can be swept away.

## The runner: `scripts/atomic_step.py`

A single file, standard library only. The agent calls it; you can too.

```bash
# 1. clean tree + green baseline → creates prune/cleanup-2026-12-05
python scripts/atomic_step.py init --verify "pytest -q"

# 2. after each single edit
python scripts/atomic_step.py step --verify "pytest -q" \
    --message "prune: remove unused parse_legacy()" --risk LOW --id C2

# 3. at the end
python scripts/atomic_step.py report --files-scanned 42 --candidates 11 --commit
```

`atomic_step.py --verify ... --message ...` without a subcommand means `step`.

| Status | Exit | Meaning | Working tree afterwards |
|---|---:|---|---|
| `COMMITTED` | 0 | verification passed, change committed | clean |
| `REVERTED` | 1 | verification failed, timed out, or a commit hook failed | clean (rolled back) |
| `ERROR` | 2 | precondition failed (not on a `prune/` branch, no git identity, …) | **untouched** |
| `NO_CHANGES` | 3 | nothing to verify | clean |
| `REJECTED` | 4 | guard refused: too many files, or `HIGH` risk without `--approved` | clean (rolled back) |

Output is JSON by default (`--format text` for humans):

```json
{
  "status": "REVERTED",
  "id": "C7",
  "message": "prune: remove apparently unused _export_csv()",
  "risk": "MEDIUM",
  "files_changed": 1,
  "insertions": 0,
  "deletions": 7,
  "reason": "verification failed (exit 1): ValueError: unsupported format: 'csv'",
  "verify": { "command": "python -m unittest discover -s tests", "exit_code": 1, "timed_out": false, "duration_s": 0.21, "output_tail": "..." }
}
```

Useful options for `step`:

| Option | Default | Purpose |
|---|---|---|
| `--verify CMD` | required | shell command that must exit 0 |
| `--message/-m MSG` | required | commit message |
| `--timeout SEC` | 900 | kill the verification process tree after this long → `REVERTED` |
| `--cwd DIR` | `.` | where to run the verification command |
| `--max-files N` | 10 | reject bulk edits (`0` disables) |
| `--risk`, `--id`, `--note` | – | recorded in the journal and the report |
| `--approved` | off | required for `--risk HIGH` |
| `--report PATH` | `PRUNE_REPORT.md` | re-rendered after every step; `none` disables |

## Example `PRUNE_REPORT.md`

This is the report produced by `python scripts/run_demo.py`:

```markdown
# Prune Report

| | |
|---|---|
| Branch | `prune/cleanup-2026-12-05` |
| Base | `main` @ `c8b9a89` |
| Verification | `python -m unittest discover -s tests` |
| Baseline run | passed in 0.18s |

## Summary

| Metric | Value |
|---|---:|
| Files audited | 7 |
| Candidates in plan | 7 |
| Steps attempted | 7 |
| Committed | 6 |
| Reverted (verification failed) | 1 |
| Rejected by guards | 0 |
| Files changed | 3 |
| Lines removed | 50 |
| Lines added | 5 |
| Net change | -45 |

## Applied changes

| # | Commit | Risk | Change | Files | +/- |
|---:|---|---|---|---:|---:|
| 1 | `0303f8a` | LOW | **C1** prune: drop unused imports in utils.py | 1 | +0 / -4 |
| 2 | `26505a5` | LOW | **C2** prune: remove unused legacy_parse_csv() and _debug_dump() | 1 | +0 / -14 |
| 3 | `6c95182` | MEDIUM | **C3** prune: replace duplicated helpers.py with utils equivalents | 2 | +3 / -16 |
| 4 | `f919eb4` | LOW | **C4** prune: remove dead DEBUG flag and branch | 1 | +0 / -4 |
| 5 | `8b1b19d` | MEDIUM | **C5** prune: inline private wrapper chain _all_items() -> _get_items_internal() | 1 | +2 / -8 |
| 6 | `ac70e92` | LOW | **C6** prune: drop comments that merely restate the code | 1 | +0 / -4 |

## Skipped steps

| # | Status | Risk | Change | Reason |
|---:|---|---|---|---|
| 1 | REVERTED | MEDIUM | **C7** prune: remove apparently unused _export_csv() | verification failed (exit 1): ValueError: unsupported format: 'csv' |
```

Each skipped step also gets a collapsible block with the tail of the
verification output.

## Architecture

```text
prune-guard/
├── CLAUDE.md                          # house rules for the agent (short, strict)
├── .claude/skills/prune-guard/
│   └── SKILL.md                       # the workflow: audit → plan → atomic loop → report
├── scripts/
│   ├── atomic_step.py                 # the runner: init / step / report (stdlib only)
│   ├── install.py                     # copy skill + runner into another repo
│   └── run_demo.py                    # scripted end-to-end demo in a sandbox
├── examples/messy_demo/               # deliberately cluttered fixture with unittest tests
└── tests/test_atomic_step.py          # runner tests against throwaway git repos
```

**Separation of duties.** The *skill* tells Claude what to look for, how to
rate risk, and when to stop and ask. The *runner* enforces the invariants the
agent must not be trusted to remember:

- `init` refuses a dirty tree, a red baseline, or a verification command that
  leaves untracked artefacts; it then creates the dated branch.
- `step` refuses to run outside `prune/*`, rejects oversized and unapproved
  HIGH-risk changes, runs verification with a hard timeout (killing the whole
  process tree), commits on success, and on failure runs
  `git reset --hard HEAD && git clean -fd`, then checks the tree really is clean.
- The report file is excluded from every step's staging and survives rollbacks.
- The session journal (`.git/prune-guard/<branch>/journal.jsonl`) lives inside
  `.git`, so it is never committed and never cleaned. The report is rendered
  from it, so statistics come from git, not from the agent's memory.

**Risk levels.**

| Level | Examples | Handling |
|---|---|---|
| LOW | unused imports, restating comments, `if False:` blocks | applied after plan approval |
| MEDIUM | deleting private functions, merging duplicate helpers, inlining wrappers | applied after plan approval |
| HIGH | anything public (`__all__`, exports, CLI flags, routes, config keys), dynamic dispatch, serialization | needs explicit per-item approval → `--approved` |

## Limitations

- prune-guard is only as safe as your verification command. If a code path has
  no tests, removing it will "pass". Use the strongest fast check you have
  (tests + linter + type checker + build).
- `git add -A` stages everything that is not ignored; make sure build and test
  artefacts are in `.gitignore` (`init` checks this for the baseline run).
- The runner does not decide *what* is dead — that is the audit's job, and the
  plan is shown to you before anything changes.

## Development

```bash
python -m unittest discover -s tests -v                       # runner tests
cd examples/messy_demo && python -m unittest discover -s tests # demo tests
python scripts/run_demo.py                                     # end-to-end
```

## License

[MIT](LICENSE)
