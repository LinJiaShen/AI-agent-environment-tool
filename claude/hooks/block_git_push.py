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


def decide(payload):
    return explain(payload) is not None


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
        reason = explain(payload)
    except Exception as e:
        print("BLOCKED by hook block_git_push.py: unreadable hook input (%s)" % e, file=sys.stderr)
        return 2
    if reason:
        print("BLOCKED by hook block_git_push.py (%s): git push is forbidden for agents; the repo owner pushes "
              "after code review%s" % (reason, rule_reference()), file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    try:
        import hook_metrics
        hook_metrics.install("block_git_push")
    except Exception:
        pass
    sys.exit(main())
