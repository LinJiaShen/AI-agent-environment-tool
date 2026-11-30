import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile

sys.dont_write_bytecode = True
HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.abspath(os.path.join(HERE, ".."))
HARNESS = os.path.join(ROOT, "tools", "harness.py")
HOOKS_JSON = os.path.join(ROOT, "hooks", "hooks.json")
CHILD_ENV_DROP = ("AGENT_ENV_FILE", "CLAUDE_PROJECT_DIR", "AGENT_PROJECT_DIR", "AGENT_STATE_DIR", "BANK_MEM_DIR")
FAILURES = []


def check(name, ok, detail=""):
    print("[%s] %s%s" % ("PASS" if ok else "FAIL", name, (" :: " + detail) if detail and not ok else ""))
    if not ok:
        FAILURES.append(name)


def clean_env(**extra):
    env = {k: v for k, v in os.environ.items() if k not in CHILD_ENV_DROP}
    env.update(PYTHONUTF8="1", PYTHONDONTWRITEBYTECODE="1")
    env.update(extra)
    return env


def hook_entries(event, tool=None):
    with open(HOOKS_JSON, encoding="utf-8") as f:
        plan = json.load(f)["hooks"]
    out = []
    for group in plan[event]:
        matcher = group.get("matcher")
        if tool is not None and matcher not in (None, "", "*") and not re.fullmatch(matcher, tool):
            continue
        for h in group["hooks"]:
            out.append(h["command"].replace("${CLAUDE_PLUGIN_ROOT}", ROOT.replace("\\", "/")))
    return out


def run_hooks(event, payload, project_dir, cwd=None, tool=None):
    results = []
    env = clean_env(CLAUDE_PLUGIN_ROOT=ROOT)
    if project_dir:
        env["CLAUDE_PROJECT_DIR"] = project_dir
    body = json.dumps(dict(payload, hook_event_name=event, cwd=cwd or project_dir or os.getcwd()))
    for command in hook_entries(event, tool):
        p = subprocess.run(command, shell=True, input=body.encode("utf-8"), capture_output=True, cwd=cwd or project_dir or os.getcwd(), env=env)
        results.append((command.split("run_hook.py")[1].strip().strip('"').strip(), p.returncode, p.stderr.decode("utf-8", "replace").strip()[-300:]))
    return results


def bash(cmd):
    return {"tool_name": "Bash", "tool_input": {"command": cmd}}


def worst(results):
    return max(rc for _, rc, _ in results)


def harness(args, cwd, **env):
    return subprocess.run([sys.executable, HARNESS] + args, cwd=cwd, capture_output=True, text=True, env=clean_env(**env), stdin=subprocess.DEVNULL)


def tree_hashes(root):
    out = {}
    for here, dirs, names in os.walk(root):
        dirs[:] = [d for d in dirs if d not in (".git", ".agent_state")]
        for n in names:
            p = os.path.join(here, n)
            with open(p, "rb") as f:
                out[os.path.relpath(p, root).replace("\\", "/")] = hashlib.sha256(f.read()).hexdigest()
    return out


def read(path):
    with open(path, "rb") as f:
        return f.read()


def hook_behaviour(label, project, protected):
    blocked = run_hooks("PreToolUse", bash("git -C %s status" % protected.replace("\\", "/")), project, tool="Bash")
    check("%s: git against protected repo blocked rc=2 by block_protected_git" % label, worst(blocked) == 2 and any(n == "block_protected_git.py" and rc == 2 for n, rc, _ in blocked), str(blocked))
    wrote = run_hooks("PreToolUse", {"tool_name": "Write", "tool_input": {"file_path": os.path.join(protected, "a.txt").replace("\\", "/"), "content": "x"}}, project, tool="Write")
    check("%s: Write into protected repo blocked rc=2 by block_protected_write" % label, any(n == "block_protected_write.py" and rc == 2 for n, rc, _ in wrote), str(wrote))
    harmless = run_hooks("PreToolUse", bash("echo hello"), project, tool="Bash")
    check("%s: harmless Bash rc=0 in every hook" % label, worst(harmless) == 0, str(harmless))
    own = run_hooks("PreToolUse", bash("git -C %s status" % project.replace("\\", "/")), project, tool="Bash")
    check("%s: git in the project itself passes" % label, worst(own) == 0, str(own))
    stop = run_hooks("Stop", {"stop_hook_active": False}, project)
    check("%s: Stop hooks (docs_freshness, bank_check) rc=0" % label, worst(stop) == 0, str(stop))
    start = run_hooks("SessionStart", {"source": "startup"}, project)
    check("%s: SessionStart hook rc=0" % label, worst(start) == 0, str(start))


