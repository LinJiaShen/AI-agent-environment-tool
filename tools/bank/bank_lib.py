# -*- coding: utf-8 -*-
"""bank_lib.py -- shared code of the memory bank (docs/bank): parser, sha helpers, index generator.

Bank layout (docs/bank/):  decisions/ADR-NNNN-<slug>.md   patterns/PAT-NNNN-*.md   architecture/ARC-NNNN-*.md   troubleshooting/TRB-NNNN-*.md   INDEX.md (generated)
Every bank file starts with a flat front matter block ('---' ... '---'):  `key: value` lines and `key:` followed by `  - item` lines.
Anything else inside the block is an error (tools-must-fail-loudly: no partial results).

code_refs item grammar:   <path>::<function>@<sha16>   function body sha (same definition as tools/funcmap: sha256 of the normalised body, first 16 hex)
                          <path>@<sha16>               whole-file sha (sha256 of the file bytes, first 16 hex)
path is relative to the agent repo (e.g. code/core/module.c) or starts with PRODUCT/ (the read-only product repo).
sources item grammar:     path relative to the agent repo (optional #anchor ignored); memory notes are docs/bank/memory/<name>.md (tools/bank/sync_memory.py); `memory:<name>` is rejected. Related: ids are [ID title](path) links.
"""
import hashlib
import json
import os
import sys
import re
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
import agent_paths as AP

HERE = os.path.dirname(os.path.abspath(__file__))
AG = os.environ.get("AGENT_PROJECT_DIR") or AP.AG
STINS_BASE = os.environ.get("BANK_STINS_BASE", AP.WORKSPACE)
CLAUDE_MEM_DIR_EXPLICIT = "BANK_MEM_DIR" in os.environ
CLAUDE_MEM_DIR = AP.MEMORY_DIR
MEM_SNAPSHOT_REL = "docs/bank/memory"
MEM_INDEX_FILE = "MEMORY.md"
MEM_README_FILE = "README.md"
SYNC_COMMAND = "harness sync-memory"

KINDS = (("decisions", "ADR"), ("patterns", "PAT"), ("architecture", "ARC"), ("troubleshooting", "TRB"), ("references", "REF"))
DIR_OF = dict((p, d) for d, p in KINDS)
COMPONENTS = AP.BANK_COMPONENTS
STATUS_RE = re.compile(r"^(active|withdrawn|superseded-by:\s*(ADR|PAT|ARC|TRB|REF)-\d{4})$")
SUPERSEDED_RE = re.compile(r"^superseded-by:\s*((?:ADR|PAT|ARC|TRB|REF)-\d{4})$")
ID_RE = re.compile(r"^(ADR|PAT|ARC|TRB|REF)-(\d{4})$")
DATE_RE = re.compile(r"^20\d\d-\d\d-\d\d$")
BANK_SCOPES = ("global", "project", "task")
REQUIRED = {"ADR": ("id", "title", "status", "date", "sources"),
            "PAT": ("id", "title", "status", "date", "sources"),
            "ARC": ("id", "title", "status", "date", "sources", "code_refs", "covers", "truth_tree"),
            "TRB": ("id", "title", "status", "date", "sources", "code_refs", "verified_by", "truth_tree"),
            "REF": ("id", "title", "status", "date", "cite", "read_depth", "topics", "answers", "sources")}
REF_TOPIC_ORDER = AP.REF_TOPIC_ORDER
REF_SEARCH_KEYS = ("cite", "read_depth", "answers")
TEMPLATES = {"ADR": ("Context", "Options", "Decision", "Consequences", "Related"),
             "PAT": ("Intent", "Forces", "Solution", "Examples", "Anti-Patterns", "Related"),
             "ARC": ("Responsibility", "Interfaces & Dependencies", "Data Flow", "Operational Notes", "Related"),
             "TRB": ("Symptoms", "Diagnostics", "Fix", "Affected Versions", "Prevention", "Related"),
             "REF": ("Key results", "Relevance", "Limits", "Related")}
MIN_COUNT = AP.BANK_MIN_COUNT
STALE_RE = re.compile(r"<!--\s*STALE:")
LIST_KEYS = ("sources", "code_refs", "covers", "topics")
TRAP_RE = re.compile(r"trap|fails?\b|bug|root cause|pitfall|hangs?\b|blind spot|silently|stale|contaminat", re.I)


