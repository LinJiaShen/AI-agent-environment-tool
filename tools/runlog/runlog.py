#!/usr/bin/env python3
"""runlog.py - shared, append-only run register for every agent (one shared log for every agent).

Register file: <repo>/docs/RUN_LOG.tsv  (override with env RUNLOG_FILE; tests do).
One line per run (replay / sim / pipeline / recording / other).  Columns (tab separated, header on line 1):
  run_id ts card agent type exe_sha256 input_session input_sha params outputs status integrity notes
Sub-commands:
  add    append one row (assigns the next run_id under a file lock so parallel agents never corrupt or reuse an id)
  find   list rows matching filters (use BEFORE starting a run: has someone already run this input with these parameters?)
  check  audit the whole file: format errors, duplicates (same type+exe+input+params), missing outputs,
         output paths claimed by more than one card (overwrite risk), integrity FAIL rows
  resolve  print the registered local output path of a run: `resolve R000123` or `resolve <k>` for the last row whose notes carry the token key=<k>
         (card ENSREF 2026-10-28; tools that need a reference run use this instead of a hard-coded scratchpad path; exit 1 = not registered / not OK / output gone)
Input library wiring (2026-10-23): `add --input-id IN0001` verifies the id with tools/datalib (file exists, sha256 matches), fills
input_sha (and input_session when empty) and writes `input_id=IN0001` as the first token of notes; `check` verifies every such id exists in
data_lib/INDEX.tsv and agrees with input_sha; `find --input-id`.  Old rows are untouched (no new column).
Rules: never edits or deletes an existing row; a malformed register is a hard error (exit 2), never silently skipped.
Exit codes: 0 ok / found, 1 findings (check) or nothing found (find --require), 2 usage / unreadable / malformed register.
"""
import argparse
import datetime
import hashlib
import json
import os
import subprocess
import re
import sys
import time

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
import agent_paths as AP

DEFAULT_LOG = AP.RUN_LOG
COLUMNS = ["run_id", "ts", "card", "agent", "type", "exe_sha256", "input_session", "input_sha",
           "params", "outputs", "status", "integrity", "notes"]
TYPES = ("replay", "sim", "pipeline", "record", "other")
STATUSES = ("OK", "FAIL", "PARTIAL", "RUNNING", "INVALID", "ABORTED")
HEX = re.compile(r"^[0-9a-f]{6,64}$")
TS = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}([+-]\d{2}:\d{2}|Z)?$")
LOCK_TIMEOUT_S = 60.0


INPUT_ID_RE = re.compile(r"(?:^|[ ;])input_id=(IN\d{4,})(?=$|[ ;])")


def log_path():
    return os.environ.get("RUNLOG_FILE") or DEFAULT_LOG


def _datalib():
    """load the adopting project's tools/datalib/datalib.py; a missing module is a hard error, never skipped"""
    import importlib.util
    p = os.path.normpath(os.path.join(AP.AG, "tools", "datalib", "datalib.py"))
    if not os.path.isfile(p):
        raise RuntimeError("runlog: datalib module not found at %s (the project must provide tools/datalib/datalib.py for --input-id)" % p)
    spec = importlib.util.spec_from_file_location("datalib", p)
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


