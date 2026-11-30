# AGENTS.md — <project name> (shared by every agent and the Leader)

Only rules that, if removed, would let the same mistake happen again. Format: one-line rule + one-sentence Why + `[rule id]`. Full reasons live in `docs/bank/patterns` (PAT). The environment is described in the agent-harness README.
Priority: the human owner's instruction in the conversation > the card's authorisation line > this file > a sub-folder AGENTS.md (the one nearest the file you edit wins).

## 0 Read order
0. Start with `harness query "<file path or topic>" --limit=8`, not with reports. `harness` = the command prefix given by the agent-harness plugin's harness skill.
1. This file → 2. `docs/CURRENT_FOCUS.md` (one row per active line; waiting, decided and parked items are in `docs/focus/`) → 3. the code → 4. `docs/p2`, `docs/closed` (archive, last resort).

## 1 Boundaries
- Read before you change: Read the target section before Edit / Write; change one thing at a time.
- Protected repos (`protected_repos` in `agent_env.json`) are read-only: no git, no writes; a hook blocks them. An empty list means none.
- Never push; the local git has no remote.
- No heredoc / here-string (a hook blocks it); write multi-line files with Write, then run them.
- Fewest comments: express intent with names; hook `comment_budget.py` blocks a net increase of comment lines.
- A new top-level scratchpad folder starts with `_MANIFEST.json` (card / purpose / created / expires).
- Decisions for the human live in one place only: the report's `## Owner decisions` section (`- [ ]`, or `- none`).

## 2 Process
- Reports go to `docs/p2/<TOPIC>_<YYYYMMDD>.md`: one-sentence conclusion first; a `Bank:` line (`Bank: ADR-…` or `Bank: none — <reason>`); a `## Result` section (spec `docs/agentenv/REPORT_SPEC.md`); a `## Owner decisions` section.
- Every run goes into the shared run log: `harness runlog add|find|check`.
- Before ending a turn, `harness docs-check` and `harness bank-check` must be clean.
- Regression: `harness regress`.

## 3 Experiment discipline
- V = measured / counted / read in code (with file:line); H = hypothesis (with a prediction that could refute it); W = withdrawn. Only V supports a decision.
- Register the criteria before looking at results; never change them afterwards.

<!-- agent-harness:begin -->
## agent-harness

This project uses the agent-harness plugin: the plugin registers the hooks, lists and thresholds live in `agent_env.json`, state and bypass files in `.agent_state/`.
- Commands use the prefix given by the plugin's harness skill (`harness query|bank-check|docs-check|runlog|regress|...`). Start with `harness query "<file path or topic>"`.
- Before ending a turn, `harness docs-check` and `harness bank-check` must be clean (a Stop hook blocks otherwise).
- Read `docs/agentenv/REPORT_SPEC.md` before writing a `docs/p2` report (copy its skeleton; the Stop hook checks against it).
- Repos in `protected_repos` are read-only: no git, no writes; never push; no heredoc.
<!-- agent-harness:end -->