def scenario_new(tmp):
    print("== b. new empty project")
    project = os.path.join(tmp, "new_proj")
    protected = os.path.join(tmp, "fake_protected")
    os.makedirs(project)
    os.makedirs(protected)
    dry = harness(["adopt", project, "--protected", protected], cwd=tmp)
    check("new: dry-run rc=0 and writes nothing", dry.returncode == 0 and os.listdir(project) == [], dry.stderr)
    print(dry.stdout)
    r = harness(["adopt", project, "--apply", "--protected", protected], cwd=tmp)
    check("new: apply rc=0", r.returncode == 0, r.stderr + r.stdout[-300:])
    bank = harness(["bank-check"], cwd=project)
    docs = harness(["docs-check"], cwd=project)
    check("new: bank_check --check clean (%s)" % bank.stdout.strip(), bank.returncode == 0, bank.stderr + bank.stdout)
    check("new: docs_freshness --check clean (%s)" % docs.stdout.strip(), docs.returncode == 0, docs.stderr + docs.stdout)
    sub = os.path.join(project, "docs")
    sub_docs = harness(["docs-check"], cwd=sub)
    check("new: project found by walking up from a subdirectory", sub_docs.returncode == 0, sub_docs.stderr)
    hook_behaviour("new", project, protected)
    before = tree_hashes(project)
    again = harness(["adopt", project, "--apply", "--protected", protected], cwd=tmp)
    check("new: second adopt changes nothing", again.returncode == 0 and tree_hashes(project) == before, again.stdout[-300:])
    return project


def scenario_opt_in(tmp, project):
    print("== b2. opt-in keys, empty bank, UTF-8 messages")
    commented = {"tool_name": "Write", "tool_input": {"file_path": os.path.join(project, "c.py"), "content": "# a\n# b\n# c\nx = 1\n"}}
    routed = [r for r in run_hooks("PreToolUse", bash("echo hi"), project, tool="Bash") if r[0] == "pat_router.py"]
    check("empty bank: pat_router rc=0", routed and routed[0][1] == 0, str(routed))
    off = [r for r in run_hooks("PreToolUse", commented, project, tool="Write") if r[0] == "comment_budget.py"]
    check("comment_budget off without the key: rc=0", off and off[0][1] == 0, str(off))
    env_path = os.path.join(project, "agent_env.json")
    original = read(env_path)
    config = json.loads(original.decode("utf-8"))
    config["comment_budget"] = True
    with open(env_path, "w", encoding="utf-8") as f:
        json.dump(config, f)
    env = clean_env(CLAUDE_PLUGIN_ROOT=ROOT, CLAUDE_PROJECT_DIR=project, PYTHONUTF8="0", PYTHONIOENCODING="cp950")
    p = subprocess.run([sys.executable, os.path.join(ROOT, "claude", "hooks", "run_hook.py"), "comment_budget.py"],
                       input=json.dumps(commented).encode("utf-8"), capture_output=True, cwd=project, env=env)
    try:
        message = p.stderr.decode("utf-8")
    except UnicodeDecodeError as e:
        message = "not UTF-8: %s" % e
    check("comment_budget on with the key: rc=2, message is UTF-8 under a cp950 locale", p.returncode == 2 and "naming" in message, message[:200])
    with open(env_path, "wb") as f:
        f.write(original)
    memory = os.path.join(tmp, "private_memory")
    os.makedirs(memory)
    with open(os.path.join(memory, "secret.md"), "w", encoding="utf-8") as f:
        f.write("---\nname: secret\ndescription: private\nmetadata:\n  type: user\n---\nprivate\n")
    bank = harness(["bank-check"], cwd=project, BANK_MEM_DIR=memory)
    check("memory_snapshot off: bank_check clean with a non-empty memory dir", bank.returncode == 0, bank.stderr + bank.stdout)
    sync = harness(["sync-memory"], cwd=project, BANK_MEM_DIR=memory)
    snapshot = os.path.join(project, "docs", "bank", "memory")
    copied = os.path.isdir(snapshot) and any(n.endswith(".md") and n != "README.md" for n in os.listdir(snapshot))
    check("memory_snapshot off: sync-memory refuses rc=2 and copies nothing", sync.returncode == 2 and not copied, sync.stderr + sync.stdout)
    report_from_spec_skeleton(project)


