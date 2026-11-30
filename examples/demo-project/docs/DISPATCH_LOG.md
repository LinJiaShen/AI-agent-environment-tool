# DISPATCH_LOG — the verbatim text of every instruction sent to an agent (Leader; append-only; numbered)

Format: `## #N  <YYYY-MM-DD HH:MMZ>  → <target>  [manual]  <title>`, then the instruction text verbatim.

## #1  2026-11-30 00:00Z  → harness  [manual]  environment setup

Created by agent-harness adopt; later dispatches are appended at the end with increasing numbers.

## #2  2026-11-30 09:00Z  → Claude-Sonnet  [manual]  L-01, 0-run: compare humidity filters (fictional)

Card: docs/phase3_lineage/CARD_SMOOTHING_20261130.md. Compare no filter, 5-sample mean and 5-sample median on data/day1.csv; count spikes left; report SMOOTHING_20261130.
