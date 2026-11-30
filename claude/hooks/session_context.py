"""SessionStart hook (matcher startup|resume|compact): re-inject the working state after a restart or a context compaction, so recovery does not depend on the
model remembering anything.

additionalContext (soft target TARGET_BYTES, hard cap CAP_BYTES = 6 KB; long strings are shortened, an L-/W-/P- ID is never cut):
  1 where to look                (one line: bank query command, AGENTS.md)
  2 CURRENT_FOCUS.md rows         (every in-progress line L-xx: line | status | next | waiting on | latest report)
  3 docs/focus/WAITING.md (every W-xx question), a PARKED pointer with its P-xx ids, the last 3 DISPATCH_LOG titles
It deliberately does NOT inject docs/bank/INDEX.md (it grows with every entry); the bank is reached through `harness query`.

Usage: hook (stdin JSON, stdout JSON)   |   python session_context.py --print   (plain text)   |   --check  (exit 2 when an input is missing/unparsable)
Failure inside the hook never blocks the session: the error text becomes the context (loud), exit 0.
"""
import json
import os
import re
import datetime
import sys

sys.dont_write_bytecode = True
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "..", "tools"))
import agent_locate
AG = agent_locate.project_dir_from_env()
CAP_BYTES = 6144
TARGET_BYTES = 4500
CLIP_WIDTHS = (90, 70, 55, 40, 28, 18)
HARNESS = 'python "%s"' % os.path.abspath(os.path.join(HERE, "..", "..", "tools", "harness.py"))
HOW = ("Rules and read order: AGENTS.md. Command prefix harness = " + HARNESS + ". Start every task with: harness query \"<path or topic>\" --limit=8 "
       "(docs/bank = decisions/patterns; baseline docs/BASELINES.md; archive docs/p2 and docs/closed only as a last resort).")
ROW_RE = re.compile(r"^\|\s*(L-\d{2,3})\s*\|(.*)$")
WAIT_RE = re.compile(r"^### (W-\d{2,3})\s+(.*)$", re.M)
PARK_RE = re.compile(r"^### (P-\d{2,3})\b", re.M)
GARDEN_RE = re.compile(r"^GARDEN_(20\d{6})(?:_\w+)?\.md$")
GARDEN_MAX_DAYS = 8


class ContextError(Exception):
    pass


def _read(path):
    if not os.path.isfile(path):
        raise ContextError("missing input file: %s" % path)
    with open(path, "rb") as f:
        return f.read().decode("utf-8-sig", "replace").replace("\r\n", "\n")


def _clip(s, n):
    s = " ".join(s.split())
    return s if len(s) <= n else s[:n - 1] + "…"


def focus_part(root, width):
    text = _read(os.path.join(root, "docs", "CURRENT_FOCUS.md"))
    out = [_clip(text.split("\n", 1)[0], 90), "IN PROGRESS (CURRENT_FOCUS rows: line | status | next | waiting on | latest report; detail docs/focus/<ID>.md):"]
    rows = 0
    for ln in text.split("\n"):
        m = ROW_RE.match(ln)
        if not m:
            continue
        cells = [c.strip() for c in m.group(2).split("|")]
        if len(cells) < 6:
            raise ContextError("CURRENT_FOCUS.md row %s has %d cells, expected ID | line | status | next | waiting | report | detail" % (m.group(1), len(cells) + 1))
        out.append("- %s %s: %s -> %s [%s] %s" % (m.group(1), _clip(cells[0], 24), _clip(cells[1], width), _clip(cells[2], width), _clip(cells[3], 16), _clip(cells[4], 40)))
        rows += 1
    if rows == 0:
        raise ContextError("CURRENT_FOCUS.md has no `| L-xx |` rows (layout changed; fix session_context.py)")
    waiting = _read(os.path.join(root, "docs", "focus", "WAITING.md"))
    out.append("WAITING FOR OWNER (docs/focus/WAITING.md):")
    for m in WAIT_RE.finditer(waiting):
        out.append("- %s %s" % (m.group(1), _clip(m.group(2), width + 40)))
    p2 = os.path.join(root, "docs", "p2")
    open_questions = []
    for fn in sorted(os.listdir(p2), reverse=True) if os.path.isdir(p2) else []:
        if fn.endswith(".md"):
            open_questions += ["%s: %s" % (fn[:-3], q) for q in re.findall(r"^- \[ \]\s+(.*)$", _read(os.path.join(p2, fn)), re.M)]
    out.append("REPORT QUESTIONS FOR OWNER (docs/p2 `- [ ]`, auto; full list tools/focus/open_items.py): %d" % len(open_questions))
    out += ["- " + _clip(q, width + 40) for q in open_questions[:5]]
    parked = PARK_RE.findall(_read(os.path.join(root, "docs", "focus", "PARKED.md")))
    out.append("PARKED %d items (%s) see docs/focus/PARKED.md; decided: docs/focus/DECIDED.md" % (len(parked), " ".join(parked)))
    return "\n".join(out)


