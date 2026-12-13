import datetime
import json
import os
import re
import sys

sys.dont_write_bytecode = True
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "..", "tools"))
import agent_locate
import hook_metrics
AG = agent_locate.project_dir_from_env()
PAT_DIR = os.environ.get("ST_PAT_DIR") or os.path.join(AG, "docs", "bank", "patterns")
CACHE_FILE = os.environ.get("PAT_ROUTER_CACHE") or os.path.join(os.environ.get("AGENT_STATE_DIR") or HERE, "pat_router_cache.json")
TASKS_DIR = os.environ.get("ST_PAT_TASKS_DIR") or os.path.join(os.path.expanduser("~"), ".claude", "scheduled-tasks")
MAX_REMIND = 3
MAX_REMIND_BYTES = 600
MIN_DRYRUN_BYTES = 200
KEY_RE = re.compile(r"^([a-z_]+):\s*(.*)$")
SUFFIXES = ("", "_b")
FIELDS = ("cmd", "path", "content", "any")
SOP_REF_RE = re.compile(r"[\w./\\:~-]*SOP[\w./\\-]*\.md", re.I)


def parse_pat(path):
    with open(path, "rb") as f:
        lines = f.read().decode("utf-8-sig").replace("\r\n", "\n").split("\n")
    if not lines or lines[0].strip() != "---":
        raise ValueError("no front matter")
    meta = {}
    for ln in lines[1:]:
        if ln.strip() == "---":
            return meta
        m = KEY_RE.match(ln)
        if m:
            meta[m.group(1)] = m.group(2).strip()
    raise ValueError("front matter not closed")


def parse_trigger(text):
    parts = text.split(" :: ")
    conds = []
    for p in parts[1:]:
        field, sep, rx = p.partition("~")
        field = field.strip()
        if not sep or field not in FIELDS:
            raise ValueError("bad condition %r (field~regex, field in %s)" % (p, "/".join(FIELDS)))
        re.compile(rx)
        conds.append([field, rx])
    tools = parts[0].strip()
    re.compile(tools)
    return tools, conds


def build_rules(pat_dir):
    rules, warnings = [], []
    for fn in sorted(os.listdir(pat_dir)):
        if not (fn.startswith("PAT-") and fn.endswith(".md")):
            continue
        try:
            meta = parse_pat(os.path.join(pat_dir, fn))
        except Exception as e:
            warnings.append("%s: %s" % (fn, e))
            continue
        if meta.get("status") != "active":
            continue
        for suf in SUFFIXES:
            trig = meta.get("trigger" + suf, "")
            if not trig or trig == "none":
                continue
            action = meta.get("action" + suf, "")
            if action not in ("block", "remind"):
                continue
            try:
                tools, conds = parse_trigger(trig)
            except Exception as e:
                warnings.append("%s: trigger%s: %s" % (fn, suf, e))
                continue
            rules.append({"pat": meta.get("id", fn[:8]), "action": action, "rule": meta.get("rule" + suf) or meta.get("rule", ""),
                          "tools": tools, "conds": conds, "check": meta.get("check" + suf, "")})
    return rules, warnings


def signature(pat_dir):
    sig = []
    contents = {}
    for fn in sorted(os.listdir(pat_dir)):
        if fn.startswith("PAT-") and fn.endswith(".md"):
            full = os.path.join(pat_dir, fn)
            st = os.stat(full)
            sig.append([fn, st.st_mtime_ns, st.st_size])
            with open(full, "rb") as f:
                contents[fn] = f.read()
    hook_metrics.note_manifest(os.path.join(pat_dir, "PAT-*.md"), contents)
    return sig


def load_rules(pat_dir=None, cache_file=None):
    pat_dir = pat_dir or PAT_DIR
    cache_file = cache_file or CACHE_FILE
    sig = signature(pat_dir)
    try:
        with open(cache_file, "r", encoding="utf-8") as f:
            cached = json.load(f)
        if cached.get("sig") == sig:
            return cached["rules"], cached.get("warnings", [])
    except Exception:
        pass
    rules, warnings = build_rules(pat_dir)
    try:
        tmp = cache_file + ".%d.tmp" % os.getpid()
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump({"sig": sig, "rules": rules, "warnings": warnings}, f, ensure_ascii=False)
        os.replace(tmp, cache_file)
    except Exception:
        pass
    return rules, warnings


def extract(tool_input):
    ti = tool_input or {}
    content = [str(ti.get(k) or "") for k in ("content", "new_string", "new_source")]
    for e in ti.get("edits") or []:
        if isinstance(e, dict):
            content.append(str(e.get("new_string") or ""))
    path = str(ti.get("file_path") or ti.get("notebook_path") or ti.get("path") or "").replace("\\", "/")
    return {"cmd": str(ti.get("command") or ""), "path": path, "content": "\n".join(content),
            "any": json.dumps(ti, ensure_ascii=False)}


