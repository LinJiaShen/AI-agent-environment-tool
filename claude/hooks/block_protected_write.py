import json
import os
import re
import sys

sys.dont_write_bytecode = True
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import hook_metrics
from block_protected_git import (AP, COMPANIES, COMPANY_NAMES, CD_WORDS, MAX_DEPTH, POP_WORDS, PREFIX_WORDS, PUSH_WORDS, SHELL_CMD_FLAGS, SHELLS, base_name, in_company,
                              resolve, split_segments, tokens, unq)

ALLOW_FILE = os.path.join(os.environ.get("AGENT_STATE_DIR") or HERE, "ALLOW_PRODUCT_WRITE")
FILE_TOOLS = ("Edit", "Write", "MultiEdit", "NotebookEdit")
SHELL_TOOLS = ("Bash", "PowerShell")
GITIGNORED_BUILD_OUTPUT_DIRS = AP.PROTECTED_BUILD_OUTPUT_DIRS
PROTECTED_INPUT_RE = re.compile(AP.PROTECTED_INPUT_PATTERN or r"(?!x)x")

NO_MATCH = r"(?!x)x"
MENTION_RE = re.compile(
    r"(?<!\w)(?:[a-z]:|/mnt/[a-z]|/cygdrive/[a-z]|/[a-z])/(?:" + "|".join(re.escape(c.split(":/", 1)[-1]) for c in COMPANIES) + r")(?!\w)" if COMPANIES else NO_MATCH)
REDIR_RE = re.compile(r">{1,2}\|?[ \t]*(\"[^\"]*\"|'[^']*'|[^\s\"'<>|&;]+)")

ANY_ARG_WRITERS = frozenset((
    "touch", "mkdir", "md", "tee", "rm", "rmdir", "rd", "del", "erase", "truncate", "chmod", "chown", "chgrp", "ln", "mklink", "shred",
    "unlink", "mv", "move", "ren", "rename", "mi", "move-item", "rni", "rename-item", "ni", "new-item", "sc", "set-content", "ac",
    "add-content", "out-file", "clear-content", "clc", "remove-item", "ri", "tee-object", "export-csv", "export-clixml", "set-itemproperty",
    "new-itemproperty", "remove-itemproperty", "set-acl", "attrib", "icacls", "takeown"))
COPY_WRITERS = frozenset(("cp", "copy", "cpi", "copy-item", "install", "ditto", "rsync", "xcopy", "robocopy"))
POWERSHELL_ALIASES = ("md", "ni", "sc", "ac", "clc", "ri", "rni", "mi", "cpi")
PS_CMDLETS = frozenset(h for h in ANY_ARG_WRITERS | COPY_WRITERS if "-" in h or h in POWERSHELL_ALIASES)
INTERPRETERS = ("python", "python3", "py", "pythonw", "node", "nodejs", "deno", "bun", "perl", "ruby", "php", "lua", "rscript")
COPY_DEST_NAMED = ("-t", "--target-directory", "-destination", "-dest")
COPY_SRC_NAMED = ("-path", "-literalpath", "-filter", "-include", "-exclude")
FIND_WRITE_ACTIONS = ("-delete", "-exec", "-execdir", "-ok", "-fprint", "-fprintf", "-fls")

QUOTE = r"""\\?['"]"""
WRITE_API_RE = re.compile(
    r"open\s*\([^)]*?(?:,\s*|mode\s*=\s*)" + QUOTE + r"[rwabxtU+]*[wax+][rwabxtU+]*" + QUOTE
    + r"|open\s*\(?[^;]*?['\"]\s*\+?>{1,2}"
    + r"|(?<!stdout)(?<!stderr)\.write(?:_text|_bytes|lines)?\s*\("
    + r"|\bshutil\.\w+\s*\(|\bos\.(?:remove|unlink|rename|renames|replace|makedirs|mkdir|rmdir|removedirs|truncate|chmod|symlink|link|utime)\s*\("
    + r"|\.(?:unlink|mkdir|touch|rmdir|rename|symlink_to|hardlink_to)\s*\("
    + r"|\b(?:rmtree|copytree)\b"
    + r"|\.(?:to_csv|to_excel|to_pickle|to_json|to_parquet|savefig|savetxt|save)\s*\(|\b(?:np|numpy)\.save\w*\s*\(|\bpickle\.dump\s*\(|\bjson\.dump\s*\("
    + r"|writeFile|appendFile|createWriteStream|writeSync|rmSync|unlinkSync|mkdirSync|renameSync|copyFileSync|rmdirSync|truncateSync"
    + r"|File\.(?:write|binwrite|delete|unlink|rename|chmod|truncate|symlink)\b|FileUtils\."
    + r"|WriteAll(?:Text|Bytes|Lines)|AppendAll(?:Text|Lines)|File\]::(?:Create|Delete|Copy|Move|Open|Replace)|Directory\]::(?:Delete|CreateDirectory|Move)",
    re.I)