def report_from_spec_skeleton(project):
    spec = read(os.path.join(project, "docs", "agentenv", "REPORT_SPEC.md")).decode("utf-8")
    skeleton = spec.split("```\n", 2)[1]
    day = json.loads(read(os.path.join(project, "agent_env.json")).decode("utf-8"))["since"]
    day = sorted(day.values())[0].replace("-", "")
    name = "DEMO_%s" % day
    text = skeleton.replace("NAME_YYYYMMDD", name).replace("CARD_NAME_YYYYMMDD", "CARD_DEMO_" + day)
    text = text.replace("L-02", "L-01").replace("<why nothing in docs/bank changed>", "demo report")
    with open(os.path.join(project, "docs", "p2", name + ".md"), "w", encoding="utf-8") as f:
        f.write(text)
    with open(os.path.join(project, "docs", "focus", "L-01.md"), "a", encoding="utf-8") as f:
        f.write("\n- [x] demo → answer: %s; skeleton passes (V)\n" % name)
    harness(["report-index"], cwd=project)
    bank = harness(["bank-check"], cwd=project)
    docs = harness(["docs-check"], cwd=project)
    check("REPORT_SPEC skeleton, filled in, passes bank-check and docs-check", bank.returncode == 0 and docs.returncode == 0, bank.stdout + docs.stdout + docs.stderr)


EXISTING_FILES = {
    "CLAUDE.md": b"# My project\r\n\r\nExisting instructions.\r\n",
    ".gitignore": b"build/\n*.o",
    "README.md": b"hello\n",
    "src/main.c": b"int main(void) { return 0; }\n",
    "src/util.py": b"print('x')\n",
    ".claude/settings.json": json.dumps({"hooks": {"PreToolUse": [{"matcher": "Bash", "hooks": [{"type": "command", "command": "echo own-hook"}]}]}}, indent=2).encode("utf-8"),
}


def scenario_existing(tmp):
    print("== c. existing project")
    project = os.path.join(tmp, "old_proj")
    protected = os.path.join(tmp, "fake_protected")
    for rel, data in EXISTING_FILES.items():
        path = os.path.join(project, rel)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "wb") as f:
            f.write(data)
    originals = {rel: read(os.path.join(project, rel)) for rel in EXISTING_FILES}
    settings_sha = hashlib.sha256(originals[".claude/settings.json"]).hexdigest()
    before = tree_hashes(project)
    dry = harness(["adopt", project, "--protected", protected], cwd=tmp)
    print(dry.stdout)
    check("existing: dry-run rc=0, mode=existing, tree unchanged", dry.returncode == 0 and "mode=existing" in dry.stdout and tree_hashes(project) == before, dry.stderr)
    check("existing: dry-run lists MERGE for CLAUDE.md and .gitignore, SKIP for settings", "[MERGE] CLAUDE.md" in dry.stdout and "[MERGE] .gitignore" in dry.stdout and "[SKIP ] .claude/settings.json" in dry.stdout, dry.stdout[:400])
    r = harness(["adopt", project, "--apply", "--protected", protected], cwd=tmp)
    check("existing: apply rc=0", r.returncode == 0, r.stderr + r.stdout[-300:])
    after = tree_hashes(project)
    for rel, data in originals.items():
        now = read(os.path.join(project, rel))
        if rel in ("CLAUDE.md", ".gitignore"):
            check("existing: %s keeps original bytes as prefix, only a suffix added" % rel, now.startswith(data) and len(now) > len(data))
        else:
            check("existing: %s byte-identical" % rel, now == data)
    check("existing: settings.json sha unchanged", hashlib.sha256(read(os.path.join(project, ".claude/settings.json"))).hexdigest() == settings_sha)
    suffix = read(os.path.join(project, "CLAUDE.md"))[len(originals["CLAUDE.md"]):]
    check("existing: CLAUDE.md suffix uses the file's CRLF and holds one block", b"\r\n" in suffix and suffix.count(b"agent-harness:begin") == 1 and b"\n" not in suffix.replace(b"\r\n", b""))
    gi_suffix = read(os.path.join(project, ".gitignore"))[len(originals[".gitignore"]):]
    check("existing: .gitignore gained only the missing line", gi_suffix.strip() == b".agent_state/", repr(gi_suffix))
    changed_old = [rel for rel in before if after.get(rel) != before[rel]]
    check("existing: only CLAUDE.md and .gitignore of the old files changed", sorted(changed_old) == [".gitignore", "CLAUDE.md"], str(changed_old))
    config = json.load(open(os.path.join(project, "agent_env.json"), encoding="utf-8"))
    check("existing: bank_min_count all 0 and since gates = adoption day", set(config["bank_min_count"].values()) == {0} and len(set(config["since"].values())) == 1)
    bank = harness(["bank-check"], cwd=project)
    docs = harness(["docs-check"], cwd=project)
    check("existing: bank_check --check clean", bank.returncode == 0, bank.stderr + bank.stdout)
    check("existing: docs_freshness --check clean", docs.returncode == 0, docs.stderr + docs.stdout)
    hook_behaviour("existing", project, protected)
    settled = tree_hashes(project)
    again = harness(["adopt", project, "--apply", "--protected", protected], cwd=tmp)
    check("existing: second adopt prints merge=0 add=0 and changes nothing", again.returncode == 0 and "add=0 merge=0" in again.stdout and tree_hashes(project) == settled, again.stdout[-400:])
    return project