def matches(rule, tool, fields):
    if not re.fullmatch(rule["tools"], tool):
        return False
    for field, rx in rule["conds"]:
        if not re.search(rx, fields[field], re.I):
            return False
    return True


def sop_files(text):
    found = []
    for tok in SOP_REF_RE.findall(text):
        tok = os.path.expanduser(tok)
        for cand in (tok if os.path.isabs(tok) else "", os.path.join(AG, tok), os.path.join(AG, "docs", "agentenv", os.path.basename(tok))):
            if hook_metrics.isfile(cand):
                found.append(cand)
                break
    return found


def check_dryrun(payload):
    ti = payload.get("tool_input") or {}
    tool = payload.get("tool_name", "")
    is_update = tool.endswith("update_scheduled_task")
    if is_update and not any(k in ti for k in ("prompt", "cronExpression", "fireAt")):
        return None
    task_id = str(ti.get("taskId") or "")
    if not re.fullmatch(r"[A-Za-z0-9._-]+", task_id):
        return "taskId missing or unsafe; give a kebab-case taskId"
    text = str(ti.get("prompt") or "")
    skill = os.path.join(TASKS_DIR, task_id, "SKILL.md")
    if is_update and hook_metrics.isfile(skill):
        text += "\n" + hook_metrics.read_bytes(skill).decode("utf-8", "replace")
    dry = os.path.join(AG, "docs", "agentenv", "DRYRUN_%s.md" % task_id)
    fix = ("run the task prompt once by hand, write the observed output and its verification conditions to docs/agentenv/DRYRUN_%s.md "
           "(it must be newer than every SOP the prompt cites), then retry" % task_id)
    if not hook_metrics.isfile(dry):
        return "no dry-run record docs/agentenv/DRYRUN_%s.md. %s" % (task_id, fix)
    hook_metrics.note_stat(dry)
    if os.path.getsize(dry) < MIN_DRYRUN_BYTES:
        return "DRYRUN_%s.md is under %d bytes (an empty file is not a dry run). %s" % (task_id, MIN_DRYRUN_BYTES, fix)
    sops = sop_files(text)
    for p in sops:
        hook_metrics.note_stat(p)
    stale = [p for p in sops if os.path.getmtime(p) > os.path.getmtime(dry)]
    if stale:
        return "DRYRUN_%s.md is older than %s (the SOP changed after the dry run). %s" % (task_id, os.path.basename(stale[0]), fix)
    return None


def check_card_budget(payload):
    content = extract(payload.get("tool_input"))["content"]
    if re.search(r"\blimit\b|time limit|time budget|run budget|max runs", content, re.I):
        return None
    return "the card states no time limit / run-count limit. Add a line like 'limit: N minutes / N runs; stop and report when exceeded', then Write again"


CARD_LINT_MAX_ITEMS = 3
CARD_LINT_MAX_CHARS = 50


def card_text_after_edit(tool, ti):
    if tool == "Write":
        return str(ti.get("content") or "")
    path = str(ti.get("file_path") or "")
    text = hook_metrics.read_bytes(path).decode("utf-8")
    edits = ti.get("edits") if tool == "MultiEdit" else [ti]
    for e in edits or []:
        old, new = str(e.get("old_string") or ""), str(e.get("new_string") or "")
        if old not in text:
            raise ValueError("old_string not found in %s" % path)
        text = text.replace(old, new) if e.get("replace_all") else text.replace(old, new, 1)
    return text


def check_card_lint(payload):
    try:
        import importlib.util
        hook_metrics.note_file_sha(os.path.join(HERE, "..", "..", "tools", "card_lint.py"))
        spec = importlib.util.spec_from_file_location("card_lint", os.path.join(HERE, "..", "..", "tools", "card_lint.py"))
        card_lint = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(card_lint)
        tool_input = payload.get("tool_input") or {}
        results = card_lint.lint_text(card_text_after_edit(str(payload.get("tool_name") or ""), tool_input), str(tool_input.get("file_path") or ""))
    except Exception as e:
        return "card_lint could not run on this card (%s: %s); the write is blocked until it can (fix the card text or tools/card_lint.py)" % (type(e).__name__, e)
    fails = [r for r in results if r[0] == "FAIL"]
    if fails:
        return "card_lint FAIL: " + " | ".join("%s line %d %s" % (r[1], r[2], r[3]) for r in fails) + ". Fix: correct that line of the card and write it again (python tools/card_lint.py <card> reproduces this)"
    notes = ["%s %s line %d %s" % (r[0], r[1], r[2], r[3][:CARD_LINT_MAX_CHARS]) for r in results[:CARD_LINT_MAX_ITEMS]]
    return ("remind", "card_lint " + "; ".join(notes)) if notes else None


