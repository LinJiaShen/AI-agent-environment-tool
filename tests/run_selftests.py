import os
import subprocess
import sys
import tempfile

sys.dont_write_bytecode = True
ROOT = os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
FIXTURE_ENV = os.environ.get("SELFTEST_ENV_FILE") or os.path.join(ROOT, "tests", "fixture", "agent_env.json")


def discover():
    found = []
    for sub in ("claude/hooks", "tools", "tests"):
        for here, dirs, names in os.walk(os.path.join(ROOT, sub)):
            dirs[:] = [d for d in dirs if d != "__pycache__"]
            found += [os.path.join(here, n) for n in names if n.startswith("test_") and n.endswith(".py")]
    return sorted(found)


def main():
    scratch = tempfile.mkdtemp(prefix="harness_selftest_")
    env = dict(os.environ, AGENT_ENV_FILE=FIXTURE_ENV, PYTHONUTF8="1", PYTHONDONTWRITEBYTECODE="1")
    failed = 0
    for path in discover():
        p = subprocess.run([sys.executable, path], cwd=scratch, env=env, capture_output=True, stdin=subprocess.DEVNULL)
        text = (p.stdout + p.stderr).decode("utf-8", "replace").strip().splitlines()
        bad = p.returncode != 0 or any("FAIL" in ln and "[FAIL]" not in ln and ln.startswith("HOOK SELFTEST") for ln in text)
        failed += bad
        print("[%s] %s  %s" % ("FAIL" if bad else "PASS", os.path.relpath(path, ROOT).replace("\\", "/"), text[-1][:120] if text else ""))
    print("== %s (%d failed)" % ("FAIL" if failed else "PASS", failed))
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
