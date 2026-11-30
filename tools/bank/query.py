# -*- coding: utf-8 -*-
"""query.py -- compact bundle of the bank entries relevant to a path or a topic.  Read order (AGENTS.md): this query -> code map / function map -> code -> docs/p2, docs/closed (archive, last resort).

usage: harness query "<path or topic>" [--limit=8] [--include=decisions,patterns,architecture,troubleshooting] [--max-bytes=4096] [--root DIR]
Scoring: id match 20; a code_ref / covers path that is a prefix or equal of the query path (or the other way round) 12; each query term in the title 3 / in the body 1 (capped).
Output: one block per entry (id, status, title, file, one key paragraph, first two sources); the whole output is cut at --max-bytes with a note naming what was dropped.
Exit 0 = printed (possibly 'no match'); 2 = the bank itself is broken (fix with claude/hooks/bank_check.py --check)."""
import os
import re
import sys

sys.dont_write_bytecode = True
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import bank_lib as B  # noqa: E402

KEY_SECTION = {"ADR": "Decision", "PAT": "Intent", "ARC": "Responsibility", "TRB": "Symptoms", "REF": "Key results"}
SECOND = {"PAT": "Solution", "TRB": "Fix", "ARC": "Interfaces & Dependencies", "ADR": "Consequences", "REF": "Relevance"}


def section(body, name, n=190):
    m = re.search(r"^## %s\s*\n(.*?)(?=^## |\Z)" % re.escape(name), body, re.M | re.S)
    if not m:
        return ""
    t = " ".join(m.group(1).split())
    return t if len(t) <= n else t[:n] + "..."


def terms(q):
    out = []
    for w in re.findall(r"[A-Za-z0-9_\.\-/\\]+|[\u4e00-\u9fff]+", q):
        w = w.replace("\\", "/")
        if re.match(r"[\u4e00-\u9fff]+$", w):
            out += [w] if len(w) <= 2 else [w[i:i + 2] for i in range(len(w) - 1)]
        elif len(w) >= 2:
            out.append(w.lower())
    return out


def qp_hit(q, ref):
    """does this code_ref mention the queried path or function name?"""
    qn = q.strip().replace("\\", "/").lower()
    return bool(qn) and qn in ref.lower()


def score(it, q, ts):
    s = 0
    if q.strip().upper() == it["id"]:
        s += 20
    qp = q.strip().replace("\\", "/")
    if "/" in qp or re.search(r"\.\w{1,4}$", qp):
        for ref in it.get("code_refs", []):
            p = B.parse_ref(ref)[0]
            fn = B.parse_ref(ref)[1] or ""
            if qp == p or qp.startswith(p.rstrip("/") + "/") or p.startswith(qp.rstrip("/") + "/") or (fn and qp.endswith("::" + fn)):
                s += 12
        for c in it.get("covers", []):
            if qp == c or qp.startswith(c.rstrip("/") + "/") or c.startswith(qp.rstrip("/") + "/"):
                s += 8
    else:
        for ref in it.get("code_refs", []):
            fn = B.parse_ref(ref)[1] or ""
            if fn and fn.lower() == qp.lower():
                s += 12
    title = it["title"].lower()
    body = it.get("_body", "").lower()
    if it["_prefix"] == "REF":
        for ident in re.findall(r"\d{4}\.\d{4,5}|10\.\d{4,9}/\S+", q):
            if ident.lower() in it.get("cite", "").lower():
                s += 20
        body +=" " + " ".join(it.get(k, "") for k in B.REF_SEARCH_KEYS).lower() + " " + " ".join(it.get("topics", [])).lower()
    s += sum(3 for t in ts if t in title)
    s += min(10, sum(1 for t in ts if t in body))
    if it.get("status") != "active":
        s = int(s * 0.5)
    return s


def main(argv):
    for st in (sys.stdout, sys.stderr):
        if hasattr(st, "reconfigure"):
            st.reconfigure(encoding="utf-8", errors="replace")
    root, limit, maxb, inc = B.AG, 8, 4096, [d for d, _ in B.KINDS]
    args = []
    i = 0
    while i < len(argv):
        a = argv[i]
        if a == "--root":
            root = os.path.abspath(argv[i + 1])
            i += 1
        elif a.startswith("--limit="):
            limit = int(a.split("=", 1)[1])
        elif a.startswith("--max-bytes="):
            maxb = int(a.split("=", 1)[1])
        elif a.startswith("--include="):
            inc = [x for x in a.split("=", 1)[1].split(",") if x]
            bad = [x for x in inc if x not in dict(B.KINDS)]
            if bad:
                print("unknown --include category: %s (valid: %s)" % (",".join(bad), ",".join(d for d, _ in B.KINDS)), file=sys.stderr)
                return 2
        else:
            args.append(a)
        i += 1
    if not args:
        print(__doc__, file=sys.stderr)
        return 2
    q = " ".join(args)
    items, problems = B.load_bank(root)
    if problems:
        print("bank is broken, query refused:\n  " + "\n  ".join(problems[:5]), file=sys.stderr)
        return 2
    ts = terms(q)
    ranked = sorted(((score(it, q, ts), it) for it in items if it["_kind"] in inc), key=lambda x: (-x[0], x[1]["id"]))
    ranked = [(s, it) for s, it in ranked if s > 0][:limit]
    if not ranked:
        print("no bank entry matches %r (categories: %s). Next: docs/function_map (funcmap show), then the code; docs/p2 and docs/closed only as a last resort." % (q, ",".join(inc)))
        return 0
    out, used = [], 0
    for rank, (s, it) in enumerate(ranked, 1):
        p = it["_prefix"]
        sup = B.SUPERSEDED_RE.match(it["status"])
        shown_status = "superseded by %s" % sup.group(1) if sup else it["status"]
        blk = "[%s] %s (%s) %s\n  file: docs/bank/%s\n  %s: %s\n" % (it["id"], it["title"], shown_status, it["date"], os.path.relpath(it["_path"], os.path.join(root, "docs", "bank")).replace("\\", "/"),
                                                                       KEY_SECTION[p], section(it["_body"], KEY_SECTION[p]))
        sec2 = section(it["_body"], SECOND[p], 140)
        if sec2:
            blk += "  %s: %s\n" % (SECOND[p], sec2)
        if it.get("code_refs"):
            shown = [r.rsplit("@", 1)[0] for r in it["code_refs"] if qp_hit(q, r)][:3] or [r.rsplit("@", 1)[0] for r in it["code_refs"][:3]]
            blk += "  code: %s\n" % "; ".join(shown)
        if p == "REF":
            blk += "  cite: %s | read_depth: %s\n" % (it["cite"][:120], it["read_depth"][:60])
        blk += "  sources: %s\n" % "; ".join(it["sources"][:2])
        if used + len(blk.encode("utf-8")) > maxb:
            out.append("... %d more matching entries cut at --max-bytes=%d (ids: %s); rerun with --include or a narrower query"
                       % (len(ranked) - rank + 1, maxb, ", ".join(x["id"] for _s, x in ranked[rank - 1:])))
            break
        out.append(blk.rstrip("\n"))
        used += len(blk.encode("utf-8"))
    print("\n".join(out))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
