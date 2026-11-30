"""Stop hook (docs must be enforced, not left to discipline): the Leader may not end a turn while the
agent docs are behind the reports.

Four checks (the 4th: reports dated >= RESULT_SECTION_SINCE need a valid `## Result` section, docs/agentenv/REPORT_SPEC.md; CURRENT_FOCUS generated columns must equal tools/focus/pm_build.py) on the agent repo docs: 1. every docs/p2/*.md is listed in docs/agentenv/REPORT_INDEX.tsv (the hook runs tools/index/build_report_index.py itself)
  2. every docs/p2/*.md dated >= FOCUS_SINCE is named in docs/CURRENT_FOCUS.md or docs/focus/*.md -> fix: name it in the line's docs/focus/<ID>.md
  3. focus ledger (ledger_findings): row/question length, CURRENT_FOCUS size, no vanished or reused L-/W-/P- ID; .snapshot.json is kept by the check
Reports older than FOCUS_SINCE are grandfathered for check 2 (CURRENT_FOCUS was rebuilt 2026-10-21 from them).

Exit 2 + stderr blocks the stop and tells Claude what to fix.  Bypass for a turn where fixing is impossible:
create .agent_state/ALLOW_STALE_DOCS (owner or Leader, say why in the reply), delete it afterwards.
Malformed hook input or a missing docs tree never blocks (fail open, but say so on stderr).
Usage outside the hook: python docs_freshness.py --check   (prints findings, exit 1 if stale)
"""
import json
import os
import re
import unicodedata
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "tools"))
import agent_paths as AP

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import stop_scope as SS

ATTRIBUTION = {}
AG =os.environ.get("AGENT_PROJECT_DIR") or AP.AG
FOCUS_SINCE = AP.SINCE["focus"]
QUESTION_SECTION_SINCE = AP.SINCE["question_section"]
RESULT_SECTION_SINCE = AP.SINCE["result_section"]
ALLOW_FILE = os.path.join(os.environ.get("AGENT_STATE_DIR") or os.path.dirname(os.path.abspath(__file__)), "ALLOW_STALE_DOCS")
DATE_RE = re.compile(r"_(20\d{6})")
ID_RE = re.compile(r"\b[LWP]-\d{2,3}\b")
ROW_RE = re.compile(r"^\|\s*(L-\d{2,3})\s*\|")
HEADING_RE = re.compile(r"^### ([LWP]-\d{2,3})\b(.*)$", re.M)
FOCUS_ROW_MAX = 300
WAIT_Q_MAX = 200
FOCUS_MAX_BYTES = 3000
SNAPSHOT_NAME = ".snapshot.json"


def _read(path):
    with open(path, encoding="utf-8", errors="replace") as fh:
        return fh.read().replace("\r\n", "\n")


def _entries(text):
    out = []
    for m in HEADING_RE.finditer(text):
        end = text.find("\n### ", m.end())
        out.append((m.group(1), m.group(2).strip(), text[m.start():len(text) if end < 0 else end]))
    return out


