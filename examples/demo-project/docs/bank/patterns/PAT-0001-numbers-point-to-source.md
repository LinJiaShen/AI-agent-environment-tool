---
id: PAT-0001
title: Every number in a report points to the tool and input that produced it
status: active
date: 2026-11-30
sources:
  - docs/agentenv/REPORT_SPEC.md
trigger: Write :: path~docs/p2/.*\.md$
action: remind
rule: every number in a report names the tool and input file that produced it
---

# PAT-0001 Every number points to its source

## Intent
A reviewer can re-derive any number in a report without asking the agent.

## Forces
Agents summarise fluently and round numbers; a number without a source cannot be checked and slowly turns into folklore.

## Solution
Next to each number, write the command and the input file (for example `python tools/count_spikes.py data/day1.csv`). The router hook reminds the agent of this rule whenever it writes a report.

## Examples
SMOOTHING_20261130: "0 spikes after filtering (count_spikes.py on data/day1.csv)".

## Anti-Patterns
"The filter removes almost all spikes." No count, no input, no way to check.

## Related
- [ADR-0001 Smooth humidity readings with a 5-sample median, not a moving average](../decisions/ADR-0001-median-filter-for-humidity.md)
