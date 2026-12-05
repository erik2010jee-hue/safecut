# AGENTS.md — safecut

Instructions for any AI coding agent (Codex CLI, Gemini CLI, Cursor, Windsurf,
GitHub Copilot, Claude Code, …) working in this repository or using
safecut to clean up another one. Claude-specific tips live in `CLAUDE.md`;
the detailed step-by-step workflow lives in
`.claude/skills/safecut/SKILL.md`.

## Project overview

safecut removes dead, duplicated and redundant code **one verified commit
at a time**. An agent proposes and makes edits; the runner
`scripts/atomic_step.py` verifies each edit, commits it on success and rolls it
back (`git reset --hard HEAD && git clean -fd`) on failure.

| Path | What it is |
|---|---|
| `scripts/atomic_step.py` | The runner: `init` / `step` / `report`. Python 3.8+, standard library only. |
| `scripts/install.py` | Installs the runner (`.safecut/atomic_step.py`) and skill/rules into another repo (`--target agents\|claude\|gemini\|cursor\|all`); appends a block to that repo's `AGENTS.md` / `CLAUDE.md`, never overwrites them. |
| `PROMPT.md` | Copy-paste prompt for web chats (no terminal): same protocol, the user runs the checks. |
| `scripts/run_demo.py` | Scripted end-to-end demo in a sandbox copy of `examples/messy_demo`. |
| `.claude/skills/safecut/SKILL.md` | The cleanup workflow (portable `name` + `description` frontmatter). |
| `mcp/` | Optional MCP server exposing `prune_init`, `prune_step`, `prune_report`. |
| `examples/messy_demo/` | Intentionally messy fixture. **Do not clean it up** — the clutter is the point. |
| `tests/` | unittest suite. |

## Setup and test commands

```bash
python -m unittest discover -s tests -v                          # full suite (needs git)
cd examples/messy_demo && python -m unittest discover -s tests   # demo fixture
python scripts/run_demo.py                                       # end-to-end demo
pip install -r mcp/requirements.txt                              # only for the MCP server
```

Run the full suite before every commit. All tests must pass.

## Cleanup protocol (mandatory for any prune / dead-code task)

The runner is `scripts/atomic_step.py` in this repo, or `.safecut/atomic_step.py`
in a repo where safecut was installed. Over MCP, use the `prune_init`,
`prune_step` and `prune_report` tools instead — same rules.

1. **Preconditions.** Clean working tree (`git status --porcelain` empty) and a
   known verification command (tests + lint/build). If either is missing, stop
   and ask the user. Never stash, commit or discard the user's work yourself.
2. **Branch.** `python <runner> init --verify "<cmd>"` — if the result has
   `warnings` (no tests ran, skipped tests, weaker than CI), show them to the
   user and agree on a stronger command before going on. It checks the baseline is
   green and creates `prune/cleanup-<YYYY-MM-DD>`. Never work on `main`.
3. **Read-only audit.** Edit nothing. Find unused imports, unused private
   functions, dead branches, duplicated helpers, pass-through wrappers,
   comments that restate code, commented-out code, unused files. Before calling
   anything unused, search for dynamic use: `getattr`/reflection, string-built
   names, registries, decorators, entry points, `__all__` / package exports.
   **Security Warnings (report only).** Also note hardcoded passwords/tokens/keys,
   `eval()`/`exec()`, `subprocess` with `shell=True`, `verify=False`,
   `pickle.loads` / `yaml.load` without `SafeLoader`, and SQL built by string
   concatenation. **Never change these automatically** and never put them in the
   plan; list them separately (location, pattern, note — never a secret's value)
   and pass each to the report with `--security`, where they appear as `HIGH`
   under `Security Warnings (Manual Review)`.
4. **Plan with risk levels** — present a table (ID, risk, file, change,
   evidence) and **wait for the user's approval**:
   - `LOW` — mechanical, cannot change behaviour;
   - `MEDIUM` — deletes private units or repoints call sites;
   - `HIGH` — public API (exports, CLI flags, routes, config keys, serialized
     formats), dynamic dispatch, or uncertain. Needs explicit per-item approval.
5. **Atomic loop.** For each approved candidate: edit only that candidate, then
   `python <runner> step --verify "<cmd>" --message "prune: …" --risk <LEVEL> --id <C#>`
   (`--approved` only for user-approved HIGH items). Read `status`:
   `COMMITTED` → next; `REVERTED` → note the reason, move on, never fix forward;
   `REJECTED` → read `reason`: split an oversized change; for "fewer tests ran"
   or "still used in …" drop the candidate or ask the user (re-run with
   `--approved` only after they confirm); `BLOCKED_SECRET` → the change added a
   likely secret and was rolled back: tell the user, don't retry;
   `ERROR` → stop and report.
6. **Report.** `python <runner> report --files-scanned <N> --candidates <M> --commit`
   (plus `--security "path:line | pattern | note"` per warning)
   writes and commits `PRUNE_REPORT.md`. Summarize for the user. Never push or merge.

### Hard rules

- At most **one candidate's edits** uncommitted at any time; no bulk or repo-wide edits.
- The runner owns git during a cleanup: never `git commit`/`reset`/`clean`/`stash`/`push` by hand.
- Never modify tests, CI, lockfiles or the verification command to get a step through.
- Never edit safecut's own files (`.safecut/`, skill/rule files, `PRUNE_REPORT.md`) in a step.
- Changing public API without marking it `HIGH` is forbidden.
- Three `REVERTED` steps in a row → pause and ask the user.

## Code style (for changes to safecut itself)

- `scripts/atomic_step.py` stays a single file with **no third-party imports**; the MCP layer is the only place allowed to depend on `mcp`.
- Type hints, small functions, Python 3.8 compatible; no comments that restate the code.
- Every behaviour change needs a test under `tests/`.
- Commit messages: imperative, `area: what and why` (e.g. `runner: roll back when staging fails`).
