# prune-guard

**Atomic, self-verifying dead-code cleanup for any AI coding agent.**
Every change is verified and committed on its own. Every change that breaks
the build is rolled back automatically — and written down.

[![ci](https://img.shields.io/badge/ci-github%20actions-blue)](.github/workflows/ci.yml)
![python](https://img.shields.io/badge/python-3.8%2B-blue)
![deps](https://img.shields.io/badge/runner%20dependencies-none-brightgreen)
![agents](https://img.shields.io/badge/works%20with-any%20AI%20coding%20agent-8A2BE2)
![license](https://img.shields.io/badge/license-MIT-green)

## Works with any AI coding agent

| Agent | How it picks up prune-guard | Install |
|---|---|---|
| **Claude Code** | skill `.claude/skills/prune-guard/SKILL.md` → `/prune-guard` | `--target claude` |
| **Gemini CLI** | skill `.gemini/skills/prune-guard/SKILL.md` | `--target gemini` |
| **Cursor** | rule `.cursor/rules/prune-guard.mdc` (agent-requested) | `--target cursor` |
| **Codex CLI, GitHub Copilot, Windsurf, Jules, …** | `AGENTS.md` → `.agents/skills/prune-guard/SKILL.md` | `--target agents --agents-md` |
| **Anything that speaks MCP** (Claude Desktop, VS Code, Cursor, Gemini CLI, …) | tools `prune_init` / `prune_step` / `prune_report` | [`mcp/server.py`](#mcp-server-optional) |

Two ways in, one set of guarantees:

- **CLI** — the agent runs `python .prune-guard/atomic_step.py …` in its shell. Zero dependencies.
- **MCP** — the agent calls typed tools; the server shells out to the very same runner.

The protocol itself is plain Markdown ([`AGENTS.md`](AGENTS.md), [`SKILL.md`](.claude/skills/prune-guard/SKILL.md)),
and the safety lives in the runner, not in any one agent's good behaviour.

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

Requirements: `git`, Python 3.8+ (standard library only), and any AI coding
agent for the interactive workflow. The MCP server additionally needs Python 3.10+
and `pip install -r mcp/requirements.txt`.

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

### 2. Let your agent prune the demo

```bash
python scripts/run_demo.py --setup-only     # sandbox with prune-guard installed for every agent
cd <sandbox path>
claude        # or: gemini / codex / open the folder in Cursor or VS Code + Copilot
```

Then ask *"prune dead code in this repo"* (in Claude Code, `/prune-guard` works too).

### 3. Use it on your own repository

```bash
# pick one or more: claude | gemini | agents | cursor | all   (default: agents)
python scripts/install.py /path/to/your/repo --target all --agents-md
cd /path/to/your/repo
git add .prune-guard .claude .gemini .agents .cursor AGENTS.md
git commit -m "chore: add prune-guard"
```

What gets installed:

| Path | Purpose |
|---|---|
| `.prune-guard/atomic_step.py` | the runner — installed **once**, shared by all agents |
| `.claude/skills/prune-guard/SKILL.md` | Claude Code skill |
| `.gemini/skills/prune-guard/SKILL.md` | Gemini CLI skill |
| `.agents/skills/prune-guard/SKILL.md` | universal location for other agents |
| `.cursor/rules/prune-guard.mdc` | Cursor rule generated from `SKILL.md` |
| `AGENTS.md` block (`--agents-md`) | a short pointer for Codex, Copilot, Windsurf & co.; your own content is kept |

`SKILL.md` uses only the portable `name` + `description` frontmatter, which
both Claude Code and Gemini CLI understand. Re-running the installer is safe;
files you edited locally are only overwritten with `--force`.

> **Why commit before the first cleanup?** A rollback runs `git clean -fd`, which removes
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

## MCP server (optional)

[`mcp/server.py`](mcp/server.py) wraps the runner as MCP tools, so any
MCP-capable client can drive a cleanup without shell access to the CLI. The
agent still edits files with its own tools; the server only verifies, commits,
rolls back and reports.

| Tool | Equivalent CLI | Key arguments |
|---|---|---|
| `prune_init` | `init` | `repo` (absolute path), `verify`, `verify_cwd`, `branch`, `timeout_s` |
| `prune_step` | `step` | `repo`, `verify`, `message`, `risk`, `candidate_id`, `approved`, `max_files` |
| `prune_report` | `report` | `repo`, `files_scanned`, `candidates`, `commit` |
| prompt `prune_guard_workflow` | – | the full workflow from `SKILL.md` |

Tool results are the runner's JSON plus `exit_code`; invalid arguments come
back as a structured `ERROR`, never as an exception.

```bash
pip install -r mcp/requirements.txt      # Python 3.10+; the runner itself stays dependency-free
```

Register it with your client — [`mcp/mcp_config.example.json`](mcp/mcp_config.example.json)
shows the common `mcpServers` shape:

| Client | Config file | Shape |
|---|---|---|
| Claude Desktop | `claude_desktop_config.json` | `{"mcpServers": {"prune-guard": {"command": "python", "args": ["/abs/path/prune-guard/mcp/server.py"]}}}` |
| Claude Code | – | `claude mcp add prune-guard -- python /abs/path/prune-guard/mcp/server.py` |
| Cursor | `.cursor/mcp.json` | same `mcpServers` shape as Claude Desktop |
| Gemini CLI | `.gemini/settings.json` | same `mcpServers` shape as Claude Desktop |
| VS Code (Copilot) | `.vscode/mcp.json` | `{"servers": {"prune-guard": {"type": "stdio", "command": "python", "args": ["/abs/path/prune-guard/mcp/server.py"]}}}` |

Set `PRUNE_GUARD_RUNNER` to use a different runner file (for example a repo's
own `.prune-guard/atomic_step.py`).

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
├── AGENTS.md                          # protocol + rules for every agent (single source of truth)
├── CLAUDE.md                          # imports AGENTS.md, adds Claude Code specifics
├── .claude/skills/prune-guard/
│   └── SKILL.md                       # the detailed workflow, portable name/description frontmatter
├── scripts/
│   ├── atomic_step.py                 # the runner: init / step / report (stdlib only)
│   ├── install.py                     # install for claude | gemini | agents | cursor | all
│   └── run_demo.py                    # scripted end-to-end demo in a sandbox
├── mcp/
│   ├── server.py                      # optional FastMCP layer: prune_init / prune_step / prune_report
│   ├── prune_tools.py                 # stdlib bridge: validation + runner subprocess
│   ├── requirements.txt
│   └── mcp_config.example.json
├── examples/messy_demo/               # deliberately cluttered fixture with unittest tests
└── tests/                             # runner, installer and MCP tests
```

**Separation of duties.** The *instructions* (`AGENTS.md`, `SKILL.md`, the
Cursor rule) tell the agent what to look for, how to rate risk, and when to
stop and ask. The *runner* enforces the invariants no agent should be trusted
to remember — whichever agent it is, and whether it calls the CLI or MCP:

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
python -m unittest discover -s tests -v                       # runner, installer, MCP bridge
cd examples/messy_demo && python -m unittest discover -s tests # demo tests
python scripts/run_demo.py                                     # end-to-end
```

The FastMCP registration test runs only when `mcp` is installed
(`pip install -r mcp/requirements.txt`); everything else needs just Python and git.
Contributor rules for all agents are in [`AGENTS.md`](AGENTS.md).

## License

[MIT](LICENSE)