class BankError(Exception):
    pass


# ---------------------------------------------------------------- parsing
def parse_front_matter(path):
    with open(path, "rb") as f:
        raw = f.read()
    text = raw.decode("utf-8-sig").replace("\r\n", "\n")
    lines = text.split("\n")
    if not lines or lines[0].strip() != "---":
        raise BankError("%s: first line must be '---'" % path)
    try:
        end = lines.index("---", 1)
    except ValueError:
        raise BankError("%s: front matter has no closing '---'" % path)
    meta, key = {}, None
    for n, ln in enumerate(lines[1:end], 2):
        if not ln.strip():
            continue
        m = re.match(r"^([a-z_]+):(?:\s+(.*))?$", ln)
        if m and not ln.startswith(" "):
            key = m.group(1)
            if key in meta:
                raise BankError("%s:%d: duplicate key %s" % (path, n, key))
            val = (m.group(2) or "").strip()
            if key in LIST_KEYS:
                if val:
                    raise BankError("%s:%d: %s must be a '- item' list" % (path, n, key))
                meta[key] = []
            else:
                meta[key] = val
            continue
        m = re.match(r"^  - (.+)$", ln)
        if m and key in LIST_KEYS:
            meta[key].append(m.group(1).strip())
            continue
        raise BankError("%s:%d: unparsable front matter line: %r" % (path, n, ln[:80]))
    meta["_body"] = "\n".join(lines[end + 1:])
    return meta


def bank_files(root=None):
    """-> list of (kind_dir, prefix, path) for every .md under the four bank directories (INDEX.md and the dirs themselves excluded)."""
    root = root or AG
    out = []
    for d, p in KINDS:
        full = os.path.join(root, "docs", "bank", d)
        if not os.path.isdir(full):
            continue
        for fn in sorted(os.listdir(full)):
            if fn.endswith(".md") and fn != "INDEX.md":
                out.append((d, p, os.path.join(full, fn)))
    return out


def load_bank(root=None):
    """-> (items, problems).  items: list of dict(front matter + '_path', '_kind', '_prefix').  problems: list of strings (schema violations)."""
    items, problems = [], []
    for d, p, path in bank_files(root):
        rel = os.path.relpath(path, root or AG).replace("\\", "/")
        try:
            meta = parse_front_matter(path)
        except BankError as e:
            problems.append(str(e))
            continue
        meta["_path"], meta["_rel"], meta["_kind"], meta["_prefix"] = path, rel, d, p
        problems.extend(validate_item(meta))
        items.append(meta)
    seen = {}
    for it in items:
        i = it.get("id", "")
        if i in seen:
            problems.append("duplicate id %s in %s and %s" % (i, seen[i], it["_rel"]))
        seen[i] = it["_rel"]
    return items, problems


def validate_item(it):
    out, rel, p = [], it["_rel"], it["_prefix"]
    for k in REQUIRED[p]:
        if k not in it or (it[k] in ("", []) and k != "covers"):
            out.append("%s: required field '%s' missing or empty" % (rel, k))
    if "covers" in REQUIRED[p] and not it.get("covers"):
        out.append("%s: required field 'covers' missing or empty" % rel)
    i = it.get("id", "")
    m = ID_RE.match(i)
    if not m or m.group(1) != p:
        out.append("%s: id %r must look like %s-NNNN" % (rel, i, p))
    elif not os.path.basename(rel).startswith(i + "-"):
        out.append("%s: file name must start with the id %s-" % (rel, i))
    if it.get("status") and not STATUS_RE.match(it["status"]):
        out.append("%s: status %r must be active / withdrawn / superseded-by: <ID>" % (rel, it["status"]))
    scope = it.get("scope")
    if scope == "session":
        out.append("%s: scope 'session' does not belong in the bank; a conversational instruction ends with its session" % rel)
    elif scope and scope not in BANK_SCOPES:
        out.append("%s: scope %r must be one of %s" % (rel, scope, " / ".join(BANK_SCOPES)))
    elif scope == "task" and not it.get("task"):
        out.append("%s: scope 'task' needs a 'task:' field naming the task; set status withdrawn when the task ends" % rel)
    if it.get("date") and not DATE_RE.match(it["date"]):
        out.append("%s: date %r must be YYYY-MM-DD" % (rel, it["date"]))
    for ref in it.get("code_refs", []):
        try:
            parse_ref(ref)
        except BankError as e:
            out.append("%s: %s" % (rel, e))
    for s in it.get("sources", []):
        if s.startswith("memory:"):
            out.append("%s: %s" % (rel, retired_memory_prefix_message(s)))
    body = it.get("_body", "")
    for h in TEMPLATES[p]:
        if not re.search(r"^## %s\s*$" % re.escape(h), body, re.M):
            out.append("%s: body lacks the section '## %s' (template for %s: %s)" % (rel, h, p, " / ".join(TEMPLATES[p])))
    if p == "ARC" and "```mermaid" not in body:
        out.append("%s: ARC body needs a ```mermaid block under '## Data Flow'" % rel)
    return out


