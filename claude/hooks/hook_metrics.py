import atexit
import hashlib
import io
import json
import os
import sys
import time

sys.dont_write_bytecode = True
HERE = os.path.dirname(os.path.abspath(__file__))
LOCK_WAIT_SECONDS = 10.0
CLI_FLAGS =("--check", "--print", "--list-traps", "--fix")
DECISION_OVERRIDE = None


def metrics_path():
    return os.environ.get("HOOK_METRICS_FILE") or os.path.join(os.environ.get("AGENT_STATE_DIR") or HERE, "metrics.jsonl")


def decision_of(code):
    if code is None or code == 0:
        return "allow"
    if code == 2:
        return "block"
    return "error"


INPUTS = {}
PRESENT = "present"
ABSENT = "absent"


REASON_MAX_CHARS = 200


def format_line(hook, tool, decision, tool_use_id="", inputs=None, extra=None):
    row = {"ts": time.strftime("%Y-%m-%dT%H:%M:%S"), "hook": hook, "tool": tool, "decision": decision,
           "tool_use_id": tool_use_id or "", "inputs": inputs or {}}
    row.update(extra or {})
    return json.dumps(row, ensure_ascii=False)


def run_source(payload):
    return "live" if isinstance(payload, dict) and payload.get("session_id") else "test"


class StderrTee:
    def __init__(self, stream):
        self.stream = stream
        self.captured = []

    def write(self, text):
        if sum(len(t) for t in self.captured) < 4 * REASON_MAX_CHARS:
            self.captured.append(str(text))
        return self.stream.write(text)

    def first_line(self):
        for line in "".join(self.captured).splitlines():
            if line.strip():
                return line.strip()[:REASON_MAX_CHARS]
        return ""

    def __getattr__(self, name):
        return getattr(self.stream, name)


def input_key(path):
    try:
        absolute = os.path.abspath(str(path))
        project = os.environ.get("AGENT_PROJECT_DIR") or os.environ.get("CLAUDE_PROJECT_DIR")
        if project:
            root = os.path.abspath(project)
            if os.path.normcase(absolute).startswith(os.path.normcase(root) + os.sep):
                return os.path.relpath(absolute, root).replace("\\", "/")
        return absolute.replace("\\", "/")
    except Exception:
        return str(path)


def note_input(path, value):
    try:
        INPUTS[input_key(path)] = value
    except Exception:
        pass


def sha_of(data):
    return "sha256:" + hashlib.sha256(data).hexdigest()


MAX_STORE_BYTES = 256 * 1024
TOO_LARGE = ":toolarge"
NAMES_TAG = ":names"
STORE_ERROR_KEY = "!store_error"


def store_dir():
    explicit = os.environ.get("HOOK_INPUT_STORE")
    if explicit:
        return explicit
    state = os.environ.get("AGENT_STATE_DIR")
    return os.path.join(state, "inputs") if state else os.path.join(os.path.dirname(metrics_path()), "inputs")


def store_bytes(data):
    value = sha_of(data)
    if len(data) > MAX_STORE_BYTES:
        return value + TOO_LARGE
    try:
        digest = value[len("sha256:"):]
        folder = os.path.join(store_dir(), digest[:2])
        target = os.path.join(folder, digest)
        if not os.path.isfile(target):
            os.makedirs(folder, exist_ok=True)
            tmp = "%s.%d.tmp" % (target, os.getpid())
            with open(tmp, "wb") as f:
                f.write(data)
            os.replace(tmp, target)
    except Exception as e:
        INPUTS[STORE_ERROR_KEY] = "%s: %s" % (type(e).__name__, str(e)[:120])
    return value


def note_bytes(path, data):
    note_input(path, store_bytes(data))


def note_names(path, names):
    note_input(path, store_bytes("\n".join(sorted(names)).encode("utf-8", "replace")) + NAMES_TAG)


def note_manifest(path, files):
    lines = ["%s\t%s" % (name, store_bytes(files[name])[len("sha256:"):].split(":")[0]) for name in sorted(files)]
    note_input(path, store_bytes("\n".join(lines).encode("utf-8")))


def note_stat(path):
    try:
        st = os.stat(path)
        note_input(path, "stat:%d:%d" % (st.st_size, st.st_mtime_ns))
    except Exception:
        note_input(path, ABSENT)


