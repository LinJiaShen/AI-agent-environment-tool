# agent-harness

[![CI](https://github.com/LinJiaShen/AI-agent-environment-tool/actions/workflows/ci.yml/badge.svg)](https://github.com/LinJiaShen/AI-agent-environment-tool/actions/workflows/ci.yml)

A Claude Code plugin that turns the rules you give AI coding agents into checks the machine enforces.

## Why

Agents that run for days on a real project repeat the same mistakes: they edit a repository they were told to treat as read-only, push without review, overwrite another agent's output, rewrite an archived report, cite a number without saying where it came from, or quietly re-try an idea that was already refuted. Writing the rule into a prompt or an `AGENTS.md` file helps for a while; the rule is forgotten once the context fills up.

agent-harness moves those rules out of prose and into hooks and checks that run on every tool call and at the end of every turn. A rule that matters is either enforced by code or it is not a rule.

## What it does

| Part | What it enforces |
|---|---|
| **Guard hooks** (PreToolUse) | No git and no writes in protected repositories; no `git push`; no heredocs in shell commands; no edits to archived reports; new files only in allowed places; an optional comment budget for code edits. Every block message ends with `Fix:` and the exact next step. |
| **Memory bank** (`docs/bank`) | Decisions (ADR), patterns and rules (PAT), architecture (ARC) and troubleshooting (TRB) as small files with required fields, an index and a `query` command. A PAT can carry a `trigger` / `action` / `rule` that the router hook turns into a block or a one-line reminder at the right tool call. |
| **Focus ledger** (`docs/CURRENT_FOCUS.md`, `docs/focus/`) | One row per active line of work. Status columns are generated from the reports, not typed by hand; an item that disappears must be moved to PARKED / DECIDED / DONE first. |
| **Report contract** (`docs/p2`) | Every report has a machine-readable `## Result` block (line, card, outcome, reason, evidence V/H/W, refuted) and an `## Owner decisions` list. A Stop hook refuses to end the turn while a report or the ledger is out of date. |
| **Shared run log** (`docs/RUN_LOG.tsv`) | Append-only, file-locked register of every run with build identity, input sha and outputs; `check` finds duplicates, missing outputs and two cards writing the same path. |
| **Dispatch log and card lint** | Every instruction sent to an agent is stored verbatim with a number; cards (task specs) are linted for missing time/run limits and statistical mistakes before they are written. |
| **Fail closed** | A hook that crashes or a broken config blocks the call (with a repair path for the hook files themselves) instead of silently letting it through. |

A project opts in by having an `agent_env.json`. In any other folder every hook exits 0 and does nothing.

## How it works

```mermaid
flowchart LR
    A[Agent tool call<br/>Bash, Edit, Write] --> H[hooks/hooks.json]
    S[Agent ends its turn] --> H
    H --> R[run_hook.py launcher<br/>fail closed, metrics]
    R --> G[Guard hooks<br/>push, protected repos,<br/>heredoc, archive, new files]
    R --> P[pat_router<br/>rules with a trigger]
    R --> T[Stop hooks<br/>bank_check, docs_freshness]
    G -->|block + Fix: line| A
    P -->|block or one-line reminder| A
    T -->|refuse to end turn| S
    P -.reads.-> B[(Memory bank<br/>docs/bank: ADR, PAT, ARC, TRB)]
    T -.checks.-> B
    T -.checks.-> F[(Focus ledger and reports<br/>CURRENT_FOCUS.md, docs/p2)]
    C[harness.py commands<br/>query, runlog, dispatch-sync,<br/>card lint, pat-lint] -.writes.-> B
    C -.writes.-> L[(Run log and dispatch log)]
```

Every hook runs through one launcher. It records each call in `.agent_state/metrics.jsonl`, and if a hook crashes or the config is broken it blocks the call instead of letting it through. Guard hooks and the rule router answer before the tool runs; the Stop hooks answer when the agent tries to end its turn, and only for problems the current session caused.

## Quick start

Requirements: Claude Code, `python` 3.9+ on PATH, Git Bash or PowerShell as the hook shell.

Install the plugin from a local clone:

```
git clone https://github.com/LinJiaShen/AI-agent-environment-tool.git agent-harness
claude plugin marketplace add ./agent-harness
claude plugin install agent-harness@agent-harness-local
```

Adopt a project (the first call is a dry run and writes nothing):

```
python agent-harness/tools/harness.py adopt <project dir>
python agent-harness/tools/harness.py adopt <project dir> --apply --protected <read-only repo>
```

Adopt never overwrites: existing files are skipped, and `CLAUDE.md` / `.gitignore` only get a marked block appended. Every date gate starts on the adoption day, so existing documents are not judged by the new rules. `--local-only` keeps the adopted files out of git.

Try the demo, a fictional project after one round of work (an agent compared humidity filters and wrote a report):

```
cd agent-harness/examples/demo-project
python ../../tools/harness.py docs-check
python ../../tools/harness.py bank-check
python ../../tools/harness.py open-items
```

Read `examples/demo-project/docs/p2/SMOOTHING_20261130.md` for the report format and `docs/CURRENT_FOCUS.md` for the generated ledger row.

## Commands

`python tools/harness.py <command>` (the `harness` skill prints the exact prefix at session start):

| command | purpose |
|---|---|
| `query "<path or topic>"` | search the memory bank before starting work |
| `bank-check`, `docs-check` | the checks the Stop hooks run; print every finding and the fix |
| `bank-index`, `report-index`, `pm-build --write` | regenerate the bank index, the report index and the ledger columns |
| `open-items` | everything still open: unchecked boxes, owner questions in reports, parked items |
| `runlog add / find / check` | the shared run log |
| `dispatch-sync` | number and store a dispatched instruction |
| `adopt`, `gen-settings` | set up a project; build its hook registration with absolute paths |
| `regress` | run the project's regression scripts |
| `pat-lint` | find two active pattern rules whose triggers overlap while one forbids what the other asks for; also unknown actions and unparsable triggers (`--pat-dir`, `--known`) |

The project is found from `CLAUDE_PROJECT_DIR`, else by walking up from the current directory to `agent_env.json`.

## Configuration (`agent_env.json`)

Required keys are written by `adopt`. Optional keys (absent = off or a neutral default):

| key | effect |
|---|---|
| `protected_repos` | repositories where git and writes are blocked (bypass files `ALLOW_PRODUCT_GIT`, `ALLOW_PRODUCT_WRITE` in `.agent_state/`) |
| `owner_name` | the name hook messages use for the human who approves bypasses and decisions |
| `comment_budget` | `true` turns on the comment-budget hook |
| `memory_snapshot` | `true` lets `sync-memory` copy the Claude memory directory into `docs/bank/memory` |
| `decision_line_pattern` | regex; a ledger line matching it must cite an existing ADR |
| `card_lint_rules` | extra card-lint rules to run (`R3`); R1, R4, R5, R6 always run (R6: a card file named `..._YYYYMMDD.md` dated 20261201 or later needs a `WRITES:` line of file globs) |
| `project_hooks`, `project_hook_runner` | the project's own hooks, registered by `gen-settings` |
| `push_rule_ref` | a rule ID appended to the git-push block message |

A key of the wrong type or a bad regex exits 2 (fail closed). Per-project state (bypass windows, hook metrics, caches) lives in `<project>/.agent_state/`, never in the plugin folder.

## Pinning a version

A project that must not follow the plugin's working tree can install it from its own marketplace pinned to a commit (`source: url`, `sha: <40 hex>`). Claude Code then runs the hooks from its cache copy of that commit, and upgrading is one explicit step. Each pinned commit needs a new `version` in `.claude-plugin/plugin.json`.

## Trust boundary

`bank-check` runs the adopting project's own `tools/graphify/graph_lib.py` and `tools/codemap/build.py` when they exist, and `regress` runs the project's regression scripts. Adopt only projects whose `tools/` you would run yourself.

## Layout

```
.claude-plugin/       plugin.json, marketplace.json
hooks/hooks.json      hook registration
skills/               harness and adopt skills
claude/hooks/         hook scripts, the run_hook.py launcher, hook unit tests
tools/                harness.py dispatcher; adopt, bank, focus, index, runlog, dispatch, regress, card_lint
tests/                run_selftests.py, acceptance scenarios, fixtures
examples/demo-project fictional adopted project that passes every check
```

## Tests

```
python tests/run_selftests.py
```

Runs every `test_*.py`, including the acceptance scenarios (new project, existing project, not adopted, broken config). CI runs them on Ubuntu and Windows with Python 3.10 and 3.12, and on Windows with 3.9. Current numbers and what each group of tests proves: [docs/TEST_RESULTS.md](docs/TEST_RESULTS.md).

## License

MIT, see [LICENSE](LICENSE).
