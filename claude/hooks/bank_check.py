"""Stop hook + `--check` (the owner rejected self-discipline as a control): the memory bank (docs/bank) may not fall behind the repo.

Interface = claude/hooks/docs_freshness.py:  Stop hook (stdin JSON, exit 2 + stderr blocks the stop), `--check` (print findings, exit 1 if any, 2 if broken input),
bypass file .agent_state/ALLOW_STALE_BANK, fail-open (loudly) when the checker itself cannot run.  Every finding names the fix command.

Checks (card CARD_AGENTENV4_BANK_20261028 section 2)
  1 schema        every bank file has its front matter fields, ids unique, `sources` exist, INDEX.md == regenerated
  2 architecture  ARC code_refs sha recomputed from the code; every code/ component directory covered by >= 1 ARC (COMPONENTS in tools/bank/bank_lib.py)
  3 troubleshoot  TRB code_refs sha recomputed; a vanished reference = the fix may no longer apply
  4 report gate   docs/p2/*.md dated >= REPORT_GATE_SINCE must carry a line `Bank: ADR-0001, TRB-0002` (existing ids) or `Bank: none - <reason>`
  5 decisions     every BASELINES.md table row and every CURRENT_FOCUS.md line that states an owner decision cites an existing ADR-NNNN
  6 memory        docs/bank/memory == the Claude memory dir (fix: harness sync-memory); each note is cited by a bank file (feedback: a PAT; trap-class, --list-traps: a TRB); Related ids are links (9)
  7 codemap       docs/bank/codemap.html source-hash == recomputed
  8 graph         docs/bank/graph/<scope>/meta.json source_hash == recomputed (call graphs; fix: python tools/graphify/build_all.py)
Stop hook auto-runs the regenerators for 6/1/7/8 first (auto_rebuild.log); usage: bank_check.py --check [--fix] [--list-traps]
"""
import os
import re
import sys

sys.dont_write_bytecode = True
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "..", "tools", "bank"))
sys.path.insert(0, os.path.join(HERE, "..", "..", "tools", "codemap"))
import bank_lib as B  # noqa: E402

sys.path.insert(0, HERE)
import stop_scope as SS

ATTRIBUTION = {}
ALLOW_FILE = os.path.join(os.environ.get("AGENT_STATE_DIR") or HERE, "ALLOW_STALE_BANK")
REPORT_GATE_SINCE = B.AP.SINCE["bank_report_gate"]
REPORT_DATE_RE = re.compile(r"_(20\d{6})")
BANK_LINE_RE = re.compile(r"^\s*(?:\*\*)?Bank:(?:\*\*)?\s*(.+?)\s*$", re.M)
BANK_NONE_RE = re.compile(r"^none\s*(?:--|—|-|:)\s*\S+")
ID_ANY_RE = re.compile(r"\b(?:ADR|PAT|ARC|TRB|REF)-\d{4}\b")
REF_ID_RE = re.compile(r"\bREF-\d{4}\b")
REF_GATE_SINCE = B.AP.SINCE["bank_ref_gate"]
REF_SKIP_DIRS = ("references", "memory", "graph")
CITE_RES = (re.compile(r"arXiv[:\s]*\d{4}\.\d{4,5}|arxiv\.org/abs/\d{4}\.\d{4,5}", re.I),
            re.compile(r"\b10\.\d{4,9}/\S+"),
            re.compile(r"\b[A-Z][a-zà-ÿ]+(?:[–-][A-Z][a-zà-ÿ]+)*(?: et al\.?)? \(?(?:19\d\d|20[01]\d|202[0-5])(?![\d-])"))
NOT_AUTHOR = frozenset("Feb Jan March April May June July August September October November December January February Wheels Update Status Version Release Copyright Challenge".split())
ADR_RE = re.compile(r"\bADR-\d{4}\b")
DECISION_LINE_RE = re.compile(B.AP.DECISION_LINE_PATTERN) if B.AP.DECISION_LINE_PATTERN else None
BASELINE_ROW_RE = re.compile(r"^\|\s*\d+\s*\|")
MAX_PER_CATEGORY = 12


