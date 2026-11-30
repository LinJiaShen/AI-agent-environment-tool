# -*- coding: utf-8 -*-
"""build_report_index.py -- regenerate docs/agentenv/REPORT_INDEX.md (+ .tsv)

Usage (scans docs/ read-only, writes only the output files):
    harness report-index
    harness report-index --docs <repo>/docs --out <repo>/docs/agentenv

One row per md file: date, topic code, kind, one-line conclusion, status, file.
Conclusion extraction order:
  1. a section whose heading says one-line / plain summary
  2. a section whose heading says Result / Verdict / Conclusion / Answer / Summary / Status / TL;DR
  3. the first paragraph after the title (skipping metadata lines such as card:, date:, sha),
     preferring the first one with a verdict word (PASS / FAIL / accepted / refuted ...), else the first (how=first-para, less reliable)
  4. all of the above fail -> "needs review" (with the title)
PREREG / ADDENDUM files carry no conclusion; they are marked "pre-registration" and take the first paragraph; not a failure.
Status: a banner line within the first 15 lines (starting with > ** STATUS or a warning sign) that says SUPERSEDED / RETRACTED /
WITHDRAWN / DEPRECATED, or a sibling file named <file>.SUPERSEDED* -> "superseded"; the replacing file is extracted when named.
A reverse scan marks X superseded when another file's header says "replaces X.md". Files under closed/ are marked "closed".

Fails loudly: a read error is listed as "needs review" and the script exits 2;
finding fewer files than the configured minimum raises (a wrong path must not produce an empty index).
Standard library only, Python 3.9+.
"""
import argparse
import collections
import datetime
import io
import os
import re
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
import agent_paths as AP
MIN_FILES = AP.REPORT_INDEX_MIN_FILES

SCOPES = [
    ("root", None, False),
    ("p2", "p2", True),
    ("closed", "closed", True),
    ("report", "report", True),
]
EXCLUDED = ["repo_map", "agentenv"]
SKIP_DIRS = set()

STATUS_CURRENT = "current"
STATUS_CLOSED = "closed"
STATUS_SUPERSEDED = "superseded"
NEEDS_REVIEW = "needs review"
PREREG_MARK = "(pre-registration, no conclusion)"

RE_DATE_NAME = re.compile(r"(20\d\d)[-_]?(0[1-9]|1[0-2])[-_]?(0[1-9]|[12]\d|3[01])")
RE_H = re.compile(r"^(#{1,4})\s+(.*?)\s*$")
HEAD_ONE = re.compile(r"one-?line|plain\s*summary|in one sentence", re.I)
HEAD_CONC = re.compile(r"verdict|conclusion|answer|summary|^status|tl;?dr|^result", re.I)
RE_SUPER = re.compile(r"SUPERSEDED|RETRACTED|WITHDRAWN|DEPRECATED|ACTIVE\s*\(keep", re.I)
RE_SUPER_NEG = re.compile(r"ACTIVE\s*\(keep", re.I)
RE_MDREF = re.compile(r"([A-Za-z0-9_\-\.]{4,}\.md)")
RE_REPLACES = re.compile(r"supersedes|replaces", re.I)
META_START = re.compile(
    r"^(card|V\s*=|H\s*=|PREREG|written|date|Leader|time|duration|status:|>|"
    r"reviewed|verified|inputs?\b|zero\b|product\b|reference definition|package\b|harness|scope|"
    r"time base|data\b|script|outputs?\b|identity|exe\b|sha|build|worktree|figure|code\b)", re.I)
VERDICT_TOK = re.compile(r"PASS|FAIL|conclusion|accept|REQUEST|REJECT|refuted|confirmed|retracted|NO-?GO|GO\b|frozen", re.I)
RE_BANNER_START = re.compile(r"^\s*(>|\*\*|\u26a0|\U0001F534|STATUS|#\s*SUPERSEDED)", re.I)


def strip_md(s):
    s = re.sub(r"!\[[^\]]*\]\([^)]*\)", "", s)
    s = re.sub(r"\[([^\]]*)\]\([^)]*\)", r"\1", s)
    s = s.replace("**", "").replace("__", "").replace("`", "")
    s = re.sub(r"^\s*[-*+>]\s+", "", s)
    s = re.sub(r"\s+", " ", s).strip()
    return s


def esc(s):
    return s.replace("|", "\\|").replace("\n", " ")


def read_text(path):
    raw = open(path, "rb").read()
    if raw[:2] in (b"\xff\xfe", b"\xfe\xff"):
        return raw.decode("utf-16")
    try:
        return raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        try:
            return raw.decode("cp950")
        except UnicodeDecodeError:
            return raw.decode("utf-8", errors="replace")