def stale_count(items):
    """number of soft `<!-- STALE: reason -->` markers in the bank (never a way around a red check)."""
    return sum(len(STALE_RE.findall(it.get("_body", ""))) for it in items)


REF_RE = re.compile(r"^(?P<path>[^:@]+)(?:::(?P<func>[^@]+))?@(?P<sha>[0-9a-f]{16})$")


def parse_ref(ref):
    m = REF_RE.match(ref)
    if not m:
        raise BankError("code_ref %r does not match <path>[::<function>]@<sha16>" % ref)
    return m.group("path"), m.group("func"), m.group("sha")


def real_path(rel, root=None):
    for repo in AP.PROTECTED_REPOS:
        repo = repo.rstrip("/\\")
        if rel.startswith(os.path.basename(repo) + "/"):
            return (STINS_BASE if "BANK_STINS_BASE" in os.environ else os.path.dirname(repo).replace("\\", "/")) + "/" + rel
    return os.path.join(root or AG, rel)


# ---------------------------------------------------------------- sha helpers
def file_sha(path):
    with open(path, "rb") as f:
        return hashlib.sha256(f.read()).hexdigest()[:16]


def body_sha(raw, start, end):
    """same definition as tools/funcmap norm_body + body_sha_of: raw split on b'\\n', 1-based inclusive lines, rstrip each, drop trailing blanks."""
    seg = [l.decode("utf-8", "replace").rstrip() for l in raw.split(b"\n")[start - 1:end]]
    while seg and not seg[-1]:
        seg.pop()
    return hashlib.sha256("\n".join(seg).encode("utf-8")).hexdigest()[:16]


_JSONL = {}


def funcmap_entries(root=None):
    """(file, name) -> list of entries, over every docs/function_map/*.jsonl (cached per root)."""
    root = root or AG
    if root in _JSONL:
        return _JSONL[root]
    idx = {}
    d = os.path.join(root, "docs", "function_map")
    if not os.path.isdir(d):
        raise BankError("function map directory missing: %s" % d)
    for fn in sorted(os.listdir(d)):
        if not fn.endswith(".jsonl"):
            continue
        with open(os.path.join(d, fn), encoding="utf-8") as f:
            for n, ln in enumerate(f, 1):
                if not ln.strip():
                    continue
                try:
                    e = json.loads(ln)
                except ValueError as ex:
                    raise BankError("%s line %d: %s" % (fn, n, ex))
                if e.get("status") == "REMOVED":
                    continue
                idx.setdefault((e["file"], e["name"]), []).append(e)
    _JSONL[root] = idx
    return idx


def current_ref_sha(path, func, root=None):
    """recompute the sha a code_ref should carry NOW.  Returns (sha, note) ; sha None + note when the target is gone / ambiguous / the function map is behind the code."""
    rp = real_path(path, root)
    if not os.path.isfile(rp):
        return None, "file %s does not exist" % path
    if not func:
        return file_sha(rp), ""
    ents = funcmap_entries(root).get((path, func))
    if not ents:
        return None, "function %s is not in the function map for %s (renamed/removed, or funcmap build not run)" % (func, path)
    if len(ents) > 1:
        return None, "function name %s is ambiguous in %s (%d entries); reference a unique name" % (func, path, len(ents))
    e = ents[0]
    with open(rp, "rb") as f:
        raw = f.read()
    cur = body_sha(raw, e["line"], e["end"])
    if cur != e["body_sha"]:
        return None, "function map is behind the code for %s:%s (run: python tools/funcmap/funcmap.py build)" % (path, func)
    return cur, ""


