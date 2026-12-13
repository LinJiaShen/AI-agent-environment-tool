import json
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import hook_metrics

GIT_OPTIONS = r"(?:\s+(?:-C\s+\S+|-c\s+\S+|--?[\w-]+(?:=\S+)?))*"
PUSH_RE = re.compile(r"\bgit(?:\.exe)?[\"']?" + GIT_OPTIONS + r"\s+[\"']?(?:push|send-pack)\b", re.I)
PUSH_VALUE = r"""["']?!?\s*(?:git(?:\.exe)?\s+(?:-\S+\s+)*)?["']?(?:push|send-pack)\b"""
SHELL_PUSH_VALUE = r"""["']?!.*\bgit(?:\.exe)?\b[^;"']*\b(?:push|send-pack)\b"""
ALIAS_DEFINITION_RE = re.compile(r"\bgit(?:\.exe)?\b[^\n]*?\balias\.[\w-]+(?:\s*=\s*|\s+)(?:" + PUSH_VALUE + "|" + SHELL_PUSH_VALUE + ")", re.I)
GIT_ALIAS_NAME_RES = (
    re.compile(r"""\balias\s+([\w.-]+)=["']?git(?:\.exe)?\b""", re.I),
    re.compile(r"""\b(?:Set-Alias|New-Alias|sal|nal)\s+(?:-Name\s+)?([\w.-]+)\s+(?:-Value\s+)?["']?git(?:\.exe)?\b""", re.I),
)
GIT_VARIABLE_RES = (
    re.compile(r"""(?<![\w$])([A-Za-z_]\w*)=["']?git(?:\.exe)?["']?(?=\s|;|&|\||$)""", re.I),
    re.compile(r"""\$([A-Za-z_]\w*)\s*=\s*["']?git(?:\.exe)?["']?(?=\s|;|&|\||$)""", re.I),
)
CONFIG_PUSH_VALUE_RE = re.compile("^(?:" + PUSH_VALUE + "|" + SHELL_PUSH_VALUE + ")", re.I)
SECTION_RE = re.compile(r"^\[\s*([^\s\]]+)(?:\s+\"[^\"]*\")?\s*\]$")


def alias_use_regex(names, variable):
    word = "|".join(re.escape(n) for n in sorted(names))
    lead = r"""(?:^|[;&|(\s])[&.]?\s*["']?\$\{?(?:%s)\}?["']?""" if variable else r"(?:^|[;&|(\s])(?:%s)(?![\w.-])"
    return re.compile(lead % word + GIT_OPTIONS + r"""\s+["']?(?:push|send-pack)\b""", re.I)


def defined_names(cmd, patterns):
    return {m.group(1) for rx in patterns for m in rx.finditer(cmd)}


def config_files(cwd):
    override = os.environ.get("ST_PUSH_ALIAS_CONFIGS")
    if override is not None:
        return [p for p in override.split(os.pathsep) if p]
    home = os.path.expanduser("~")
    files = [os.path.join(home, ".gitconfig"), os.path.join(home, ".config", "git", "config"),
             os.path.join(os.environ.get("ProgramData", ""), "Git", "config"), os.path.join(os.environ.get("ProgramFiles", ""), "Git", "etc", "gitconfig"),
             os.path.join((os.environ.get("AGENT_PROJECT_DIR") or ""), ".git", "config")]
    here = os.path.abspath(cwd) if isinstance(cwd, str) and cwd else None
    while here:
        files.append(os.path.join(here, ".git", "config"))
        parent = os.path.dirname(here)
        here = parent if parent != here else None
    return files


def push_aliases_in(path):
    names, section = set(), None
    try:
        lines = hook_metrics.read_bytes(path).decode("utf-8", "replace").splitlines()
    except OSError:
        return names
    for line in lines:
        text = line.strip()
        m = SECTION_RE.match(text)
        if m:
            section = m.group(1).lower()
        elif section == "alias":
            key, sep, value = text.partition("=")
            if sep and CONFIG_PUSH_VALUE_RE.match(value.strip()):
                names.add(key.strip())
    return names


def explain(payload):
    if payload.get("tool_name") not in ("Bash", "PowerShell"):
        return None
    cmd = (payload.get("tool_input") or {}).get("command") or ""
    if PUSH_RE.search(cmd):
        return "git push"
    if ALIAS_DEFINITION_RE.search(cmd):
        return "defines a git alias that runs push"
    if not re.search(r"git", cmd, re.I):
        return None
    shell_names = defined_names(cmd, GIT_ALIAS_NAME_RES)
    if shell_names and alias_use_regex(shell_names, False).search(cmd):
        return "push through a shell alias of git"
    variable_names = defined_names(cmd, GIT_VARIABLE_RES)
    if variable_names and alias_use_regex(variable_names, True).search(cmd):
        return "push through a variable holding git"
    configured = set()
    for path in config_files(payload.get("cwd")):
        configured |= push_aliases_in(path)
    if configured and re.search(r"\bgit(?:\.exe)?[\"']?" + GIT_OPTIONS + r"""\s+["']?(?:%s)["']?(?![\w-])""" % "|".join(re.escape(n) for n in sorted(configured)), cmd):
        return "push through a configured git alias"
    return None