def ledger_state(ag):
    fdir = os.path.join(ag, "docs", "focus")
    focus_text = _read(os.path.join(ag, "docs", "CURRENT_FOCUS.md"))
    problems = []
    if not os.path.isdir(fdir):
        return ["docs/focus/ is missing -> restore it (WAITING.md, DECIDED.md, PARKED.md, L-xx.md)"], set(), set(), {}
    texts = {}
    for name in ("WAITING.md", "DECIDED.md", "PARKED.md"):
        path = os.path.join(fdir, name)
        if not os.path.isfile(path):
            problems.append("docs/focus/%s is missing -> restore it (moved items must stay somewhere)" % name)
        else:
            texts[name] = _read(path)
    done_path = os.path.join(fdir, "DONE.md")
    texts["DONE.md"] = _read(done_path) if os.path.isfile(done_path) else ""
    if problems:
        return problems, set(), set(), {}

    focus_bytes = len(focus_text.encode("utf-8"))
    if focus_bytes > FOCUS_MAX_BYTES:
        problems.append("CURRENT_FOCUS.md is %d B (> %d B) -> move long text to a report or docs/focus/<ID>.md and keep one sentence plus a pointer here" % (focus_bytes, FOCUS_MAX_BYTES))
    active, seen = set(), set()
    titles = {"active": {}, "resolved": {}}
    for ln in focus_text.split("\n"):
        m = ROW_RE.match(ln)
        if not m:
            continue
        i = m.group(1)
        if i in seen:
            problems.append("%s appears twice in CURRENT_FOCUS.md -> one row per ID" % i)
        seen.add(i)
        active.add(i)
        cells = ln.split("|")
        titles["active"][i] = cells[2].strip() if len(cells) > 2 else ""
        if len(ln) > FOCUS_ROW_MAX:
            problems.append("CURRENT_FOCUS.md row %s is %d chars (> %d) -> move long text to a report or docs/focus/%s.md and keep one sentence plus a pointer here" % (i, len(ln), FOCUS_ROW_MAX, i))
    seen = set()
    parked_ids = {i for i, _, _ in _entries(texts["PARKED.md"])}
    for i, title, body in _entries(texts["WAITING.md"]):
        owner = re.search(r"^- belongs to:\s*([LP]-\d{2,3})", body, re.M)
        if not owner:
            problems.append("WAITING.md %s has no `- belongs to: L-xx` line -> name the line this question belongs to" % i)
        elif owner.group(1) in parked_ids:
            problems.append("WAITING.md %s belongs to parked %s -> move it into that PARKED entry (handled when it resumes), "
                            "do not ask %s now" % (i, owner.group(1), AP.OWNER))
        if i in seen:
            problems.append("%s appears twice in WAITING.md -> one entry per ID" % i)
        seen.add(i)
        active.add(i)
        titles["active"][i] = title
        if len(title) > WAIT_Q_MAX:
            problems.append("WAITING.md %s question is %d chars (> %d) -> move long text to a report or docs/focus/%s.md and keep one sentence plus a pointer here" % (i, len(title), WAIT_Q_MAX, i))

    resolved, resumed, follow = set(), set(), []
    for name in ("PARKED.md", "DECIDED.md", "DONE.md"):
        seen = set()
        for i, title, body in _entries(texts[name]):
            if i in seen:
                problems.append("%s appears twice in %s -> IDs are never reused" % (i, name))
            seen.add(i)
            titles["resolved"][i] = re.sub(r"\s*resumed\b.*$", "", title)
            ids = {i}
            if name == "DECIDED.md":
                body_follow = re.findall(r"^- follow_up:\s*(.*)$", body, re.M)
                if not body_follow or not body_follow[0].strip():
                    problems.append("DECIDED.md %s has no `- follow_up:` line -> write `none` or the card / L-ID that still has to be opened" % i)
                else:
                    follow.append((i, body_follow[0]))
            if name == "PARKED.md":
                for m in re.finditer(r"^- former ID:\s*(.*)$", body, re.M):
                    ids.update(ID_RE.findall(m.group(1)))
            if name == "DONE.md":
                named = re.findall(r"[A-Z][A-Z0-9_]+_20\d{6}", body)
                if not any(os.path.isfile(os.path.join(ag, "docs", "p2", r + ".md")) for r in named):
                    problems.append("DONE.md %s names no existing docs/p2 report -> add the report name (e.g. FOO_20261111)" % i)
            resolved |= ids
            if name == "PARKED.md" and "resumed" in title:
                resumed |= ids
    for i in sorted((active & resolved) - resumed):
        problems.append("%s is both active and resolved (ID reuse) -> new work gets a new ID; to resume a parked item add `resumed YYYY-MM-DD` to its PARKED heading" % i)
    for i, value in follow:
        for ref in ID_RE.findall(value):
            if ref not in active and ref not in resolved:
                problems.append("DECIDED.md %s follow_up points to %s which does not exist -> open that L-ID row in CURRENT_FOCUS.md first" % (i, ref))
    return problems, active, resolved, titles


