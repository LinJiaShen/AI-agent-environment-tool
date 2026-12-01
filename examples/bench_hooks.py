import json
import os
import platform
import shutil
import statistics
import subprocess
import sys
import tempfile
import time

ROOT = os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
LAUNCHER = os.path.join(ROOT, "claude", "hooks", "run_hook.py")
REPS = int(os.environ.get("BENCH_REPS", "30"))


def percentile(values, q):
    ordered = sorted(values)
    return ordered[min(len(ordered) - 1, int(round(q * (len(ordered) - 1))))]


def time_hook(name, payload, env, cwd):
    data = json.dumps(payload)
    times, codes = [], set()
    for _ in range(REPS):
        t0 = time.perf_counter()
        r = subprocess.run([sys.executable, LAUNCHER, name], input=data, capture_output=True, text=True, env=env, cwd=cwd)
        times.append((time.perf_counter() - t0) * 1000.0)
        codes.add(r.returncode)
    return times, codes


def report(label, times, extra=""):
    print("| %s | %d | %.1f | %.1f | %.1f |%s" % (label, len(times), statistics.median(times), percentile(times, 0.9), max(times), extra))


base = tempfile.mkdtemp(prefix="harness_bench_")
try:
    project = os.path.join(base, "demo-project")
    shutil.copytree(os.path.join(ROOT, "examples", "demo-project"), project)
    subprocess.run(["git", "init", "-q", project], check=True)
    env = dict(os.environ, CLAUDE_PROJECT_DIR=project, PYTHONUTF8="1", PYTHONDONTWRITEBYTECODE="1")
    env.pop("AGENT_ENV_FILE", None)
    print("Environment: %s, Python %s, %d repetitions per row, wall time per hook process in ms" %
          (platform.platform(terse=True), platform.python_version(), REPS))
    print()
    print("| hook (through run_hook.py) | n | median | p90 | max | exit codes")
    print("|---|---|---|---|---|---|")
    bash = lambda cmd: {"tool_name": "Bash", "tool_input": {"command": cmd}, "cwd": project, "hook_event_name": "PreToolUse"}
    stop = {"hook_event_name": "Stop", "cwd": project, "transcript_path": ""}
    rows = [("block_git_push.py, git push to an unlisted repo", "block_git_push.py", bash("git push")),
            ("block_protected_git.py, git status", "block_protected_git.py", bash("git status")),
            ("pat_router.py, harmless Bash call", "pat_router.py", bash("echo hello")),
            ("docs_freshness.py, end of turn", "docs_freshness.py", stop),
            ("bank_check.py, end of turn", "bank_check.py", stop)]
    for label, name, payload in rows:
        times, codes = time_hook(name, payload, env, project)
        report(label, times, " %s |" % ",".join(str(c) for c in sorted(codes)))

    sys.path.insert(0, os.path.join(ROOT, "tools"))
    sys.path.insert(0, os.path.join(ROOT, "claude", "hooks"))
    os.environ.update(CLAUDE_PROJECT_DIR=project)
    import block_git_push
    payload = bash("git -C %s push origin main" % project)
    inner = []
    for _ in range(5):
        t0 = time.perf_counter()
        for _ in range(200):
            block_git_push.push_refusal(payload)
        inner.append((time.perf_counter() - t0) * 1000.0 / 200)
    print()
    print("In-process repository classification (push_refusal on one command): median %.3f ms over 5 x 200 calls" % statistics.median(inner))
finally:
    shutil.rmtree(base, True)
