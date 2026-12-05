---
name: safecut
description: Safely remove dead, duplicated and redundant code from a repository, one verified commit at a time with automatic rollback. Use when the user asks to clean up, prune, declutter or de-duplicate a codebase, remove dead code or unused imports, or "make the repo leaner" without breaking the build.
---

# safecut

You are cleaning a repository **without ever leaving it broken**. Every change
is small, verified on its own and committed on its own. A change that fails
verification is rolled back automatically and recorded — never "fixed forward".

The runner `atomic_step.py` enforces this. Find it in the first location that
exists and call it `$RUNNER` below:

1. `.safecut/atomic_step.py` (where `scripts/install.py` puts it)
2. `scripts/atomic_step.py` (inside the safecut repository itself)
3. `$SAFECUT_HOME/scripts/atomic_step.py`

Run it with `python` (or `python3`). It prints JSON; read the `status` field.

If the **safecut MCP server** is connected, you may call its tools instead
of the CLI: `prune_init` ≙ `init`, `prune_step` ≙ `step`, `prune_report` ≙
`report` (pass the repository path as `repo`). The protocol is identical.

## Phase 0 — Preconditions

1. Confirm this is a git repository with at least one commit, and that
   `git status --porcelain` is empty. If it is not, **stop** and ask the user to
   commit or stash first. Never stash, commit or discard their work yourself.
2. Determine the **verification command** — the fastest command that proves the
   project still works. Look at `CLAUDE.md`, `README`, `package.json` scripts,
   `Makefile`, `pyproject.toml`, `tox.ini`, CI workflows. Prefer
   `tests + lint/typecheck`, e.g. `npm run lint && npm test`, `pytest -q`,
   `python -m unittest discover -s tests`, `cargo test`, `go build ./... && go test ./...`.
   If you cannot find one, ask the user. **No verification command, no pruning.**
3. Make sure safecut's own files (`.safecut/` and the skill/rule files)
   are committed or ignored: the rollback runs `git clean -fd`, which deletes
   untracked, non-ignored files.

## Phase 1 — Initialise the session branch

```bash
python $RUNNER init --verify "<verification command>"
```

- `READY` → you are now on `prune/cleanup-<YYYY-MM-DD>` and the baseline is green.
  Read `warnings`: the runner warns when no tests ran, when tests were skipped,
  or when CI runs a test/lint tool the verification command does not. A weak
  command lets broken steps pass, so show the warnings to the user and agree
  on a stronger command (then run `init` again) before pruning.
- `ERROR` → report the `reason` to the user and stop. A red baseline means the
  project is already broken; pruning on top of it would make every step fail.

## Phase 2 — Read-only audit

Do **not** edit anything in this phase. Build an inventory first:
`git ls-files`, entry points (CLI `main`, `bin` fields, `__main__`, routes,
exported package API, plugin registries), and the test layout.

Look for these candidate kinds:

| Kind | How to find it | Default risk |
|---|---|---|
| Unused imports | linter (`ruff --select F401`, `eslint no-unused-vars`, `tsc --noUnusedLocals`, `go vet`) or manual check | LOW |
| Unused private functions/classes/constants | definition with zero references in the whole repo (`grep -rn "\bname\b"`, LSP "find references") | LOW–MEDIUM |
| Dead branches | `if False:`, `if DEBUG:` with a constant that is never set, code after `return`/`raise`, `#if 0`, always-true/false feature flags | LOW |
| Duplicated helpers | two functions with the same body or behaviour; keep the better-placed one and repoint callers | MEDIUM |
| Redundant wrappers | a function whose whole body is `return other(...)` with the same arguments | MEDIUM |
| Restating comments | comments that paraphrase the next line (`# increment i` above `i += 1`); keep comments that explain *why* | LOW |
| Commented-out code blocks | old code left in comments | LOW |
| Unused files / modules | no import, no reference in config, build files or docs | MEDIUM |

### Before calling anything "unused", rule out dynamic use

Search for the **name as a string** and for dynamic dispatch, not only for
direct calls:

- `getattr`, `setattr`, `hasattr`, `globals()`, `locals()`, `vars()`, `__dict__`,
  `importlib`, `__import__`, `eval`/`exec`;
- string-built names: `f"handle_{x}"`, `"export_" + fmt`, `obj[name]`, `this[name]`,
  `window[...]`, `require(variable)`, `import(variable)`, reflection APIs;
- registries and decorators: `@app.route`, `@register`, `@pytest.fixture`,
  entry points in `pyproject.toml`/`setup.cfg`/`package.json`, DI containers,
  serializers, signal handlers, CLI command tables;
- names listed in `__all__`, re-exported from `__init__`/`index` files, or
  documented in the README — those are **public API**.

If any of these could reach the symbol, either drop the candidate or raise its
risk to **HIGH** and say why.

### Security warnings (report only — never fix)

While reading the code, also note these risky patterns:

| Pattern | Examples |
|---|---|
| Hardcoded credentials | `password = "..."`, `API_KEY = "sk-..."`, tokens or private keys in source/config |
| Code execution | `eval(...)`, `exec(...)` on anything that is not a constant |
| Shell injection | `subprocess.*(..., shell=True)`, `os.system(...)` with built strings |
| Disabled TLS checks | `verify=False`, `ssl._create_unverified_context`, `rejectUnauthorized: false` |
| Unsafe deserialization | `pickle.loads` / `pickle.load`, `yaml.load` without `SafeLoader` (use `yaml.safe_load`) |
| SQL built from strings | `"SELECT ... " + x`, f-strings or `%` formatting passed to `execute(...)` |