def _norm_title(s):
    return "".join(c for c in s.lower() if unicodedata.category(c)[0] not in "PZC")


def ledger_findings(ag):
    problems, active, resolved, titles = ledger_state(ag)
    snap_path = os.path.join(ag, "docs", "focus", SNAPSHOT_NAME)
    if os.path.isfile(snap_path):
        try:
            snap = json.loads(_read(snap_path))
            old_active, old_resolved = set(snap["active"]), set(snap["resolved"])
            old_titles = snap.get("titles", {})
        except Exception as e:
            problems.append("docs/focus/%s is unreadable (%s) -> delete it once; the next run recreates it" % (SNAPSHOT_NAME, e))
            old_active = old_resolved = set()
            old_titles = {}
        for bucket in ("active", "resolved"):
            for i, old in sorted(old_titles.get(bucket, {}).items()):
                new = titles.get(bucket, {}).get(i)
                if new is not None and _norm_title(new) != _norm_title(old):
                    problems.append("%s title changed (was `%s`, now `%s`) -> a new title needs a new ID; move the old ID to PARKED/DONE" % (i, old[:60], new[:60]))
        gone = sorted(old_active - active - resolved)
        if gone:
            problems.append("ID(s) %s vanished from CURRENT_FOCUS/WAITING -> move each to PARKED (with `- former ID: <id>`), DECIDED (W-xx) or DONE (name the report); never delete" % ", ".join(gone))
        lost = sorted(old_resolved - resolved)
        if lost:
            problems.append("resolved ID(s) %s were removed from PARKED/DECIDED/DONE -> restore them; entries may only be added" % ", ".join(lost))
    if not problems:
        try:
            with open(snap_path, "w", encoding="utf-8", newline="\n") as fh:
                json.dump({"active": sorted(active), "resolved": sorted(resolved), "titles": titles}, fh, ensure_ascii=False, sort_keys=True)
        except OSError as e:
            problems.append("cannot write docs/focus/%s (%s)" % (SNAPSHOT_NAME, e))
    return problems


DECISION_WORDS_RE = re.compile(r"approv|waiting (?:on|for) ?" + re.escape(AP.OWNER) + r"|checkbox|\d+ ?questions?", re.I)
REPORT_TOKEN_RE = re.compile(r"\b([A-Z][A-Z0-9_]{3,}?)(?:_(20\d{6}))?\b")
REGRESS_FAIL_RE = re.compile(r"regress[^;|]*?(\d+) ?FAIL", re.I)
LATEST_REPORT_RE = re.compile(r"^Latest report[^:]*:\s*([A-Z][A-Z0-9_]+_20\d{6})", re.M)


def open_texts(ag):
    out = []
    for ln in _read(os.path.join(ag, "docs", "CURRENT_FOCUS.md")).split("\n"):
        m = ROW_RE.match(ln)
        cells = ln.split("|")
        if m and len(cells) > 4:
            out.append(("CURRENT_FOCUS.md %s next" % m.group(1), cells[4]))
    fdir = os.path.join(ag, "docs", "focus")
    for name in sorted(os.listdir(fdir)) if os.path.isdir(fdir) else []:
        if name.endswith(".md"):
            for n, ln in enumerate(_read(os.path.join(fdir, name)).split("\n"), 1):
                if ln.startswith("- [ ]"):
                    out.append(("docs/focus/%s:%d" % (name, n), ln))
    return out


def report_file(p2, name, date):
    if date:
        path = os.path.join(p2, "%s_%s.md" % (name, date))
        return path if os.path.isfile(path) else None
    hits = sorted(f for f in os.listdir(p2) if re.match(re.escape(name) + r"_20\d{6}\.md$", f))
    return os.path.join(p2, hits[-1]) if hits else None