PIPE_WRITER_RE = re.compile(r"\bxargs\b[^|;&\n]*\b(?:rm|mv|cp|touch|tee|sed|chmod|dd|truncate)\b", re.I)


def build_output(p):
    repo = next((c for c in COMPANIES if p is not None and p.startswith(c + "/")), None)
    if repo is None:
        return False
    rel = p[len(repo) + 1:]
    if any(ch in rel for ch in "*?[") or PROTECTED_INPUT_RE.search(rel):
        return False
    return any(rel.startswith(d + "/") for d in GITIGNORED_BUILD_OUTPUT_DIRS)


def protected(p):
    return in_company(p) and not build_output(p)


def mentions(text):
    flat = re.sub(r"/{2,}", "/", text.replace("\\", "/").lower())
    return bool(MENTION_RE.search(flat))


def head_index(toks):
    for i, t in enumerate(toks):
        word = unq(t).lower()
        if word in PREFIX_WORDS or re.match(r"^[A-Za-z_][A-Za-z0-9_]*=", unq(t)):
            continue
        return i
    return None


def head_name(tok):
    name = base_name(tok).lower()
    return name[:-4] if name.endswith(".exe") else name


def option_value(tok):
    if tok.startswith("--") and "=" in tok:
        return tok.split("=", 1)[1]
    m = re.match(r"^-[A-Za-z]+:(.+)$", tok)
    return m.group(1) if m else None


def arg_paths(args, powershell):
    out = []
    for a in args:
        a = unq(a)
        if a.startswith("-"):
            value = option_value(a)
            if value is None:
                continue
            a = unq(value)
        if not a:
            continue
        out.extend(a.split(",") if powershell and "," in a else [a])
    return out


def positionals(args, skip_next, slash_options):
    pos, named, i = [], {}, 0
    while i < len(args):
        a = unq(args[i])
        low = a.lower()
        if low in COPY_DEST_NAMED and i + 1 < len(args):
            named["dest"] = unq(args[i + 1])
            i += 2
            continue
        if low.startswith("--target-directory="):
            named["dest"] = a.split("=", 1)[1]
        elif low in skip_next:
            i += 2
            continue
        elif a.startswith("-") or (slash_options and re.match(r"^/[A-Za-z?]+(:.*)?$", a)):
            pass
        else:
            pos.append(a)
        i += 1
    return pos, named


def values_after(args, low, flags):
    return [unq(args[i + 1]) for i, a in enumerate(low[:-1]) if a in flags]


def values_attached(args, prefixes):
    return [option_value(unq(a)) for a in args if unq(a).lower().startswith(prefixes)]