def scenario_unadopted(tmp):
    print("== d. project without agent_env.json")
    project = os.path.join(tmp, "plain_proj")
    protected = os.path.join(tmp, "fake_protected")
    os.makedirs(project)
    probes = [
        ("PreToolUse", bash("git -C %s status" % protected.replace("\\", "/")), "Bash"),
        ("PreToolUse", bash("cat <<EOF\nx\nEOF"), "Bash"),
        ("PreToolUse", bash("git push origin main"), "Bash"),
        ("PreToolUse", {"tool_name": "Write", "tool_input": {"file_path": os.path.join(protected, "a.txt"), "content": "x"}}, "Write"),
        ("Stop", {"stop_hook_active": False}, None),
        ("SessionStart", {"source": "startup"}, None),
    ]
    for event, payload, tool in probes:
        results = run_hooks(event, payload, project, tool=tool)
        check("unadopted: %s %s all hooks rc=0, silent" % (event, tool or ""), worst(results) == 0 and all(not err for _, _, err in results), str(results))
    results = run_hooks("PreToolUse", bash("git push origin main"), None, cwd=project, tool="Bash")
    check("unadopted: no CLAUDE_PROJECT_DIR, cwd walk-up finds nothing, rc=0", worst(results) == 0, str(results))
    cli = harness(["bank-check"], cwd=project)
    check("unadopted: CLI command exits 2 with a clear message", cli.returncode == 2 and "not adopted" in cli.stderr, cli.stderr)
    print("== d2. adopted but broken agent_env.json fails closed")
    broken = os.path.join(tmp, "broken_proj")
    os.makedirs(broken)
    with open(os.path.join(broken, "agent_env.json"), "w", encoding="utf-8") as f:
        f.write("{not json")
    results = run_hooks("PreToolUse", bash("echo hi"), broken, tool="Bash")
    check("broken JSON: every PreToolUse hook rc=2", all(rc == 2 for _, rc, _ in results) and results, str(results))
    stop = run_hooks("Stop", {}, broken)
    check("broken JSON: Stop hooks rc=2", all(rc == 2 for _, rc, _ in stop) and stop, str(stop))
    nokey = os.path.join(tmp, "nokey_proj")
    os.makedirs(nokey)
    with open(os.path.join(nokey, "agent_env.json"), "w", encoding="utf-8") as f:
        json.dump({"workspace_root": tmp}, f)
    results = run_hooks("PreToolUse", bash("echo hi"), nokey, tool="Bash")
    check("missing keys: every PreToolUse hook rc=2 and names the keys", all(rc == 2 and "lacks" in err for _, rc, err in results) and results, str(results))


def main():
    tmp = tempfile.mkdtemp(prefix="harness_plugin_")
    print("tmp:", tmp)
    scenario_opt_in(tmp, scenario_new(tmp))
    scenario_existing(tmp)
    scenario_unadopted(tmp)
    if os.environ.get("HARNESS_KEEP_TMP") != "1":
        shutil.rmtree(tmp, ignore_errors=True)
    print("== %s (%d failures)" % ("FAIL" if FAILURES else "PASS", len(FAILURES)))
    return 1 if FAILURES else 0


if __name__ == "__main__":
    sys.exit(main())
