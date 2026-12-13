# Test report

Status on 2026-12-01, plugin version 0.5.14. Every number below comes from running this repository's own tests: `python tests/run_selftests.py`, the per-file `unittest` summaries, `examples/scope_demo.py`, `examples/bench_hooks.py` and the demo-project checks. CI runs the same tests on every push ([workflow](../.github/workflows/ci.yml), [runs](https://github.com/LinJiaShen/AI-agent-environment-tool/actions/workflows/ci.yml)).

0.5.15 re-run on 2026-12-13: Windows 11, Python 3.9.13, `python tests/run_selftests.py` 24 pass, 0 fail; `examples/scope_demo.py` and the three demo-project checks (`docs-check`, `bank-check`, `open-items`) exit 0. The other platforms below were not re-run for 0.5.15; the numbers in the tables are from 0.5.14.

## Summary

| Platform | Python | Test files | Result |
|---|---|---|---|
| Windows 11 | 3.9.13 | 24 | 24 pass, 0 fail (about 40 s) |
| Windows 11, TEMP on an 8.3 short path | 3.12.7 | 24 | 24 pass, 0 fail |
| Ubuntu 22.04 (WSL2) | 3.10.12 | 24 | 24 pass, 0 fail |

CI matrix: Ubuntu and Windows with Python 3.10 and 3.12, plus Windows with Python 3.9 (the current Ubuntu runner image no longer offers 3.9). macOS is not tested.

The 24 files hold 254 `unittest` cases, 52 end-to-end acceptance checks, and three script-style self-tests that print their own pass line.

## What is covered

| Area | Files | Cases | What the tests prove |
|---|---|---|---|
| Guard hooks | `claude/hooks/test_block_*.py`, `test_guard_*.py` | 72 + heredoc self-test | git and writes in protected repositories, heredocs, archive edits and new top-level folders are blocked with a repair step; harmless calls pass; a protected repository named by its Windows short or long name is the same repository |
| Repository classification and push | `claude/hooks/test_block_git_push.py` | 11 (in the 72 above) | push allowed into a listed personal repository (directly, from a subfolder, via `-C`, `cd`, a worktree, `bash -c`); refused for protected repositories, the agent workspace, unlisted repositories, plain folders, unknown cwd, `cd $X`, aliases, and a chain where one target is protected; a personal entry above protected repositories does not open them; `git init`, `add`, `commit`, `status` never blocked; the block message names the reason and the repair |
| Rule scope and lifecycle | `tests/test_rule_scope.py` | 7 | edits inside a personal repository skip project rules; protected or workspace paths can never be personal; `scope: session` is rejected and `scope: task` needs a task name; only `active` rules reach the session (withdrawn and superseded do not); a memory removed at the source stays removed from the snapshot |
| Metrics | `tests/test_metricsid.py`, `tests/test_hookinput.py` | 18 | every hook call is recorded with its tool-use id; payloads with a `session_id` are `live`, others `test`; blocks carry the first line of the reason and no payload; hook inputs can be restored after the fact |
| Fail closed | `tests/test_failclosed.py`, `tests/test_harnessfix.py` | 30 | a hook that crashes on import or at run time blocks the call and is counted as `error`; read-only tools and edits to the hook files themselves still pass so the hook can be repaired |
| Stop hooks | `tests/test_stopscope.py`, `claude/hooks/test_docs_freshness_result.py` | 22 + self-test | the end-of-turn checks block only on findings the current session caused, and report every finding with a fix |
| Comment budget | `tests/test_comment_*.py` | 17 | new code comments are limited to a whitelist of prefixes; the hook announces itself once |
| Card lint and declared writes | `tools/test_card_lint.py`, `tests/test_card_writes_hook.py` | 22 | task cards need time and run limits; cards from 2026-12-01 on must declare the files they will write |
| Rule contradictions | `tools/test_pat_lint.py` | 12 | two active rules whose triggers overlap while one blocks what the other requires are reported with both ids |
| Run log | `tools/runlog/test_runlog*.py` | 10 | append-only, file-locked log; output files are hashed at `add` and re-hashed by `verify` |
| Focus ledger | `tools/focus/test_*.py` | 5 + self-test | ledger columns are generated from reports; open items are listed in full |
| Adopt and project tools | `tests/test_l07_init.py`, `claude/hooks/test_project_tools.py` | 39 | adopting a project never overwrites files; generated hook settings match what is installed |
| Acceptance scenarios | `tests/test_plugin_acceptance.py` | 52 checks | four projects run through the real hook launcher: a new project, an existing project, a folder that never adopted the plugin (every hook silent), and a broken config (every blocking hook fails closed) |

`examples/scope_demo.py` prints the five scope scenarios shown in the README (protected push blocked, personal push allowed, unresolved target blocked, unlisted repository blocked, withdrawn task rule no longer injected). The demo project passes `docs-check`, `bank-check` and `open-items` with exit code 0.

## Hook latency

`python examples/bench_hooks.py` on the Windows 11 machine above, Python 3.9.13, 30 runs per row, one Python process per hook call through `run_hook.py` against a copy of the demo project:

| hook | median ms | p90 ms | max ms |
|---|---|---|---|
| `block_git_push.py`, push to an unlisted repository (blocked) | 53.8 | 59.0 | 64.3 |
| `block_protected_git.py`, `git status` | 50.1 | 53.3 | 69.7 |
| `pat_router.py`, harmless Bash call | 51.2 | 52.5 | 60.1 |
| `docs_freshness.py`, end of turn | 65.0 | 68.8 | 72.3 |
| `bank_check.py`, end of turn | 74.0 | 76.1 | 76.7 |

Classifying one push target inside the process (`push_refusal`) takes a median of 0.102 ms over 5 × 200 calls, so almost all of the per-call cost is starting Python. The demo project is small; Stop hooks on a large bank take longer. These numbers describe one machine and are not a performance claim.

## Found while preparing CI

- On Ubuntu's system Python the first Linux run failed 4 fail-closed cases: the distribution replaces `sys.excepthook`, and the launcher took any replaced hook to be its own metrics hook and skipped recording the crash. The block still happened; only the `error` count was missing. Fixed with a marker only the metrics hook sets.
- The first hosted CI run failed on Windows because the runner's TEMP is an 8.3 short path (`C:\Users\RUNNER~1\...`). The protected-repository guard treated any `~` as an unresolvable home path and let the call through, so a protected repository named by its short name was not blocked; the Stop scope check compared short and long forms and blocked wrongly. Both fixed and covered by a test that names one repository both ways.
- While porting 0.5.14, `tests/test_rule_scope.py` used Windows-only absolute paths and failed on Linux; it now builds paths for the running OS.

## How to reproduce

```
python tests/run_selftests.py
python examples/scope_demo.py
python examples/bench_hooks.py
cd examples/demo-project
python ../../tools/harness.py docs-check
python ../../tools/harness.py bank-check
python ../../tools/harness.py open-items
```
