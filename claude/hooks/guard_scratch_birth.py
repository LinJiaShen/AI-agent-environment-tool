import json
import os
import re
import sys

sys.dont_write_bytecode = True
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import hook_metrics
sys.path.insert(0, os.path.join(HERE, "..", "..", "tools", "datamap"))
from block_protected_git import AP, norm, split_segments, tokens, unq

AG = os.path.abspath(os.environ.get("AGENT_PROJECT_DIR") or AP.AG)
ALLOW_FILE = os.path.join(os.environ.get("AGENT_STATE_DIR") or HERE, "ALLOW_SCRATCH_BIRTH")
MANIFEST_NAME = "_MANIFEST.json"
FILE_TOOLS = ("Edit", "Write", "MultiEdit", "NotebookEdit")
SHELL_TOOLS = ("Bash", "PowerShell")
EXEMPT_TOPS = ("_quarantine",)
MKDIR_HEADS = ("mkdir", "md", "new-item", "ni")
READ_HEADS = frozenset(("ls", "dir", "cat", "head", "tail", "wc", "stat", "test", "[", "diff", "cmp", "file", "grep", "egrep", "rg", "cd", "pushd", "chdir", "sl", "set-location",
                        "get-childitem", "gci", "get-content", "gc", "type", "test-path", "select-string", "sls", "get-item", "gi", "rm", "rmdir", "rd", "del", "erase",
                        "remove-item", "ri", "echo", "printf", "write-output", "write-host"))
MENTION_RE = re.compile(r"(?P<pre>[^\s\"'=<>|;&()]*?)scratchpad/+(?P<top>[^/\s\"'<>|;&*?$%{}()`,]+)(?P<tail>/?)", re.I)


def top_dir(top):
    return os.path.join(AG, "scratchpad", top)


def has_manifest(top):
    return hook_metrics.isfile(os.path.join(top_dir(top), MANIFEST_NAME))


def template_text(top):
    import manifest
    return ("scratchpad/%s is a new top-level scratchpad directory and has no %s (every scratchpad directory is registered when it is created).\n"
            "Write scratchpad/%s/%s first (the Write tool creates the directory), then the rest. Content:\n%s\n"
            "card = the card that asked for it, purpose = one line, created = today, expires = a date or empty. Do not put baseline/archive status in it.") % (
                top, MANIFEST_NAME, top, MANIFEST_NAME, manifest.TEMPLATE)


def under_agent_scratchpad(path, cwd):
    p = norm(path)
    if not (re.match(r"^[a-z]:/", p) or p.startswith("/")):
        base = norm(cwd) if cwd else norm(AG)
        p = base + "/" + p
    p = os.path.normpath(p).replace("\\", "/").lower()
    root = os.path.normpath(norm(AG)).replace("\\", "/").lower() + "/scratchpad/"
    if not p.startswith(root):
        return None
    parts = p[len(root):].split("/")
    return parts


def real_top_name(lower_top):
    base = os.path.join(AG, "scratchpad")
    if hook_metrics.isdir(base):
        for n in hook_metrics.listdir(base):
            if n.lower() == lower_top:
                return n
    return None


def file_tool_verdict(tool, tool_input, cwd):
    path = tool_input.get("file_path") or tool_input.get("notebook_path") or tool_input.get("path")
    if not isinstance(path, str) or not path:
        return None
    parts = under_agent_scratchpad(path, cwd)
    if not parts or len(parts) < 2:
        return None
    top_lower = parts[0]
    spelled = re.search(r"scratchpad/+([^/]+)", path.replace("\\", "/"), re.I)
    top = real_top_name(top_lower) or (spelled.group(1) if spelled else top_lower)
    if top_lower in EXEMPT_TOPS:
        return None
    if len(parts) == 2 and parts[1] == MANIFEST_NAME.lower():
        content = tool_input.get("content")
        if tool == "Write" and isinstance(content, str):
            import manifest
            _obj, problems = manifest.parse(content)
            if problems:
                return "scratchpad/%s/%s is invalid: %s\nContent:\n%s" % (top, MANIFEST_NAME, "; ".join(problems), manifest.TEMPLATE)
        return None
    if has_manifest(top):
        return None
    return template_text(top)


def head_of(seg):
    toks = tokens(seg)
    for t in toks:
        w = unq(t).lower()
        if w in ("command", "env", "exec", "time", "nohup", "sudo", "&", "call") or re.match(r"^[a-z_][a-z0-9_]*=", w):
            continue
        return os.path.basename(w).replace(".exe", "")
    return ""


def shell_verdict(cmd, cwd):
    flat = cmd.replace("\\", "/")
    if "scratchpad" not in flat.lower():
        return None
    root = os.path.normpath(norm(AG)).replace("\\", "/").lower() + "/"
    cwd_here = os.path.normpath(norm(cwd)).replace("\\", "/").lower() + "/" if cwd else root
    births = []
    for seg in split_segments(flat):
        head = head_of(seg)
        if head in READ_HEADS and ">" not in seg:
            continue
        for m in MENTION_RE.finditer(seg):
            pre = m.group("pre").rstrip("/")
            if pre in ("", "."):
                base = cwd_here
            else:
                base = os.path.normpath(norm(pre)).replace("\\", "/").lower() + "/"
            if base != root:
                continue
            top = m.group("top")
            if top.lower() in EXEMPT_TOPS:
                continue
            if not (m.group("tail") == "/" or head in MKDIR_HEADS):
                continue
            real = real_top_name(top.lower())
            if real and has_manifest(real):
                continue
            births.append(real or top)
    for top in births:
        if (top + "/" + MANIFEST_NAME).lower() not in flat.lower():
            return template_text(top)
    return None


def main():
    try:
        data = json.loads(sys.stdin.buffer.read().decode("utf-8"))
        if not isinstance(data, dict):
            raise ValueError("hook input is not a JSON object")
    except Exception as e:
        sys.stderr.write("BLOCKED by hook guard_scratch_birth.py: unreadable hook input (%s)\n" % e)
        return 2
    tool = str(data.get("tool_name") or "")
    if tool not in FILE_TOOLS and tool not in SHELL_TOOLS:
        return 0
    tool_input_text = json.dumps(data.get("tool_input"), ensure_ascii=False)
    if os.path.basename(ALLOW_FILE) in tool_input_text:
        sys.stderr.write("BLOCKED by hook guard_scratch_birth.py: only %s creates or removes .agent_state/%s.\n" % (AP.OWNER, os.path.basename(ALLOW_FILE)))
        return 2
    if hook_metrics.exists(ALLOW_FILE):
        sys.stderr.write("guard_scratch_birth: bypassed by %s\n" % ALLOW_FILE)
        return 0
    tool_input = data.get("tool_input") if isinstance(data.get("tool_input"), dict) else {}
    cwd = data.get("cwd") if isinstance(data.get("cwd"), str) and data.get("cwd") else None
    try:
        if tool in FILE_TOOLS:
            why = file_tool_verdict(tool, tool_input, cwd)
        else:
            cmd = tool_input.get("command")
            why = shell_verdict(cmd, cwd) if isinstance(cmd, str) and cmd else None
    except Exception as e:
        sys.stderr.write("BLOCKED by hook guard_scratch_birth.py: check could not run (%s: %s); fix the hook, do not work around it\n" % (type(e).__name__, e))
        return 2
    if why:
        sys.stderr.write("BLOCKED by hook guard_scratch_birth.py: " + why + "\n")
        return 2
    return 0


if __name__ == "__main__":
    try:
        import hook_metrics
        hook_metrics.install("guard_scratch_birth")
    except Exception:
        pass
    sys.exit(main())