def latest_quick_regress(ag):
    runs = os.path.join(ag, "scratchpad", "agentenv3", "regress_runs")
    for d in sorted(os.listdir(runs), reverse=True) if os.path.isdir(runs) else []:
        try:
            s = json.loads(_read(os.path.join(runs, d, "summary.json")))
        except (OSError, ValueError):
            continue
        if s.get("mode") == "quick":
            n_fail = s.get("n_fail")
            own = [r for r in s.get("results") or [] if r.get("name") == "docs_fresh" and r.get("status") == "FAIL"]
            return d, (n_fail - len(own) if n_fail is not None else None)
    return None, None


def stale_open_items(ag):
    p2 = os.path.join(ag, "docs", "p2")
    problems = []
    run_id, n_fail = latest_quick_regress(ag)
    for where, text in open_texts(ag):
        if DECISION_WORDS_RE.search(text):
            for name, date in REPORT_TOKEN_RE.findall(text):
                path = report_file(p2, name, date)
                if not path:
                    continue
                body = _read(path)
                if "- [x]" in body or "- [ ]" in body:
                    problems.append("%s copies decisions from %s by hand; open_items.py lists that report's open checkboxes "
                                    "automatically -> delete the copy (keep the report as the only record)" % (where, os.path.basename(path)[:-3]))
        m = REGRESS_FAIL_RE.search(text)
        if m and n_fail is not None and int(m.group(1)) != n_fail:
            problems.append("%s says regress has %s FAIL, latest quick run %s has %d -> update the count"
                            % (where, m.group(1), run_id, n_fail))
    rows = {}
    for ln in _read(os.path.join(ag, "docs", "CURRENT_FOCUS.md")).split("\n"):
        m = ROW_RE.match(ln)
        cells = ln.split("|")
        if m and len(cells) > 6:
            rows[m.group(1)] = cells[6].strip()
    for i, cell in sorted(rows.items()):
        path = os.path.join(ag, "docs", "focus", i + ".md")
        latest = LATEST_REPORT_RE.search(_read(path)) if os.path.isfile(path) else None
        if latest and cell and latest.group(1) != cell:
            problems.append("docs/focus/%s.md `Latest report` is %s but the CURRENT_FOCUS row says %s -> make them the same"
                            % (i, latest.group(1), cell))
    return problems


RESULT_KEYS = ("line", "card", "outcome", "reason", "evidence", "refuted")
RESULT_ENUM = {"outcome": ("success", "failure", "partial", "open"), "evidence": ("V", "H", "W")}
RESULT_LINE_RE = re.compile(r"^(line|card|outcome|reason|evidence|refuted):[ \t]*(.*?)[ \t]*$", re.M)
RESULT_FIX = ("Fix: add a `## Result` section after the first paragraph with these six keys, one `key: value` per line, "
              "e.g. `## Result` / `line: L-07` / `card: CARD_NAME_20261119` / `outcome: success|failure|partial|open` / `reason: <one sentence>` / "
              "`evidence: V|H|W` / `refuted: none`")