def _read(path):
    with open(path, "rb") as f:
        return f.read().decode("utf-8-sig", "replace")


def _cap(lines, label):
    if len(lines) <= MAX_PER_CATEGORY:
        return lines
    return lines[:MAX_PER_CATEGORY] + ["%s: ... and %d more" % (label, len(lines) - MAX_PER_CATEGORY)]


def attribute(finding, paths, mode="any"):
    ATTRIBUTION[finding] = (tuple(paths), mode)
    return finding


def graph_scope_files(gl, root, scope):
    cfg = gl.load_cfg()
    files = set()
    for comp in gl.SCOPES[scope]["components"]:
        files.update(p for _, p in gl.list_component_files(gl.component_cfg(cfg, comp)))
    files.update(os.path.join(root, rel) for rel in gl.TOOL_FILES)
    arc_dir = os.path.join(root, "docs", "bank", "architecture")
    if os.path.isdir(arc_dir):
        files.update(os.path.join(arc_dir, fn) for fn in os.listdir(arc_dir) if fn.endswith(".md"))
    return files


def graph_findings(root):
    graph_lib = os.path.join(root, "tools", "graphify", "graph_lib.py")
    if not os.path.isfile(graph_lib):
        return []
    try:
        import importlib.util as ilu
        spec = ilu.spec_from_file_location("graph_lib_t", graph_lib)
        gl = ilu.module_from_spec(spec)
        spec.loader.exec_module(gl)
        found = gl.stale_findings()
    except Exception as e:
        return ["graph: cannot verify docs/bank/graph (%s) -> run: python tools/graphify/build_all.py --check" % e]
    for f in found:
        m = GRAPH_STALE_RE.match(f)
        if m:
            try:
                built = os.path.getmtime(os.path.join(root, "docs", "bank", "graph", m.group(1), "meta.json"))
                changed = [p for p in graph_scope_files(gl, root, m.group(1)) if os.path.isfile(p) and os.path.getmtime(p) > built]
                if changed:
                    attribute(f, changed, "all")
            except Exception:
                pass
    return found


def findings(root=None, mem_dir=None):
    ATTRIBUTION.clear()
    return graph_findings(root or B.AG) + bank_findings(root, mem_dir) + pat_router_findings(B.load_bank(root or B.AG)[0])


def memory_sync_findings(root, claude_dir):
    claude_dir = claude_dir or B.CLAUDE_MEM_DIR
    if not os.path.isdir(claude_dir):
        if B.CLAUDE_MEM_DIR_EXPLICIT or claude_dir != B.CLAUDE_MEM_DIR:
            return ["memory: Claude memory directory %s does not exist -> correct BANK_MEM_DIR" % claude_dir]
        return []
    added, changed, removed, readme_stale = B.sync_diff(claude_dir, root)
    parts = ["%s %s" % (tag, ", ".join(names[:6]) + (" ..." if len(names) > 6 else "")) for tag, names in (("new in Claude memory:", added), ("changed in Claude memory:", changed), ("deleted from Claude memory:", removed)) if names]
    if readme_stale:
        parts.append("docs/bank/memory/README.md is stale")
    if not parts:
        return []
    return ["memory: docs/bank/memory is out of step with the Claude memory directory (%s) -> run: %s" % ("; ".join(parts), B.SYNC_COMMAND)]


PAT_ACTIONS = ("block", "remind", "enforced", "none")
PAT_RULE_MAX = 80


