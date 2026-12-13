# Changelog

## 0.5.15 (2026-12-13)

The allow-list key in `agent_env.json` is renamed `push_allowlist`.

- `block_git_push`, `pat_router` and `comment_budget` read the list through `agent_locate.push_allowlist`; the key name of 0.5.14 is still read when `push_allowlist` is absent, so an existing `agent_env.json` keeps its behaviour.
- `agent_locate.file_target_in_allowlisted_repo` and `agent_locate.allowlisted_repo_cfg` replace the functions named after the old key.
- The block message and the README, architecture page and scope demo use the new key name.
- New tests: `tests/test_rule_scope.LegacyKey` (new key wins, old key is the fallback, old key still routes files); `test_block_git_push.PushTargets` uses the new key.

## 0.5.14 (2026-12-01)

Rule scope: project policy stays in the project, temporary rules end.

- `block_git_push` decides by the resolved target repository instead of refusing every push. Protected repositories and the agent workspace are always refused; an unresolved target (variable, alias, `cd $X`, not a repository) is refused. Worktrees resolve to their main repository. The message names the enforcement type, scope, reason and repair.
- `block_protected_git.git_invocations` exposes every git invocation and its targets; `analyse` is built on it.
- New optional allow-list key in `agent_env.json` (renamed `push_allowlist` in 0.5.15). Entries that overlap a protected repository or the workspace are ignored. `pat_router` and `comment_budget` skip file edits inside personal repositories.
- Memory bank entries may declare `scope: global | project | task`; `task` requires `task:`; `scope: session` is rejected. Only `active` entries are injected or routed, so a finished task rule is closed by setting `withdrawn`.
- Metrics lines carry `source` (`live` or `test`) and `session_id`; `block` and `error` lines carry `reason` (first stderr line, at most 200 characters, no tool payload).
- New tests: `test_block_git_push.PushTargets`, `tests/test_metricsid.py` (source, session, reason), `tests/test_rule_scope.py` (allow-listed repo routing, bank scope, withdrawn rules not injected, removed memory stays removed).
- `examples/scope_demo.py` (fictional repositories, real hooks) and `examples/bench_hooks.py` (hook latency); both run without network access.
- Docs: README rewritten with architecture, enforcement, classification, scope and governance diagrams and a limitations section; new `docs/ARCHITECTURE.md`; `docs/TEST_RESULTS.md` renamed to `docs/TEST_REPORT.md`.

## Fixes published after 0.5.13 without a version bump (commits b078628, e927bb6)

- The launcher recorded no `error` metric when the interpreter had installed its own `sys.excepthook` (Ubuntu's system Python). It now checks a marker that only the metrics hook sets.
- The protected-repository guard treated any `~` as a home path and let the call through, so a protected repository named by its Windows 8.3 short name was not blocked. Only a leading `~` is home now, and short names are expanded on Windows.
- The Stop scope check compared short and long path forms and blocked on findings caused by others.
- CI workflow, test report and README architecture diagram added.

## 0.5.13

- `runlog add --outputs` records output hashes; `runlog verify` re-hashes them; `runlog check` reports changed or missing outputs.
- `harness pat-lint` reports contradicting active PAT rules.
- Card lint R6: cards dated 2026-12-01 or later need a `WRITES:` line.

Earlier versions were not published separately.