def parse_result(text, line_ids=None):
    """Return (dict of the Result section keys, list of problems). line_ids=None skips the line existence check."""
    text = text.replace("\r\n", "\n")
    m = re.search(r"^## Result[ \t]*\n(.*?)(?=^## |\Z)", text, re.M | re.S)
    if not m:
        hint = " (the key lines are in another section; move them under `## Result`)" if RESULT_LINE_RE.search(text) else ""
        return {}, ["no `## Result` section%s. %s" % (hint, RESULT_FIX)]
    kv, errs = {}, []
    for k, v in RESULT_LINE_RE.findall(m.group(1)):
        if k in kv:
            errs.append("duplicate key `%s`" % k)
        kv[k] = v
    for k in RESULT_KEYS:
        if k not in kv:
            errs.append("missing key `%s`" % k)
        elif not kv[k]:
            errs.append("empty value for `%s`" % k)
    for k, allowed in RESULT_ENUM.items():
        v = kv.get(k)
        if v and v not in allowed:
            extra = " (no notes in brackets in the value; put the explanation in reason)" if re.search(r"[()]", v) else ""
            errs.append("`%s` must be one of %s, got `%s`%s" % (k, "|".join(allowed), v, extra))
    if kv.get("card") and not re.fullmatch(r"CARD_[A-Z0-9_]+_20\d{6}", kv["card"]):
        errs.append("`card` must look like CARD_NAME_YYYYMMDD, got `%s`" % kv["card"])
    if kv.get("line"):
        for i in re.split(r",\s*", kv["line"]):
            if not re.fullmatch(r"L-\d{2,3}", i):
                errs.append("`line` must be L-xx (comma separated for several), got `%s`" % i)
            elif line_ids is not None and i not in line_ids:
                errs.append("`line` %s does not exist in the focus ledger" % i)
    return kv, errs


def result_findings(ag, reports, line_ids):
    out = []
    for f in reports:
        d = DATE_RE.search(f)
        if not d or d.group(1) < RESULT_SECTION_SINCE:
            continue
        _, errs = parse_result(_read(os.path.join(ag, "docs", "p2", f)), line_ids)
        for e in errs:
            out.append(attribute("%s: `## Result` section: %s -> see docs/agentenv/REPORT_SPEC.md" % (f, e), [f], ag))
    return out


def generated_cell_findings(ag):
    path = os.path.join(ag, "tools", "focus", "pm_build.py")
    if not os.path.isfile(path):
        return []
    sys.path.insert(0, os.path.dirname(path))
    try:
        import pm_build
        want = pm_build.focus_cells(ag)
    except Exception as e:
        return ["pm_build.focus_cells failed (%s) -> fix tools/focus/pm_build.py" % e]
    finally:
        sys.path.pop(0)
    out = []
    for ln in _read(os.path.join(ag, "docs", "CURRENT_FOCUS.md")).split("\n"):
        m = ROW_RE.match(ln)
        cells = ln.split("|")
        if m and len(cells) > 6 and m.group(1) in want:
            status, latest = want[m.group(1)]
            if cells[3].strip() != status or cells[6].strip() != latest:
                out.append(attribute("CURRENT_FOCUS.md %s Status / Latest report are generated columns and differ from pm_build -> run: harness pm-build --write "
                                     "(do not edit them by hand)" % m.group(1), [latest + ".md"], ag))
    return out


def attribute(finding, report_names, ag):
    ATTRIBUTION[finding] = (tuple(os.path.join(ag, "docs", "p2", n) for n in report_names), "all")
    return finding