PUSH_SUBCOMMANDS = ("push", "send-pack")
OPTIONS_WITH_VALUE = ("-c", "-C", "--git-dir", "--work-tree", "--namespace", "--exec-path")


def subcommand_of(toks, gi):
    i = gi + 1
    while i < len(toks):
        word = toks[i].strip("\"'")
        if word in OPTIONS_WITH_VALUE:
            i += 2
            continue
        if word.startswith("-"):
            i += 1
            continue
        return word.lower()
    return ""


def repo_root_of(path):
    here = path
    while here:
        dot_git = os.path.join(here, ".git")
        if os.path.isdir(dot_git):
            return here
        if os.path.isfile(dot_git):
            try:
                with open(dot_git, encoding="utf-8", errors="replace") as f:
                    pointer = f.read().strip()
            except OSError:
                return None
            m = re.match(r"gitdir:\s*(.+?)[\\/]+\.git[\\/]+worktrees[\\/]+[^\\/]+$", pointer)
            return m.group(1).replace("\\", "/").lower() if m else here
        parent = os.path.dirname(here)
        here = parent if parent != here else None
    return None


def push_allowed_roots(bg):
    import agent_locate
    import agent_paths
    agent_root = bg.long_form(bg.norm(agent_paths.AG)).rstrip("/")
    roots = []
    for entry in agent_locate.push_allowlist(agent_paths.CFG):
        root = bg.long_form(bg.norm(entry)).rstrip("/")
        if root and not bg.in_company(root) and not inside(root, agent_root):
            roots.append(root)
    return agent_root, roots


def inside(path, root):
    return path == root or path.startswith(root + "/")


def target_refusal(bg, target):
    if target is None:
        return "push target could not be resolved"
    root = repo_root_of(target)
    if root is None:
        return "push target %s is not inside a git repository" % target
    root = bg.long_form(bg.norm(root)).rstrip("/")
    if bg.in_company(root):
        return "%s is a protected repo" % root
    agent_root, allowed = push_allowed_roots(bg)
    if inside(root, agent_root):
        return "%s is the agent repo (local only, never pushed)" % root
    if not any(inside(root, a) for a in allowed):
        return "%s is not listed in agent_env.json push_allowlist" % root
    return None


def push_refusal(payload):
    reason = explain(payload)
    if reason is None:
        return None
    if reason != "git push":
        return reason + "; an indirect push cannot be resolved to a repo"
    try:
        import block_protected_git as bg
    except (ImportError, SystemExit) as e:
        return "git push; repo policy unavailable (%s)" % e
    cwd = payload.get("cwd")
    pushes = [targets for seg, toks, gi, targets in bg.git_invocations((payload.get("tool_input") or {}).get("command") or "", cwd if isinstance(cwd, str) and cwd else None)
              if subcommand_of(toks, gi) in PUSH_SUBCOMMANDS]
    if not pushes:
        return "git push whose target could not be resolved"
    for targets in pushes:
        for target in targets:
            refusal = target_refusal(bg, target)
            if refusal:
                return refusal
    return None


def decide(payload):
    return push_refusal(payload) is not None


def rule_reference():
    try:
        import agent_paths
        ref = agent_paths.CFG.get("push_rule_ref", "")
    except (ImportError, SystemExit):
        return ""
    return " (%s)" % ref if ref else ""


def main():
    try:
        payload = json.loads(sys.stdin.buffer.read().decode("utf-8"))
        reason = push_refusal(payload)
    except Exception as e:
        print("BLOCKED by hook block_git_push.py: unreadable hook input (%s)" % e, file=sys.stderr)
        return 2
    if reason:
        print("BLOCKED by hook block_git_push.py [hard enforcement, scope: target repo]: %s. Rule%s: only repos listed "
              "in agent_env.json push_allowlist may be pushed; protected repos and the agent repo never. "
              "Repair: the owner adds the repo root to push_allowlist, or pushes it in person."
              % (reason, rule_reference() or " (push policy)"), file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    try:
        import hook_metrics
        hook_metrics.install("block_git_push")
    except Exception:
        pass
    sys.exit(main())