def pat_router_findings(items):
    sys.path.insert(0, HERE)
    import pat_router
    out = []
    for it in items:
        if it["_prefix"] != "PAT" or it.get("status") != "active":
            continue
        pid, rel = it["id"], it["_rel"]
        fix = "-> add trigger/action/rule to %s front matter (format: claude/hooks/pat_router.py, table: scratchpad/pat_router/triggers.tsv)" % rel
        trig = it.get("trigger", "")
        if not trig:
            out.append("patterns: %s has no `trigger:` %s; if no tool call can carry it write `trigger: none` plus `retire_candidate: <why>`" % (pid, fix))
            continue
        if not it.get("rule"):
            out.append("patterns: %s has no one-line `rule:` %s" % (pid, fix))
        if trig == "session":
            continue
        if trig == "none":
            if not it.get("retire_candidate"):
                out.append("patterns: %s has `trigger: none` without `retire_candidate: <why it cannot be bound>` -> add the reason (%s decides retirement)" % (pid, B.AP.OWNER))
            continue
        for suf in pat_router.SUFFIXES:
            t = it.get("trigger" + suf, "")
            if not t:
                continue
            action, rule = it.get("action" + suf, ""), it.get("rule" + suf) or it.get("rule", "")
            if action not in PAT_ACTIONS[:3]:
                out.append("patterns: %s action%s %r must be block / remind / enforced -> correct it" % (pid, suf, action))
            if len(rule) > PAT_RULE_MAX:
                out.append("patterns: %s rule%s is %d chars, max %d -> shorten" % (pid, suf, len(rule), PAT_RULE_MAX))
            try:
                pat_router.parse_trigger(t)
            except Exception as e:
                out.append("patterns: %s trigger%s does not parse (%s) -> fix the regex" % (pid, suf, e))
            chk = it.get("check" + suf, "")
            if action == "block" and chk and chk not in pat_router.CHECKS:
                out.append("patterns: %s check%s %r is not in pat_router.CHECKS -> add it there or correct the name" % (pid, suf, chk))
    return out


def citation_in(line):
    for rx in CITE_RES:
        for m in rx.finditer(line):
            if m.group(0).split()[0] not in NOT_AUTHOR:
                return m.group(0)
    return ""


def reference_gated_files(root):
    bank = os.path.join(root, "docs", "bank")
    for here, dirs, names in os.walk(bank):
        dirs[:] = sorted(d for d in dirs if d not in REF_SKIP_DIRS)
        for fn in sorted(names):
            if fn.endswith(".md") and fn != "INDEX.md":
                yield os.path.relpath(os.path.join(here, fn), root).replace("\\", "/")
    p2 = os.path.join(root, "docs", "p2")
    if os.path.isdir(p2):
        for fn in sorted(os.listdir(p2)):
            m = REPORT_DATE_RE.search(fn)
            if fn.endswith(".md") and m and m.group(1) >= REF_GATE_SINCE:
                yield "docs/p2/" + fn


def reference_findings(root, items):
    known = set(it["id"] for it in items if it["_prefix"] == "REF")
    out = []
    for rel in reference_gated_files(root):
        text = _read(os.path.join(root, rel))
        named = REF_ID_RE.findall(text)
        for i in sorted(set(named) - known):
            out.append("references: %s names %s which does not exist -> correct the id (harness query \"<author year>\")" % (rel, i))
        if named:
            continue
        for n, ln in enumerate(text.split("\n"), 1):
            hit = citation_in(ln)
            if hit:
                out.append("references: %s line %d cites %r but the file names no REF-NNNN -> run: harness query \"%s\"; a REF exists: write its id in this file; none: write docs/bank/references/REF-NNNN-<slug>.md "
                           "(fields: tools/bank/bank_lib.py REQUIRED; read_depth = what you really read) then harness bank-index; source not found: write 'no source found' instead of the citation" % (rel, n, hit, hit))
                break
    return out


def superseded_findings(items):
    ids = {it["id"] for it in items}
    out = []
    for it in items:
        m = B.SUPERSEDED_RE.match(it.get("status", ""))
        if not m:
            continue
        target = m.group(1)
        if target == it["id"]:
            out.append("%s is superseded by itself -> point `status: superseded-by:` at the entry that replaces it" % it["id"])
        elif target not in ids:
            out.append("%s is superseded-by %s, which is not in the bank -> write the replacing entry first or correct the id in its `status:` line" % (it["id"], target))
    return out