def findings(ag=AG):
    ATTRIBUTION.clear()
    p2 = os.path.join(ag, "docs", "p2")
    idx = os.path.join(ag, "docs", "agentenv", "REPORT_INDEX.tsv")
    focus = os.path.join(ag, "docs", "CURRENT_FOCUS.md")
    for path in (p2, idx, focus):
        if not os.path.exists(path):
            raise FileNotFoundError(path)
    reports = sorted(f for f in os.listdir(p2) if f.endswith(".md"))
    with open(idx, encoding="utf-8", errors="replace") as fh:
        idx_text = fh.read()
    focus_text = _read(focus)
    fdir = os.path.join(ag, "docs", "focus")
    if os.path.isdir(fdir):
        for name in sorted(os.listdir(fdir)):
            if name.endswith(".md"):
                focus_text += "\n" + _read(os.path.join(fdir, name))
    out = ledger_findings(ag) + stale_open_items(ag)
    _, led_active, led_resolved, _ = ledger_state(ag)
    out += result_findings(ag, reports, {i for i in led_active | led_resolved if i.startswith("L-")})
    out += generated_cell_findings(ag)
    unindexed = [f for f in reports if f not in idx_text]
    if unindexed:
        out.append("REPORT_INDEX.tsv is missing %d report(s): %s -> run: harness report-index"
                   % (len(unindexed), ", ".join(unindexed[:8]) + (" ..." if len(unindexed) > 8 else "")))
    unfocused = []
    for f in reports:
        m = DATE_RE.search(f)
        if m and m.group(1) >= FOCUS_SINCE and f[:-3] not in focus_text:
            unfocused.append(f)
    no_question_section = [f for f in reports if (DATE_RE.search(f) or [None, ""])[1] >= QUESTION_SECTION_SINCE
                           and not re.search(r"^## Owner decisions\s*$", _read(os.path.join(p2, f)), re.M)]
    for f in reports:
        sec = re.search(r"^## Owner decisions\s*\n(.*?)(?=^## |\Z)", _read(os.path.join(p2, f)), re.M | re.S)
        bad = [l for l in (sec.group(1).split("\n") if sec else []) if l.startswith("- ")
               and not l.startswith(("- [ ]", "- [x]", "- [X]")) and l.strip() != "- none"]
        if bad:
            out.append(attribute("%s: `## Owner decisions` line not a checkbox: %s -> write `- [ ] ...`, or exactly `- none` "
                                 "(explanations go in another section)" % (f, bad[0]), [f], ag))
    if no_question_section:
        out.append(attribute("report(s) without a `## Owner decisions` section: %s -> add it; each question one `- [ ] ...` line "
                             "(open_items.py lists them), or a single `- none`" % ", ".join(no_question_section), no_question_section, ag))
    if unfocused:
        out.append(attribute("CURRENT_FOCUS.md does not mention %d report(s) dated >= %s: %s -> add each to CURRENT_FOCUS "
                             "(line status, next step, who it waits on)" % (len(unfocused), FOCUS_SINCE, ", ".join(unfocused)), unfocused, ag))
    return out


def main():
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")
    if "--check" in sys.argv:
        f = findings()
        if not f:
            print("docs fresh")
            return 0
        transcript = sys.argv[sys.argv.index("--transcript") + 1] if "--transcript" in sys.argv[:-1] else ""
        if not transcript:
            print("\n".join(f))
            return 1
        results = SS.classify(f, ATTRIBUTION, AG, {"transcript_path": transcript})
        print("\n".join(line + SS.tag(verdict, reason) for line, verdict, reason in results))
        return 1 if SS.split(results)[0] else 0
    if os.path.exists(ALLOW_FILE):
        print("docs_freshness: bypassed by %s" % ALLOW_FILE, file=sys.stderr)
        return 0
    payload = SS.read_payload()
    try:
        f = findings()
        if any(x.startswith("REPORT_INDEX.tsv is missing") for x in f):
            import subprocess
            subprocess.run([sys.executable, os.path.join(AG, "tools", "index", "build_report_index.py")], cwd=AG,
                           stdin=subprocess.DEVNULL, capture_output=True, timeout=240)
            f = findings()
    except Exception as e:
        print("docs_freshness: check could not run (%s); not blocking" % e, file=sys.stderr)
        return 0
    if not f:
        return 0
    blocking, warnings = SS.split(SS.classify(f, ATTRIBUTION, AG, payload))
    if warnings:
        print("docs_freshness WARNING (not blocking; someone else's uncommitted work):\n- " + "\n- ".join(line + SS.tag(v, r) for line, v, r in warnings), file=sys.stderr)
    if not blocking:
        import hook_metrics
        hook_metrics.DECISION_OVERRIDE = "warn"
        return 0
    print("Agent docs are stale; fix before ending the turn (hook docs_freshness.py):\n- " + "\n- ".join(line + SS.tag(v, r) for line, v, r in blocking), file=sys.stderr)
    return 2


if __name__ == "__main__":
    try:
        import hook_metrics
        hook_metrics.install("docs_freshness")
    except Exception:
        pass
    sys.exit(main())
