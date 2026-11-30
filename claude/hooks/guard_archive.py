"""PreToolUse hook: read-only archive (docs/p2, docs/closed) and docs/bank protection, including shell write targets.
Edit / Write / MultiEdit / NotebookEdit on an EXISTING archive file is blocked; creating a new file there, and a docs/p2 report dated today, stay allowed.
Bash / PowerShell: each command segment (split_segments of block_protected_git, bash -c and powershell -Command strings included, cd tracked) is parsed for its write targets.
Blocked when a target is an existing archive file: sed -i, perl -i, > and >>, tee, cp / mv destination (mv source too), rm / del / Remove-Item / find -delete,
Set-Content / Add-Content / Out-File, dd of=, python open(path, "w") / write_text / shutil / os file calls.  Deleting anything under docs/bank is blocked.
A target built from $VAR, ~ or a substitution cannot be resolved and is allowed.  Every message carries Fix:.
Exit 2 + stderr blocks.  Bypass (Leader/owner only, say why, delete afterwards): .agent_state/ALLOW_ARCHIVE_EDIT.  Malformed input fails open, loudly on stderr.
Companion permissions.deny entries are in docs/p2/AGENTENV4_BANK_20261028.md (settings snippet).
"""
import glob
import json
import os
import re
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import hook_metrics

sys.dont_write_bytecode = True
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "..", "tools"))
import agent_locate
AG = agent_locate.project_dir_from_env()
ALLOW_FILE = os.path.join(os.environ.get("AGENT_STATE_DIR") or HERE, "ALLOW_ARCHIVE_EDIT")
ARCHIVE_DIRS = ("docs/p2/", "docs/closed/")
BANK_DIR = "docs/bank/"
EDIT_TOOLS = ("Edit", "Write", "MultiEdit", "NotebookEdit")
SHELL_TOOLS = ("Bash", "PowerShell")
MAX_DEPTH = 3

DELETE_CMDS = ("rm", "rmdir", "rd", "del", "erase", "remove-item", "ri", "unlink")
WRITE_CMDS = ("tee", "tee-object", "set-content", "sc", "add-content", "ac", "out-file", "clear-content", "clc", "truncate")
COPY_CMDS = ("cp", "copy", "copy-item", "cpi")
MOVE_CMDS = ("mv", "move", "move-item", "mi", "ren", "rename", "rename-item", "rni")
INPLACE_CMDS = ("sed", "perl")
PYTHON_CMDS = ("python", "python3", "py", "pythonw")
INPLACE_FLAG = re.compile(r"^-[A-Za-z]*i|^--in-place")
REDIRECT = re.compile(r"^[^'\"]*?(?<![-=<])>>?(?!&)(.*)$")
PY_OPEN = re.compile(r"open\(\s*[rbfu]*['\"]([^'\"]+)['\"]\s*,\s*(?:mode\s*=\s*)?['\"]([^'\"]*)['\"]")
PY_PATH_CALL = re.compile(r"Path\(\s*['\"]([^'\"]+)['\"]\s*\)\s*\.\s*(write_text|write_bytes|unlink|rename|touch)\b")
PY_FS_CALL = re.compile(r"(shutil\.(copy\w*|move|rmtree)|os\.(replace|rename|remove|unlink|rmdir))\(([^)]*)\)")
PY_LITERAL = re.compile(r"['\"]([^'\"]+)['\"]")
PY_DELETES = ("rmtree", "remove", "unlink", "rmdir")
FIX_ARCHIVE = "write a NEW report (creating a new file there is allowed), or if this is a legitimate correction ask the Leader/%s to create .agent_state/ALLOW_ARCHIVE_EDIT"


def owner_name():
    try:
        import agent_paths
    except (SystemExit, ImportError):
        return "the project owner"
    return agent_paths.OWNER


def TODAY_RE(p):
    m = re.search(r"_(20\d{6})[^/]*$", p)
    return bool(m) and m.group(1) == time.strftime("%Y%m%d")


def norm(p):
    return os.path.normcase(os.path.abspath(p)).replace("\\", "/")


def archive_root(ag, d):
    return norm(os.path.join(ag, d)) + "/"


def archive_of(path, ag):
    for d in ARCHIVE_DIRS:
        if (path + "/").startswith(archive_root(ag, d)):
            return d
    return None