def bank_findings(root=None, mem_dir=None):
    root = root or B.AG
    out = []
    items, problems = B.load_bank(root)
    # ---- 1 schema
    out += _cap(["schema: " + p + " -> fix the file (fields: tools/bank/bank_lib.py REQUIRED), then `harness bank-index`" for p in problems], "schema")
    if not problems:
        idx_path = os.path.join(root, "docs", "bank", "INDEX.md")
        want = B.render_index(items, root) + "\n"
        if not os.path.isfile(idx_path):
            out.append("schema: docs/bank/INDEX.md missing -> run: harness bank-index")
        elif _read(idx_path).replace("\r\n", "\n") != want:
            out.append("schema: docs/bank/INDEX.md differs from the bank files -> run: harness bank-index")
    out += _cap(["schema: " + x for x in superseded_findings(items)], "schema superseded")
    bad_src = []
    for it in items:
        for s in it.get("sources", []):
            if not s.startswith("memory:") and B.resolve_source(s, root) is None:
                bad_src.append("%s: source %s does not exist -> correct the path or drop the source" % (it["id"], s))
    out += _cap(["schema: " + x for x in bad_src], "schema sources")
    # ---- 2 / 3 code_refs
    stale = []
    for it in items:
        if it["_prefix"] not in ("ARC", "TRB"):
            continue
        for ref in it.get("code_refs", []):
            try:
                path, func, rec = B.parse_ref(ref)
            except B.BankError:
                continue                                   # already reported as schema problem
            try:
                cur, note = B.current_ref_sha(path, func, root)
            except B.BankError as e:
                stale.append(attribute("%s: cannot verify %s (%s)" % (it["id"], ref, e), [B.real_path(path, root)]))
                continue
            what = path + (":" + func if func else "")
            if cur is None:
                if it["_prefix"] == "TRB":
                    stale.append(attribute("troubleshooting: %s references %s but %s -> the fix may no longer apply: re-verify then restamp, or mark `status: superseded-by: ...`" % (it["id"], what, note), [B.real_path(path, root)]))
                else:
                    stale.append(attribute("architecture: %s references %s but %s -> update the file, then `harness restamp %s`" % (it["id"], what, note, it["id"]), [B.real_path(path, root)]))
            elif cur != rec:
                if it["_prefix"] == "TRB":
                    stale.append(attribute("troubleshooting: %s references %s which changed -> re-verify the fix still holds, update the file, then `harness restamp %s`" % (it["id"], what, it["id"]), [B.real_path(path, root)]))
                else:
                    stale.append(attribute("architecture: %s references %s which changed -> update the file, then `harness restamp %s`" % (it["id"], what, it["id"]), [B.real_path(path, root)]))
    out += _cap(stale, "code_refs")
    code_dir = os.path.join(root, "code")
    if os.path.isdir(code_dir):
        arcs = [it for it in items if it["_prefix"] == "ARC"]
        present = sorted(d for d in os.listdir(code_dir) if os.path.isdir(os.path.join(code_dir, d)))
        for d in present:
            if d not in B.COMPONENTS:
                out.append("architecture: code/%s is not a registered component -> add it to COMPONENTS in tools/bank/bank_lib.py and write an ARC file covering it" % d)
        for d in B.COMPONENTS:
            pref = "code/" + d
            if not any(c.rstrip("/") == pref for a in arcs for c in a["covers"]):
                out.append("architecture: component %s is not covered by any ARC file (`covers:`) -> write docs/bank/architecture/ARC-NNNN-*.md with `covers: %s`" % (pref, pref))
        for a in arcs:
            for c in a["covers"]:
                if not os.path.exists(B.real_path(c, root)):
                    out.append("architecture: %s covers %s which does not exist -> fix `covers:`" % (a["id"], c))
    # ---- 4 report gate
    p2 = os.path.join(root, "docs", "p2")
    ids = set(it["id"] for it in items)
    gate = []
    if os.path.isdir(p2):
        for fn in sorted(os.listdir(p2)):
            m = REPORT_DATE_RE.search(fn)
            if not fn.endswith(".md") or not m or m.group(1) < REPORT_GATE_SINCE:
                continue
            m2 = BANK_LINE_RE.search(_read(os.path.join(p2, fn)))
            if not m2:
                gate.append(attribute("report gate: docs/p2/%s has no `Bank:` line -> add `Bank: ADR-NNNN, TRB-NNNN` (bank files you created/updated) or `Bank: none - <why>`" % fn, [os.path.join(p2, fn)]))
                continue
            val = m2.group(1)
            if BANK_NONE_RE.match(val):
                continue
            named = ID_ANY_RE.findall(val)
            if not named:
                gate.append(attribute("report gate: docs/p2/%s `Bank:` line names no id and is not `none - <reason>`" % fn, [os.path.join(p2, fn)]))
            for i in named:
                if i not in ids:
                    gate.append(attribute("report gate: docs/p2/%s `Bank:` names %s which does not exist -> create docs/bank/... %s or correct the id" % (fn, i, i), [os.path.join(p2, fn)]))
    out += _cap(gate, "report gate")
    # ---- 5 decisions
    dec = []
    bl = os.path.join(root, "docs", "BASELINES.md")
    if os.path.isfile(bl):
        for n, ln in enumerate(_read(bl).split("\n"), 1):
            if BASELINE_ROW_RE.match(ln):
                got = ADR_RE.findall(ln)
                if not got:
                    dec.append("decisions: BASELINES.md line %d (row %s) cites no ADR -> write docs/bank/decisions/ADR-NNNN-*.md and add its id to the row" % (n, ln.split("|")[1].strip()))
                for i in got:
                    if i not in ids:
                        dec.append("decisions: BASELINES.md line %d cites %s which does not exist" % (n, i))
    fdir = os.path.join(root, "docs", "focus")
    cf = os.path.join(root, "docs", "CURRENT_FOCUS.md")
    scanned = [("CURRENT_FOCUS.md", cf)]
    if os.path.isdir(fdir):
        scanned += [("docs/focus/" + f, os.path.join(fdir, f)) for f in sorted(os.listdir(fdir)) if f.endswith(".md")]
    for label, spath in scanned:
        if os.path.isfile(spath):
            for n, ln in enumerate(_read(spath).split("\n"), 1):
                if DECISION_LINE_RE and DECISION_LINE_RE.search(ln):
                    got = ADR_RE.findall(ln)
                    if not got:
                        dec.append("decisions: %s line %d states a %s decision without an ADR -> write the ADR and cite `ADR-NNNN` on that line: %s" % (label, n, B.AP.OWNER, ln.strip()[:70]))
                    for i in got:
                        if i not in ids:
                            dec.append("decisions: %s line %d cites %s which does not exist" % (label, n, i))
    out += _cap(dec, "decisions")
    mem, names = [], []
    if B.AP.MEMORY_SNAPSHOT:
        mem = memory_sync_findings(root, mem_dir)
        try:
            names = B.memory_files(root)
        except B.BankError as e:
            mem.append("memory: %s" % e)
    cited_any, cited_pat, cited_trb = set(), set(), set()
    note_prefix, note_suffix = B.MEM_SNAPSHOT_REL + "/", ".md"
    for it in items:
        for s in it.get("sources", []):
            if s.startswith(note_prefix) and s.endswith(note_suffix):
                name = s[len(note_prefix):-len(note_suffix)]
                cited_any.add(name)
                if it["_prefix"] == "PAT":
                    cited_pat.add(name)
                if it["_prefix"] == "TRB":
                    cited_trb.add(name)
    for nm in names:
        info = B.memory_info(nm, B.memory_snapshot_dir(root))
        path = B.memory_note_path(nm)
        if nm not in cited_any:
            mem.append("memory: %s (type %s) is in no bank file -> write the ADR/PAT/ARC/TRB and add `- %s` to its sources" % (nm, info["type"] or "?", path))
            continue
        if info["type"] == "feedback" and nm not in cited_pat:
            mem.append("memory: feedback memory %s is not cited by any PAT -> write docs/bank/patterns/PAT-NNNN-*.md with `- %s`" % (nm, path))
        if B.is_trap_memory(info) and nm not in cited_trb:
            mem.append("memory: trap-class memory %s is not cited by any TRB -> write docs/bank/troubleshooting/TRB-NNNN-*.md with `- %s` (or tell the Leader the TRAP_RE hit is a false positive)" % (nm, path))
    out += _cap(mem, "memory")
    out += _cap(["related: " + x for x in B.related_findings(items)], "related")
    out += _cap(reference_findings(root, items), "references")
    ref_idx = os.path.join(root, "docs", "bank", "references", "INDEX.md")
    if not problems and any(it["_prefix"] == "REF" for it in items):
        want_ref = B.render_ref_index(items, root) + "\n"
        if not os.path.isfile(ref_idx) or _read(ref_idx).replace("\r\n", "\n") != want_ref:
            out.append("references: docs/bank/references/INDEX.md differs from the REF files -> run: harness bank-index")
    cat = os.path.join(root, "docs", "agentenv", "RULES_CATALOG.md")
    if os.path.isfile(cat):
        pat_text = "\n".join(it.get("_body", "") for it in items if it["_prefix"] == "PAT")
        miss = [i for i in re.findall(r"^### ([A-E]\d\d) ", _read(cat), re.M) if not re.search(r"\b%s\b" % i, pat_text)]
        if miss:
            out.append("patterns: RULES_CATALOG rule(s) %s appear in no PAT file -> add them to a docs/bank/patterns/PAT-*.md (group file for their section)" % ", ".join(miss[:15]))
    for pre, need in B.MIN_COUNT.items():
        have = sum(1 for it in items if it["_prefix"] == pre and it.get("status") == "active")
        if have < need:
            out.append("coverage: only %d active %s files, minimum is %d -> write more from real sources (do not pad)" % (have, pre, need))
    n_stale = B.stale_count(items)
    if os.path.isfile(cf):
        mm = re.search(r"^.*Bank STALE markers:\s*(\d+)", _read(cf), re.M)
        if not mm:
            out.append("stale display: CURRENT_FOCUS.md has no line `Bank STALE markers: N` -> add it (current count %d)" % n_stale)
        elif int(mm.group(1)) != n_stale:
            out.append("stale display: CURRENT_FOCUS.md says %s STALE markers, the bank has %d -> update that line (a STALE marker never silences another finding)" % (mm.group(1), n_stale))
    cm = os.path.join(root, "docs", "bank", "codemap.html")
    codemap_build = os.path.join(root, "tools", "codemap", "build.py")
    if not os.path.isfile(codemap_build):
        return out
    if not os.path.isfile(cm):
        out.append("codemap: docs/bank/codemap.html missing -> run: python tools/codemap/build.py")
    else:
        try:
            import importlib.util
            spec = importlib.util.spec_from_file_location("codemap_build", codemap_build)
            CM = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(CM)
            m =re.search(r'<meta name="source-hash" content="([0-9a-f]+)"', _read(cm))
            cur = CM.source_hash(root)
            if not m:
                out.append("codemap: codemap.html has no source-hash meta -> run: python tools/codemap/build.py")
            elif m.group(1) != cur:
                out.append("codemap: codemap.html is out of date (function map / ARC / code file list changed) -> run: python tools/codemap/build.py")
        except Exception as e:                              # noqa: BLE001
            out.append("codemap: cannot verify codemap.html (%s) -> run: python tools/codemap/build.py" % e)
    return out


