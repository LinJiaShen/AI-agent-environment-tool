import argparse
import json
import os
import re
import subprocess
import sys
import time

sys.dont_write_bytecode = True
HERE = os.path.dirname(os.path.abspath(__file__))
PLUGIN_ROOT = os.path.abspath(os.path.join(HERE, "..", ".."))
TEMPLATES = os.path.join(HERE, "templates")
BEGIN_MARK = "<!-- agent-harness:begin -->"
END_MARK = "<!-- agent-harness:end -->"
STATE_IGNORE = ".agent_state/"
NEW_GITIGNORE_LINES = ("__pycache__/", "*.pyc", "scratchpad/", STATE_IGNORE)
EXISTING_GITIGNORE_LINES = (STATE_IGNORE,)
TEMPLATE_FILES = (
    ("CURRENT_FOCUS.md", "docs/CURRENT_FOCUS.md"),
    ("DISPATCH_LOG.md", "docs/DISPATCH_LOG.md"),
    ("focus/WAITING.md", "docs/focus/WAITING.md"),
    ("focus/DECIDED.md", "docs/focus/DECIDED.md"),
    ("focus/PARKED.md", "docs/focus/PARKED.md"),
    ("focus/DONE.md", "docs/focus/DONE.md"),
    ("focus/BACKGROUND.md", "docs/focus/BACKGROUND.md"),
    ("focus/L-01.md", "docs/focus/L-01.md"),
    ("REPORT_SPEC.md", "docs/agentenv/REPORT_SPEC.md"),
)
SKELETON_DIRS = ("docs/bank/decisions", "docs/bank/patterns", "docs/bank/architecture", "docs/bank/troubleshooting", "docs/bank/references",
                 "docs/bank/memory", "docs/p2", "docs/closed", "docs/agentenv", "docs/phase3_lineage")
GENERATED = (("docs/bank/INDEX.md", "bank-index"), ("docs/agentenv/REPORT_INDEX.tsv", "report-index"))
HARNESS_BLOCK = (
    BEGIN_MARK + "\n"
    "## agent-harness\n"
    "\n"
    "This project uses the agent-harness plugin: the plugin registers the hooks, lists and thresholds live in `agent_env.json`, state and bypass files in `.agent_state/`.\n"
    "- Commands use the prefix given by the plugin's harness skill (`harness query|bank-check|docs-check|runlog|regress|...`). Start with `harness query \"<file path or topic>\"`.\n"
    "- Before ending a turn, `harness docs-check` and `harness bank-check` must be clean (a Stop hook blocks otherwise).\n"
    "- Read `docs/agentenv/REPORT_SPEC.md` before writing a `docs/p2` report (copy its skeleton; the Stop hook checks against it).\n"
    "- Repos in `protected_repos` are read-only: no git, no writes; never push; no heredoc.\n"
    + END_MARK + "\n"
)


class AdoptError(Exception):
    pass


def read_bytes(path):
    with open(path, "rb") as f:
        return f.read()


def template_text(rel):
    with open(os.path.join(TEMPLATES, rel), encoding="utf-8", newline="") as f:
        return f.read()


def env_config(target, protected, today):
    return {
        "workspace_root": os.path.dirname(target).replace("\\", "/"),
        "repo_root": "",
        "protected_repos": [os.path.abspath(p).replace("\\", "/") for p in protected],
        "protected_build_output_dirs": [],
        "protected_input_pattern": "",
        "python": "python",
        "memory_project_dir": "",
        "legacy_transcript_dirs": [],
        "bank_components": [],
        "bank_min_count": {"ADR": 0, "PAT": 0, "ARC": 0, "TRB": 0},
        "funcmap_components": {"default": [], "extra": []},
        "report_index_min_files": 0,
        "since": {"focus": today, "question_section": today, "result_section": today, "bank_report_gate": today, "bank_ref_gate": today, "backfill": today},
    }


def newline_of(data):
    return b"\r\n" if b"\r\n" in data else b"\n"


def append_block(original, block_text):
    nl = newline_of(original)
    block = block_text.replace("\n", nl.decode()).encode("utf-8")
    sep = b"" if original.endswith(b"\n") or not original else nl
    return original + sep + (nl if original else b"") + block


def append_lines(original, lines):
    nl = newline_of(original)
    present = {ln.strip() for ln in original.decode("utf-8", "replace").splitlines()}
    missing = [ln for ln in lines if ln not in present]
    if not missing:
        return None, []
    sep = b"" if original.endswith(b"\n") or not original else nl
    return original + sep + nl.join(m.encode("utf-8") for m in missing) + nl, missing