def seg_write_hit(toks, cwd_n, tool):
    start = head_index(toks)
    if start is None:
        return None
    toks = toks[start:]
    head = head_name(toks[0])
    args = toks[1:]
    powershell = head in PS_CMDLETS or tool == "PowerShell"

    def inside(paths):
        for p in paths:
            r = resolve(p, cwd_n)
            if protected(r):
                return r
        return None

    if head in ANY_ARG_WRITERS:
        return inside(arg_paths(args, powershell))
    if head in COPY_WRITERS:
        two_positional = head in ("xcopy", "robocopy")
        pos, named = positionals(args, COPY_SRC_NAMED, two_positional)
        dest = named.get("dest") or (pos[1] if two_positional and len(pos) > 1 else (pos[-1] if len(pos) > 1 else None))
        return inside([dest]) if dest else None
    low = [unq(a).lower() for a in args]
    if head in ("sed", "perl") and any(re.match(r"^-[a-z]*i", a) or a.startswith("--in-place") for a in low):
        return inside(arg_paths(args, False))
    if head == "dd":
        return inside([unq(a)[3:] for a in args if unq(a).startswith("of=")])
    if head in ("curl", "wget"):
        vals = values_after(args, low, ("-o", "--output", "-O", "--output-document", "-P", "--directory-prefix"))
        vals += values_attached(args, ("--output=", "--output-document=", "--directory-prefix="))
        return inside([v for v in vals if v])
    if head == "tar":
        vals = values_after(args, low, ("-c", "--directory")) + values_attached(args, ("--directory=",))
        extracting = any(re.match(r"^-?[a-z]*x[a-z]*$", a) or a == "--extract" for a in low[:2])
        if extracting and protected(cwd_n) and not vals:
            return cwd_n
        return inside([v for v in vals if v])
    if head == "unzip":
        vals = values_after(args, low, ("-d",))
        if vals:
            return inside(vals)
        if protected(cwd_n) and not any(a in ("-l", "-p", "-t", "-z", "-v") for a in low):
            return cwd_n
    if head == "find" and any(a in FIND_WRITE_ACTIONS for a in low):
        return inside([unq(a) for a in args if not unq(a).startswith(("-", "!", "(", ")"))][:4])
    return None


def redirect_targets(seg):
    found, quote, i = [], None, 0
    while i < len(seg):
        c = seg[i]
        if quote:
            quote = None if c == quote else quote
        elif c in "\"'":
            quote = c
        elif c == ">" and (i == 0 or seg[i - 1] not in "<=-"):
            m = REDIR_RE.match(seg, i)
            if m:
                found.append(m.group(1))
                i = m.end() - 1
        i += 1
    return found


def redirect_hit(seg, cwd_n):
    for raw_target in redirect_targets(seg):
        target = unq(raw_target)
        if target in ("", "/dev/null", "nul", "$null") or target.startswith("&"):
            continue
        r = resolve(target, cwd_n)
        if protected(r):
            return r
    return None


def apply_cd(toks, head, cwd_n, stack):
    if head in PUSH_WORDS:
        stack.append(cwd_n)
    arg, j = None, 1
    while j < len(toks):
        word = unq(toks[j]).lower()
        if word in ("-path", "-literalpath"):
            if j + 1 < len(toks):
                arg = unq(toks[j + 1])
            break
        if word.startswith("-") or word == "/d":
            j += 1
            continue
        arg = unq(toks[j])
        break
    return resolve(arg, cwd_n) if arg else None


def nested_command(toks, cwd_n, tool, depth):
    name = head_name(toks[0])
    if name in SHELLS:
        for j in range(1, len(toks) - 1):
            if unq(toks[j]).lower() in SHELL_CMD_FLAGS:
                return analyse(" ".join(unq(x) for x in toks[j + 1:]), cwd_n, tool, depth + 1)
        return None
    rest = toks[1:]
    for j in range(1, len(toks)):
        if unq(toks[j]) in ("--", "-e", "--exec"):
            rest = toks[j + 1:]
            break
    return analyse(" ".join(unq(x) for x in rest), None, tool, depth + 1)


def analyse(cmd, cwd, tool, depth=0):
    stack = []
    cwd_n = None if cwd is None else resolve(cwd, None)
    if PIPE_WRITER_RE.search(cmd) and (mentions(cmd) or protected(cwd_n)):
        return (cmd.strip(), "xargs writer fed from the company repo")
    for seg in split_segments(cmd):
        toks = tokens(seg)
        if not toks:
            continue
        head = unq(toks[0]).lower()
        if head in CD_WORDS or head in PUSH_WORDS:
            cwd_n = apply_cd(toks, head, cwd_n, stack)
            continue
        if head in POP_WORDS:
            cwd_n = stack.pop() if stack else None
            continue
        hit = redirect_hit(seg, cwd_n)
        if hit:
            return (seg.strip(), hit)
        name = head_name(toks[0])
        if (name in SHELLS or name == "wsl") and depth < MAX_DEPTH:
            nested = nested_command(toks, cwd_n, tool, depth)
            if nested:
                return nested
            continue
        hit = seg_write_hit(toks, cwd_n, tool)
        if hit:
            return (seg.strip(), hit)
        start = head_index(toks)
        interpreter = start is not None and head_name(toks[start]) in INTERPRETERS
        if (interpreter or tool == "PowerShell") and WRITE_API_RE.search(seg):
            if mentions(seg):
                return (seg.strip(), "inline code names the company repo and calls a write API")
            if interpreter and protected(cwd_n):
                return (seg.strip(), "inline code writes relative to cwd %s" % cwd_n)
    return None