def list_traps(root=None):
    rows = []
    for nm in B.memory_files(root):
        info = B.memory_info(nm, B.memory_snapshot_dir(root))
        if B.is_trap_memory(info):
            rows.append("%s [%s] %s" % (nm, info["type"], info["description"][:90]))
    return rows


GRAPH_STALE_RE = re.compile(r"^graph: docs/bank/graph/(\w+) is out of date")
AUTO_LOG = os.path.join(os.environ.get("AGENT_STATE_DIR") or HERE, "auto_rebuild.log")


def auto_fix_commands(found):
    cmds = []
    if any(f.startswith("memory: docs/bank/memory is out of step") for f in found):
        cmds.append(["tools/bank/sync_memory.py"])
    scopes = [m.group(1) for m in (GRAPH_STALE_RE.match(f) for f in found) if m]
    cmds += [["tools/graphify/build_all.py", "--scope", s] for s in scopes]
    if any(f.startswith("codemap:") for f in found) or scopes:
        cmds.append(["tools/codemap/build.py"])
    if cmds or any(f.startswith(("schema: docs/bank/INDEX.md", "references: docs/bank/references/INDEX.md")) for f in found):
        cmds.append(["tools/bank/gen_index.py"])
    return cmds


def run_auto_fix(found):
    import subprocess
    import time
    done = []
    for c in auto_fix_commands(found):
        r = subprocess.run([sys.executable] + c, cwd=B.AG, stdin=subprocess.DEVNULL,
                           capture_output=True, text=True, timeout=240)
        done.append("%s exit %d" % (" ".join(c), r.returncode))
    if done:
        with open(AUTO_LOG, "a", encoding="utf-8") as fh:
            fh.write("%s %s\n" % (time.strftime("%Y-%m-%d %H:%M:%S"), "; ".join(done)))
    return done