def archived_existing(path, ag):
    d = archive_of(path, ag)
    if d is None:
        return None
    if d == "docs/p2/" and TODAY_RE(path):
        return None
    return d if hook_metrics.exists(path) else None


def in_bank(path, ag):
    return (path + "/").startswith(archive_root(ag, BANK_DIR))


def shell_abs(token, cwd):
    t = token.strip().strip("\"'")
    if not t or any(ch in t for ch in "$`%") or t.startswith("~"):
        return None
    t = t.replace("\\", "/")
    if os.name == "nt":
        m = re.match(r"^/(?:mnt|cygdrive)/([A-Za-z])(/.*|)$", t) or re.match(r"^/([A-Za-z])(/.*|)$", t)
        if m:
            t = m.group(1) + ":" + (m.group(2) or "/")
    if not (re.match(r"^[A-Za-z]:/", t) or t.startswith("/")):
        if cwd is None:
            return None
        t = cwd + "/" + t
    return norm(t)


def expand(path):
    if any(ch in path for ch in "*?["):
        return [norm(m) for m in glob.glob(path)]
    return [path]


def positional(toks):
    return [t for t in toks if t and not t.startswith("-") and not re.match(r"^/[A-Za-z]$", t)]


def split_command(toks, bg):
    i = 0
    while i < len(toks):
        t = toks[i]
        if re.match(r"^[A-Za-z_]\w*=", t) or t.lower() in bg.PREFIX_WORDS:
            i += 1
            continue
        break
    if i >= len(toks):
        return "", []
    name = os.path.basename(toks[i].replace("\\", "/")).lower()
    if name.endswith(".exe"):
        name = name[:-4]
    return name, toks[i + 1:]


def python_targets(text):
    text = text.replace('\\"', '"')
    writes, deletes = [], []
    for path, mode in PY_OPEN.findall(text):
        if re.search(r"[wax+]", mode):
            writes.append(path)
    for path, verb in PY_PATH_CALL.findall(text):
        (deletes if verb == "unlink" else writes).append(path)
    for m in PY_FS_CALL.finditer(text):
        lits = PY_LITERAL.findall(m.group(4))
        if not lits:
            continue
        verb = m.group(2) or m.group(3)
        if verb in PY_DELETES:
            deletes += lits
        elif verb.startswith("copy"):
            writes.append(lits[-1])
        else:
            writes += lits
    return writes, deletes


def copy_targets(pos, cwd):
    dest = shell_abs(pos[-1], cwd)
    if dest is not None and os.path.isdir(dest):
        return [dest + "/" + os.path.basename(s.replace("\\", "/").rstrip("/")) for s in pos[:-1]]
    return [pos[-1]]


def absolute_all(effects):
    resolved = [shell_abs(token, at) for token, at in effects]
    return [p for p in resolved if p is not None]


def before_shell_comment(raw_tokens):
    for k, t in enumerate(raw_tokens):
        if t.startswith("#"):
            return raw_tokens[:k]
    return raw_tokens


def find_roots(args):
    roots = []
    for a in args:
        if a.startswith("-") or a in ("(", "!"):
            break
        roots.append(a)
    return roots


def segment_effects(seg, cwd, bg, depth):
    raw = before_shell_comment(bg.tokens(seg))
    toks =[bg.unq(t) for t in raw]
    writes, deletes, new_cwd = [], [], cwd
    for k, r in enumerate(raw):
        m = None if r[:1] in "\"'" else REDIRECT.match(r)
        if m:
            target = m.group(1) or (bg.unq(raw[k + 1]) if k + 1 < len(raw) else "")
            if target:
                writes.append(target)
    name, args = split_command(toks, bg)
    pos = positional(args)
    if name in bg.CD_WORDS or name in bg.PUSH_WORDS:
        new_cwd = shell_abs(pos[0], cwd) if pos else cwd
    elif name in bg.SHELLS and depth < MAX_DEPTH:
        for j, a in enumerate(args[:-1]):
            if a.lower() in bg.SHELL_CMD_FLAGS:
                w, d, _ = command_effects(args[j + 1], cwd, bg, depth + 1)
                writes += absolute_all(w)
                deletes += absolute_all(d)
                break
    elif name in PYTHON_CMDS:
        w, d = python_targets(seg)
        writes, deletes = writes + w, deletes + d
    elif name in INPLACE_CMDS and any(INPLACE_FLAG.match(a) for a in args if a.startswith("-")):
        writes += pos
    elif name in WRITE_CMDS:
        writes += pos
    elif name in DELETE_CMDS:
        deletes += pos
    elif name == "git" and pos[:1] == ["rm"]:
        deletes += pos[1:]
    elif name in COPY_CMDS and len(pos) >= 2:
        writes += copy_targets(pos, cwd)
    elif name in MOVE_CMDS and len(pos) >= 2:
        writes += copy_targets(pos, cwd) + pos[:-1]
    elif name == "dd":
        writes += [a[3:] for a in args if a.startswith("of=")]
    elif name == "find" and ("-delete" in args or any(a.lower() in DELETE_CMDS + INPLACE_CMDS + MOVE_CMDS for a in args)):
        deletes += find_roots(args)
    return writes, deletes, new_cwd