# ---------------------------------------------------------------- locking
class FileLock:
    """cross-process lock on <log>.lock (msvcrt on Windows, fcntl elsewhere); blocks up to LOCK_TIMEOUT_S then fails loudly"""

    def __init__(self, path):
        self.path = path + ".lock"
        self.fh = None

    def __enter__(self):
        d = os.path.dirname(self.path)
        if d:
            os.makedirs(d, exist_ok=True)
        self.fh = open(self.path, "a+b")
        t0 = time.time()
        while True:
            try:
                if os.name == "nt":
                    import msvcrt
                    self.fh.seek(0)
                    msvcrt.locking(self.fh.fileno(), msvcrt.LK_NBLCK, 1)
                else:
                    import fcntl
                    fcntl.flock(self.fh.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
                return self
            except OSError:
                if time.time() - t0 > LOCK_TIMEOUT_S:
                    self.fh.close()
                    raise RuntimeError("runlog: could not get the lock %s within %.0f s (another agent hung?)" % (self.path, LOCK_TIMEOUT_S))
                time.sleep(0.02)

    def __exit__(self, *a):
        try:
            if os.name == "nt":
                import msvcrt
                self.fh.seek(0)
                msvcrt.locking(self.fh.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                import fcntl
                fcntl.flock(self.fh.fileno(), fcntl.LOCK_UN)
        finally:
            self.fh.close()


# ---------------------------------------------------------------- io
def clean(v):
    return re.sub(r"[\t\r\n]+", " ", str(v if v is not None else "")).strip()


def read_rows(path, strict=True):
    """returns list of dict rows; raises ValueError on a malformed register (header, column count)"""
    if not os.path.exists(path):
        return []
    with open(path, "rb") as f:
        raw = f.read()
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError as e:
        raise ValueError("%s is not valid UTF-8: %s" % (path, e))
    if "\r" in text:
        raise ValueError("%s contains CR characters (must be LF only)" % path)
    lines = text.split("\n")
    if lines and lines[-1] == "":
        lines.pop()
    if not lines:
        return []
    if lines[0].split("\t") != COLUMNS:
        raise ValueError("%s: header mismatch (expected %s)" % (path, "\\t".join(COLUMNS)))
    rows = []
    for n, ln in enumerate(lines[1:], start=2):
        parts = ln.split("\t")
        if len(parts) != len(COLUMNS):
            raise ValueError("%s line %d: %d columns, expected %d" % (path, n, len(parts), len(COLUMNS)))
        d = dict(zip(COLUMNS, parts))
        d["_line"] = n
        rows.append(d)
    return rows


def sha256_file(p):
    h = hashlib.sha256()
    with open(p, "rb") as f:
        for blk in iter(lambda: f.read(1 << 20), b""):
            h.update(blk)
    return h.hexdigest()


def resolve_sha(v):
    """value is a hex sha (prefix allowed) or a path of an existing file whose sha256 is computed"""
    v = clean(v)
    if not v:
        return ""
    if HEX.match(v.lower()):
        return v.lower()
    if os.path.isfile(v):
        return sha256_file(v)
    raise ValueError("not a hex sha and not an existing file: %r" % v)


def sidecar_path():
    return log_path() + ".outputs.jsonl"


def read_sidecar(path=None):
    path = path or sidecar_path()
    records = {}
    if not os.path.exists(path):
        return records
    with open(path, "rb") as f:
        raw = f.read().decode("utf-8")
    for n, line in enumerate(raw.split("\n"), 1):
        if not line.strip():
            continue
        try:
            rec = json.loads(line)
            rid = rec["run_id"]
            entries = [(e["path"], e["sha256"], int(e["bytes"])) for e in rec["outputs"]]
        except (ValueError, KeyError, TypeError) as e:
            raise ValueError("%s line %d: unreadable outputs record (%s: %s)" % (path, n, type(e).__name__, e))
        if rid in records:
            raise ValueError("%s line %d: second outputs record for %s" % (path, n, rid))
        records[rid] = {"entries": entries, "verify_cmd": rec.get("verify_cmd") or "", "cwd": rec.get("cwd") or ""}
    return records


def hash_outputs(paths):
    entries = []
    for p in paths:
        full = os.path.abspath(clean(p)).replace("\\", "/")
        if not os.path.isfile(full):
            raise ValueError("--outputs path is not an existing file: %s" % p)
        entries.append((full, sha256_file(full), os.path.getsize(full)))
    return entries


def append_sidecar(rid, entries, verify_cmd):
    rec = {"run_id": rid, "verify_cmd": verify_cmd, "cwd": os.getcwd().replace("\\", "/"),
           "outputs": [{"path": p, "sha256": h, "bytes": n} for p, h, n in entries]}
    with open(sidecar_path(), "ab") as f:
        f.write((json.dumps(rec, ensure_ascii=False) + "\n").encode("utf-8"))
        f.flush()
        os.fsync(f.fileno())


def next_id(rows):
    mx = 0
    for r in rows:
        m = re.match(r"^R(\d+)$", r["run_id"])
        if m:
            mx = max(mx, int(m.group(1)))
    return "R%06d" % (mx + 1)


# ---------------------------------------------------------------- add
def cmd_add(a):
    if a.type not in TYPES:
        print("runlog add: --type must be one of %s" % ", ".join(TYPES), file=sys.stderr)
        return 2
    if a.status not in STATUSES:
        print("runlog add: --status must be one of %s" % ", ".join(STATUSES), file=sys.stderr)
        return 2
    if not a.card or not a.agent:
        print("runlog add: --card and --agent are required", file=sys.stderr)
        return 2
    try:
        exe = resolve_sha(a.exe_sha)
        insha = resolve_sha(a.input_sha)
    except ValueError as e:
        print("runlog add: %s" % e, file=sys.stderr)
        return 2
    notes = clean(a.notes)
    session = clean(a.input_session)
    if a.input_id:
        if not re.match(r"^IN\d{4,}$", a.input_id):
            print("runlog add: --input-id must look like IN0001 (got %r)" % a.input_id, file=sys.stderr)
            return 2
        dl = _datalib()
        try:
            drow, dpath, dwarn = dl.verify(a.input_id)        # existence + sha, same check `datalib resolve` does
        except dl.DatalibError as e:
            print("runlog add: input id %s failed datalib verification, nothing recorded:\n%s" % (a.input_id, e), file=sys.stderr)
            return 2
        for w in dwarn:
            print("runlog add: datalib warning: " + w, file=sys.stderr)
        if insha and not drow["sha256"].startswith(insha):
            print("runlog add: --input-sha %s disagrees with the library sha of %s (%s...)" % (insha, a.input_id, drow["sha256"][:16]), file=sys.stderr)
            return 2
        insha = drow["sha256"]
        if not session:
            session = drow["session"]
        notes = ("input_id=%s; %s" % (a.input_id, notes)) if notes else "input_id=%s" % a.input_id
    ts = clean(a.ts) or datetime.datetime.now().astimezone().replace(microsecond=0).isoformat()
    if not TS.match(ts):
        print("runlog add: --ts must be ISO 8601 like 2026-10-21T18:44:03+08:00 (got %r)" % ts, file=sys.stderr)
        return 2
    try:
        output_entries = hash_outputs(getattr(a, "outputs", None) or [])
    except ValueError as e:
        print("runlog add: %s; nothing recorded" % e, file=sys.stderr)
        return 2
    path = log_path()
    with FileLock(path):
        try:
            rows = read_rows(path)
            read_sidecar()
        except ValueError as e:
            print("runlog add: REFUSING to append to a malformed register: %s" % e, file=sys.stderr)
            return 2
        rid = next_id(rows)
        row = [rid, ts, clean(a.card), clean(a.agent), a.type, exe, session, insha,
               clean(a.params), ";".join(absolute_output(clean(o)) for o in (a.output or [])), a.status, clean(a.integrity), notes]
        line = "\t".join(row) + "\n"
        exists = os.path.exists(path) and os.path.getsize(path) > 0
        with open(path, "ab") as f:
            if not exists:
                f.write(("\t".join(COLUMNS) + "\n").encode("utf-8"))
            else:
                f.seek(0, os.SEEK_END)
                if f.tell() > 0:
                    with open(path, "rb") as g:
                        g.seek(-1, os.SEEK_END)
                        if g.read(1) != b"\n":
                            f.write(b"\n")
            f.write(line.encode("utf-8"))
            f.flush()
            os.fsync(f.fileno())
        verify_cmd = clean(getattr(a, "verify_cmd", ""))
        if output_entries or verify_cmd:
            append_sidecar(rid, output_entries, verify_cmd)
    print(rid)
    return 0


# ---------------------------------------------------------------- find
def match(r, a):
    def sub(field, val):
        return val is None or val.lower() in r[field].lower()
    if a.card and a.card.lower() not in r["card"].lower():
        return False
    if a.agent and a.agent.lower() not in r["agent"].lower():
        return False
    if a.type and r["type"] != a.type:
        return False
    if a.status and r["status"] != a.status:
        return False
    if a.exe_sha and not r["exe_sha256"].startswith(a.exe_sha.lower()):
        return False
    if a.input and not (sub("input_session", a.input) or r["input_sha"].startswith(a.input.lower())):
        return False
    if getattr(a, "input_id", None):
        m = INPUT_ID_RE.search(r["notes"])
        if not m or m.group(1) != a.input_id.upper():
            return False
    if not sub("params", a.params) or not sub("outputs", a.output) or not sub("notes", a.notes):
        return False
    if a.since and r["ts"][:len(a.since)] < a.since:
        return False
    return True


def cmd_find(a):
    try:
        rows = read_rows(log_path())
    except ValueError as e:
        print("runlog find: malformed register: %s" % e, file=sys.stderr)
        return 2
    hits = [r for r in rows if match(r, a)]
    if a.count:
        print(len(hits))
    else:
        for r in hits:
            print("\t".join(r[c] for c in COLUMNS))
        print("# %d of %d rows match" % (len(hits), len(rows)), file=sys.stderr)
    if a.require and not hits:
        return 1
    return 0


# ---------------------------------------------------------------- resolve
KEY_RE = re.compile(r"(?:^|[ ;])key=(\S+?)(?=$|[ ;])")


def resolve(ident, path=None):
    """registered local output paths of a run: ident is a run_id (R000123) or a notes key (key=<ident> token; the LAST row carrying it wins, so a
    correction is a new row).  Raises LookupError (loud, no fallback) when the row is missing, is not status OK, has no local output or a recorded output is not on disk;
    ValueError when the register is malformed."""
    rows = read_rows(path or log_path())
    if re.match(r"^R\d{6}$", ident):
        hits = [r for r in rows if r["run_id"] == ident]
    else:
        hits = [r for r in rows if ident in KEY_RE.findall(r["notes"])]
    if not hits:
        raise LookupError("runlog resolve: nothing registered for %r" % ident)
    row = hits[-1]
    if row["status"] != "OK":
        raise LookupError("runlog resolve: %s (%r) has status %s, not OK" % (row["run_id"], ident, row["status"]))
    outs = [o.strip() for o in row["outputs"].split(";") if o.strip() and not is_remote(o.strip())]
    if not outs:
        raise LookupError("runlog resolve: %s (%r) has no local output" % (row["run_id"], ident))
    missing = [o for o in outs if not os.path.exists(o)]
    if missing:
        raise LookupError("runlog resolve: %s (%r) output missing on disk: %s" % (row["run_id"], ident, "; ".join(missing)))
    return outs


def cmd_resolve(a):
    try:
        outs = resolve(a.ident)
    except ValueError as e:
        print("runlog resolve: malformed register: %s" % e, file=sys.stderr)
        return 2
    except LookupError as e:
        print(str(e), file=sys.stderr)
        return 1
    print("\n".join(outs) if a.all else outs[0])
    return 0


def hash_state(path, expected_sha, expected_bytes):
    if not os.path.isfile(path):
        return "MISSING", "file not on disk"
    size = os.path.getsize(path)
    sha = sha256_file(path)
    if sha == expected_sha and size == expected_bytes:
        return "MATCH", "sha256 %s... %d bytes" % (sha[:12], size)
    return "MISMATCH", "recorded %s... %d bytes, now %s... %d bytes" % (expected_sha[:12], expected_bytes, sha[:12], size)


def run_verify_cmd(cmd, cwd, timeout):
    try:
        done = subprocess.run(cmd, shell=True, cwd=cwd if os.path.isdir(cwd) else None, capture_output=True, timeout=timeout, stdin=subprocess.DEVNULL)
    except subprocess.TimeoutExpired:
        return None, "timeout after %.0f s" % timeout
    tail = (done.stdout + done.stderr).decode("utf-8", "replace").strip().splitlines()[-10:]
    return done.returncode, "\n".join(tail)


def cmd_verify(a):
    try:
        rows = {r["run_id"]: r for r in read_rows(log_path())}
        records = read_sidecar()
    except ValueError as e:
        print("runlog verify: malformed register: %s" % e, file=sys.stderr)
        return 2
    if a.run_id not in rows:
        print("runlog verify: %s is not in the register" % a.run_id, file=sys.stderr)
        return 2
    if a.run_id not in records:
        print("runlog verify: %s has no recorded outputs or verify command (add it with --outputs / --verify-cmd); nothing to verify" % a.run_id, file=sys.stderr)
        return 2
    rec = records[a.run_id]
    bad = 0
    for path, sha, size in rec["entries"]:
        state, detail = hash_state(path, sha, size)
        bad += state != "MATCH"
        print("%s %s (%s)" % (state, path, detail))
    if rec["verify_cmd"]:
        rc, tail = run_verify_cmd(rec["verify_cmd"], rec["cwd"], a.timeout)
        if tail:
            print(tail)
        print("VERIFY-CMD rc=%s: %s" % ("TIMEOUT" if rc is None else rc, rec["verify_cmd"]))
        bad += rc != 0
    print("verify %s: %s" % (a.run_id, "FAIL" if bad else "PASS"))
    return 1 if bad else 0


def _tombstones():
    import importlib.util
    p = os.path.normpath(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "datamap", "tombstones.py"))
    if not os.path.isfile(p):
        raise RuntimeError("runlog: tombstones module not found at %s" % p)
    spec = importlib.util.spec_from_file_location("tombstones_for_runlog", p)
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    ag = os.environ.get("RUNLOG_AGENT_DIR") or os.path.dirname(os.path.dirname(os.path.abspath(log_path())))
    return m, ag, m.read(ag)


def is_remote(p):
    return (bool(re.match(r"^(remote|ssh|wsl|http|https):", p, re.I)) or p.startswith("~") or p.startswith("/root/")
            or p.startswith("/home/") or bool(re.match(r"^[A-Za-z]:/Program Files/Git/(home|root)/", p)))


def is_relative_local(p):
    return not is_remote(p) and not os.path.isabs(p) and not re.match(r"^[A-Za-z]:", p)


def absolute_output(p):
    return os.path.abspath(p).replace("\\", "/") if p and is_relative_local(p) else p


ACK_KINDS = ("INTEGRITY", "MISSING", "DUPLICATE", "OVERWRITE", "HASH")


def ack_path():
    return log_path() + ".ack.tsv"


def read_acks():
    out = {}
    p = ack_path()
    if not os.path.exists(p):
        return out
    with open(p, encoding="utf-8") as f:
        for n, line in enumerate(f.read().splitlines(), 1):
            if not line.strip():
                continue
            c = line.split("\t")
            if len(c) != 4 or c[0] not in ACK_KINDS or not c[1] or not c[2].strip():
                raise RuntimeError("runlog: malformed ack line %d in %s (need kind<TAB>key<TAB>reason<TAB>ts, kind in %s)" % (n, p, "/".join(ACK_KINDS)))
            out[(c[0], c[1])] = c[2]
    return out


def cmd_ack(a):
    reason = clean(a.reason)
    if not reason:
        print("runlog ack: --reason is required", file=sys.stderr)
        return 2
    rows = {r["run_id"]: r for r in read_rows(log_path())}
    if a.kind == "INTEGRITY":
        for k in a.keys:
            if k not in rows or not rows[k]["integrity"].upper().startswith("FAIL"):
                print("runlog ack: %s is not a run with a recorded integrity FAIL" % k, file=sys.stderr)
                return 2
            if rows[k]["status"] == "OK":
                print("runlog ack: %s has status OK with integrity FAIL; that is a register defect, not a handled failure" % k, file=sys.stderr)
                return 2
    have = read_acks()
    ts = datetime.datetime.now().strftime("%Y-%m-%dT%H:%M:%S")
    with FileLock(log_path()):
        with open(ack_path(), "ab") as f:
            for k in a.keys:
                if (a.kind, k) not in have:
                    f.write(("%s\t%s\t%s\t%s\n" % (a.kind, clean(k), reason, ts)).encode("utf-8"))
    print("acked %d" % len(a.keys))
    return 0


def cmd_check(a):
    path = log_path()
    try:
        rows = read_rows(path)
    except ValueError as e:
        print("runlog check: MALFORMED REGISTER: %s" % e)
        return 2
    findings = []
    try:
        acks = read_acks()
    except RuntimeError as e:
        print("runlog check: %s" % e)
        return 2
    used_acks = set()

    def keep(kind, key, text):
        if (kind, key) in acks:
            used_acks.add((kind, key))
        else:
            findings.append(text)

    seen_ids = {}
    for r in rows:
        ln = r["_line"]
        if r["run_id"] in seen_ids:
            findings.append("line %d: duplicate run_id %s (also line %d)" % (ln, r["run_id"], seen_ids[r["run_id"]]))
        seen_ids[r["run_id"]] = ln
        if not TS.match(r["ts"]):
            findings.append("line %d %s: bad timestamp %r" % (ln, r["run_id"], r["ts"]))
        if r["type"] not in TYPES:
            findings.append("line %d %s: bad type %r" % (ln, r["run_id"], r["type"]))
        if r["status"] not in STATUSES:
            findings.append("line %d %s: bad status %r" % (ln, r["run_id"], r["status"]))
        for col in ("exe_sha256", "input_sha"):
            if r[col] and not HEX.match(r[col]):
                findings.append("line %d %s: %s is not hex: %r" % (ln, r["run_id"], col, r[col]))
        if not r["card"] or not r["agent"]:
            findings.append("line %d %s: empty card/agent" % (ln, r["run_id"]))
        if r["integrity"].upper().startswith("FAIL") and r["status"] == "OK":
            findings.append("line %d %s: status OK but integrity %r" % (ln, r["run_id"], r["integrity"]))
    # duplicates: same type + exe + input + params (all four non-empty) -> the second run repeated the first
    keyd = {}
    for r in rows:
        if r["status"] in ("ABORTED",):
            continue
        if r["exe_sha256"] and r["input_session"] and r["params"]:
            k = (r["type"], r["exe_sha256"], r["input_session"], r["input_sha"], r["params"])
            keyd.setdefault(k, []).append(r)
    for k, lst in keyd.items():
        if len(lst) > 1:
            keep("DUPLICATE", ",".join(sorted(x["run_id"] for x in lst)), "DUPLICATE (same type/exe/input/params): " + ", ".join("%s(%s,%s)" % (x["run_id"], x["card"], x["ts"][:16]) for x in lst))
    claims = {}
    legacy_relative = []
    retired_outputs = []
    try:
        tomb_mod, tomb_ag, tomb_rows = _tombstones()
    except ValueError as e:
        print("runlog check: MALFORMED TOMBSTONES: %s" % e)
        return 2
    for r in rows:
        if not r["outputs"]:
            continue
        for o in r["outputs"].split(";"):
            o = o.strip()
            if not o:
                continue
            claims.setdefault(o.replace("\\", "/").lower(), set()).add((r["card"], r["run_id"]))
            if r["status"] in ("RUNNING", "ABORTED", "FAIL"):
                continue
            if is_remote(o):
                continue
            if os.path.exists(o):
                continue
            if is_relative_local(o):
                legacy_relative.append(o)
                continue
            if not os.path.exists(o):
                tomb = tomb_mod.lookup(tomb_rows, tomb_mod.rel_of(tomb_ag, o)) if not tomb_mod.rel_of(tomb_ag, o).startswith("..") else None
                if tomb:
                    retired_outputs.append(o)
                    continue
                keep("MISSING", "%s|%s" % (r["run_id"], o), "MISSING OUTPUT: %s (%s, card %s, status %s)" % (o, r["run_id"], r["card"], r["status"]))
    for o, s in claims.items():
        cards = {c for c, _ in s}
        if len(cards) > 1:
            ids = ",".join(sorted(i for _, i in s))
            keep("OVERWRITE", ids, "OVERWRITE RISK: output %s claimed by cards %s (%s)" % (o, ", ".join(sorted(cards)), ids.replace(",", ", ")))
    for r in rows:
        if r["integrity"].upper().startswith("FAIL"):
            keep("INTEGRITY", r["run_id"], "INTEGRITY FAIL recorded: %s (%s): %s" % (r["run_id"], r["card"], r["integrity"]))
    try:
        records = read_sidecar()
    except ValueError as e:
        print("runlog check: MALFORMED OUTPUTS SIDECAR: %s" % e)
        return 2
    row_ids = {r["run_id"]: r for r in rows}
    hashed = 0
    for rid, rec in records.items():
        if rid not in row_ids:
            findings.append("outputs record for %s has no row in the register" % rid)
            continue
        for p, sha, size in rec["entries"]:
            hashed += 1
            state, detail = hash_state(p, sha, size)
            if state == "MATCH":
                continue
            if state == "MISSING":
                if tomb_mod.rel_of(tomb_ag, p).startswith("..") or not tomb_mod.lookup(tomb_rows, tomb_mod.rel_of(tomb_ag, p)):
                    keep("HASH", "%s|%s" % (rid, p), "HASH MISSING: recorded output %s of %s (%s) is gone" % (p, rid, row_ids[rid]["card"]))
            else:
                keep("HASH", "%s|%s" % (rid, p), "HASH MISMATCH: %s of %s (%s) changed after the run was registered: %s" % (p, rid, row_ids[rid]["card"], detail))
    if hashed:
        print("runlog check: %d recorded output hashes in %s compared" % (hashed, os.path.basename(sidecar_path())))
    with_id = [(r, m.group(1)) for r in rows for m in [INPUT_ID_RE.search(r["notes"])] if m]
    if with_id:
        try:
            dl = _datalib()
            lib = {x["id"]: x for x in dl.must_read()}
        except Exception as e:           # any failure to read the library is a finding, never a silent skip
            findings.append("input_id rows exist (%d) but the datalib index cannot be read: %s" % (len(with_id), str(e).splitlines()[0]))
            lib = None
        if lib is not None:
            for r, i in with_id:
                if i not in lib:
                    findings.append("line %d %s: input_id %s is not in the datalib index" % (r["_line"], r["run_id"], i))
                elif r["input_sha"] and not lib[i]["sha256"].startswith(r["input_sha"]):
                    findings.append("line %d %s: input_sha %s disagrees with the library sha of %s (%s...)" % (r["_line"], r["run_id"], r["input_sha"][:16], i, lib[i]["sha256"][:16]))
    stale = sorted(set(acks) - used_acks)
    print("runlog check: %d rows in %s, %d findings (%d acknowledged in %s, %d stale acks)" % (len(rows), path, len(findings), len(used_acks), os.path.basename(ack_path()), len(stale)))
    if retired_outputs:
        print("runlog check: %d output(s) retired, see docs/agentenv/TOMBSTONES.tsv (not findings); first: %s" % (len(retired_outputs), retired_outputs[0]))
    if legacy_relative:
        print("runlog check: %d outputs recorded as relative paths before add made them absolute; existence not checkable" % len(legacy_relative))
    for f in findings:
        print("  - " + f)
    return 1 if findings else 0


# ---------------------------------------------------------------- main
def main(argv):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sp = ap.add_subparsers(dest="cmd", required=True)
    p = sp.add_parser("add", help="append a run")
    p.add_argument("--card", required=True, help="card id, e.g. CARD_SMOOTHING_20261130")
    p.add_argument("--agent", required=True, help="who ran it, e.g. sonnet-worker / leader")
    p.add_argument("--type", required=True, choices=TYPES)
    p.add_argument("--exe-sha", default="", help="sha256 (prefix ok) of exe/so, or a file path (sha computed)")
    p.add_argument("--input-session", default="", help="data session name/path, e.g. s01/a")
    p.add_argument("--input-sha", default="", help="sha256 (prefix ok) of the input, or a file path")
    p.add_argument("--input-id", default="", help="datalib id (IN0001): verified with datalib (existence+sha), fills input_sha and, if empty, input_session; recorded as notes token input_id=IN0001")
    p.add_argument("--params", default="", help="CMD / parameter string (one line)")
    p.add_argument("--output", action="append", help="output path (repeatable)")
    p.add_argument("--outputs", nargs="+", metavar="FILE", help="existing output files whose sha256 and size are recorded in the sidecar (checked later by verify / check)")
    p.add_argument("--verify-cmd", default="", help="command that re-derives the pass/fail of this run; `verify <run_id>` runs it and reports its exit code")
    p.add_argument("--status", default="OK", choices=STATUSES)
    p.add_argument("--integrity", default="", help="integrity-check result, e.g. 'PASS epochs=2390 KML ok' or 'FAIL: missing epoch'")
    p.add_argument("--notes", default="")
    p.add_argument("--ts", default="", help="ISO time (default now)")
    p.set_defaults(fn=cmd_add)
    p = sp.add_parser("find", help="list matching rows (substring filters, AND)")
    for n in ("card", "agent", "input", "input-id", "params", "output", "notes", "since", "exe-sha"):
        p.add_argument("--" + n)
    p.add_argument("--type", choices=TYPES)
    p.add_argument("--status", choices=STATUSES)
    p.add_argument("--count", action="store_true")
    p.add_argument("--require", action="store_true", help="exit 1 when nothing matches")
    p.set_defaults(fn=cmd_find)
    p = sp.add_parser("resolve", help="print the registered local output path of a run (run_id or notes key=<k>); exit 1 when missing")
    p.add_argument("ident", help="run_id (R000123) or a key= token in notes")
    p.add_argument("--all", action="store_true", help="print every local output, not only the first")
    p.set_defaults(fn=cmd_resolve)
    p = sp.add_parser("ack", help="record a handled known finding in the sidecar (the register is never edited)")
    p.add_argument("kind", choices=ACK_KINDS)
    p.add_argument("keys", nargs="+", help="INTEGRITY: run_id; MISSING: run_id|output path; DUPLICATE: sorted run_ids joined by ','")
    p.add_argument("--reason", required=True)
    p.set_defaults(fn=cmd_ack)
    p = sp.add_parser("verify", help="recompute the recorded output hashes of a run and re-run its verify command; exit 0 only when all match and the command exits 0")
    p.add_argument("run_id", help="R000123")
    p.add_argument("--timeout", type=float, default=600.0, help="seconds allowed for the verify command")
    p.set_defaults(fn=cmd_verify)
    p = sp.add_parser("check", help="audit the register")
    p.set_defaults(fn=cmd_check)
    a = ap.parse_args(argv)
    if hasattr(a, "exe_sha") and a.cmd == "find":
        pass
    try:
        return a.fn(a)
    except RuntimeError as e:
        print(str(e), file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
