"""PreToolUse hook: block agents from running git against any protected repo
(every entry of protected_repos in agent_env.json, empty = nothing blocked; read-only for agents).  The local agent repo is NOT blocked.

Registered for Bash and PowerShell.  Reads the hook JSON on stdin; exit 2 + stderr message blocks the call.

How the target of a git command is decided (per command segment, split on ; && || | & and newlines, quote-aware):
  1. an explicit target wins:  git -C <path> ...,  --git-dir[=]<path>,  --work-tree[=]<path>;
  2. otherwise the effective working directory: the hook JSON "cwd", updated by cd / pushd / popd / Set-Location /
     Push-Location / Pop-Location segments that appear earlier in the same command (relative paths are resolved);
  3. bash -c "...", sh -c, powershell -Command "...", wsl ... are analysed recursively.
Paths are normalised: backslashes, case, /d/..., /mnt/d/..., /cygdrive/d/..., ../ segments.  PRODUCT_agent is a different directory
(the match requires the path to END at PRODUCT or continue with a slash).
Known limits (documented, not silently ignored; 8.3 short names are expanded): a target built from a shell variable / leading ~ / command substitution cannot be
resolved and is allowed; a cwd of None (unknown, e.g. after cd $X) is allowed.
Bypass for owner-authorised commits: create the file .agent_state/ALLOW_PRODUCT_GIT (or point env PRODUCT_GIT_ALLOW_FILE at a file);
delete it afterwards.  Malformed hook input never blocks.
"""
import json
import os
import posixpath
import re
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "tools"))
import agent_paths as AP
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import hook_metrics

ALLOW_FILE = os.environ.get("PRODUCT_GIT_ALLOW_FILE") or os.path.join(os.environ.get("AGENT_STATE_DIR") or os.path.dirname(os.path.abspath(__file__)), "ALLOW_PRODUCT_GIT")
MAX_DEPTH = 3

CD_WORDS = ("cd", "chdir", "set-location", "sl")
PUSH_WORDS = ("pushd", "push-location")
POP_WORDS = ("popd", "pop-location")
PREFIX_WORDS = ("command", "env", "exec", "time", "nohup", "sudo", "&", "call", "start-process")
SHELLS = ("bash", "sh", "zsh", "dash", "pwsh", "powershell", "cmd")
SHELL_CMD_FLAGS = ("-c", "-lc", "-ic", "-command", "-c", "/c", "-commandwithargs")


def norm(p):
    p = p.strip().strip("\"'").replace("\\", "/")
    m = re.match(r"^/(?:mnt|cygdrive)/([A-Za-z])(/|$)(.*)$", p)
    if m:
        p = m.group(1) + ":/" + m.group(3)
    else:
        m = re.match(r"^/([A-Za-z])(/|$)(.*)$", p)
        if m:
            p = m.group(1) + ":/" + m.group(3)
    p = p.lower()
    p = re.sub(r"/{2,}", "/", p)
    return p


def is_abs(p):
    return bool(re.match(r"^[a-z]:/", p)) or p.startswith("/")


def long_form(p):
    if os.name != "nt" or "~" not in p:
        return p
    try:
        return norm(os.path.realpath(p)).rstrip("/") or p
    except (OSError, ValueError):
        return p


def resolve(p, cwd):
    """absolute normalised path or None when unresolvable; a ~ inside a segment (8.3 short name) is literal"""
    if any(ch in p for ch in ("$", "%", "`")) or p.strip().strip("\"'").startswith("~"):
        return None
    q = norm(p)
    if q == "":
        return None
    if not is_abs(q):
        if cwd is None:
            return None
        q = cwd + "/" + q
    q = long_form(posixpath.normpath(q))
    if re.match(r"^[a-z]:$", q):
        q += "/"
    return q


COMPANIES = tuple(long_form(c) for c in AP.protected_norms())
COMPANY_NAMES = tuple(posixpath.basename(c) for c in COMPANIES)


def in_company(p):
    return p is not None and any(p == c or p.startswith(c + "/") for c in COMPANIES)


def split_segments(cmd):
    """quote-aware split on ; && || | & newline"""
    segs, cur, q, i, n = [], [], None, 0, len(cmd)
    while i < n:
        c = cmd[i]
        if q:
            cur.append(c)
            if c == "\\" and q == '"' and i + 1 < n and cmd[i + 1] == '"':
                cur.append(cmd[i + 1])
                i += 1
            elif c == q:
                q = None
        elif c in "\"'":
            q = c
            cur.append(c)
        elif c in ";\n\r":
            segs.append("".join(cur))
            cur = []
        elif c in "&|":
            segs.append("".join(cur))
            cur = []
            if i + 1 < n and cmd[i + 1] == c:
                i += 1
        else:
            cur.append(c)
        i += 1
    segs.append("".join(cur))
    return [s for s in segs if s.strip()]


TOKEN_RE = re.compile(r"\"[^\"]*\"|'[^']*'|\S+")


def tokens(seg):
    out = []
    for t in TOKEN_RE.findall(seg):
        t = t.strip()
        t = t.strip("(){}")
        if t:
            out.append(t)
    return out


def unq(t):
    return t.strip("\"'")


def base_name(t):
    return posixpath.basename(norm(unq(t)))


def is_git_token(t):
    return base_name(t) in ("git", "git.exe")


def find_git(toks):
    """index of the git token if the segment is a git invocation (only wrapper words / VAR=x before it)"""
    for i, t in enumerate(toks):
        if is_git_token(t):
            return i
        tl = unq(t).lower()
        if tl in PREFIX_WORDS or re.match(r"^[A-Za-z_][A-Za-z0-9_]*=", unq(t)):
            continue
        return None
    return None


