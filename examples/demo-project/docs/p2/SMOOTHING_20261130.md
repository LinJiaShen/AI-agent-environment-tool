# SMOOTHING_20261130 — median filter removes humidity spikes (fictional example)

A 5-sample median removes every humidity spike in the one-day sample; a moving average leaves all of them at reduced size.

Bank: ADR-0001, PAT-0001

## Result
line: L-01
card: CARD_SMOOTHING_20261130
outcome: success
reason: the median ignores a single outlier in each 5-sample window
evidence: V
refuted: none

## Numbers

| filter | spikes left | tool and input |
|---|---|---|
| none | 7 | `python tools/count_spikes.py data/day1.csv` |
| moving average (5) | 7, each about 1/5 the size | `python tools/count_spikes.py data/day1.csv --filter mean5` |
| median (5) | 0 | `python tools/count_spikes.py data/day1.csv --filter median5` |

All data in this example project is invented to show the report format.

## Owner decisions
- [ ] Use the 5-sample median as the default filter (ADR-0001)?
