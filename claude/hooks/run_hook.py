import io
import json
import os
import re
import runpy
import sys
import traceback

sys.dont_write_bytecode = True
HERE = os.path.dirname(os.path.abspath(__file__))
PLUGIN_ROOT = os.path.abspath(os.path.join(HERE, "..", ".."))
sys.path.insert(0, os.path.join(HERE, "..", "..", "tools"))
import agent_locate

HOOKS_JSON = os.path.join(PLUGIN_ROOT, "hooks", "hooks.json")
HOOK_CALL = re.compile(r"run_hook\.py\"?\s+(\S+\.py)")
FILE_TOOLS = ("Edit", "Write", "MultiEdit", "NotebookEdit")
READ_ONLY_TOOLS = ("Read", "Grep", "Glob", "LS", "NotebookRead")
SHELL_TOOLS = ("Bash", "PowerShell")
ADOPT_CALL = re.compile(r"harness\.py[\"']?\s+adopt\b")
ENV_FILE_NAME = agent_locate.ENV_FILE_NAME


def force_utf8_streams():
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")


def blocking_hooks():
    try:
        with open(HOOKS_JSON, encoding="utf-8") as f:
            plan = json.load(f)["hooks"]
        return {m.group(1) for group in plan.get("PreToolUse", []) for h in group.get("hooks", []) for m in [HOOK_CALL.search(h.get("command", ""))] if m}
    except (OSError, ValueError, KeyError, AttributeError):
        return None


def is_blocking(name):
    names = blocking_hooks()
    return True if names is None else name in names


def peek_payload():
    payload = {}
    try:
        if sys.stdin is None or sys.stdin.isatty():
            return payload
        raw = sys.stdin.buffer.read()
        sys.stdin = io.TextIOWrapper(io.BytesIO(raw), encoding="utf-8")
        data = json.loads(raw.decode("utf-8"))
        if isinstance(data, dict):
            payload = data
    except Exception:
        pass
    return payload


def touched_path(payload):
    ti = payload.get("tool_input")
    if not isinstance(ti, dict):
        return ""
    value = ti.get("file_path") or ti.get("notebook_path") or ""
    return os.path.normcase(os.path.realpath(value)) if isinstance(value, str) and value else ""


def inside(path, root):
    root = os.path.normcase(os.path.realpath(root))
    return bool(path) and path.startswith(root + os.sep)


def repair_roots(script_dir=None):
    roots = [PLUGIN_ROOT]
    project = os.environ.get(agent_locate.PROJECT_ENV)
    if project:
        roots.append(os.path.join(project, "claude", "hooks"))
    if script_dir:
        roots.append(script_dir)
    return roots


def is_repair_edit(payload, script_dir=None):
    if payload.get("tool_name") not in FILE_TOOLS:
        return False
    path = touched_path(payload)
    return any(inside(path, root) for root in repair_roots(script_dir))


def is_adopt_call(payload):
    tool = payload.get("tool_name")
    ti = payload.get("tool_input") if isinstance(payload.get("tool_input"), dict) else {}
    if tool in SHELL_TOOLS:
        command = ti.get("command")
        return isinstance(command, str) and bool(ADOPT_CALL.search(command))
    if tool in FILE_TOOLS:
        return os.path.basename(touched_path(payload)) == ENV_FILE_NAME
    return False


def record_error(name, payload):
    try:
        import hook_metrics
        hook_metrics.record(name, str(payload.get("tool_name") or payload.get("hook_event_name") or ""), "error", str(payload.get("tool_use_id") or ""))
    except Exception:
        pass


def crash_verdict(name, payload, script=None, blocking=None):
    exc = sys.exc_info()
    kind = "%s: %s" % (exc[0].__name__, exc[1])
    if getattr(sys.excepthook, "records_metrics", False):
        sys.excepthook(*exc)
    else:
        traceback.print_exception(*exc)
        record_error(name, payload)
    if not (is_blocking(name) if blocking is None else blocking):
        return 1
    script_dir = os.path.dirname(script) if script else None
    if payload.get("tool_name") in READ_ONLY_TOOLS:
        sys.stderr.write("run_hook: WARNING hook %s crashed (%s); allowing this %s because it neither writes nor runs commands, and Edit needs a prior Read to reach the repair path\n" % (name, kind, payload.get("tool_name")))
        return 0
    if is_repair_edit(payload, script_dir):
        sys.stderr.write("run_hook: hook %s crashed (%s); allowing this %s because it edits the hook or plugin files (repair path)\n" % (name, kind, payload.get("tool_name")))
        return 0
    sys.stderr.write("BLOCKED by run_hook: hook %s crashed or could not be imported (%s). A blocking hook that fails must block, so this tool call is refused. "
                     "Fix: repair %s (Edit/Write on files under %s or the project claude/hooks folder are still allowed while a hook is broken), "
                     "then re-run the tool call.\n" % (name, kind, script or os.path.join(HERE, name), PLUGIN_ROOT))
    return 2


def missing_env_verdict(name, payload, message):
    sys.stderr.write("BLOCKED by run_hook: %s\n" % message if is_blocking(name) else "run_hook: %s\n" % message)
    if not is_blocking(name):
        return 1
    if is_adopt_call(payload):
        sys.stderr.write("run_hook: allowing this call because it runs harness.py adopt or writes %s\n" % ENV_FILE_NAME)
        return 0
    return 2


def main(argv):
    force_utf8_streams()
    if len(argv) != 2 or not argv[1].endswith(".py") or os.sep in argv[1] or "/" in argv[1]:
        sys.stderr.write("run_hook: usage: run_hook.py <hook file name in claude/hooks>\n")
        return 2
    name = argv[1]
    script = os.path.join(HERE, name)
    if not os.path.isfile(script):
        sys.stderr.write("run_hook: %s does not exist\n" % script)
        return 2
    payload = peek_payload()
    if agent_locate.locate_env_file() is None:
        message = agent_locate.missing_env_message()
        return missing_env_verdict(name, payload, message) if message else 0
    agent_locate.boot()
    return run_script(name, script, payload)


def run_script(name, script, payload, blocking=None):
    sys.argv = [script]
    sys.path.insert(0, HERE)
    sys.path.insert(0, os.path.dirname(script))
    try:
        runpy.run_path(script, run_name="__main__")
    except SystemExit as e:
        code = e.code
        if code is None:
            return 0
        if isinstance(code, int):
            return code
        sys.stderr.write("%s\n" % code)
        return 1
    except BaseException:
        return crash_verdict(name, payload, script if blocking is not None else None, blocking)
    return 0


def main_project(script):
    force_utf8_streams()
    script = os.path.abspath(script)
    name = os.path.basename(script)
    payload = peek_payload()
    if not script.endswith(".py") or not os.path.isfile(script):
        sys.stderr.write("BLOCKED by run_hook: project hook %s does not exist\n" % script)
        return 2
    return run_script(name, script, payload, blocking=True)


if __name__ == "__main__":
    sys.exit(main(sys.argv))