def check_agent_model(payload):
    ti = payload.get("tool_input") or {}
    model = str(ti.get("model") or "").lower()
    if ti.get("subagent_type") == "fork" or not model or model == "sonnet":
        return None
    return "sub-agents run on Sonnet only (%s). Pass model: \"sonnet\" or omit the override" % owner_name()


def check_remote_pgrep(payload):
    return "kill only PIDs you recorded yourself (echo $! at launch, then kill <pid>); never pgrep/pkill -f on a remote host"


AGENT_TARGET_RE = re.compile(re.escape(os.path.basename(os.path.abspath(AG))) + r"|(^|[\s/\\'\"=])(scratchpad|docs|tools|code|claude|data_lib|data_rebuild)[/\\]|\b(cd|pushd|Set-Location|sl)\s+['\"]?(\./)?(scratchpad|docs|tools|code|claude|data_lib|data_rebuild)\b", re.I)


DELETE_RE = re.compile(r"\brm\s+(-\w*[rR]|--recursive)|rmtree|Remove-Item\b[^|;\n]*-Recurse|\brmdir\b|\brd\b[^|;\n]*\s/s|\bdel\b[^|;\n]*\s/s|\bfind\b[^|;\n]*-delete|(Remove-Item|\bri)\b[^|;\n]*\s-r|\bgit\s+clean\b[^|;\n]*-\w*[fd]|\brobocopy\b[^|;\n]*/mir|\brsync\b[^|;\n]*--delete|os\.(?:rmdir|removedirs)\(", re.I)
SEGMENT_SPLIT_RE = re.compile(r"&&|\|\||[;|&\n]")
TOKEN_RE = re.compile(r"\"[^\"]*\"|'[^']*'|\S+")
QUARANTINE_DIR = "scratchpad/_quarantine/"
QUARANTINE_DAY_RE = re.compile(r"_quarantine/(\d{8})(?:/|$)")
MIN_QUARANTINE_DAYS = 7
PYTHON_WORDS = ("python", "python3", "py", "python.exe", "py.exe", "python3.exe")
VERB_WORDS = frozenset(("rm", "rmdir", "rd", "del", "remove-item", "ri", "find", "git", "clean") + PYTHON_WORDS)


def is_quarantine_call(segment):
    for tok in TOKEN_RE.findall(segment):
        word = tok.strip("\"'")
        if os.path.basename(word).lower() == "quarantine.py":
            return True
        if not (word.startswith("-") or os.path.basename(word).lower() in PYTHON_WORDS or re.match(r"^\w+=", word)):
            return False
    return False


def quarantine_period_over(target):
    m = QUARANTINE_DAY_RE.search(target.lower())
    if not m:
        return False
    try:
        day = datetime.datetime.strptime(m.group(1), "%Y%m%d").date()
    except ValueError:
        return False
    return (datetime.date.today() - day).days >= MIN_QUARANTINE_DAYS


def targets_all_quarantined(segment):
    targets = [t.strip("\"'") for t in TOKEN_RE.findall(segment) if not t.startswith("-") and t.strip("\"'").lower() not in VERB_WORDS]
    return bool(targets) and all(QUARANTINE_DIR in t.lower() and quarantine_period_over(t) for t in targets)


def check_delete_needs_quarantine(payload):
    cmd = extract(payload.get("tool_input"))["cmd"].replace("\\", "/")
    if not AGENT_TARGET_RE.search(cmd):
        return None
    for segment in SEGMENT_SPLIT_RE.split(cmd):
        if DELETE_RE.search(segment) and not is_quarantine_call(segment) and not targets_all_quarantined(segment):
            return ("recursive delete inside %s: python tools/tidy/quarantine.py move <path...> (then verify, restore, purge after 7 days; %s approves deletion). "
                    "Only a quarantine.py call or a target under a scratchpad/_quarantine/<YYYYMMDD>/ older than 7 days passes (the retention period is part of the safety net)") % (os.path.basename(os.path.abspath(AG)), owner_name())
    return None


CHECKS = {"dryrun_before_schedule": check_dryrun, "card_budget": check_card_budget,
          "agent_model_sonnet": check_agent_model, "remote_pgrep_f": check_remote_pgrep,
          "delete_needs_quarantine": check_delete_needs_quarantine, "card_lint": check_card_lint}