def para_lines(lines, start, maxlines=3):
    out = []
    for ln in lines[start:]:
        if RE_H.match(ln):
            break
        t = ln.strip()
        if not t or re.match(r"^[|\-:\s]+$", t) or t.startswith("```"):
            if out and not t:
                if len(" ".join(out)) > 60:
                    break
            continue
        if t.startswith("|"):
            cells = [c.strip() for c in t.strip("|").split("|")]
            t = " / ".join(c for c in cells if c)
        out.append(strip_md(t))
        if len(out) >= maxlines:
            break
    return out


def extract_conclusion(lines, kind):
    heads = []
    for i, ln in enumerate(lines):
        m = RE_H.match(ln)
        if m and len(m.group(1)) >= 2:
            heads.append((i, strip_md(m.group(2))))
    for rx in (HEAD_ONE, HEAD_CONC):
        for i, h in heads:
            if rx.search(h):
                txt = " ".join(para_lines(lines, i + 1))
                if len(txt) >= 8:
                    return txt, "sec:" + h[:12]
    start = 0
    for i, ln in enumerate(lines):
        if RE_H.match(ln) and len(RE_H.match(ln).group(1)) == 1:
            start = i + 1
            break
    paras, cur = [], []
    in_code = False
    for ln in lines[start:start + 120]:
        t = ln.strip()
        if t.startswith("```"):
            in_code = not in_code
            continue
        if in_code:
            continue
        if not t or RE_H.match(t) or t.startswith("|"):
            if cur:
                paras.append(cur)
                cur = []
            continue
        if META_START.match(t):
            if cur:
                paras.append(cur)
                cur = []
            continue
        cur.append(strip_md(t))
    if cur:
        paras.append(cur)
    paras = [" ".join(p[:2]) for p in paras if len(" ".join(p)) >= 15]
    for p in paras:
        if VERDICT_TOK.search(p):
            return p, "first-para"
    if paras:
        return paras[0], "first-para"
    return "", "none"


def guess_kind(stem, scope):
    u = stem.upper()
    if "PREREG" in u and "ADDENDUM" in u:
        return "PREREG_ADDENDUM"
    if "PREREG" in u:
        return "PREREG"
    if "ADDENDUM" in u:
        return "ADDENDUM"
    if u.startswith("DERIVATION"):
        return "DERIVATION"
    if u.startswith("DESIGN"):
        return "DESIGN"
    if u in ("README", "SUMMARY") or u.startswith("SUMMARY"):
        return "SUMMARY"
    if u.startswith("ADR"):
        return "ADR"
    if "TABLE" in u:
        return "TABLE"
    return "REPORT"


def topic_code(stem):
    s = RE_DATE_NAME.sub("", stem)
    s = re.sub(r"__+", "_", s).strip("_- ")
    return s or stem


def find_date(name, title, lines, mtime):
    m = RE_DATE_NAME.search(name)
    if m:
        return "%s-%s-%s" % m.groups(), ""
    m = RE_DATE_NAME.search(title or "")
    if m:
        return "%s-%s-%s" % m.groups(), ""
    for ln in lines[:40]:
        m = re.search(r"(20\d\d)-(0[1-9]|1[0-2])-(0[1-9]|[12]\d|3[01])", ln)
        if m:
            return "%s-%s-%s" % m.groups(), "(in file)"
    return datetime.date.fromtimestamp(mtime).isoformat(), "(mtime)"