# ---------------------------------------------------------------- memory
def memory_snapshot_dir(root=None):
    return os.path.join(root or AG, MEM_SNAPSHOT_REL)


def memory_note_path(name):
    return "%s/%s.md" % (MEM_SNAPSHOT_REL, name)


def retired_memory_prefix_message(src):
    return "source %s uses the retired `memory:` prefix -> write %s" % (src, memory_note_path(src[7:]))


def note_names(directory, excluded):
    if not os.path.isdir(directory):
        raise BankError("memory directory missing: %s" % directory)
    return sorted(f[:-3] for f in os.listdir(directory) if f.endswith(".md") and f not in excluded)


def memory_files(root=None):
    return note_names(memory_snapshot_dir(root), (MEM_README_FILE,))


def claude_memory_names(claude_dir=None):
    return note_names(claude_dir or CLAUDE_MEM_DIR, (MEM_INDEX_FILE,))


def read_bytes(path):
    with open(path, "rb") as f:
        return f.read()


def render_memory_readme(claude_dir, names):
    out = ["# docs/bank/memory -- instructions from %s (owner) and facts the Leader recorded" % AP.OWNER, "",
           "This directory is a snapshot of the Claude project memory directory, synced by `%s`; do not edit by hand. One entry per file: an instruction from %s (owner) or a fact the Leader recorded; "
           "the header `description` carries the date, `type` separates rules (feedback), project facts (project) and pointers (reference). "
           "Bank ADR / PAT / ARC / TRB entries cite these files in `sources`; a reader of a bank entry opens `docs/bank/memory/<name>.md` to see the original words and date. "
           "Content may include host and account names, never passwords; %s is never pushed." % (SYNC_COMMAND, AP.OWNER, os.path.basename(os.path.abspath(AG))), "",
           "| file | type | description |", "|---|---|---|"]
    for nm in names:
        info = memory_info(nm, claude_dir)
        out.append("| [%s](%s.md) | %s | %s |" % (nm, nm, info["type"] or "?", info["description"].replace("|", "/")))
    return "\n".join(out) + "\n"


def sync_diff(claude_dir=None, root=None):
    claude_dir = claude_dir or CLAUDE_MEM_DIR
    src = claude_memory_names(claude_dir)
    dst_dir = memory_snapshot_dir(root)
    dst = memory_files(root) if os.path.isdir(dst_dir) else []
    added = [n for n in src if n not in dst]
    removed = [n for n in dst if n not in src]
    changed = [n for n in src if n in dst and read_bytes(os.path.join(claude_dir, n + ".md")) != read_bytes(os.path.join(dst_dir, n + ".md"))]
    readme = os.path.join(dst_dir, MEM_README_FILE)
    readme_stale = not os.path.isfile(readme) or read_bytes(readme) != render_memory_readme(claude_dir, src).encode("utf-8")
    return added, changed, removed, readme_stale


def memory_info(name, directory=None):
    """-> dict(name, type, description) read from the memory file's header (default: the repo snapshot)."""
    with open(os.path.join(directory or memory_snapshot_dir(), name + ".md"), "rb") as f:
        text = f.read().decode("utf-8-sig", "replace")
    head = text.split("\n---", 2)[0] if text.startswith("---") else text[:1500]
    t = re.search(r"^\s+type:\s*(\S+)", head, re.M)
    d = re.search(r"^description:\s*(.*)$", head, re.M)
    return dict(name=name, type=(t.group(1) if t else ""), description=(d.group(1).strip().strip('"') if d else ""))


def is_trap_memory(info):
    return bool(TRAP_RE.search(info["name"] + " " + info["description"]))


def resolve_source(src, root=None):
    if src.startswith("memory:"):
        raise BankError(retired_memory_prefix_message(src))
    p = real_path(src.split("#", 1)[0], root)
    return p if os.path.exists(p) else None