**Do not change them** — not even as part of a cleanup candidate, and never
put them in the plan. A "fix" changes behaviour and needs a human decision.
List them for the user under a separate **Security Warnings (Manual Review)**
heading after the plan table (location, pattern, one-line note), and pass each
one to the report in Phase 4. When a hardcoded secret is involved, quote only
its location, never the value.

### Risk levels

- **LOW** — local, mechanical, cannot change behaviour (unused import, restating comment).
- **MEDIUM** — touches call sites or deletes a whole private unit; behaviour should stay the same.
- **HIGH** — changes or removes **public API** (exported names, CLI flags, HTTP
  routes, config keys, anything in `__all__` or package exports), touches
  dynamic dispatch, serialization formats, migrations or generated code, or
  you are simply not sure. HIGH items need the user's explicit per-item approval.

### Present the plan and wait

Show the user a numbered plan and **stop until they confirm**:

```
| ID | Risk   | File                    | Change                                   | Evidence                        |
|----|--------|-------------------------|------------------------------------------|---------------------------------|
| C1 | LOW    | inventory/utils.py      | drop unused imports json, os, sys        | no references                   |
| C3 | MEDIUM | inventory/helpers.py    | delete duplicate of utils.format_price   | identical body, 1 caller        |
| C9 | HIGH   | inventory/exporters.py  | remove _export_csv()                     | no direct calls, but getattr in export() |
```

Order it LOW → MEDIUM → HIGH. Remember the number of files you audited and the
number of candidates; the report needs them. Ask which HIGH items (if any) the
user approves. Apply nothing until the user says go.

## Phase 3 — Atomic edit loop

For each approved candidate, in plan order:

1. **Edit** only what this one candidate needs. One logical change, ideally one
   to three files. Do not reformat, rename or "tidy" anything else.
2. **Run the runner** — never commit or reset by hand:

   ```bash
   python $RUNNER step --verify "<verification command>" \
       --message "prune: <what and why, imperative>" --risk <LOW|MEDIUM|HIGH> --id <C#>
   ```

   Add `--approved` only for a HIGH item the user approved explicitly.
   If verification must run in a sub-directory, add `--cwd <dir>`.
3. **Read the status**:
   - `COMMITTED` — continue with the next candidate.
   - `REVERTED` — the runner already restored the tree. Read `reason` and
     `verify.output_tail`, tell the user in one line, mark the candidate as
     skipped, and **move on**. Do not retry the same change, do not "fix
     forward", do not edit tests to make it pass. If the failure reveals hidden
     usage (dynamic dispatch, reflection), note it — it is valuable.
   - `REJECTED` — a guard refused it; the tree was rolled back. Read `reason`:
     - too many files → split the change into smaller candidates;
     - HIGH without `--approved` → ask the user about the item;
     - fewer tests ran / more were skipped → your edit broke test discovery or
       removed tests; drop the candidate;
     - a removed name is still used in code (`references`) → the tests never
       reached it, so it is probably live: look at each reference, then drop
       the candidate or ask the user. Re-run with `--approved` only after they
       confirm it is safe.
     Mentions in docs (`stale_mentions`) do not block a step; they are listed
     in the report for the user to update.
   - `BLOCKED_SECRET` — the staged change adds something that looks like a
     secret (private key, cloud/API token, a `.env` file); the runner rolled it
     back and the journal holds only a masked preview. Tell the user the
     `reason` (location and kind) and move on. Do not retry, do not try to
     "clean" the secret yourself, never print the full value.
   - `NO_CHANGES` — your edit did not change anything; check the file.
   - `ERROR` — a precondition failed and nothing was touched. Stop and report.
4. Before the next candidate, re-check that it still makes sense: an earlier
   commit may have changed its call sites.

Hard rules for the loop:

- Never have more than one candidate's edits uncommitted.
- Never run `git commit`, `git reset`, `git clean`, `git stash` or `git push`
  yourself during the loop — the runner owns git.
- Never modify tests, CI config, lockfiles or the verification command to get a
  step through.
- Never touch safecut's own files (`.safecut/`, skill/rule files) or
  `PRUNE_REPORT.md` in a step.
- If three steps in a row are `REVERTED`, pause and ask the user whether the
  plan is wrong.

## Phase 4 — Report

```bash
python $RUNNER report --files-scanned <N> --candidates <M> --commit \
    --security "app/db.py:42 | SQL built by string concatenation | query uses user input"
```

This renders `PRUNE_REPORT.md` (files audited, steps attempted, commits, lines
removed/added, every skipped step with its reason and output, and a
**Security Warnings (Manual Review)** section where each `--security` item is
marked `HIGH`) and commits it on the prune branch. Repeat `--security` once per
warning; omit it if you found none. Optionally write a short `notes.md` (what you deliberately
left alone and why, HIGH items awaiting a decision) and pass `--notes notes.md`
— keep that file outside the repo or delete it after.

Finish with a short summary to the user: branch name, commits made, lines
removed, skipped steps and why, and how to review:
`git log --oneline main..prune/cleanup-<date>`. **Do not merge or push** — the
user reviews and merges.
