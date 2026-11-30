#!/usr/bin/env python3
import contextlib
import csv
import io
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
HOOKS_DIR = os.path.join(HERE, "..", "..", "claude", "hooks")
sys.path.insert(0, HOOKS_DIR)
sys.path.insert(0, os.path.join(HERE, "..", "runlog"))
import docs_freshness as dfz
from runlog import FileLock

LEDGER_LOCK_REL = "docs/CURRENT_FOCUS.md"
LEDGER_HELD = set()

AG = dfz.AP.AG
BACKFILL_SINCE = dfz.AP.SINCE["backfill"]
PRE_ERA = "2026-10-28"
BACKFILL_REL = "scratchpad/pmauto/backfill.tsv"
BACKFILL_COLS = ["report", "line", "card", "result", "reason", "verified", "refuted", "source", "status"]
CARD_COLS = ["card", "dispatches", "first_dispatch", "target", "scope", "reports", "report_result", "status", "accepted_by", "runs"]
TIMELINE_COLS = ["line", "date", "report", "card", "result", "reason", "verified", "refuted", "source"]
RUN_LOG_COLS = ["run_id", "ts", "card", "agent", "type", "exe_sha256", "input_session", "input_sha",
                "params", "outputs", "status", "integrity", "notes"]
REASON_CAP = 60
CARD_RE = re.compile(r"CARD_[A-Z0-9_]+_20\d{6}")
CARD_PATH_RE = re.compile(r"phase3_lineage[/\\](CARD_[A-Z0-9_]+_20\d{6})\.md")
REPORT_RE = re.compile(r"\b[A-Z][A-Z0-9]*(?:_[A-Z0-9]+)*_20\d{6}\b")
DISPATCH_RE = re.compile(r"^## #(\d+)\s+(\d{4}-\d{2}-\d{2})[^\n]*?→ (\S+)", re.M)
HEAD_LINES = 12
PENDING_RE = r"to accept|not accepted|delivered, not accepted|- \[ \]"
FAIL_RE = re.compile(r"\b(?:refuted|fail(?:s|ed|ure)?|not met|no effect)\b", re.I)
OK_RE = re.compile(r"\b(?:all pass|pass(?:es|ed)?|met|fixed|done|shipped)\b", re.I)
USAGE = ("usage: pm_build.py [--write] [--check] [--backfill [--force]] [--root DIR]; "
         "no flag prints a summary; see docs/agentenv/REPORT_SPEC.md")


class PMError(Exception):
    pass


def rd(ag, rel):
    p = os.path.join(ag, rel)
    if not os.path.isfile(p):
        raise PMError("missing source: %s" % rel)
    with open(p, "rb") as f:
        return f.read().decode("utf-8-sig").replace("\r\n", "\n")


def clean(v):
    return re.sub(r"[\t\n\r]+", " ", str(v)).strip()


def tsv(cols, rows):
    out = io.StringIO()
    w = csv.writer(out, delimiter="\t", lineterminator="\n", quoting=csv.QUOTE_NONE, quotechar=None, escapechar=None)
    w.writerow(cols)
    for r in rows:
        w.writerow([clean(r.get(c, "")) for c in cols])
    return out.getvalue()


def read_tsv(ag, rel, cols, optional=False):
    if optional and not os.path.isfile(os.path.join(ag, rel)):
        return []
    lines = rd(ag, rel).split("\n")
    if lines and lines[-1] == "":
        lines.pop()
    if not lines or lines[0].split("\t") != cols:
        raise PMError("%s: header is not %s" % (rel, "\t".join(cols)))
    rows = []
    for n, ln in enumerate(lines[1:], 2):
        c = ln.split("\t")
        if len(c) != len(cols):
            raise PMError("%s:%d: %d columns, expected %d" % (rel, n, len(c), len(cols)))
        rows.append(dict(zip(cols, c)))
    return rows


def dispatches(ag):
    text = rd(ag, "docs/DISPATCH_LOG.md")
    ms = list(DISPATCH_RE.finditer(text))
    if not ms:
        raise PMError("docs/DISPATCH_LOG.md: no `## #N date -> target` entries")
    out = []
    for i, m in enumerate(ms):
        body = text[m.end():ms[i + 1].start() if i + 1 < len(ms) else len(text)]
        path_hit = CARD_PATH_RE.search(body)
        any_hit = CARD_RE.search(body)
        card = path_hit.group(1) if path_hit else (any_hit.group(0) if any_hit else "")
        out.append(dict(no=int(m.group(1)), date=m.group(2), target=m.group(3), card=card))
    return out


