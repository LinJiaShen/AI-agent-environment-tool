# Test results

Status on 2026-12-01, plugin version 0.5.13. Every number below comes from `python tests/run_selftests.py`, the per-file `unittest` summaries it prints, and the demo-project checks. CI runs the same commands on every push (see [`.github/workflows/ci.yml`](../.github/workflows/ci.yml)).

## Summary

| Platform | Python | Test files | Result | Wall time |
|---|---|---|---|---|
| Windows 11 | 3.9.13 | 23 | 23 pass, 0 fail | about 41 s |
| Windows 11, TEMP on an 8.3 short path | 3.12.7 | 23 | 23 pass, 0 fail | not measured |
| Ubuntu 22.04 (WSL2) | 3.10.12 | 23 | 23 pass, 0 fail | not measured |

CI matrix: Ubuntu and Windows with Python 3.10 and 3.12, plus Windows with Python 3.9 (the current Ubuntu runner image no longer offers 3.9).

The 23 files hold 240 `unittest` cases, 52 end-to-end acceptance checks, and three script-style self-tests that print their own pass line.

## What is covered

| Area | Files | Cases | What the tests prove |
|---|---|---|---|
| Guard hooks | `claude/hooks/test_block_*.py`, `test_guard_*.py` | 67 + heredoc self-test | `git push`, git and writes in protected repositories, heredocs, archive edits and new top-level folders are blocked with a `Fix:` line; harmless calls pass; a protected repository named by its Windows short name (`RUNNER~1`) or long name is the same repository |
| Fail closed | `tests/test_failclosed.py`, `tests/test_harnessfix.py` | 30 | A hook that crashes on import or at run time blocks the call and is counted as `error`; read-only tools and edits to the hook files themselves still pass so the hook can be repaired |
| Hook inputs and metrics | `tests/test_hookinput.py`, `tests/test_metricsid.py` | 16 | Every hook run is recorded with its tool-use id; inputs can be restored after the fact |
| Stop hooks | `tests/test_stopscope.py`, `claude/hooks/test_docs_freshness_result.py` | 22 + self-test | The end-of-turn checks block only on findings the current session caused, and report every finding with a fix |
| Comment budget | `tests/test_comment_*.py` | 17 | New code comments are limited to a whitelist of prefixes; the hook announces itself once |
| Card lint and declared writes | `tools/test_card_lint.py`, `tests/test_card_writes_hook.py` | 22 | Task cards need time and run limits; cards from 2026-12-01 on must declare the files they will write |
| Rule contradictions | `tools/test_pat_lint.py` | 12 | Two active rules whose triggers overlap while one blocks what the other requires are reported with both ids |
| Run log | `tools/runlog/test_runlog*.py` | 10 | Append-only, file-locked log; output files are hashed at `add` and re-hashed by `verify`, so a changed or missing output is caught |
| Focus ledger | `tools/focus/test_*.py` | 5 + self-test | Ledger columns are generated from reports; open items are listed in full |
| Adopt and project tools | `tests/test_l07_init.py`, `claude/hooks/test_project_tools.py` | 39 | Adopting a project never overwrites files; generated hook settings match what is installed |
| Acceptance scenarios | `tests/test_plugin_acceptance.py` | 52 checks | Four projects run through the real hook launcher: a new project, an existing project, a folder that never adopted the plugin (every hook silent), and a broken config (every blocking hook fails closed) |

The demo project in `examples/demo-project` passes `docs-check`, `bank-check` and `open-items` with exit code 0.

## Found while preparing CI

On Ubuntu's system Python, the first Linux run failed 4 cases in the fail-closed tests. The cause: the distribution replaces `sys.excepthook` with its crash reporter, and the launcher took any replaced hook to be its own metrics hook. It then skipped recording the crash. The block itself still happened; only the `error` count was missing. The launcher now checks for a marker that only the metrics hook sets, and all 23 files pass on both platforms.

The first GitHub run failed on Windows. The runner's TEMP is an 8.3 short path (`C:\Users\RUNNER~1\...`), and two things broke:

- The protected-repository guard treated any path containing `~` as a home-directory path it could not resolve, and let the call through. A command that named a protected repository by its short name was therefore not blocked. Now only a leading `~` counts as the home directory; on Windows, short names in targets and in `protected_repos` are expanded to the long form before comparing.
- The end-of-turn scope check compared paths from the transcript (short form) with paths from git (long form), so it could not tell that a finding came from someone else's change, and blocked. It now expands short names the same way.

Both were reproduced locally by pointing TEMP at a short path, and a test now names one repository both ways.

## How to reproduce

```
python tests/run_selftests.py
cd examples/demo-project
python ../../tools/harness.py docs-check
python ../../tools/harness.py bank-check
python ../../tools/harness.py open-items
```