def plan_for(target, protected, today):
    mode = "new" if (not os.path.exists(target) or not os.listdir(target)) else "existing"
    steps = []

    def exists(rel):
        return os.path.exists(os.path.join(target, rel))

    def add(rel, content):
        if exists(rel):
            steps.append(("SKIP", rel, "already exists, left untouched", None))
        else:
            steps.append(("ADD", rel, "new file", content))

    add("agent_env.json", (json.dumps(env_config(target, protected, today), indent=2, ensure_ascii=False) + "\n").encode("utf-8"))
    for src, dst in TEMPLATE_FILES:
        add(dst, template_text(src).replace("{{TODAY}}", "%s-%s-%s" % (today[:4], today[4:6], today[6:8])).encode("utf-8"))
    for d in SKELETON_DIRS:
        full = os.path.join(target, d)
        if os.path.isdir(full) and os.listdir(full):
            steps.append(("SKIP", d + "/.gitkeep", "directory already has content", None))
        else:
            add(d + "/.gitkeep", b"")

    if mode == "new":
        add("AGENTS.md", append_block(template_text("AGENTS.md").encode("utf-8"), HARNESS_BLOCK))
        add("CLAUDE.md", template_text("CLAUDE.md").encode("utf-8"))
        add(".gitignore", "\n".join(NEW_GITIGNORE_LINES).encode("utf-8") + b"\n")
    else:
        docs = [n for n in ("CLAUDE.md", "AGENTS.md") if exists(n)]
        marked = next((n for n in docs if BEGIN_MARK.encode() in read_bytes(os.path.join(target, n))), None)
        if marked:
            steps.append(("SKIP", marked, "agent-harness block already present", None))
        elif not docs:
            add("CLAUDE.md", HARNESS_BLOCK.encode("utf-8"))
        else:
            original = read_bytes(os.path.join(target, docs[0]))
            steps.append(("MERGE", docs[0], "append agent-harness block at the end (%d lines)" % HARNESS_BLOCK.count("\n"), append_block(original, HARNESS_BLOCK)))
        if exists(".gitignore"):
            merged, missing = append_lines(read_bytes(os.path.join(target, ".gitignore")), EXISTING_GITIGNORE_LINES)
            if merged is None:
                steps.append(("SKIP", ".gitignore", "already ignores %s" % ", ".join(EXISTING_GITIGNORE_LINES), None))
            else:
                steps.append(("MERGE", ".gitignore", "append missing line(s): %s" % ", ".join(missing), merged))
        else:
            add(".gitignore", "\n".join(EXISTING_GITIGNORE_LINES).encode("utf-8") + b"\n")
        if exists(".claude/settings.json"):
            steps.append(("SKIP", ".claude/settings.json", "project hooks left byte-for-byte; plugin hooks run alongside; `harness gen-settings <dir>` prints the absolute-path version from agent_env.json and its diff", None))

    for out, _ in GENERATED:
        steps.append(("GEN" if not exists(out) else "SKIP", out, "generated by the plugin after the files above are written" if not exists(out) else "already exists, left untouched", None))
    return mode, steps


SCAN_SKIP_DIRS = frozenset((".git", "node_modules", "scratchpad", "__pycache__", ".agent_state", ".venv", "venv"))
SCAN_MAX_DEPTH = 3
UPLOAD_SCRIPT_MARK = "sync_bundle"
EXCLUDE_FILE = os.path.join(".git", "info", "exclude")


def git_remotes(target):
    config = os.path.join(target, ".git", "config")
    if os.path.isfile(config):
        with open(config, encoding="utf-8", errors="replace") as f:
            return sorted(set(re.findall(r'^\s*\[remote\s+"([^"]+)"\]', f.read(), re.M)))
    if os.path.exists(os.path.join(target, ".git")):
        r = subprocess.run(["git", "-C", target, "remote"], capture_output=True, text=True, stdin=subprocess.DEVNULL)
        if r.returncode != 0:
            raise AdoptError("cannot list git remotes of %s: %s" % (target, r.stderr.strip()))
        return sorted(r.stdout.split())
    return []


def upload_scripts(target):
    found = []
    base_depth = target.rstrip("/\\").count(os.sep)
    for here, dirs, names in os.walk(target):
        depth = here.rstrip("/\\").count(os.sep) - base_depth
        dirs[:] = [d for d in dirs if d not in SCAN_SKIP_DIRS] if depth < SCAN_MAX_DEPTH else []
        found += [os.path.relpath(os.path.join(here, n), target).replace("\\", "/") for n in names if UPLOAD_SCRIPT_MARK in n.lower()]
    return sorted(found)


def is_tracked(target, rel):
    if not os.path.exists(os.path.join(target, ".git")):
        return False
    r = subprocess.run(["git", "-C", target, "ls-files", "--error-unmatch", "--", rel], capture_output=True, stdin=subprocess.DEVNULL)
    return r.returncode == 0


def upload_warnings(target):
    remotes, scripts = git_remotes(target), upload_scripts(target)
    out = []
    if remotes:
        out.append("git remote(s) %s: every tracked file this adoption adds would be uploaded by a push" % ", ".join(remotes))
    if scripts:
        out.append("upload mechanism %s: files tracked by git may be sent by it, including the adopted ones" % ", ".join(scripts))
    return out