def decide(payload, rules):
    tool = str(payload.get("tool_name") or "")
    fields = extract(payload.get("tool_input"))
    reminds = []
    for r in rules:
        if not matches(r, tool, fields):
            continue
        if r["action"] == "block":
            fn = CHECKS.get(r["check"]) if r["check"] else None
            if r["check"] and fn is None:
                sys.stderr.write("pat_router: %s names unknown check %r; rule skipped\n" % (r["pat"], r["check"]))
                continue
            fix = fn(payload) if fn else "see docs/bank/patterns/%s-*.md" % r["pat"]
            if isinstance(fix, tuple):
                reminds.append((r["pat"], fix[1]))
            elif fix:
                return ("block", r["pat"], r["rule"], fix)
        else:
            reminds.append((r["pat"], r["rule"]))
    if reminds:
        return ("remind", reminds)
    return ("allow",)


def remind_text(reminds):
    out, used = [], 0
    for pat, rule in sorted(set(reminds), key=lambda pr: (not pr[1].startswith("card_lint"), pr))[:MAX_REMIND]:
        line = "%s: %s" % (pat, rule)
        size = len(line.encode("utf-8")) + 1
        if used + size > MAX_REMIND_BYTES:
            break
        out.append(line)
        used += size
    return "\n".join(out)


def is_repair_edit(payload):
    ti = payload.get("tool_input") or {}
    if str(payload.get("tool_name") or "") not in ("Edit", "Write", "MultiEdit", "NotebookEdit"):
        return False
    path = os.path.normcase(os.path.abspath(str(ti.get("file_path") or ti.get("notebook_path") or "")))
    roots = (HERE, PAT_DIR, os.path.join(AG, "docs", "bank", "patterns")) + tuple(os.path.join(AG, d) for d in project_setting("repair_dirs", []))
    return any(path.startswith(os.path.normcase(os.path.abspath(root)) + os.sep) for root in roots)


def project_setting(key, default):
    try:
        import agent_paths
        return agent_paths.CFG.get(key, default)
    except Exception:
        return default


def owner_name():
    return project_setting("owner_name", "") or "the project owner"


def project_requires_rules():
    try:
        import agent_paths
        return int(agent_paths.CFG["bank_min_count"].get("PAT", 0)) > 0
    except Exception:
        return True


def fail_closed(payload, error):
    if is_repair_edit(payload):
        sys.stderr.write("pat_router: rules unavailable (%s); allowing this edit because it targets the hook or the PAT files\n" % error)
        return 0
    sys.stderr.buffer.write(("BLOCKED by hook pat_router.py: cannot evaluate the PAT rules (%s). The hook is broken, not your command; "
                             "all tools stay blocked until it is repaired. Fix: restore %s (docs/bank/patterns/PAT-*.md must exist with active rules; "
                             "run python tools/bank/bank_check.py --check) or %s (backup in scratchpad/harness_fix/orig/); Edit/Write on those paths "
                             "is still allowed while the hook is broken.\n" % (error, PAT_DIR, os.path.join(HERE, "pat_router.py"))).encode("utf-8"))
    sys.stderr.flush()
    return 2


def main():
    try:
        payload = json.loads(sys.stdin.buffer.read().decode("utf-8"))
        if not isinstance(payload, dict):
            raise ValueError("hook input is not a JSON object")
    except Exception as e:
        sys.stderr.write("BLOCKED by hook pat_router.py: unreadable hook input (%s)\n" % e)
        return 2
    if agent_locate.file_target_in_allowlisted_repo(payload, agent_locate.allowlisted_repo_cfg()):
        return 0
    try:
        rules, warnings = load_rules()
        for w in warnings[:3]:
            sys.stderr.write("pat_router: skipped broken PAT data (%s); run bank_check.py --check\n" % w)
        if not rules and not warnings and not project_requires_rules() and not any(re.match(r"PAT-\d{4}.*\.md$", f) for f in os.listdir(PAT_DIR)):
            return 0
        if not rules:
            raise RuntimeError("no active PAT rule loaded from %s" % PAT_DIR)
        d = decide(payload, rules)
    except Exception as e:
        return fail_closed(payload, e)
    if d[0] == "block":
        sys.stderr.buffer.write(("BLOCKED by %s: %s. Fix: %s\n" % (d[1], d[2].rstrip(". "), d[3])).encode("utf-8"))
        sys.stderr.flush()
        return 2
    if d[0] == "remind":
        text = remind_text(d[1])
        if text:
            try:
                import hook_metrics
                hook_metrics.DECISION_OVERRIDE = "remind:" + ",".join(sorted(set(p for p, _ in d[1]))[:MAX_REMIND])
            except Exception:
                pass
            sys.stdout.write(json.dumps({"hookSpecificOutput": {"hookEventName": "PreToolUse", "additionalContext": text}}))
    return 0


if __name__ == "__main__":
    try:
        import hook_metrics
        hook_metrics.install("pat_router")
    except Exception:
        pass
    sys.exit(main())
