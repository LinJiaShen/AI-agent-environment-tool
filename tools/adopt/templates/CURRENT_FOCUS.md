# CURRENT_FOCUS — active lines

One row per line, at most 300 characters; details in docs/focus/<ID>.md. Waiting items (WAITING), decided (DECIDED), parked (PARKED) and background (BACKGROUND) all live in docs/focus/. A replaced or finished item must first move to PARKED / DECIDED / DONE; docs_freshness blocks otherwise.

| ID | Line | Status | Next | Waiting on | Latest report | Detail |
|---|---|---|---|---|---|---|
| L-01 | Setup | new | fill agent_env.json, write the first ADR / PAT | Leader | | [detail](focus/L-01.md) |

Bank STALE markers: 0