LINK_RE = re.compile(r"\[([^\]]*)\]\(([^)\s]*)\)")
BANK_ID_RE = re.compile(r"(?<![A-Za-z0-9])(?:ADR|PAT|ARC|TRB|REF)-\d{4}(?!\d)")


def related_section(body):
    m = re.search(r"^## Related\s*\n(.*?)(?=^## |\Z)", body, re.M | re.S)
    return m.group(1) if m else ""


def related_link(it, target):
    rel = os.path.relpath(target["_path"], os.path.dirname(it["_path"])).replace("\\", "/")
    return "[%s %s](%s)" % (target["id"], target["title"], rel)


def related_findings(items):
    by_id = dict((it["id"], it) for it in items)
    out = []
    for it in items:
        sec = related_section(it.get("_body", ""))
        base = os.path.dirname(it["_path"])
        for text, target in LINK_RE.findall(sec):
            if re.match(r"^[A-Za-z][A-Za-z0-9+.-]*:", target) or target.startswith("#"):
                continue
            tpath = os.path.normpath(os.path.join(base, target.split("#", 1)[0]))
            if not os.path.exists(tpath):
                out.append("%s: Related link [%s](%s) points to a file that does not exist -> correct the relative path" % (it["id"], text[:40], target))
                continue
            named = BANK_ID_RE.match(text.strip())
            if named and not os.path.basename(tpath).startswith(named.group(0) + "-"):
                out.append("%s: Related link text names %s but the target is %s -> fix the link" % (it["id"], named.group(0), os.path.basename(tpath)))
        for i in sorted(set(BANK_ID_RE.findall(LINK_RE.sub("", sec)))):
            if i in by_id:
                out.append("%s: Related names %s without a link -> write %s" % (it["id"], i, related_link(it, by_id[i])))
            else:
                out.append("%s: Related names %s which does not exist -> correct the id" % (it["id"], i))
    return out


# ---------------------------------------------------------------- INDEX.md
def render_index(items, root=None):
    out = ["# Bank INDEX", "",
           "Generated by `harness bank-index` -- do not edit by hand (`claude/hooks/bank_check.py` fails when this file differs from the regenerated one).", ""]
    for d, p in KINDS:
        rows = sorted((it for it in items if it["_prefix"] == p), key=lambda x: x["id"])
        out.append("## %s (%s) -- %d files" % (d, p, len(rows)))
        out.append("")
        if p == "REF":
            out.append("One file per cited paper or book. Listed by topic in `references/INDEX.md` (generated together with this file).")
            out.append("")
            continue
        out.append("| id | title | status | date | sources | file |")
        out.append("|---|---|---|---|---:|---|")
        for it in rows:
            out.append("| %s | %s | %s | %s | %d | `%s` |" % (it["id"], it["title"].replace("|", "/"), it["status"], it["date"], len(it["sources"]),
                                                              os.path.relpath(it["_path"], os.path.join(root or AG, "docs", "bank")).replace("\\", "/")))
        out.append("")
    return "\n".join(out)


def render_ref_index(items, root=None):
    refs = sorted((it for it in items if it["_prefix"] == "REF"), key=lambda x: x["id"])
    groups = {}
    for it in refs:
        groups.setdefault(it["topics"][0], []).append(it)
    order = [t for t in REF_TOPIC_ORDER if t in groups] + sorted(t for t in groups if t not in REF_TOPIC_ORDER)
    out = ["# References INDEX", "",
           "Generated by `harness bank-index` -- do not edit by hand. One file per cited paper or book, grouped by the first entry of `topics:`; a REF's other topics are in its front matter. Find one with `harness query \"<author year | arXiv id | topic>\"`.", ""]
    for t in order:
        rows = groups[t]
        out.append("## %s -- %d files" % (t, len(rows)))
        out.append("")
        out.append("| id | title | read_depth | sources | file |")
        out.append("|---|---|---|---:|---|")
        for it in rows:
            out.append("| %s | %s | %s | %d | `%s` |" % (it["id"], it["title"].replace("|", "/")[:90], it["read_depth"].replace("|", "/")[:40], len(it["sources"]), os.path.basename(it["_path"])))
        out.append("")
    return "\n".join(out)
