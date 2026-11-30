---
name: adopt
description: Adopt the agent-harness plugin in a project folder (new empty folder or an existing project). Lists what would be added, skipped or merged first; writes only with --apply and never overwrites. Use when the user asks to set up, adopt or initialise the agent environment in a folder.
---

# adopt a project

1. Dry-run first and show the user the output:

```
python "${CLAUDE_PLUGIN_ROOT}/tools/harness.py" adopt "<project dir>" [--protected "<read-only repo>"...]
```

   Lines are `[ADD]` new file, `[MERGE]` text appended at the end of an existing file (CLAUDE.md or AGENTS.md block, missing .gitignore lines), `[GEN]` generated afterwards, `[SKIP]` already present and left untouched. An existing `.claude/settings.json` is never touched.

   `[WARN ]` lines mean the target has a git remote or an upload script (`sync_bundle`): show them and offer `--local-only` (adopted files go to `.git/info/exclude`; tracked files are not edited). `harness gen-settings <dir>` prints the absolute-path hook registration and its diff against the existing `.claude/settings.json`.

2. Only after the user agrees, repeat with `--apply` (and `--local-only` if chosen). A second run changes nothing.

3. Fill `agent_env.json` (`protected_repos`, `bank_components`, thresholds; the `since` gates default to the adoption day), then run `harness bank-check` and `harness docs-check`.

Adoption is what turns the hooks on: without `agent_env.json` every hook of the plugin exits 0.