def command_effects(cmd, cwd, bg, depth=0):
    writes, deletes = [], []
    for seg in bg.split_segments(cmd):
        w, d, cwd = segment_effects(seg, cwd, bg, depth)
        writes += [(t, cwd) for t in w]
        deletes += [(t, cwd) for t in d]
    return writes, deletes, cwd


def shell_block(cmd, cwd, ag):
    try:
        import block_protected_git as bg
    except (SystemExit, ImportError) as e:
        raise RuntimeError("segment parser block_protected_git unavailable (%s). Fix: repair claude/hooks/block_protected_git.py or its agent_env.json" % e)
    start = shell_abs(cwd, None) if cwd else None
    writes, deletes, _ = command_effects(cmd, start or norm(ag), bg)
    for token, at in writes + deletes:
        p = shell_abs(token, at or norm(ag))
        if p is None:
            continue
        for q in expand(p):
            d = archived_existing(q, ag)
            if d:
                return True, ("`%s` would modify %s, which is in the read-only archive (%s). Old reports and closed cases are not edited. Fix: %s."
                              % (cmd.strip()[:80], token, d, FIX_ARCHIVE % owner_name()))
    for token, at in deletes:
        p = shell_abs(token, at or norm(ag))
        if p is not None and in_bank(p, ag):
            return True, ("deleting under docs/bank is blocked (bank entries are superseded or withdrawn via their `status:` field, never deleted). "
                          "Fix: set `status: superseded` or `withdrawn` in the entry; if a file was created by mistake, ask the Leader to remove it and record why.")
    return False, ""


def decide(payload, ag=AG):
    tool = payload.get("tool_name", "")
    ti = payload.get("tool_input") or {}
    if tool in EDIT_TOOLS:
        fp = ti.get("file_path") or ti.get("notebook_path") or ""
        if not fp:
            return False, ""
        p = norm(fp if os.path.isabs(fp) else os.path.join(ag, fp))
        for d in ARCHIVE_DIRS:
            root = norm(os.path.join(ag, d)) + "/"
            if p.startswith(root):
                if d == "docs/p2/" and TODAY_RE(p):
                    return False, ""
                if hook_metrics.exists(p):
                    return True, ("%s is in the read-only archive (%s). Old reports and closed cases are not edited. Fix: %s."
                                  % (fp, d, FIX_ARCHIVE % owner_name()))
                if tool != "Write":
                    return True, "%s: Edit on a non-existent archive path. Fix: use the Write tool to create a new file." % fp
        return False, ""
    if tool in SHELL_TOOLS:
        return shell_block(ti.get("command") or "", payload.get("cwd"), ag)
    return False, ""


def main():
    try:
        payload = json.loads(sys.stdin.buffer.read().decode("utf-8"))
    except Exception as e:
        print("BLOCKED by hook guard_archive.py: unreadable hook input (%s)" % e, file=sys.stderr)
        return 2
    if hook_metrics.exists(ALLOW_FILE):
        print("guard_archive: bypassed by %s" % ALLOW_FILE, file=sys.stderr)
        return 0
    try:
        block, why = decide(payload)
    except Exception as e:
        print("BLOCKED by hook guard_archive.py: check could not run (%s)" % e, file=sys.stderr)
        return 2
    if block:
        print("BLOCKED by hook guard_archive.py: " + why, file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    try:
        import hook_metrics
        hook_metrics.install("guard_archive")
    except Exception:
        pass
    sys.exit(main())
