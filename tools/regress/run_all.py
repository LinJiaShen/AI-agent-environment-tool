import json
import os
import subprocess
import sys
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor

sys.dont_write_bytecode = True
PLUGIN_ROOT = os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", ".."))
sys.path.insert(0, os.path.join(PLUGIN_ROOT, "tools"))
import agent_paths as AP
ROOT = AP.AG
OUT_ROOT = os.path.join(AP.STATE_DIR, "regress_runs")
TEST_TIMEOUT_SECONDS = 300
WORKERS = 4


def discover_tests():
    found = []
    for sub in ("claude/hooks", "tools", "tests"):
        for here, dirs, names in os.walk(os.path.join(ROOT, sub)):
            dirs[:] = [d for d in dirs if d not in ("__pycache__", "regress")]
            found += [os.path.relpath(os.path.join(here, n), ROOT).replace("\\", "/") for n in names if n.startswith("test_") and n.endswith(".py")]
    return sorted(found)


def run(cmd, cwd, timeout):
    env = dict(os.environ, PYTHONUTF8="1", PYTHONDONTWRITEBYTECODE="1")
    try:
        p = subprocess.run(cmd, cwd=cwd, env=env, capture_output=True, timeout=timeout, stdin=subprocess.DEVNULL)
    except subprocess.TimeoutExpired:
        return 124, "timeout after %d s" % timeout
    text = (p.stderr or p.stdout).decode("utf-8", "replace").strip()
    return p.returncode, (text.splitlines() or [""])[-1][:200]


def run_test(rel, scratch):
    rc, tail = run([sys.executable, os.path.join(ROOT, rel)], scratch, TEST_TIMEOUT_SECONDS)
    return {"name": "unit:" + rel, "status": "PASS" if rc == 0 else "FAIL", "detail": "" if rc == 0 else tail}


def run_check(name, script):
    rc, tail = run([sys.executable, os.path.join(PLUGIN_ROOT, "claude", "hooks", script), "--check"], ROOT, 600)
    return {"name": name, "status": "PASS" if rc == 0 else "FAIL", "detail": "" if rc == 0 else tail}


def main():
    started = time.time()
    scratch = tempfile.mkdtemp(prefix="regress_")
    with ThreadPoolExecutor(max_workers=WORKERS) as pool:
        results = list(pool.map(lambda rel: run_test(rel, scratch), discover_tests()))
    results.append(run_check("docs_fresh", "docs_freshness.py"))
    results.append(run_check("bank_check", "bank_check.py"))
    n_fail = sum(1 for r in results if r["status"] == "FAIL")
    out_dir = os.path.join(OUT_ROOT, time.strftime("%Y%m%d_%H%M%S"))
    os.makedirs(out_dir, exist_ok=True)
    summary = {"mode": "quick", "overall": "FAIL" if n_fail else "PASS", "n_fail": n_fail, "n_pass": len(results) - n_fail, "secs": round(time.time() - started, 1), "results": results}
    with open(os.path.join(out_dir, "summary.json"), "w", encoding="utf-8") as f:
        json.dump(summary, f, indent=1, ensure_ascii=False)
    for r in results:
        print("[%s] %s %s" % (r["status"], r["name"], r["detail"]))
    print("== quick: %s  pass=%d fail=%d  %.1fs" % (summary["overall"], summary["n_pass"], n_fail, summary["secs"]))
    return 1 if n_fail else 0


if __name__ == "__main__":
    sys.exit(main())