def file_tool_hit(tool_input, cwd):
    cwd_n = None if cwd is None else resolve(cwd, None)
    for key in ("file_path", "notebook_path", "path"):
        p = tool_input.get(key)
        if isinstance(p, str) and p:
            r = resolve(p, cwd_n)
            if protected(r):
                return r
    return None


def allow_file_touched(tool, tool_input):
    if tool in FILE_TOOLS:
        p = tool_input.get("file_path") or tool_input.get("notebook_path") or tool_input.get("path") or ""
        return os.path.basename(str(p).replace("\\", "/")) == os.path.basename(ALLOW_FILE)
    cmd = str(tool_input.get("command") or "")
    return os.path.basename(ALLOW_FILE) in cmd and re.search(r"(>|\btouch\b|\bcp\b|\bmv\b|\brm\b|New-Item|Set-Content|Out-File|Remove-Item|open\(|write)", cmd) is not None


def block(tool, offending, target):
    sys.stderr.write(
        "BLOCKED by project hook (block_protected_write.py): writing to the protected repo %s is forbidden for agents "
        "(read-only; AGENTS.md A02, CLAUDE.md).\n  tool: %s\n  offending: %s\n  resolved target: %s\n"
        "Allowed: read it (cat, grep, Read) and write inside %s (scratchpad/, docs/) or the build-output dirs %s (log_data.dat* and wildcards stay blocked).  A %s-authorised "
        "product edit needs %s to create .agent_state/ALLOW_PRODUCT_WRITE by hand; agents cannot create it.\n" % (" | ".join(p.replace("/", "\\") for p in AP.PROTECTED_REPOS), tool, str(offending)[:200], target, AP.AG, ", ".join(GITIGNORED_BUILD_OUTPUT_DIRS), AP.OWNER, AP.OWNER))
    return 2


def main():
    if not COMPANIES:
        return 0
    try:
        data = json.loads(sys.stdin.buffer.read().decode("utf-8"))
        if not isinstance(data, dict):
            raise ValueError("hook input is not a JSON object")
    except Exception as e:
        sys.stderr.write("BLOCKED by hook block_protected_write.py: unreadable hook input (%s)\n" % e)
        return 2
    tool = str(data.get("tool_name") or "")
    if tool not in FILE_TOOLS and tool not in SHELL_TOOLS:
        return 0
    tool_input = data.get("tool_input") if isinstance(data.get("tool_input"), dict) else {}
    cwd = data.get("cwd") if isinstance(data.get("cwd"), str) and data.get("cwd") else None
    text = json.dumps(tool_input, ensure_ascii=False)
    if allow_file_touched(tool, tool_input):
        sys.stderr.write("BLOCKED by hook block_protected_write.py: only %s creates or removes .agent_state/ALLOW_PRODUCT_WRITE.\n" % AP.OWNER)
        return 2
    if hook_metrics.exists(ALLOW_FILE):
        return 0
    try:
        if tool in FILE_TOOLS:
            r = file_tool_hit(tool_input, cwd)
            return block(tool, tool_input.get("file_path") or tool_input.get("notebook_path") or tool_input.get("path"), r) if r else 0
        cmd = tool_input.get("command")
        if not isinstance(cmd, str) or not cmd:
            return 0
        if not any(name in cmd.lower() for name in COMPANY_NAMES) and not in_company(resolve(cwd, None) if cwd else None):
            return 0
        hit = analyse(cmd, cwd, tool)
    except Exception as e:
        if mentions(text) or (cwd and mentions(cwd)):
            sys.stderr.write("BLOCKED by hook block_protected_write.py: analysis error (%s) on a command naming a protected repo\n" % e)
            return 2
        return 0
    return block(tool, hit[0], hit[1]) if hit else 0


if __name__ == "__main__":
    try:
        import hook_metrics
        hook_metrics.install("block_protected_write")
    except Exception:
        pass
    sys.exit(main())
