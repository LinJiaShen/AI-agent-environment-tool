"""PreToolUse hook: block Bash commands that use a heredoc ("<<") or run python on stdin ("python -")."""
import json
import re
import sys

try:
    import hook_metrics
    hook_metrics.install("block_heredoc")
except Exception:
    pass

STDIN_PY = re.compile(r"(^|[\s;&|(/\\])(python[0-9.]*|py)(\.exe)?(\s+-\w+)*\s+-(?=$|[\s;&|)])")

try:
    data = json.loads(sys.stdin.buffer.read().decode("utf-8"))
except Exception:
    sys.exit(0)
cmd = ((data.get("tool_input") or {}).get("command") or "")
if "<<" in cmd:
    sys.stderr.write(
        "BLOCKED by project hook: heredoc / here-string ('<<') is forbidden in Bash (harness rule). "
        "Write the multi-line file with the Write tool, then run it (e.g. python path/to/script.py).\n")
    sys.exit(2)
if STDIN_PY.search(cmd):
    sys.stderr.write(
        "BLOCKED by project hook: 'python -' reads stdin and hangs until the tool timeout (harness rule). "
        "Write the script with the Write tool, then run python path/to/script.py </dev/null.\n")
    sys.exit(2)
sys.exit(0)