def git_targets(toks, gi, cwd):
    """list of resolved explicit targets after the git token (-C, --git-dir, --work-tree); [] if none"""
    out = []
    cur = cwd
    i = gi + 1
    while i < len(toks):
        t = unq(toks[i])
        tl = t.lower()
        if t == "-C" and i + 1 < len(toks):
            r = resolve(unq(toks[i + 1]), cur)
            out.append(r)
            if r is not None:
                cur = r
            i += 2
            continue
        for opt in ("--git-dir", "--work-tree"):
            if tl == opt and i + 1 < len(toks):
                out.append(_gitdir_to_tree(resolve(unq(toks[i + 1]), cur)))
                i += 1
                break
            if tl.startswith(opt + "="):
                out.append(_gitdir_to_tree(resolve(t[len(opt) + 1:], cur)))
                break
        i += 1
    return out


def _gitdir_to_tree(p):
    if p is not None and p.endswith("/.git"):
        return p[:-5]
    return p


ENV_TARGET_RE = re.compile(r"\bGIT_(?:DIR|WORK_TREE)\s*=\s*(\"[^\"]*\"|'[^']*'|[^\s;&|]+)", re.I)


def env_targets_of(seg, cwd):
    return [_gitdir_to_tree(resolve(unq(m.group(1)), cwd)) for m in ENV_TARGET_RE.finditer(seg)]


def analyse(cmd, cwd, depth=0, env_targets=()):
    stack = []
    env_targets = list(env_targets)
    cwd_n = None if cwd is None else resolve(cwd, None)
    for seg in split_segments(cmd):
        toks = tokens(seg)
        if not toks:
            continue
        env_targets += env_targets_of(seg, cwd_n)
        head = unq(toks[0]).lower()
        if head in CD_WORDS or head in PUSH_WORDS:
            if head in PUSH_WORDS:
                stack.append(cwd_n)
            arg = None
            j = 1
            while j < len(toks):
                tl = unq(toks[j]).lower()
                if tl in ("-path", "-literalpath"):
                    if j + 1 < len(toks):
                        arg = unq(toks[j + 1])
                    break
                if tl.startswith("-") or tl == "/d":
                    j += 1
                    continue
                arg = unq(toks[j])
                break
            cwd_n = resolve(arg, cwd_n) if arg else None
            continue
        if head in POP_WORDS:
            cwd_n = stack.pop() if stack else None
            continue
        # nested shells
        hb = base_name(toks[0])
        if hb.endswith(".exe"):
            hb = hb[:-4]
        if hb in SHELLS and depth < MAX_DEPTH:
            for j in range(1, len(toks) - 1):
                if unq(toks[j]).lower() in SHELL_CMD_FLAGS:
                    inner = " ".join(unq(x) for x in toks[j + 1:])
                    r = analyse(inner, cwd_n, depth + 1, env_targets)
                    if r:
                        return r
                    break
            continue
        if hb == "wsl" and depth < MAX_DEPTH:
            rest = []
            for j in range(1, len(toks)):
                if unq(toks[j]) in ("--", "-e", "--exec"):
                    rest = toks[j + 1:]
                    break
            else:
                rest = toks[1:]
            r = analyse(" ".join(unq(x) for x in rest), None, depth + 1)
            if r:
                return r
            continue
        gi = find_git(toks)
        if gi is None:
            continue
        targets = git_targets(toks, gi, cwd_n) + env_targets
        if targets:
            for t in targets:
                if in_company(t):
                    return (seg.strip(), t)
        elif in_company(cwd_n):
            return (seg.strip(), cwd_n)
    return None


def main():
    try:
        data = json.loads(sys.stdin.buffer.read().decode("utf-8"))
        if not isinstance(data, dict):
            raise ValueError("hook input is not a JSON object")
    except Exception as e:
        sys.stderr.write("BLOCKED by hook block_protected_git.py: unreadable hook input (%s)\n" % e)
        return 2
    tool = data.get("tool_name") or ""
    if tool not in ("Bash", "PowerShell"):
        return 0
    cmd = ((data.get("tool_input") or {}).get("command") or "")
    if not isinstance(cmd, str) or not re.search(r"git", cmd, re.I):
        return 0
    if not COMPANIES or hook_metrics.exists(ALLOW_FILE):
        return 0
    cwd = data.get("cwd")
    hit = analyse(cmd, cwd if isinstance(cwd, str) and cwd else None)
    if hit:
        seg, target = hit
        sys.stderr.write(
            "BLOCKED by project hook (block_protected_git.py): git against the protected repo %s is forbidden "
            "for agents (read-only; no git, no writes - %s rule, CLAUDE.md / AGENTS.md A02).\n"
            "  offending command segment: %s\n  resolved target: %s\n"
            "Allowed: git inside %s (local repo, never push).  To read an old version of a product file "
            "ask the Leader / use a card that authorises 'git show' output to another directory; a %s-authorised commit uses the "
            ".agent_state/ALLOW_PRODUCT_GIT window.\n" % (" | ".join(p.replace("/", "\\") for p in AP.PROTECTED_REPOS), AP.OWNER, seg[:200], target, AP.AG, AP.OWNER))
        return 2
    return 0


if __name__ == "__main__":
    try:
        import hook_metrics
        hook_metrics.install("block_protected_git")
    except Exception:
        pass
    sys.exit(main())