def main():
    for st in (sys.stdout, sys.stderr):
        if hasattr(st, "reconfigure"):
            st.reconfigure(encoding="utf-8", errors="replace")
    if "--list-traps" in sys.argv:
        print("\n".join(list_traps()))
        return 0
    if "--check" in sys.argv:
        try:
            f = findings()
        except Exception as e:
            print("bank_check: broken input: %s" % e, file=sys.stderr)
            return 2
        if f and "--fix" in sys.argv:
            print("\n".join(run_auto_fix(f)))
            f = findings()
        if not f:
            print("bank fresh")
            return 0
        transcript = sys.argv[sys.argv.index("--transcript") + 1] if "--transcript" in sys.argv[:-1] else ""
        if not transcript:
            print("\n".join(f))
            return 1
        results = SS.classify(f, ATTRIBUTION, B.AG, {"transcript_path": transcript})
        print("\n".join(line + SS.tag(verdict, reason) for line, verdict, reason in results))
        return 1 if SS.split(results)[0] else 0
    if os.path.exists(ALLOW_FILE):
        print("bank_check: bypassed by %s" % ALLOW_FILE, file=sys.stderr)
        return 0
    payload = SS.read_payload()
    try:
        f = findings()
    except Exception as e:
        print("bank_check: check could not run (%s); not blocking" % e, file=sys.stderr)
        return 0
    if f:
        try:
            run_auto_fix(f)
            f = findings()
        except Exception as e:
            f.append("auto-rebuild failed (%s)" % e)
    if not f:
        return 0
    blocking, warnings = SS.split(SS.classify(f, ATTRIBUTION, B.AG, payload))
    if warnings:
        print("bank_check WARNING (not blocking; someone else's uncommitted work):\n- " + "\n- ".join(line + SS.tag(v, r) for line, v, r in warnings), file=sys.stderr)
    if not blocking:
        import hook_metrics
        hook_metrics.DECISION_OVERRIDE = "warn"
        return 0
    print("The memory bank is behind the repo; fix before ending the turn (hook bank_check.py):\n- " + "\n- ".join(line + SS.tag(v, r) for line, v, r in blocking), file=sys.stderr)
    return 2


if __name__ == "__main__":
    try:
        import hook_metrics
        hook_metrics.install("bank_check")
    except Exception:
        pass
    sys.exit(main())
