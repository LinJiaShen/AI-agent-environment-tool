# agent-harness

[![CI](https://github.com/LinJiaShen/AI-agent-environment-tool/actions/workflows/ci.yml/badge.svg)](https://github.com/LinJiaShen/AI-agent-environment-tool/actions/workflows/ci.yml)
![version](https://img.shields.io/badge/plugin-0.5.15-blue)
![python](https://img.shields.io/badge/python-3.9%20%7C%203.10%20%7C%203.12-blue)
![license](https://img.shields.io/badge/license-MIT-green)

A Claude Code plugin that turns the rules you give AI coding agents into checks the machine enforces.

Current version: **0.5.15** ([changelog](CHANGELOG.md)). Detailed design: [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md). Test evidence: [docs/TEST_REPORT.md](docs/TEST_REPORT.md).

## The problem

Agents that run for days on a real project repeat the same mistakes: they edit a repository they were told to treat as read-only, push without review, overwrite another agent's output, rewrite an archived report, cite a number without saying where it came from, or quietly re-try an idea that was already refuted. Writing the rule into a prompt or an `AGENTS.md` file helps for a while; the rule is forgotten once the context fills up.

Two quieter failures appear once rules are enforced at all:

- **A temporary instruction becomes a permanent rule.** "Freeze the pricing page during launch week" is right for one week. Stored as a rule with no end, it keeps blocking edits a month later.
- **One project's policy leaks into unrelated work.** A team policy like "agents never push" belongs to the team's repositories. Applied to everything, it also blocks the owner's own portfolio site, which has nothing to do with the team.

agent-harness moves rules out of prose and into hooks and checks that run on every tool call and at the end of every turn, and gives each rule a scope and a lifecycle so it applies where it should and stops when it should.

## What it does

| Part | What it enforces |
|---|---|
| **Guard hooks** (PreToolUse) | No git and no writes in protected repositories; `git push` only to repositories the owner listed; no heredocs in shell commands; no edits to archived reports; new files only in allowed places; an optional comment budget for code edits. Every block message says why and gives the repair step. |
| **Repository classification** | Each git target is resolved (`-C`, `--git-dir`, `--work-tree`, `GIT_DIR`, `cd`/`pushd`, nested shells, worktrees) and classed as protected, agent workspace, personal, or unknown. Unknown targets are refused. |
| **Memory bank** (`docs/bank`) | Decisions (ADR), patterns and rules (PAT), architecture (ARC) and troubleshooting (TRB) as small files with required fields, an index and a `query` command. Entries carry a status (`active`, `withdrawn`, `superseded-by`) and an optional scope (`global`, `project`, `task`). |
| **PAT router** | A PAT with a `trigger` / `action` / `rule` is turned into a block or a one-line reminder at the matching tool call, or into a line injected at session start. Only `active` rules are loaded. |
| **Focus ledger** (`docs/CURRENT_FOCUS.md`, `docs/focus/`) | One row per active line of work. Status columns are generated from the reports, not typed by hand; an item that disappears must be moved to PARKED / DECIDED / DONE first. |
| **Report contract** (`docs/p2`) | Every report has a machine-readable `## Result` block (line, card, outcome, reason, evidence V/H/W, refuted) and an `## Owner decisions` list. A Stop hook refuses to end the turn while a report or the ledger is out of date. |
| **Shared run log** (`docs/RUN_LOG.tsv`) | Append-only, file-locked register of every run with build identity, input sha and output hashes; `check` finds duplicates and changed or missing outputs, `verify` re-hashes them. |
| **Dispatch log and card lint** | Every instruction sent to an agent is stored verbatim with a number; cards (task specs) are linted for missing time/run limits, undeclared write paths and statistical mistakes. |
| **Metrics** | Every hook call writes one line: hook, tool, decision, `source` (`live` or `test`), `session_id`, and for a block the first line of the reason. |
| **Fail closed** | A hook that crashes or a broken config blocks the call (with a repair path for the hook files themselves) instead of silently letting it through. |

A project opts in by having an `agent_env.json`. In any other folder every hook exits 0 and does nothing.

## System architecture

```mermaid
flowchart LR
    A[Agent tool call<br/>Bash, Edit, Write] --> H[hooks/hooks.json]
    S[Agent ends its turn] --> H
    H --> R[run_hook.py launcher<br/>fail closed, metrics]
    R --> G[Guard hooks<br/>push, protected repos,<br/>heredoc, archive, new files]
    R --> P[pat_router<br/>rules with a trigger]
    R --> T[Stop hooks<br/>bank_check, docs_freshness]
    G -->|block + repair step| A
    P -->|block or one-line reminder| A
    T -->|refuse to end turn| S
    P -.reads active rules.-> B[(Memory bank<br/>docs/bank: ADR, PAT, ARC, TRB)]
    T -.checks.-> B
    T -.checks.-> F[(Focus ledger and reports<br/>CURRENT_FOCUS.md, docs/p2)]
    C[harness.py commands<br/>query, runlog, dispatch-sync,<br/>card lint, pat-lint] -.writes.-> B
    C -.writes.-> L[(Run log and dispatch log)]
    R -.one line per call.-> M[(.agent_state/metrics.jsonl)]
```

Every hook runs through one launcher. It records each call, and if a hook crashes or the config is broken it blocks the call instead of letting it through. Guard hooks and the rule router answer before the tool runs; the Stop hooks answer when the agent tries to end its turn, and only for problems the current session caused.

## Tool-call enforcement

```mermaid
sequenceDiagram
    participant Agent
    participant CC as Claude Code
    participant L as run_hook.py
    participant Hook as guard hook / pat_router
    Agent->>CC: Bash "git -C ../site push"
    CC->>L: PreToolUse JSON on stdin
    L->>L: find agent_env.json (none: exit 0, hook silent)
    L->>Hook: run with project paths set
    alt rule matches
        Hook-->>L: exit 2, "BLOCKED ... reason ... Repair: ..."
        L-->>CC: exit 2
        CC-->>Agent: call refused, reason shown
    else no rule matches
        Hook-->>L: exit 0
        CC->>CC: run the command
    end
    L->>L: metrics line: decision, source, session_id, reason
```

## Repository classification for `git push`

```mermaid
flowchart TD
    C[git push command] --> R{target resolved?<br/>-C, --git-dir, GIT_DIR, cd, worktree}
    R -->|no: $VAR, alias, unknown cwd| B1[BLOCK: target could not be resolved]
    R -->|yes| G{inside a git repository?}
    G -->|no| B2[BLOCK: not a repository]
    G -->|yes| P{protected repo?}
    P -->|yes| B3[BLOCK: protected]
    P -->|no| W{the agent workspace itself?}
    W -->|yes| B4[BLOCK: agent repo is local only]
    W -->|no| L{inside a push_allowlist entry?}
    L -->|no| B5[BLOCK: not listed]
    L -->|yes| OK[ALLOW]
```

Protected and workspace checks come first, so a `push_allowlist` entry that sits above a protected repository does not open it. File edits inside a personal repository skip the project's PAT rules and comment budget; the protected-repository write guard still applies everywhere.

## Rule scope and lifecycle

```mermaid
stateDiagram-v2
    [*] --> session: owner says it in chat
    session --> [*]: session ends (never stored in the bank)
    [*] --> active: PAT written with scope global / project / task
    active --> withdrawn: task finished or rule retired
    active --> superseded: replaced by a newer PAT
    withdrawn --> [*]
    superseded --> [*]
    note right of active
        only active rules are injected
        or routed to tool calls
    end note
```

| scope | lives in | ends |
|---|---|---|
| `session` | the conversation only | when the session ends; `bank-check` rejects `scope: session` in the bank |
| `task` | a PAT with `scope: task` and `task: <name>` | when its status is set to `withdrawn` |
| `project` | a PAT in this project's bank | when withdrawn or superseded; never applied to `push_allowlist` |
| `global` | a PAT marked global | when withdrawn or superseded |

**Fictional example.** The team behind *orchard-firmware* adopts the harness in its agent workspace *orchard-agent*. `orchard-firmware` is listed in `protected_repos`; the owner's own site `my-portfolio` is listed in `push_allowlist`. During launch week the owner adds `PAT-0901 scope: task, task: launch-week` ("freeze the pricing page"). The output below is from `python examples/scope_demo.py`, which runs the real hooks against temporary repositories:

```
1. Push to the protected repository
  $ git -C <tmp>/orchard-firmware push origin main
    -> BLOCKED
    BLOCKED by hook block_git_push.py [hard enforcement, scope: target repo]: <tmp>/orchard-firmware is a protected repo. Rule (push policy): only repos listed in agent_env.json push_allowlist may be pushed; protected repos and the agent repo never. Repair: the owner adds the personal repo root to push_allowlist, or pushes it in person.

2. Push to a configured personal repository
  $ git -C <tmp>/my-portfolio push origin main
    -> ALLOWED

3. Push whose target cannot be resolved
  $ cd $REPO && git push
    -> BLOCKED
    BLOCKED by hook block_git_push.py [hard enforcement, scope: target repo]: push target could not be resolved. ...

4. Push to a repository nobody listed
  $ git push
    -> BLOCKED
    BLOCKED by hook block_git_push.py [hard enforcement, scope: target repo]: <tmp>/side-project is not listed in agent_env.json push_allowlist. ...

5. A temporary task rule, then the task ends
  status: active    -> injected into the session: True
  status: withdrawn -> injected into the session: False
```

## Memory bank and PAT router

The bank is a folder of small Markdown files with YAML front matter. `harness query "<path or topic>"` returns the entries that mention a file or topic, so an agent reads the relevant decisions before it reads code. `bank-check` validates every entry (required fields, status, scope, links that resolve) and blocks the end of a turn while the bank is behind the repository.

A PAT can also carry three fields that make it executable:

```yaml
trigger: Write :: path~docs/p2/.*\.md$    # tool regex, then field~regex conditions (cmd, path, content, any); or: session
action: remind                            # block or remind
rule: every number in a report names the tool and input file that produced it
```

(This is `PAT-0001` of the demo project.)

`pat_router` loads only `active` PATs, matches each tool call against the triggers, and blocks or adds a one-line reminder. `harness pat-lint` reports two active rules whose triggers overlap while one forbids what the other requires.

## Task and report governance

```mermaid
flowchart LR
    Card[Task card<br/>limits, WRITES:, owner approval line] -->|card lint| Dispatch[dispatch-sync<br/>numbered, stored verbatim]
    Dispatch --> Agent[Agent works]
    Agent -->|runlog add, output hashes| Run[(RUN_LOG.tsv)]
    Agent --> Report[Report in docs/p2<br/>## Result, ## Owner decisions]
    Report -->|pm-build| Ledger[CURRENT_FOCUS.md<br/>generated columns]
    Report -->|docs_freshness Stop hook| Gate{report and ledger<br/>up to date?}
    Gate -->|no| Agent
    Gate -->|yes| Done[turn may end]
```

## Test evidence

24 test files, 254 `unittest` cases plus 52 end-to-end acceptance checks, run on 2026-12-01 against this repository (full table in [docs/TEST_REPORT.md](docs/TEST_REPORT.md)):

| platform | Python | result |
|---|---|---|
| Windows 11 | 3.9.13 | 24 / 24 files pass |
| Windows 11, TEMP on an 8.3 short path | 3.12.7 | 24 / 24 files pass |
| Ubuntu 22.04 (WSL2) | 3.10.12 | 24 / 24 files pass |
| Hosted CI | Ubuntu and Windows × 3.10, 3.12; Windows × 3.9 | see the CI badge |

Representative acceptance scenarios: a new project, an existing project, a folder that never adopted the plugin (every hook silent), and a broken config (every blocking hook fails closed).

Hook latency on the Windows machine above (`python examples/bench_hooks.py`, 30 runs each, one Python process per hook call as Claude Code runs them): median 50 to 74 ms, p90 53 to 76 ms. Classifying a push target inside the process takes about 0.1 ms; almost all of the cost is starting Python. These are single-machine numbers, not a performance claim.

## Trust boundary and limitations

- **Not a sandbox.** The hooks see the tool calls Claude Code reports to them. They are not an operating-system security boundary; a process the agent starts can do anything the user account can.
- **An agent that can edit its own configuration can weaken enforcement.** `agent_env.json`, the hook files, the bypass files in `.agent_state/` and the plugin pin are ordinary files. Protect them with review and version control.
- **Approval in chat is not authenticated by the hooks.** When the owner says "yes" in the conversation, no hook can verify who said it. Bypass windows (`ALLOW_*` files) are created by whoever can write the folder.
- **`push_allowlist` is not permission to publish.** It only means the push hook will not refuse that repository. Whether the content may be released outside the project is a separate decision for its owner.
- **Bash routing is static analysis.** Targets built from variables, aliases, `eval`, command substitution or scripts are not resolved. The push hook refuses those; other guards allow them and say so in their documented limits.
- **Project tools run as you.** `bank-check` runs the adopting project's own `tools/graphify/graph_lib.py` and `tools/codemap/build.py` when they exist, and `regress` runs the project's regression scripts. Adopt only projects whose `tools/` you would run yourself.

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

Try the demos:

```
python agent-harness/examples/scope_demo.py
cd agent-harness/examples/demo-project
python ../../tools/harness.py docs-check
python ../../tools/harness.py bank-check
python ../../tools/harness.py open-items
```

`demo-project` is a fictional project after one round of work (an agent compared humidity filters and wrote a report). Read `examples/demo-project/docs/p2/SMOOTHING_20261130.md` for the report format and `docs/CURRENT_FOCUS.md` for the generated ledger row.

## Commands

`python tools/harness.py <command>` (the `harness` skill prints the exact prefix at session start):

| command | purpose |
|---|---|
| `query "<path or topic>"` | search the memory bank before starting work |
| `bank-check`, `docs-check` | the checks the Stop hooks run; print every finding and the fix |
| `bank-index`, `report-index`, `pm-build --write` | regenerate the bank index, the report index and the ledger columns |
| `open-items` | everything still open: unchecked boxes, owner questions in reports, parked items |
| `runlog add / find / check / verify` | the shared run log |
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
| `push_allowlist` | the owner's independent repositories: `git push` is allowed only into these, and PAT rules and the comment budget skip file edits there. Entries inside a protected repository or the agent workspace are ignored. Absent = no repository may be pushed. |
| `owner_name` | the name hook messages use for the human who approves bypasses and decisions |
| `comment_budget` | `true` turns on the comment-budget hook |
| `memory_snapshot` | `true` lets `sync-memory` copy the Claude memory directory into `docs/bank/memory`; a memory deleted at the source is removed from the snapshot |
| `decision_line_pattern` | regex; a ledger line matching it must cite an existing ADR |
| `card_lint_rules` | extra card-lint rules to run (`R3`); R1, R4, R5, R6 always run (R6: a card file named `..._YYYYMMDD.md` dated 20261201 or later needs a `WRITES:` line of file globs) |
| `project_hooks`, `project_hook_runner` | the project's own hooks, registered by `gen-settings` |
| `push_rule_ref` | a rule ID appended to the git-push block message |

A key of the wrong type or a bad regex exits 2 (fail closed). Per-project state (bypass windows, hook metrics, caches) lives in `<project>/.agent_state/`, never in the plugin folder.

## Pinning a version

A project that must not follow the plugin's working tree can install it from its own marketplace pinned to a commit (`source: url`, `sha: <40 hex>`). Claude Code then runs the hooks from its cache copy of that commit, and upgrading is one explicit step. Each pinned commit needs a new `version` in `.claude-plugin/plugin.json`.

## Layout

```
.claude-plugin/        plugin.json, marketplace.json
hosted-CI workflow folder   CI
hooks/hooks.json       hook registration
skills/                harness and adopt skills
claude/hooks/          hook scripts, the run_hook.py launcher, hook unit tests
tools/                 harness.py dispatcher; adopt, bank, focus, index, runlog, dispatch, regress, card_lint, pat_lint
tests/                 run_selftests.py, acceptance scenarios, fixtures
examples/demo-project  fictional adopted project that passes every check
examples/scope_demo.py repository and rule-scope demonstration
examples/bench_hooks.py hook latency measurement
docs/                  ARCHITECTURE.md, TEST_REPORT.md, report spec
```

## Tests

```
python tests/run_selftests.py
```

Runs every `test_*.py`, including the acceptance scenarios. CI runs them on Ubuntu and Windows with Python 3.10 and 3.12, and on Windows with 3.9, then runs the scope demo and the demo-project checks.

## License

MIT, see [LICENSE](LICENSE).
