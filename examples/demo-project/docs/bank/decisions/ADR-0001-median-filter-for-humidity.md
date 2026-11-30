---
id: ADR-0001
title: Smooth humidity readings with a 5-sample median, not a moving average
status: active
date: 2026-11-30
sources:
  - docs/p2/SMOOTHING_20261130.md
---

# ADR-0001 Smooth humidity readings with a 5-sample median

## Context
The (fictional) greenhouse logger reads a humidity sensor once per second. About one reading in 200 is a spike to 100 % caused by condensation on the probe.

## Options
1. Moving average over 5 samples: spikes still leak through at 1/5 amplitude.
2. Median over 5 samples: a single spike is removed completely.
3. Reject readings above a fixed threshold: breaks on genuinely humid days.

## Decision
Option 2, a 5-sample median. The replay in SMOOTHING_20261130 counted 0 spikes left after filtering (V).

## Consequences
Output lags by 2 samples (2 s), acceptable for a greenhouse. Two spikes in a row would still pass; revisit if that is ever counted.

## Related
- [PAT-0001 Every number in a report points to the tool and input that produced it](../patterns/PAT-0001-numbers-point-to-source.md)