def report_files(ag):
    d = os.path.join(ag, "docs", "p2")
    if not os.path.isdir(d):
        raise PMError("missing docs/p2")
    return sorted(f[:-3] for f in os.listdir(d) if f.endswith(".md"))


def report_date(name):
    m = dfz.DATE_RE.search(name)
    return m.group(1) if m else ""


def line_ids(ag):
    problems, active, resolved, _ = dfz.ledger_state(ag)
    if problems:
        raise PMError("focus ledger: " + "; ".join(problems))
    return {i for i in active | resolved if i.startswith("L-")}


def answers(ag):
    out = []
    fdir = os.path.join(ag, "docs", "focus")
    for name in sorted(os.listdir(fdir)):
        if not name.endswith(".md"):
            continue
        for n, ln in enumerate(rd(ag, "docs/focus/" + name).split("\n"), 1):
            if "answer:" not in ln or not re.match(r"^\s*- \[[xX]\]", ln):
                continue
            reps = sorted({r for r in REPORT_RE.findall(ln) if not r.startswith("CARD_")} | set(CARD_RE.findall(ln)))
            tags = re.findall(r"\(([VHW])[^)]*\)", ln)
            out.append(("%s:%d" % (name, n), reps, tags[-1] if tags else "", ("rejected" if re.search(r"rejected|REJECT", ln) else "archived" if "answer: archived" in ln else "")))
    return out


def run_counts(ag):
    counts = {}
    for r in read_tsv(ag, "docs/RUN_LOG.tsv", RUN_LOG_COLS, optional=True):
        counts[r["card"]] = counts.get(r["card"], 0) + 1
    return counts


SUMMARY_SECTIONS = ("Summary", "Conclusion", "Result", "Verdict")


def summary_text(text):
    for head in SUMMARY_SECTIONS:
        m = re.search(r"^## %s[^\n]*\n(.*?)(?=^## |\Z)" % head, text, re.M | re.S)
        if m and m.group(1).strip():
            return re.sub(r"[*`]", "", " ".join(m.group(1).split()))[:400]
    return ""


def first_sentence(text):
    summary = summary_text(text)
    if summary:
        return summary
    m = re.match(r"# [^\n:]*:\s*(.+)", text)
    return re.sub(r"[*`]", "", m.group(1).strip()) if m else ""


def classify(sentence):
    bad = bool(FAIL_RE.search(sentence))
    good = bool(OK_RE.search(FAIL_RE.sub("", sentence)))
    if bad and good:
        return "partial"
    if bad:
        return "failure"
    if good:
        return "success"
    return ""


def line_candidates(ag, name):
    cands = set()
    for ln in rd(ag, "docs/CURRENT_FOCUS.md").split("\n"):
        m = dfz.ROW_RE.match(ln)
        if m and name in ln:
            cands.add(m.group(1))
    for f in sorted(os.listdir(os.path.join(ag, "docs", "focus"))):
        m = re.fullmatch(r"(L-\d{2,3})\.md", f)
        if m and name in rd(ag, "docs/focus/" + f):
            cands.add(m.group(1))
    if cands:
        return sorted(cands)
    for f in ("WAITING.md", "DECIDED.md", "PARKED.md", "DONE.md", "BACKGROUND.md"):
        if os.path.isfile(os.path.join(ag, "docs", "focus", f)):
            for _, _, body in dfz._entries(rd(ag, "docs/focus/" + f)):
                if name in body:
                    cands.update(re.findall(r"\bL-\d{2,3}\b", body))
    return sorted(cands)


def backfill_rows(ag):
    by_stem = {}
    for d in dispatches(ag):
        if d["card"]:
            by_stem.setdefault(d["card"][len("CARD_"):], d["card"])
    ans = answers(ag)
    rows = []
    for name in report_files(ag):
        if report_date(name) < BACKFILL_SINCE:
            continue
        text = rd(ag, "docs/p2/%s.md" % name)
        if not dfz.parse_result(text)[1]:
            continue
        cands = line_candidates(ag, name)
        sentence = first_sentence(text)
        verdict = classify(summary_text(text) or sentence)
        tags = [a[2] for a in ans if name in a[1] and a[2]]
        row = dict(report=name, line=cands[0] if len(cands) == 1 else "", card=by_stem.get(name, ""), result=verdict,
                   reason=sentence[:120], verified=tags[-1] if tags else "", refuted="", source="heuristic")
        why = []
        if not row["line"]:
            why.append("line ambiguous: " + ",".join(cands) if cands else "line unknown")
        why += ["%s unknown" % k for k in ("result", "reason", "verified") if not row[k]]
        row["status"] = "unresolved: " + "; ".join(why) if why else "inferred"
        rows.append(row)
    return rows