def dispatch_part(root, n=3):
    text = _read(os.path.join(root, "docs", "DISPATCH_LOG.md"))
    heads = [l for l in text.split("\n") if l.startswith("## #")]
    if not heads:
        raise ContextError("DISPATCH_LOG.md has no '## #' headings")
    return "LAST %d DISPATCH_LOG ENTRIES:\n" % n + "\n".join("- " + _clip(h[3:], 120) for h in heads[-n:])


def reply_rules_part(root):
    pdir = os.path.join(root, "docs", "bank", "patterns")
    rules = []
    for fn in sorted(os.listdir(pdir)) if os.path.isdir(pdir) else []:
        if not (fn.startswith("PAT-") and fn.endswith(".md")):
            continue
        head = _read(os.path.join(pdir, fn)).split("\n---", 1)[0]
        if re.search(r"^trigger:\s*session\s*$", head, re.M) and re.search(r"^status:\s*active\s*$", head, re.M):
            m = re.search(r"^rule:\s*(.+)$", head, re.M)
            if not m:
                raise ContextError("%s has trigger: session but no rule:" % fn)
            rules.append("- %s: %s" % (fn[:8], m.group(1).strip()))
    return "REPLY RULES (apply to every reply):\n" + "\n".join(rules) if rules else ""


def garden_part(root, today=None):
    pdir = os.path.join(root, "docs", "p2")
    if not os.path.isdir(pdir):
        return ""
    dates = [m.group(1) for m in (GARDEN_RE.match(fn) for fn in os.listdir(pdir)) if m]
    if not dates:
        return "Gardening has never run: run python tools/garden/garden_scan.py"
    last = max(dates)
    overdue = ((today or datetime.date.today()) - datetime.datetime.strptime(last, "%Y%m%d").date()).days
    if overdue <= GARDEN_MAX_DAYS:
        return ""
    return "Gardening is %d days overdue (last GARDEN_%s): run python tools/garden/garden_scan.py" % (overdue, last)


def build(root=None, cap=CAP_BYTES, target=TARGET_BYTES, today=None):
    root = root or AG
    text = ""
    replies = reply_rules_part(root)
    garden = garden_part(root, today)
    for width in CLIP_WIDTHS:
        text = "\n\n".join(p for p in [HOW, garden, replies, focus_part(root, width), dispatch_part(root)] if p)
        if len(text.encode("utf-8")) <= target:
            return text
    if len(text.encode("utf-8")) > cap:
        raise ContextError("injection is %d B at the smallest clip width, over the %d B cap; archive in-progress lines to docs/focus/PARKED.md" % (len(text.encode("utf-8")), cap))
    return text


def main(argv):
    for st in (sys.stdout, sys.stderr):
        if hasattr(st, "reconfigure"):
            st.reconfigure(encoding="utf-8", errors="replace")
    if "--print" in argv or "--check" in argv:
        try:
            t = build()
        except ContextError as e:
            print("session_context: %s" % e, file=sys.stderr)
            return 2
        if "--print" in argv:
            print(t)
        else:
            print("ok %d bytes" % len(t.encode("utf-8")))
        return 0
    try:
        json.loads(sys.stdin.buffer.read().decode("utf-8"))
    except Exception:                                      # noqa: BLE001
        pass
    try:
        t = build()
    except Exception as e:                                 # noqa: BLE001  never block a session; make the failure visible in the context
        t = "session_context.py could not build the working-state summary (%s). Read docs/CURRENT_FOCUS.md and AGENTS.md by hand." % e
    print(json.dumps({"hookSpecificOutput": {"hookEventName": "SessionStart", "additionalContext": t}}))
    return 0


if __name__ == "__main__":
    try:
        import hook_metrics
        hook_metrics.install("session_context")
    except Exception:
        pass
    sys.exit(main(sys.argv[1:]))
