# REPORT_SPEC — what a docs/p2 report must contain

The Stop hooks (`bank-check`, `docs-check`) enforce every rule below on reports in `docs/p2/` whose file name date is on or after the adoption day (`since` in `agent_env.json`). Copy the skeleton, fill it in, run both checks.

## Skeleton (copy this)

```
# NAME_YYYYMMDD — one-line title

One sentence: the conclusion.

Bank: none - <why nothing in docs/bank changed>

## Result
line: L-02
card: CARD_NAME_YYYYMMDD
outcome: success
reason: one sentence
evidence: V
refuted: none

## Owner decisions
- none
```

If the work created or updated bank entries, write them instead: `Bank: PAT-0001, ADR-0002`. If the owner must answer something, replace `- none` with one `- [ ] question` line per question.

## Rules

| where | rule | checked by |
|---|---|---|
| file name | `docs/p2/<NAME>_<YYYYMMDD>.md` | docs-check |
| `Bank:` line | names existing bank ids (ADR/PAT/ARC/TRB/REF) you created or updated, or `none - <reason>` | bank-check |
| `## Result` | keys `line card outcome reason evidence refuted`, one each; `outcome` is `success`/`failure`/`partial`/`open`; `evidence` is `V`/`H`/`W` (no brackets); `line` must be an ID in `docs/CURRENT_FOCUS.md`; `refuted` names a refuted hypothesis or is `none` | docs-check |
| `## Owner decisions` | every line `- [ ] ...`, or exactly `- none` | docs-check |
| ledger | the report name appears in `docs/CURRENT_FOCUS.md` or `docs/focus/<ID>.md` | docs-check |
| DONE | a line moved to `docs/focus/DONE.md` must name an existing report (e.g. `NAME_20261113`) | docs-check |
| index | `docs/agentenv/REPORT_INDEX.tsv` lists every report: run `harness report-index` after adding one | docs-check |

V = measured / counted / read in code (with file:line); H = hypothesis (with a prediction that could prove it wrong); W = withdrawn. Only V supports a decision.

## Ledger rules

- `docs/CURRENT_FOCUS.md` rows are generated in part: run `harness pm-build --write` after a report changes a line; never hand-edit the Status / Latest report columns.
- A line's title never changes; to retitle, open a new ID and move the old one to PARKED or DONE. Lines are moved, never deleted.
- Accepting a report in a line file: `- [x] question → answer: <REPORT_NAME>; one sentence (V|H|W)`. A line containing `rejected` or REJECT counts as a rejection.