def timeline(ag, ids):
    rows, errs = [], []
    backfill = {r["report"]: r for r in read_tsv(ag, BACKFILL_REL, BACKFILL_COLS, optional=True)}
    for name in report_files(ag):
        text = rd(ag, "docs/p2/%s.md" % name)
        kv, e = dfz.parse_result(text, ids)
        if not e:
            for ln in kv["line"].split(","):
                rows.append(dict(line=ln.strip(), date=report_date(name), report=name, card=kv["card"], result=kv["outcome"],
                                 reason=kv["reason"], verified=kv["evidence"], refuted=kv["refuted"], source="report"))
        elif kv:
            errs.append("%s: invalid `## Result`: %s" % (name, "; ".join(e)))
        elif name in backfill and backfill[name]["line"] and backfill[name]["result"]:
            b = backfill[name]
            if b["line"] not in ids:
                raise PMError("%s: backfill line %s not in focus ledger" % (name, b["line"]))
            rows.append(dict(line=b["line"], date=report_date(name), report=name, card=b["card"], result=b["result"], reason=b["reason"],
                             verified=b["verified"] or "?", refuted=b["refuted"], source="backfill:" + b["source"]))
    if errs:
        raise PMError("\n".join(errs))
    rows.sort(key=lambda r: (r["line"], r["date"], r["report"]))
    return rows


def cited_cards(ag, reports):
    out = {}
    for name in reports:
        head = "\n".join(rd(ag, "docs/p2/%s.md" % name).split("\n")[:HEAD_LINES])
        for c in set(CARD_RE.findall(head)):
            out.setdefault(c, set()).add(name)
    return out


def focus_mentions(ag):
    lines = []
    fdir = os.path.join(ag, "docs", "focus")
    for name in sorted(os.listdir(fdir)):
        if name.endswith(".md"):
            for n, ln in enumerate(rd(ag, "docs/focus/" + name).split("\n"), 1):
                if not re.search(PENDING_RE, ln):
                    lines.append(("%s:%d" % (name, n), ln))
    return lines


def card_status(ag, tl):
    reports = report_files(ag)
    ans = answers(ag)
    runs = run_counts(ag)
    cited = cited_cards(ag, reports)
    mentions = focus_mentions(ag)
    result_of = {r["report"]: r["result"] for r in tl}
    cards = {}
    for d in dispatches(ag):
        if d["card"]:
            c = cards.setdefault(d["card"], dict(nos=[], date=d["date"], target=d["target"]))
            c["nos"].append(d["no"])
    rows = []
    for card in sorted(cards):
        reps = [r for r in reports if r == card[len("CARD_"):]]
        reps += [r["report"] for r in tl if r["card"] == card and r["report"] not in reps]
        reps += sorted(cited.get(card, ()))
        reps = sorted(set(reps))
        hits = [a for a in ans if card in a[1] or any(r in a[1] for r in reps)]
        if hits:
            status = next((h[3] for h in hits if h[3]), "accepted")
        elif not reps:
            status = "dispatched, not delivered"
        else:
            seen = [w for w, ln in mentions if any(r in ln for r in reps)]
            status, hits = ("presumed accepted", [(seen[0], [], "", "")]) if seen else ("delivered, not accepted", [])
        c = cards[card]
        rows.append(dict(card=card, dispatches=",".join("#%d" % n for n in sorted(c["nos"])), first_dispatch=c["date"], target=c["target"],
                         scope="pre" if c["date"] < PRE_ERA else "post", reports=",".join(reps),
                         report_result=",".join(result_of.get(r, "?") for r in reps), status=status,
                         accepted_by=",".join(h[0] + ("(%s)" % h[2] if h[2] else "") for h in hits), runs=runs.get(card, 0)))
    return rows


