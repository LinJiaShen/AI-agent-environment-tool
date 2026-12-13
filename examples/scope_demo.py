import json
import os
import re
import shutil
import subprocess
import sys
import tempfile

ROOT = os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
PUSH_HOOK = os.path.join(ROOT, "claude", "hooks", "block_git_push.py")


def make_repo(path):
    os.makedirs(os.path.join(path, ".git"))
    return path.replace("\\", "/")


def pat(pid, status, rule, extra=""):
    return ("---\nid: %s\ntitle: demo rule\nstatus: %s\ndate: 2026-12-01\n%strigger: session\naction: remind\nrule: %s\n"
            "sources:\n  - AGENTS.md\n---\n\n# %s\n\n## Intent\nx\n\n## Forces\nx\n\n## Solution\nx\n\n## Examples\nx\n\n"
            "## Anti-Patterns\nx\n\n## Related\nx\n" % (pid, status, extra, rule, pid))


def hide(text):
    return re.sub(re.escape(BASE), "<tmp>", text, flags=re.I)


def run_push(env, command, cwd):
    payload = {"tool_name": "Bash", "tool_input": {"command": command}, "cwd": cwd}
    r = subprocess.run([sys.executable, PUSH_HOOK], input=json.dumps(payload), capture_output=True, text=True, env=env)
    verdict = "ALLOWED" if r.returncode == 0 else "BLOCKED"
    print("  $ %s\n    -> %s" % (hide(command), verdict))
    if r.stderr.strip():
        print("    " + hide(r.stderr.strip()))


def session_rules(env, project):
    code = ("import sys; sys.path.insert(0, %r); import session_context; print(session_context.reply_rules_part(%r))"
            % (os.path.join(ROOT, "claude", "hooks"), project))
    r = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, env=dict(env, AGENT_PROJECT_DIR=project))
    return r.stdout


BASE = os.path.realpath(tempfile.mkdtemp(prefix="harness_demo_")).replace("\\", "/")
try:
    project = os.path.join(BASE, "orchard-agent")
    shutil.copytree(os.path.join(ROOT, "tests", "fixture"), project)
    make_repo(project)
    protected = make_repo(os.path.join(BASE, "orchard-firmware"))
    personal = make_repo(os.path.join(BASE, "my-portfolio"))
    unlisted = make_repo(os.path.join(BASE, "side-project"))
    env_file = os.path.join(project, "agent_env.json")
    with open(env_file, encoding="utf-8") as f:
        cfg = json.load(f)
    cfg.update({"workspace_root": project.replace("\\", "/"), "repo_root": project.replace("\\", "/"),
                "protected_repos": [protected], "push_allowlist": [personal]})
    with open(env_file, "w", encoding="utf-8") as f:
        json.dump(cfg, f)
    env = dict(os.environ, AGENT_ENV_FILE=env_file, HOOK_METRICS_FILE=os.path.join(BASE, "metrics.jsonl"), PYTHONUTF8="1")

    print("Fictional setup: agent workspace orchard-agent, protected repo orchard-firmware,")
    print("push_allowlist = [my-portfolio], side-project not listed.\n")
    print("1. Push to the protected repository")
    run_push(env, "git -C %s push origin main" % protected, project)
    print("\n2. Push to a configured personal repository")
    run_push(env, "git -C %s push origin main" % personal, project)
    print("\n3. Push whose target cannot be resolved")
    run_push(env, "cd $REPO && git push", project)
    print("\n4. Push to a repository nobody listed")
    run_push(env, "git push", unlisted)

    print("\n5. A temporary task rule, then the task ends")
    rule_file = os.path.join(project, "docs", "bank", "patterns", "PAT-0901-launch-week.md")
    os.makedirs(os.path.dirname(rule_file), exist_ok=True)
    with open(rule_file, "w", encoding="utf-8", newline="\n") as f:
        f.write(pat("PAT-0901", "active", "LAUNCH_WEEK: freeze the pricing page", "scope: task\ntask: launch-week\n"))
    print("  status: active    -> injected into the session: %s" % ("LAUNCH_WEEK" in session_rules(env, project)))
    with open(rule_file, "w", encoding="utf-8", newline="\n") as f:
        f.write(pat("PAT-0901", "withdrawn", "LAUNCH_WEEK: freeze the pricing page", "scope: task\ntask: launch-week\n"))
    print("  status: withdrawn -> injected into the session: %s" % ("LAUNCH_WEEK" in session_rules(env, project)))

    print("\nMetrics lines written by these hook calls (source=test: the payloads had no session_id):")
    with open(os.path.join(BASE, "metrics.jsonl"), encoding="utf-8") as f:
        for line in f:
            row = json.loads(line)
            print("  %-8s source=%s reason=%s" % (row["decision"], row.get("source"), hide(row.get("reason") or "-")[:70]))
finally:
    shutil.rmtree(BASE, True)
