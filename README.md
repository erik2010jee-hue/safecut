# safecut

**Atomic, self-verifying dead-code cleanup for any AI coding agent.**
Every change is verified and committed on its own. Every change that breaks
the build is rolled back automatically — and written down.

[![ci](https://github.com/erik2010jee-hue/safecut/actions/workflows/ci.yml/badge.svg)](https://github.com/erik2010jee-hue/safecut/actions/workflows/ci.yml)
![python](https://img.shields.io/badge/python-3.8%2B-blue)
![deps](https://img.shields.io/badge/dependencies-zero-brightgreen)
![agents](https://img.shields.io/badge/works%20with-any%20AI%20coding%20agent-8A2BE2)
![license](https://img.shields.io/badge/license-MIT-green)

## Zero dependencies

**All you need is Python 3 and Git.** No `pip install`, no Node, no server,
no MCP. The runner is one standard-library Python file that gets copied into
your repository; the instructions are plain Markdown. It works the same in a
terminal, in CI, or driven by any agent that can run a shell command.

```bash
python scripts/install.py /path/to/repo --target all     # one command, any project
```

## Works with any AI coding agent

| Agent | What it reads | Install with | Then |
|---|---|---|---|
| **Claude Code** | `.claude/skills/safecut/SKILL.md` + block in `CLAUDE.md` | `--target claude` | type `/safecut` |
| **Gemini CLI** | `.gemini/skills/safecut/SKILL.md` + block in `AGENTS.md` | `--target gemini` | ask *"prune dead code"* |
| **Cursor** | rule `.cursor/rules/safecut.mdc` (agent-requested) | `--target cursor` | ask *"prune dead code with safecut"* |
| **Codex CLI, GitHub Copilot, Windsurf, Jules, …** | block in `AGENTS.md` → `.agents/skills/safecut/SKILL.md` | `--target agents` *(default)* | ask *"prune dead code"* |
| **A web chat** (Claude.ai, ChatGPT, Gemini) | [`PROMPT.md`](PROMPT.md) — paste it, you run the tests | nothing | paste the prompt |
| **MCP clients** *(optional)* | tools `prune_init` / `prune_step` / `prune_report` | [`mcp/server.py`](#mcp-server-optional) | call the tools |

The protocol is the same everywhere ([`AGENTS.md`](AGENTS.md),
[`SKILL.md`](.claude/skills/safecut/SKILL.md)), and the safety lives in the
runner, not in any one agent's good behaviour.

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

safecut turns cleanup into a sequence of tiny, independently verified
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

Requirements: **Python 3.8+ and Git.** That's it. An AI coding agent is
optional (the demo runs without one); the optional MCP server is the only part
that needs a `pip install`.

> **macOS / Linux:** the commands below use `python`. If that is missing or
> points to Python 2 on your system, use `python3` instead
> (e.g. `python3 scripts/run_demo.py`). safecut runs on Windows, macOS and
> Linux; `--verify` commands run in your platform's shell (`cmd.exe` on
> Windows, `/bin/sh` elsewhere), so write them for that shell.

### 1. Watch the guard work (no agent needed)

```bash
git clone https://github.com/erik2010jee-hue/safecut.git
cd safecut
python scripts/run_demo.py
```

This copies [`examples/messy_demo`](examples/messy_demo) into a temporary git
repository and replays a scripted cleanup: six real fixes get committed, and
one "obviously unused" function — which is actually called through `getattr` —
breaks the tests and is rolled back automatically.

### 2. Let your agent prune the demo

```bash
python scripts/run_demo.py --setup-only     # sandbox with safecut installed for every agent
cd <sandbox path>
claude        # or: gemini / codex / open the folder in Cursor or VS Code + Copilot
```

Then ask *"prune dead code in this repo"* (in Claude Code, `/safecut` works too).

### 3. Install into any project — one command

```bash
python scripts/install.py /path/to/your/repo --target all
cd /path/to/your/repo
git add .safecut .agents .claude .gemini .cursor AGENTS.md CLAUDE.md
git commit -m "chore: add safecut"     # the installer prints the exact paths it touched
```

`--target` can be `agents` (default), `claude`, `gemini`, `cursor` or `all`,
and may be repeated (`--target claude --target cursor`). What gets installed:

| Target | Files | Context file |
|---|---|---|
| *(always)* | `.safecut/atomic_step.py` — the runner, installed **once** and shared | – |
| `agents` | `.agents/skills/safecut/SKILL.md` | block appended to `AGENTS.md` |
| `claude` | `.claude/skills/safecut/SKILL.md` | block appended to `CLAUDE.md` |
| `gemini` | `.gemini/skills/safecut/SKILL.md` | block appended to `AGENTS.md` |
| `cursor` | `.cursor/rules/safecut.mdc` (generated from `SKILL.md`) | – |

**Your files are safe.** An existing `AGENTS.md` or `CLAUDE.md` is never
overwritten: safecut appends one block between
`<!-- safecut:begin -->` / `<!-- safecut:end -->` markers, keeps your
line endings, and on later runs refreshes that block in place instead of adding
another. Re-running the installer is idempotent (byte-for-byte), an installed
skill you edited is only replaced with `--force`, and if anything is wrong
nothing is written at all. Use `--no-context` to leave both files untouched.

`SKILL.md` uses only the portable `name` + `description` frontmatter, which
both Claude Code and Gemini CLI understand. If your Gemini CLI setup does not
load `AGENTS.md`, add it to `context.fileName` in `.gemini/settings.json`.

### 4. Run it in your agent

| Agent | How to start |
|---|---|
| Claude Code | `/safecut` (or just ask) |
| Gemini CLI | `gemini`, then *"prune dead code in this repo with safecut"* |
| Cursor | Agent chat: *"prune dead code with safecut"* |
| Codex CLI / Copilot / Windsurf | *"prune dead code in this repo"* |
| No agent | run the three runner commands yourself (below) |

### 5. No terminal at all? Use the web-chat prompt

[`PROMPT.md`](PROMPT.md) is a copy-paste prompt for Claude.ai, ChatGPT or
Gemini. The assistant follows the same protocol — audit, risk-rated plan, one
change per message — and *you* apply each change, run your tests and answer
`PASS` or `FAIL`. A `FAIL` means "undo and move on", exactly like the runner.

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
| `REJECTED` | 4 | guard refused: too many files, `HIGH` risk without `--approved`, fewer tests ran than before, or a removed definition is still used in code | clean (rolled back) |
| `BLOCKED_SECRET` | 5 | the staged change adds a likely secret (private key, API token, `.env` file) | clean (rolled back) |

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

`report` also takes `--security "path:line | pattern | note"` (repeatable): risky
code the audit found and deliberately left alone, listed as `HIGH` under
**Security Warnings (Manual Review)**.

## MCP server (optional)

> Not needed for anything above — skip this section unless your client prefers
> MCP tools over shell commands.

[`mcp/server.py`](mcp/server.py) wraps the runner as MCP tools, so any
MCP-capable client can drive a cleanup without shell access to the CLI. The
agent still edits files with its own tools; the server only verifies, commits,
rolls back and reports.

| Tool | Equivalent CLI | Key arguments |
|---|---|---|
| `prune_init` | `init` | `repo` (absolute path), `verify`, `verify_cwd`, `branch`, `timeout_s` |
| `prune_step` | `step` | `repo`, `verify`, `message`, `risk`, `candidate_id`, `approved`, `max_files` |
| `prune_report` | `report` | `repo`, `files_scanned`, `candidates`, `commit` |
| prompt `safecut_workflow` | – | the full workflow from `SKILL.md` |

Tool results are the runner's JSON plus `exit_code`; invalid arguments come
back as a structured `ERROR`, never as an exception.

```bash
pip install -r mcp/requirements.txt      # Python 3.10+; the runner itself stays dependency-free
```

Register it with your client — [`mcp/mcp_config.example.json`](mcp/mcp_config.example.json)
shows the common `mcpServers` shape:

| Client | Config file | Shape |
|---|---|---|
| Claude Desktop | `claude_desktop_config.json` | `{"mcpServers": {"safecut": {"command": "python", "args": ["/abs/path/safecut/mcp/server.py"]}}}` |
| Claude Code | – | `claude mcp add safecut -- python /abs/path/safecut/mcp/server.py` |
| Cursor | `.cursor/mcp.json` | same `mcpServers` shape as Claude Desktop |
| Gemini CLI | `.gemini/settings.json` | same `mcpServers` shape as Claude Desktop |
| VS Code (Copilot) | `.vscode/mcp.json` | `{"servers": {"safecut": {"type": "stdio", "command": "python", "args": ["/abs/path/safecut/mcp/server.py"]}}}` |

Set `SAFECUT_RUNNER` to use a different runner file (for example a repo's
own `.safecut/atomic_step.py`).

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
safecut/
├── AGENTS.md                          # protocol + rules for every agent (single source of truth)
├── CLAUDE.md                          # imports AGENTS.md, adds Claude Code specifics
├── PROMPT.md                          # copy-paste prompt for web chats (no terminal needed)
├── .claude/skills/safecut/
│   └── SKILL.md                       # the detailed workflow, portable name/description frontmatter
├── scripts/
│   ├── atomic_step.py                 # the runner: init / step / report (stdlib only)
│   ├── install.py                     # install into any repo: agents | claude | gemini | cursor | all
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
- `init` also measures the verification command: it counts the tests that ran
  (unittest, pytest, jest, vitest, mocha, cargo) and warns when none ran, when
  some were skipped, or when CI (GitHub Actions) runs a test or lint tool that
  `--verify` does not.
- `step` refuses to run outside `prune/*`, rejects oversized and unapproved
  HIGH-risk changes, runs verification with a hard timeout (killing the whole
  process tree), and rejects a green run that executed fewer tests than the
  last green run, or that leaves a removed function/class still named in code
  (`git grep` on the staged tree; mentions in docs are only listed in the
  report). It commits on success, and on failure runs
  `git reset --hard HEAD && git clean -fd`, then checks the tree really is clean.
- The report file is excluded from every step's staging and survives rollbacks.
- The session journal (`.git/safecut/<branch>/journal.jsonl`) lives inside
  `.git`, so it is never committed and never cleaned. The report is rendered
  from it, so statistics come from git, not from the agent's memory.

**Risk levels.**

| Level | Examples | Handling |
|---|---|---|
| LOW | unused imports, restating comments, `if False:` blocks | applied after plan approval |
| MEDIUM | deleting private functions, merging duplicate helpers, inlining wrappers | applied after plan approval |
| HIGH | anything public (`__all__`, exports, CLI flags, routes, config keys), dynamic dispatch, serialization | needs explicit per-item approval → `--approved` |

## Security Model

What safecut protects against, and what it does not:

- **A broken build.** Every change is verified before it is committed; a
  failure is rolled back. This is only as strong as your verification command.
- **Leaking secrets in a cleanup commit.** Before committing, the runner scans
  the lines a step *adds* (and the files it adds) for private keys, AWS,
  GitHub, OpenAI, Anthropic, Slack, Google and Stripe token formats, and for
  `.env` files (`.env.example` and similar templates are allowed). On a hit the
  step is rolled back with `BLOCKED_SECRET`; the journal and report keep only a
  masked preview. It is a regex safety net, not a secret scanner: it does not
  scan history or existing code, and it will miss formats it does not know. Use
  gitleaks or trufflehog for that.
- **Dangerous patterns** (`eval`/`exec`, `shell=True`, `verify=False`,
  `pickle.loads`, `yaml.load` without `SafeLoader`, SQL string building,
  hardcoded credentials) are **reported, never auto-fixed**: the agent lists
  them as `HIGH` under *Security Warnings (Manual Review)*. Spotting them is up
  to the agent's audit, so the list is best-effort.
- **Staying inside the repository.** The runner refuses to run outside a git
  work tree, and rejects a `--report` path or `--cwd` that resolves outside the
  repository root (or into `.git`). Rollback uses `git reset --hard` and
  `git clean -fd`, which only touch the repository.

> [!WARNING]
> `--verify` runs an arbitrary shell command, and test suites execute the
> project's code. Do not run safecut (or its tests) on a repository you do
> not trust without reading what that command will execute first — ideally in a
> container or VM.

## Limitations

- safecut is only as safe as your verification command. If a code path has
  no tests, removing it will "pass". Use the strongest fast check you have
  (tests + linter + type checker + build); `init` warns when the command looks
  weaker than CI or skips tests.
- The "still referenced" guard is a name search, not a type-checker: it misses
  names built at runtime (`getattr(obj, "handle_" + kind)`) and can object to an
  unrelated symbol with the same name (another class's method). Removed names
  shorter than 4 characters are not checked.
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