def focus_cells(ag):
    last_dispatch = {}
    for d in dispatches(ag):
        last_dispatch[d["card"]] = max(last_dispatch.get(d["card"], 0), d["no"])

    def recency(r):
        return (r["date"], last_dispatch.get(r["card"], 0), r["report"])

    best = {}
    for r in timeline(ag, line_ids(ag)):
        if r["source"].startswith("backfill:") and r["source"] != "backfill:leader":
            continue
        if r["line"] not in best or recency(r) > recency(best[r["line"]]):
            best[r["line"]] = r
    out = {}
    for i, r in best.items():
        v = r["verified"] if r["verified"] in ("V", "H", "W") else "unmarked"
        out[i] = ("%s (%s) %s-%s: %s" % (r["result"], v, r["date"][4:6], r["date"][6:], r["reason"][:REASON_CAP].rstrip()), r["report"])
    return out


def focus_text(ag):
    cells = focus_cells(ag)
    out = []
    for ln in rd(ag, "docs/CURRENT_FOCUS.md").split("\n"):
        m = dfz.ROW_RE.match(ln)
        c = ln.split("|")
        if m and len(c) > 6 and m.group(1) in cells:
            c[3], c[6] = " %s " % cells[m.group(1)][0], " %s " % cells[m.group(1)][1]
            ln = "|".join(c)
        out.append(ln)
    return "\n".join(out)


def outputs(ag):
    tl = timeline(ag, line_ids(ag))
    return {"docs/agentenv/CARD_STATUS.tsv": tsv(CARD_COLS, card_status(ag, tl)),
            "docs/agentenv/TIMELINE.tsv": tsv(TIMELINE_COLS, tl),
            "docs/CURRENT_FOCUS.md": focus_text(ag)}


@contextlib.contextmanager
def ledger_lock(ag):
    key = os.path.normcase(os.path.abspath(ag))
    if key in LEDGER_HELD:
        yield
        return
    lock = FileLock(os.path.join(ag, LEDGER_LOCK_REL))
    try:
        lock.__enter__()
    except RuntimeError as e:
        raise PMError(str(e))
    LEDGER_HELD.add(key)
    try:
        yield
    finally:
        LEDGER_HELD.discard(key)
        lock.__exit__(None, None, None)


def put(ag, rel, text):
    with ledger_lock(ag):
        os.makedirs(os.path.dirname(os.path.join(ag, rel)), exist_ok=True)
        with open(os.path.join(ag, rel), "wb") as f:
            f.write(text.encode("utf-8"))


def main(argv):
    if "-h" in argv or "--help" in argv:
        print(USAGE)
        return 0
    ag = os.path.abspath(argv[argv.index("--root") + 1]) if "--root" in argv else AG
    writes = "--write" in argv or "--backfill" in argv
    try:
        with ledger_lock(ag) if writes else contextlib.nullcontext():
            return run(argv, ag)
    except PMError as e:
        sys.stderr.write("pm_build: %s\n" % e)
        return 2


def run(argv, ag):
    try:
        if "--backfill" in argv:
            if os.path.exists(os.path.join(ag, BACKFILL_REL)) and "--force" not in argv:
                raise PMError("%s exists; --force overwrites Leader edits" % BACKFILL_REL)
            rows = backfill_rows(ag)
            os.makedirs(os.path.dirname(os.path.join(ag, BACKFILL_REL)), exist_ok=True)
            put(ag, BACKFILL_REL, tsv(BACKFILL_COLS, rows))
            bad = [r for r in rows if r["status"] != "inferred"]
            print("backfill: %d reports, %d inferred, %d unresolved -> %s" % (len(rows), len(rows) - len(bad), len(bad), BACKFILL_REL))
            return 0
        outs = outputs(ag)
        if "--write" in argv:
            for rel, text in sorted(outs.items()):
                put(ag, rel, text)
        if "--check" in argv:
            stale = [rel for rel, text in sorted(outs.items())
                     if not os.path.isfile(os.path.join(ag, rel)) or rd(ag, rel) != text]
            print("stale: " + ", ".join(stale) if stale else "pm_build outputs fresh")
            return 1 if stale else 0
        n_cards = outs["docs/agentenv/CARD_STATUS.tsv"].count("\n") - 1
        n_rows = outs["docs/agentenv/TIMELINE.tsv"].count("\n") - 1
        print("pm_build: %d cards, %d timeline rows%s" % (n_cards, n_rows, " (written)" if "--write" in argv else ""))
        return 0
    except PMError as e:
        sys.stderr.write("pm_build: %s\n" % e)
        return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
