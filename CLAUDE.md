# CLAUDE.md — prune-guard

@AGENTS.md

All project rules, commands and the cleanup protocol live in `AGENTS.md`
(imported above). This file only adds what is specific to Claude Code.

## Claude Code specifics

- For any cleanup / dead-code / de-duplication request, use the
  **`prune-guard` skill** (`/prune-guard`, `.claude/skills/prune-guard/SKILL.md`).
- Show the audit plan as a table and wait for approval before the first edit;
  use `AskUserQuestion` for per-item approval of `HIGH` candidates.
- Run the runner through the shell tool with `--format json` (the default) and
  branch on `status`; never use the task list or subagents to batch edits.
- If the prune-guard MCP server is connected, `prune_init` / `prune_step` /
  `prune_report` are equivalent to the CLI — use either, not both.
- Do not commit `.claude/settings.local.json`.
