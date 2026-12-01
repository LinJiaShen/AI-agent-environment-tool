import datetime
import glob
import json
import os
import subprocess
import sys

sys.dont_write_bytecode = True
HERE = os.path.dirname(os.path.abspath(__file__))
EDIT_TOOLS = ("Edit", "Write", "MultiEdit", "NotebookEdit")
SHELL_TOOLS = ("Bash", "PowerShell")
GIT_TIMEOUT = 60
COMMIT_SLACK = 1.0

WARN_REASON = "uncommitted change by someone else, this session never touched it"
NO_TRANSCRIPT = "this session's transcript is unreadable, so authorship cannot be judged"
NO_ATTRIBUTION = "cannot tell which files caused it"
NO_GIT = "git status is unavailable"
NO_CAUSE = "no uncommitted change explains it (the lag is committed)"
TOUCHED = "this session edited %s"


def norm(path):
    absolute = os.path.abspath(path)
    if os.name == "nt" and "~" in absolute:
        absolute = os.path.realpath(absolute)
    return os.path.normcase(absolute).replace("\\", "/")


def read_payload(stream=None):
    stream = stream or sys.stdin
    try:
        if stream is None or stream.isatty():
            return {}
        data = json.loads(stream.read())
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def transcript_files(payload):
    tp = payload.get("transcript_path")
    if not isinstance(tp, str) or not tp or not os.path.isfile(tp):
        return None
    files = [tp]
    sub = os.path.join(os.path.splitext(tp)[0], "subagents")
    if os.path.isdir(sub):
        files += sorted(glob.glob(os.path.join(sub, "*.jsonl")))
    return files


def tool_uses(path):
    out = []
    with open(path, "rb") as fh:
        for raw in fh:
            if not raw.strip():
                continue
            entry = json.loads(raw.decode("utf-8", "replace"))
            message = entry.get("message") if isinstance(entry, dict) else None
            content = message.get("content") if isinstance(message, dict) else None
            if not isinstance(content, list):
                continue
            for block in content:
                if isinstance(block, dict) and block.get("type") == "tool_use":
                    out.append((block.get("name") or "", block.get("input") or {}, entry.get("cwd"), entry_epoch(entry)))
    return out


def entry_epoch(entry):
    try:
        return datetime.datetime.fromisoformat(str(entry["timestamp"]).replace("Z", "+00:00")).timestamp()
    except Exception:
        return float("inf")


def shell_targets(command, cwd, root, ga, bg):
    start = ga.shell_abs(cwd, None) if cwd else None
    writes, deletes, _ = ga.command_effects(command, start or ga.norm(root), bg)
    found = []
    for token, at in writes + deletes:
        resolved = ga.shell_abs(token, at or ga.norm(root))
        if resolved is not None:
            found += ga.expand(resolved)
    return found


def touched_paths(payload, root):
    files = transcript_files(payload)
    if files is None:
        return None
    try:
        sys.path.insert(0, HERE)
        import guard_archive as ga
        import block_protected_git as bg
        touched = {}
        for path in files:
            for name, ti, cwd, epoch in tool_uses(path):
                targets = []
                if name in EDIT_TOOLS:
                    fp = ti.get("file_path") or ti.get("notebook_path") or ""
                    if fp:
                        targets = [norm(fp if os.path.isabs(fp) else os.path.join(root, fp))]
                elif name in SHELL_TOOLS:
                    command = ti.get("command") or ""
                    if command:
                        targets = [norm(p) for p in shell_targets(command, cwd, root, ga, bg)]
                for t in targets:
                    touched[t] = max(touched.get(t, 0.0), epoch)
        return touched
    except BaseException:
        return None


def git_out(root, *args):
    p = subprocess.run(["git", "-C", root] + list(args), capture_output=True, stdin=subprocess.DEVNULL, timeout=GIT_TIMEOUT)
    if p.returncode != 0:
        raise RuntimeError(p.stderr.decode("utf-8", "replace"))
    return p.stdout


def dirty_paths(root):
    try:
        top = git_out(root, "rev-parse", "--show-toplevel").decode("utf-8", "replace").strip()
        parts = git_out(root, "status", "--porcelain=v1", "-z", "--untracked-files=all").decode("utf-8", "replace").split("\0")
    except Exception:
        return None
    dirty, i = set(), 0
    while i < len(parts):
        entry = parts[i]
        i += 1
        if len(entry) < 4:
            continue
        dirty.add(norm(os.path.join(top, entry[3:])))
        if entry[0] in "RC" and i < len(parts):
            dirty.add(norm(os.path.join(top, parts[i])))
            i += 1
    return dirty


def last_touch(path, touched):
    times = [t for base, t in touched.items() if path == base or path.startswith(base + "/")]
    return max(times) if times else None


def last_commit_epoch(root, path):
    try:
        out = git_out(root, "log", "-1", "--format=%ct", "--", path).decode("utf-8", "replace").strip()
        return float(out) if out else None
    except Exception:
        return None


def touched_by(shown, touched, root):
    for p in sorted(shown):
        t = last_touch(p, touched)
        if t is None:
            continue
        committed = last_commit_epoch(root, shown[p])
        if committed is None or committed + COMMIT_SLACK < t:
            return p
    return None


def judge(finding, attribution, touched, dirty_cache, root):
    if touched is None:
        return "block", NO_TRANSCRIPT
    spec = attribution.get(finding)
    if not spec or not spec[0]:
        return "block", NO_ATTRIBUTION
    shown = {norm(p): p for p in spec[0]}
    paths = set(shown)
    mode = spec[1]
    mine = touched_by(shown, touched, root)
    if mine:
        return "block", TOUCHED % os.path.relpath(shown[mine], root).replace("\\", "/")
    if "dirty" not in dirty_cache:
        dirty_cache["dirty"] = dirty_paths(root)
    dirty = dirty_cache["dirty"]
    if dirty is None:
        return "block", NO_GIT
    hit = paths & dirty if mode == "any" else (paths if paths <= dirty else set())
    if not hit:
        return "block", NO_CAUSE
    return "warn", WARN_REASON


def classify(found, attribution, root, payload):
    try:
        touched = touched_paths(payload, root)
        cache = {}
        return [(f,) + judge(f, attribution, touched, cache, root) for f in found]
    except BaseException as e:
        return [(f, "block", "attribution failed (%s: %s)" % (type(e).__name__, e)) for f in found]


def tag(verdict, reason):
    return " [%s: %s]" % (verdict, reason)


def split(results):
    return [r for r in results if r[1] == "block"], [r for r in results if r[1] == "warn"]