def exists(path):
    found = os.path.exists(path)
    note_input(path, PRESENT if found else ABSENT)
    return found


def isfile(path):
    found = os.path.isfile(path)
    note_input(path, PRESENT if found else ABSENT)
    return found


def isdir(path):
    found = os.path.isdir(path)
    note_input(path, PRESENT if found else ABSENT)
    return found


def listdir(path):
    names = os.listdir(path)
    note_names(path, names)
    return names


def read_bytes(path):
    try:
        with open(path, "rb") as f:
            data = f.read()
    except OSError:
        note_input(path, ABSENT)
        raise
    note_bytes(path, data)
    return data


def note_file_sha(path):
    try:
        with open(path, "rb") as f:
            note_bytes(path, f.read())
    except Exception:
        note_input(path, ABSENT)


def note_env_file():
    try:
        sys.path.insert(0, os.path.join(HERE, "..", "..", "tools"))
        import agent_locate
        path = agent_locate.locate_env_file()
        if path:
            note_file_sha(path)
    except Exception:
        pass


LOCK_OFFSET = 1 << 40


def acquire_lock(fd):
    deadline = time.time() + LOCK_WAIT_SECONDS
    while True:
        try:
            if os.name == "nt":
                import msvcrt
                os.lseek(fd, LOCK_OFFSET, 0)
                msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            return True
        except OSError:
            if time.time() >= deadline:
                return False
            time.sleep(0.003)


def release_lock(fd):
    try:
        if os.name == "nt":
            import msvcrt
            os.lseek(fd, LOCK_OFFSET, 0)
            msvcrt.locking(fd, msvcrt.LK_UNLCK, 1)
        else:
            import fcntl
            fcntl.flock(fd, fcntl.LOCK_UN)
    except OSError:
        pass


def warn_unwritable(error):
    try:
        sys.stderr.write("hook_metrics: cannot write %s (%s: %s); this hook call is not counted\n" % (metrics_path(), type(error).__name__, error))
    except Exception:
        pass


def record(hook, tool, decision, tool_use_id="", inputs=None, extra=None):
    line = (format_line(hook, tool, decision, tool_use_id, inputs, extra) + "\n").encode("utf-8")
    fd = None
    locked = False
    try:
        fd = os.open(metrics_path(), os.O_WRONLY | os.O_CREAT | os.O_APPEND | getattr(os, "O_BINARY", 0))
        locked = acquire_lock(fd)
        os.lseek(fd, 0, 2)
        os.write(fd, line)
    except Exception as e:
        warn_unwritable(e)
    finally:
        if fd is not None:
            if locked:
                release_lock(fd)
            try:
                os.close(fd)
            except OSError:
                pass


def install(hook):
    try:
        if any(a in CLI_FLAGS for a in sys.argv[1:]) or sys.stdin.isatty():
            return
        raw = sys.stdin.buffer.read()
        sys.stdin = io.TextIOWrapper(io.BytesIO(raw), encoding="utf-8")
        tool = ""
        tool_use_id = ""
        extra = {"source": "test"}
        try:
            data = json.loads(raw.decode("utf-8"))
            if isinstance(data, dict):
                tool = str(data.get("tool_name") or data.get("hook_event_name") or "")
                tool_use_id = str(data.get("tool_use_id") or "")
                extra = {"source": run_source(data), "session_id": str(data.get("session_id") or "")}
        except Exception:
            pass
        note_env_file()
        state = {"done": False}
        real_exit = sys.exit
        tee = StderrTee(sys.stderr)
        sys.stderr = tee

        def finish(decision):
            if not state["done"]:
                state["done"] = True
                final = DECISION_OVERRIDE or decision
                row_extra = dict(extra)
                if final != "allow":
                    row_extra["reason"] = tee.first_line()
                record(hook, tool, final, tool_use_id, dict(INPUTS), row_extra)

        def logged_exit(code=None):
            finish(decision_of(code))
            real_exit(code)

        previous_hook = sys.excepthook

        def logged_excepthook(*exc):
            finish("error")
            previous_hook(*exc)

        logged_excepthook.records_metrics = True
        sys.exit = logged_exit
        sys.excepthook = logged_excepthook
        atexit.register(lambda: finish("allow"))
    except Exception as e:
        try:
            sys.stderr.write("hook_metrics: install failed (%s: %s); this hook call is not counted\n" % (type(e).__name__, e))
        except Exception:
            pass
