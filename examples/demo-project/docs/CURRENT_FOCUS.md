# CURRENT_FOCUS — active lines

One row per line, at most 300 characters; details in docs/focus/<ID>.md. Waiting items (WAITING), decided (DECIDED), parked (PARKED) and background (BACKGROUND) all live in docs/focus/. A replaced or finished item must first move to PARKED / DECIDED / DONE; docs_freshness blocks otherwise.

| ID | Line | Status | Next | Waiting on | Latest report | Detail |
|---|---|---|---|---|---|---|
| L-01 | Setup | success (V) 11-30: the median ignores a single outlier in each 5-sample window | fill agent_env.json, write the first ADR / PAT | Leader | SMOOTHING_20261130 | [detail](focus/L-01.md) |

Bank STALE markers: 0
