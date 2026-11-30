import glob
import os
import re
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
import agent_paths as AP
AG = AP.AG


class SourceError(Exception):
    pass


def rd(rel):
    p = os.path.join(AG, rel)
    if not os.path.isfile(p):
        raise SourceError("missing source: %s" % rel)
    with open(p, "rb") as f:
        return f.read().decode("utf-8-sig").replace("\r\n", "\n")


def active():
    rows = []
    for m in re.finditer(r"^\|\s*(L-\d+)\s*\|(.*)$", rd("docs/CURRENT_FOCUS.md"), re.M):
        c = [x.strip() for x in m.group(2).split("|")]
        if len(c) < 5:
            raise SourceError("CURRENT_FOCUS row %s malformed" % m.group(1))
        rows.append("%s %s -> %s [waiting on %s]" % (m.group(1), c[0], c[2], c[3]))
    if not rows:
        raise SourceError("CURRENT_FOCUS.md has no L rows")
    return rows


def headed(rel, idre, field=None):
    text = rd(rel)
    out = []
    for m in re.finditer(r"^### (%s)\s+(.*?)\n(.*?)(?=^### |\Z)" % idre, text, re.M | re.S):
        line = "%s %s" % (m.group(1), m.group(2).strip())
        if field:
            f = re.search(r"^- %s:\s*(.*)$" % field, m.group(3), re.M)
            line += " -> %s: %s" % (field, f.group(1).strip() if f else "(not recorded)")
        out.append(line)
    return out


def decided_follow_ups(active_ids):
    out = []
    for m in re.finditer(r"^### (W-\d+)[^\n]*\n(?:(?!^### )[^\n]*\n)*?- follow_up:\s*(L-\d+|none)([^\n]*)", rd("docs/focus/DECIDED.md"), re.M | re.S):
        if m.group(2) != "none":
            out.append("%s follow_up %s%s%s" % (m.group(1), m.group(2), m.group(3).rstrip(), "" if m.group(2) in active_ids else " (not an active line!)"))
    return out


def checkboxes():
    out = []
    files = sorted(glob.glob(os.path.join(AG, "docs", "focus", "*.md"))) + sorted(glob.glob(os.path.join(AG, "docs", "bank", "decisions", "ADR-*.md")))
    for fn in files:
        rel = os.path.relpath(fn, AG).replace("\\", "/")
        for i, ln in enumerate(rd(rel).split("\n"), 1):
            m = re.match(r"^\s*- \[ \]\s+(.*)$", ln)
            if m:
                out.append("%s:%d %s" % (rel, i, m.group(1)))
    return out


def report_questions():
    out, seen = [], set()
    for fn in sorted(glob.glob(os.path.join(AG, "docs", "p2", "*.md")), key=os.path.getmtime, reverse=True):
        rel = os.path.relpath(fn, AG).replace("\\", "/")
        text = rd(rel)
        m = re.search(r"^## Owner decisions\s*\n(.*?)(?=^## |\Z)", text, re.M | re.S)
        for l in (m.group(1).split("\n") if m else []):
            if l.startswith("- ") and not l.startswith(("- [ ]", "- [x]", "- [X]")) and l.strip() != "- none":
                raise SourceError("%s: question not a checkbox (write `- [ ] ...`, answered `- [x] ... → answer: ...`): %s" % (rel, l))
        for q in re.finditer(r"^- \[ \]\s+(.*)$", text, re.M):
            if q.group(1).strip() not in seen:
                seen.add(q.group(1).strip())
                out.append("%s: %s" % (os.path.basename(rel)[:-3], q.group(1).strip()))
    return out


def main():
    try:
        act = active()
        ids = {a.split()[0] for a in act}
        sections = [
            ("Active lines (CURRENT_FOCUS)", act),
            ("Waiting for the owner (WAITING)", headed("docs/focus/WAITING.md", r"W-\d+")),
            ("Decided, no card yet (DECIDED follow_up)", decided_follow_ups(ids)),
            ("Open checkboxes (docs/focus, ADR)", checkboxes()),
            ("Report questions for you (docs/p2, listed until answered)", report_questions()),
            ("Parked (PARKED)", headed("docs/focus/PARKED.md", r"P-\d+", "resume when")),
        ]
    except SourceError as e:
        sys.stderr.write("open_items: %s\n" % e)
        return 2
    out = []
    for title, items in sections:
        out.append("## %s (%d)" % (title, len(items)))
        out += ["- " + x for x in items] or ["- (none)"]
    sys.stdout.buffer.write(("\n".join(out) + "\n").encode("utf-8"))
    return 0


if __name__ == "__main__":
    sys.exit(main())
