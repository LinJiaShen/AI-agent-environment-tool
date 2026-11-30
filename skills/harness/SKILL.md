---
name: harness
description: Commands of the agent-harness plugin for an adopted project (memory bank query, bank and docs checks, run log, report index, open items). Use when a project's AGENTS.md says "harness query", "harness bank-check", "harness docs-check", "harness runlog" or similar.
---

# harness commands

The command prefix `harness` in AGENTS.md and hook messages means:

```
python "${CLAUDE_PLUGIN_ROOT}/tools/harness.py" <command> [args]
```

Run it from inside the project (the project root is found from `CLAUDE_PROJECT_DIR`, else by walking up from the current directory to `agent_env.json`). A folder without `agent_env.json` is not adopted: hooks do nothing there and these commands exit 2.

| command | does |
|---|---|
| `query "<path or topic>" [--limit=8]` | search the memory bank (ADR, PAT, ARC, TRB); first command of every task |
| `bank-check` | memory bank must match the repo (Stop hook runs it too) |
| `docs-check` | focus ledger, report index and result sections must be current (Stop hook runs it too) |
| `bank-index` | regenerate `docs/bank/INDEX.md` |
| `restamp <ARC-or-TRB id>` | refresh code hashes after re-reading the code |
| `sync-memory` | mirror the Claude memory directory into `docs/bank/memory` |
| `report-index` | regenerate `docs/agentenv/REPORT_INDEX.md` and `.tsv` |
| `open-items` | list every open `- [ ]` item |
| `pm-build [--write] [--check]` | generated columns of `docs/CURRENT_FOCUS.md` |
| `runlog add|find|check` | append-only shared run register `docs/RUN_LOG.tsv` |
| `dispatch-sync` | append a manual dispatch entry to `docs/DISPATCH_LOG.md` |
| `regress` | the project's own `test_*.py` plus docs-check and bank-check |
| `adopt <dir> [--apply] [--protected <dir>...]` | adopt a folder; dry-run unless `--apply` |

Project state (bypass windows `ALLOW_*`, metrics, caches) lives in `<project>/.agent_state/`.