def local_only_plan(target, steps):
    if not os.path.isdir(os.path.join(target, ".git")):
        return steps, [], "no .git directory: nothing to exclude (a repository created later would track the adopted files)"
    rewritten, lines = [], []
    for kind, rel, note, data in steps:
        if kind == "MERGE" and is_tracked(target, rel):
            rewritten.append(("SKIP", rel, "local-only: tracked file is not edited (the change would be uploaded); add the text yourself if you want it shared", None))
            continue
        rewritten.append((kind, rel, note, data))
        if kind in ("ADD", "GEN") and not rel.endswith("/.gitkeep"):
            lines.append("/" + rel)
        elif kind == "ADD":
            lines.append("/" + rel[:-len("/.gitkeep")] + "/")
    lines.append("/" + STATE_IGNORE)
    return rewritten, sorted(set(lines)), ""


def write_exclude(target, lines):
    path = os.path.join(target, EXCLUDE_FILE)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    original = read_bytes(path) if os.path.exists(path) else b""
    merged, missing = append_lines(original, lines)
    if merged is not None:
        with open(path, "wb") as f:
            f.write(merged)
    return missing


def write_file(target, rel, data):
    path = os.path.join(target, rel)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "wb") as f:
        f.write(data)


def run_generators(target, steps):
    env = dict(os.environ, AGENT_ENV_FILE=os.path.join(target, "agent_env.json"), PYTHONUTF8="1", PYTHONDONTWRITEBYTECODE="1")
    env.pop("CLAUDE_PROJECT_DIR", None)
    todo = {rel for kind, rel, _, _ in steps if kind == "GEN"}
    for out, command in GENERATED:
        if out not in todo:
            continue
        r = subprocess.run([sys.executable, os.path.join(PLUGIN_ROOT, "tools", "harness.py"), command], cwd=target, env=env, capture_output=True, text=True, stdin=subprocess.DEVNULL)
        if r.returncode != 0:
            raise AdoptError("harness %s failed (exit %d): %s" % (command, r.returncode, (r.stderr or r.stdout).strip()[-400:]))


def main(argv=None):
    ap = argparse.ArgumentParser(description="adopt the agent-harness plugin in a project folder (dry-run by default; --apply writes; never overwrites)")
    ap.add_argument("target", help="project folder (new/empty or existing)")
    ap.add_argument("--apply", action="store_true", help="write the planned ADD/MERGE steps")
    ap.add_argument("--protected", nargs="*", default=[], help="read-only repos for agent_env.json protected_repos")
    ap.add_argument("--local-only", action="store_true", help="keep the adopted files out of git: append them to .git/info/exclude and leave tracked files unedited")
    ap.add_argument("--today", default=time.strftime("%Y%m%d"), help="since-gate date (default today)")
    a = ap.parse_args(argv)
    target = os.path.abspath(a.target)
    if os.path.exists(target) and not os.path.isdir(target):
        sys.stderr.write("adopt: %s is not a directory\n" % target)
        return 2
    try:
        mode, steps = plan_for(target, a.protected, a.today)
        warnings = upload_warnings(target) if os.path.isdir(target) else []
        exclude_lines, exclude_note = [], ""
        if a.local_only:
            steps, exclude_lines, exclude_note = local_only_plan(target, steps)
    except (OSError, ValueError, AdoptError) as e:
        sys.stderr.write("adopt: %s\n" % e)
        return 2
    print("adopt: mode=%s target=%s %s%s" % (mode, target, "APPLY" if a.apply else "DRY-RUN", " LOCAL-ONLY" if a.local_only else ""))
    for kind, rel, note, _ in steps:
        print("[%-5s] %s  (%s)" % (kind, rel, note))
    for w in warnings:
        print("[WARN ] %s" % w)
    if warnings and not a.local_only:
        print("[WARN ] to keep the adopted files out of git, re-run with --local-only (appends them to %s; tracked files are not edited)" % EXCLUDE_FILE.replace("\\", "/"))
    if a.local_only:
        print("[LOCAL] %s" % (exclude_note or "%d line(s) for %s: %s" % (len(exclude_lines), EXCLUDE_FILE.replace("\\", "/"), ", ".join(exclude_lines))))
    counts = {k: sum(1 for s in steps if s[0] == k) for k in ("ADD", "MERGE", "GEN", "SKIP")}
    print("summary: add=%(ADD)d merge=%(MERGE)d generate=%(GEN)d skip=%(SKIP)d warn=" % counts + str(len(warnings)))
    if not a.apply:
        print("dry-run: nothing written; re-run with --apply")
        return 0
    try:
        if exclude_lines:
            write_exclude(target, exclude_lines)
        for kind, rel, _, data in steps:
            if kind in ("ADD", "MERGE"):
                write_file(target, rel, data)
        run_generators(target, steps)
    except (OSError, AdoptError) as e:
        sys.stderr.write("adopt: %s\n" % e)
        return 2
    print("applied: fill agent_env.json (README), then: harness bank-check && harness docs-check")
    return 0


if __name__ == "__main__":
    sys.exit(main())