def main():
    ap = argparse.ArgumentParser()
    default_docs = os.path.join(AP.AG, "docs")
    ap.add_argument("--docs", default=default_docs)
    ap.add_argument("--out", default=os.path.join(default_docs, "agentenv"))
    a = ap.parse_args()
    docs = os.path.abspath(a.docs)
    if not os.path.isdir(docs):
        raise SystemExit("docs directory does not exist: " + docs)

    entries = []
    errors = []
    seen = set()
    for scope, sub, rec in SCOPES:
        base = docs if sub is None else os.path.join(docs, sub)
        if not os.path.isdir(base):
            continue
        if rec:
            walk = os.walk(base)
        else:
            walk = [(base, [], os.listdir(base))]
        for d, dirs, fnames in walk:
            dirs[:] = [x for x in dirs if os.path.relpath(os.path.join(d, x), docs).replace("\\", "/") not in SKIP_DIRS]
            for fn in sorted(fnames):
                if not fn.lower().endswith(".md"):
                    continue
                p = os.path.join(d, fn)
                if not os.path.isfile(p) or p in seen:
                    continue
                seen.add(p)
                rel = os.path.relpath(p, docs).replace("\\", "/")
                try:
                    text = read_text(p)
                    st = os.stat(p)
                except Exception as e:
                    errors.append((rel, repr(e)))
                    entries.append(dict(rel=rel, scope=scope, date="", dsrc="", code=topic_code(os.path.splitext(fn)[0]),
                                        kind="?", concl="%s (read failed: %s)" % (NEEDS_REVIEW, e), how="error", status="?", super=""))
                    continue
                lines = text.splitlines()
                title = ""
                for ln in lines[:30]:
                    m = RE_H.match(ln)
                    if m and len(m.group(1)) == 1:
                        title = strip_md(m.group(2))
                        break
                stem = os.path.splitext(fn)[0]
                kind = guess_kind(stem, scope)
                date, dsrc = find_date(fn, title, lines, st.st_mtime)
                concl, how = extract_conclusion(lines, kind)
                if kind in ("PREREG", "PREREG_ADDENDUM", "ADDENDUM") and how != "none":
                    concl = PREREG_MARK + " " + concl
                if how == "none":
                    if kind in ("PREREG", "PREREG_ADDENDUM", "ADDENDUM"):
                        concl, how = PREREG_MARK, "prereg"
                    else:
                        concl, how = "%s (no extractable paragraph; title: %s)" % (NEEDS_REVIEW, title[:80] or "none"), "none"
                status, sup = STATUS_CURRENT, ""
                head = lines[:40]
                for ln in head[:15]:
                    if RE_SUPER_NEG.search(ln):
                        continue
                    if RE_SUPER.search(ln) and RE_BANNER_START.search(ln):
                        refs = [r for r in RE_MDREF.findall(ln) if r != fn]
                        status = STATUS_SUPERSEDED + " (header banner)"
                        sup = refs[0] if refs else ""
                        break
                side = [x for x in os.listdir(d) if x.startswith(fn) and "SUPERSEDED" in x.upper() and x != fn]
                if side:
                    status = STATUS_SUPERSEDED + " (sibling file %s)" % side[0]
                if scope == "closed" and status == STATUS_CURRENT:
                    status = STATUS_CLOSED
                entries.append(dict(rel=rel, scope=scope, date=date, dsrc=dsrc, code=topic_code(stem), kind=kind,
                                    concl=concl[:240], how=how, status=status, super=sup, fn=fn, head=head))

    if len(entries) < MIN_FILES:
        raise SystemExit("found only %d md files (minimum %d), the path may be wrong: %s" % (len(entries), MIN_FILES, docs))

    by_base = collections.defaultdict(list)
    for e in entries:
        by_base[os.path.basename(e["rel"])].append(e)
    rev = 0
    for e in entries:
        if "head" not in e:
            continue
        for ln in e["head"]:
            if not RE_REPLACES.search(ln):
                continue
            if re.search(r"superseded by", ln, re.I):
                continue
            for ref in RE_MDREF.findall(ln):
                for t in by_base.get(ref, []):
                    if t is e or t["status"].startswith(STATUS_SUPERSEDED):
                        continue
                    t["status"] = STATUS_SUPERSEDED + " (per header of %s)" % os.path.basename(e["rel"])
                    t["super"] = os.path.basename(e["rel"])
                    rev += 1

    os.makedirs(a.out, exist_ok=True)
    now = datetime.datetime.now().strftime("%Y-%m-%d %H:%M")
    tot_md = 0
    for dp, dn, fn in os.walk(docs):
        tot_md += sum(1 for x in fn if x.lower().endswith(".md"))
    excl_counts = {}
    for ex in EXCLUDED:
        c = 0
        for dp, dn, fn in os.walk(os.path.join(docs, ex)):
            c += sum(1 for x in fn if x.lower().endswith(".md"))
        excl_counts[ex] = c
    n_manual = sum(1 for e in entries if e["concl"].startswith(NEEDS_REVIEW))
    n_prereg = sum(1 for e in entries if e["concl"].startswith(PREREG_MARK))
    n_sup = sum(1 for e in entries if e["status"].startswith(STATUS_SUPERSEDED))
    n_closed = sum(1 for e in entries if e["status"] == STATUS_CLOSED)
    how_cnt = collections.Counter(e["how"].split(":")[0] for e in entries)
    scope_cnt = collections.Counter(e["scope"] for e in entries)

    entries.sort(key=lambda e: (e["scope"], e["date"], e["rel"]), reverse=False)

    md = []
    md.append("# REPORT_INDEX — index of reports under docs/ (generated, do not edit)")
    md.append("")
    md.append("Generated by `harness report-index` (%s). Safe to rerun; hand edits are overwritten." % now)
    md.append("")
    md.append("## Coverage")
    md.append("")
    md.append("- Indexed md files: **%d** (md files under docs/: %d; the difference is the exclusions below, %d)." % (
        len(entries), tot_md, sum(excl_counts.values())))
    md.append("- Excluded (counted): " + ", ".join("%s %d" % (k, v) for k, v in excl_counts.items()) + ". Reason: generated indexes and agent-environment files.")
    md.append("- By scope: " + ", ".join("%s %d" % (k, v) for k, v in scope_cnt.most_common()) + ".")
    md.append("- Conclusion source: " + ", ".join("%s %d" % (k, v) for k, v in how_cnt.most_common()) + ". \"sec\" = from a conclusion-type section, \"first-para\" = first paragraph (less reliable), \"prereg\" = pre-registration without a conclusion, \"none\" = **%d need review**, \"error\" = %d read failures." % (n_manual, len(errors)))
    md.append("- Pre-registrations (PREREG / ADDENDUM): %d; superseded or retracted: %d; closed: %d." % (n_prereg, n_sup, n_closed))
    md.append("- Status is a **keyword heuristic** (SUPERSEDED / RETRACTED / WITHDRAWN in the first 40 lines, sibling files, reverse \"replaces X.md\"); misses are possible, read the header before citing.")
    md.append("- The one-line conclusion is an **extracted excerpt**, not a rewrite; when it conflicts with the file, the file wins.")
    md.append("")

    pref = collections.Counter()
    for e in entries:
        if e["scope"] in ("p2",):
            pref[re.split(r"[_\-]", e["code"])[0]] += 1
    md.append("## p2 topic prefixes (top 40)")
    md.append("")
    md.append("| prefix | count |")
    md.append("|---|---|")
    for k, v in pref.most_common(40):
        md.append("| %s | %d |" % (esc(k), v))
    md.append("")

    md.append("## Needs review (extraction or read failed)")
    md.append("")
    mlist = [e for e in entries if e["concl"].startswith(NEEDS_REVIEW)]
    if not mlist:
        md.append("None.")
    for e in mlist:
        md.append("- `%s` (%s)" % (e["rel"], e["concl"]))
    md.append("")

    cur = None
    for e in entries:
        if e["scope"] != cur:
            cur = e["scope"]
            md.append("")
            md.append("## Scope: %s (%d files, oldest first; (mtime) = no date in name or title, file modification time used)" % (cur, scope_cnt[cur]))
            md.append("")
            md.append("| date | code | kind | one-line conclusion | status | file |")
            md.append("|---|---|---|---|---|---|")
        st = e["status"] + ((" → " + e["super"]) if e["super"] and "per header" not in e["status"] and "sibling" not in e["status"] else "")
        md.append("| %s%s | %s | %s | %s | %s | `%s` |" % (
            e["date"], e["dsrc"], esc(e["code"]), e["kind"], esc(e["concl"]), esc(st), e["rel"]))
    md.append("")

    outp = os.path.join(a.out, "REPORT_INDEX.md")
    tmp = outp + ".tmp"
    with io.open(tmp, "w", encoding="utf-8", newline="\n") as f:
        f.write("\n".join(md))
    os.replace(tmp, outp)

    outt = os.path.join(a.out, "REPORT_INDEX.tsv")
    tmp = outt + ".tmp"
    with io.open(tmp, "w", encoding="utf-8", newline="\n") as f:
        f.write("date\tdate_src\tscope\tcode\tkind\tstatus\tsuperseded_by\thow\tfile\tconclusion\n")
        for e in entries:
            f.write("\t".join([e["date"], e["dsrc"], e["scope"], e["code"], e["kind"], e["status"], e["super"], e["how"],
                               e["rel"], e["concl"].replace("\t", " ")]) + "\n")
    os.replace(tmp, outt)

    print("indexed=%d total_md=%d manual=%d prereg=%d superseded=%d closed=%d errors=%d reverse_super=%d" % (
        len(entries), tot_md, n_manual, n_prereg, n_sup, n_closed, len(errors), rev))
    print("how:", dict(how_cnt))
    print("scopes:", dict(scope_cnt))
    print("excluded:", excl_counts)
    print("wrote", outp, outt)
    if errors:
        for r, e in errors:
            sys.stderr.write("READ ERROR %s %s\n" % (r, e))
        sys.exit(2)


if __name__ == "__main__":
    main()
