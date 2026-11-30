# runlog — one shared run register for every agent

Purpose: when several agents share a machine, they must not overwrite each other's outputs, and one shared log should record every run. `docs/RUN_LOG.tsv` is an append-only register with one row per run (replay, simulation, pipeline, recording).

## Columns (TSV, line 1 is the header)
| column | content |
|---|---|
| `run_id` | `R000001` upward; taken as max+1 under the lock, never reused |
| `ts` | ISO 8601 time (default now; backfilled rows use the output file mtime and say so in notes) |
| `card` | card name, e.g. `CARD_SMOOTHING_20261130` |
| `agent` | who ran it |
| `type` | `replay` / `sim` / `pipeline` / `record` / `other` |
| `exe_sha256` | sha256 of the executable or library (a prefix of 6+ hex digits, or a file path for the tool to hash) |
| `input_session` / `input_sha` | input dataset name and the input file sha |
| `params` | command line / parameters (one line; point long ones to a CMD.txt) |
| `outputs` | output paths separated by `;`; paths starting with `remote:` / `ssh:` / `wsl:` / `/root/` count as remote and `check` does not test they exist |
| `status` | `OK` / `FAIL` / `PARTIAL` / `RUNNING` / `INVALID` / `ABORTED` |
| `integrity` | integrity-check result (e.g. `PASS rows=2494` or `FAIL: missing epoch`) |
| `notes` | anything else |

## Usage
```
python tools/runlog/runlog.py find --input s01/a --type replay      # before a run: has anyone run this input?
python tools/runlog/runlog.py add --card CARD_X_20261021 --agent me --type replay \
    --exe-sha path/app.exe --input-session s01/a --input-sha <sha or file> \
    --params "CMD=.../CMD.txt" --output path/out.csv --status OK --integrity "PASS rows=1000"
python tools/runlog/runlog.py check                                     # at the end: duplicates, missing outputs, one output claimed by two cards, integrity FAIL
```
- `find`: substring filter per column (AND); `--exe-sha` and `--input` match a prefix; `--count` prints only the count; `--require` exits 1 when nothing matches.
- `check`: malformed rows, duplicates (same type + exe + input + params), missing outputs, **one output path claimed by different cards (overwrite risk)**, `integrity FAIL`. Any finding exits 1; a broken register exits 2.
- Append only: never edit or delete a row; correct with a new row (`notes` says which row it corrects).
- Concurrency: a file lock on `<log>.lock` (`msvcrt` on Windows, `fcntl` elsewhere), fails loudly after 60 s; `fsync` after each write. A broken register refuses appends (tools must fail loudly on damage).
- Tests: `python tools/runlog/test_runlog.py` (parallel appends from several processes, broken file, duplicates, missing outputs, one output claimed by two cards). The `RUNLOG_FILE` environment variable moves the register (for tests).
