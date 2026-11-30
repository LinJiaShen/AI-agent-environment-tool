import argparse
import json
import os
import sys

sys.dont_write_bytecode = True
HERE = os.path.dirname(os.path.abspath(__file__))
PLUGIN_ROOT = os.path.abspath(os.path.join(HERE, "..", ".."))
sys.path.insert(0, os.path.join(PLUGIN_ROOT, "tools"))
import agent_locate

HOOKS_JSON = os.path.join(PLUGIN_ROOT, "hooks", "hooks.json")
FORBIDDEN = ("$CLAUDE_PROJECT_DIR", "${CLAUDE_PROJECT_DIR}", "${CLAUDE_PLUGIN_ROOT}", "%CLAUDE_PROJECT_DIR%")


def slash(path):
    return os.path.abspath(path).replace("\\", "/")


def load_config(project):
    env_file = os.path.join(project, agent_locate.ENV_FILE_NAME)
    if not os.path.isfile(env_file):
        sys.stderr.write("gen-settings: %s has no %s (adopt the project first)\n" % (project, agent_locate.ENV_FILE_NAME))
        raise SystemExit(2)
    cfg = agent_locate.validate(env_file)
    return cfg, agent_locate.project_root(env_file, cfg)


def project_entries(cfg, root):
    python = cfg.get("python") or "python"
    runner = cfg.get("project_hook_runner")
    runner_path = None if not runner else (runner if os.path.isabs(runner) else os.path.join(root, runner))
    out = []
    for h in cfg.get("project_hooks", []):
        script = h["script"] if os.path.isabs(h["script"]) else os.path.join(root, h["script"])
        if runner_path is None:
            command = '%s "%s"' % (python, slash(script))
        else:
            if os.path.normcase(os.path.dirname(os.path.abspath(script))) != os.path.normcase(os.path.dirname(os.path.abspath(runner_path))):
                sys.stderr.write("gen-settings: project_hook_runner %s must sit in the same folder as the hook %s\n" % (runner, h["script"]))
                raise SystemExit(2)
            command = '%s "%s" %s' % (python, slash(runner_path), os.path.basename(script))
        entry = {"type": "command", "command": command}
        if "timeout" in h:
            entry["timeout"] = h["timeout"]
        out.append((h["event"], h.get("matcher"), entry))
    return out


def plugin_entries(cfg):
    python = cfg.get("python") or "python"
    with open(HOOKS_JSON, encoding="utf-8") as f:
        plan = json.load(f)["hooks"]
    out = []
    for event, groups in plan.items():
        for group in groups:
            for hook in group["hooks"]:
                command = hook["command"].replace("${CLAUDE_PLUGIN_ROOT}", slash(PLUGIN_ROOT))
                if command.startswith("python "):
                    command = python + command[len("python"):]
                entry = {k: v for k, v in hook.items() if k != "command"}
                entry["command"] = command
                out.append((event, group.get("matcher"), entry))
    return out


def build_hooks(entries):
    hooks = {}
    for event, matcher, entry in entries:
        groups = hooks.setdefault(event, [])
        if groups and groups[-1].get("matcher") == matcher and ("matcher" in groups[-1]) == (matcher is not None):
            groups[-1]["hooks"].append(entry)
            continue
        group = {} if matcher is None else {"matcher": matcher}
        group["hooks"] = [entry]
        groups.append(group)
    return hooks


def generate(project, standalone):
    cfg, root = load_config(project)
    entries = (plugin_entries(cfg) if standalone else []) + project_entries(cfg, root)
    text = json.dumps({"hooks": build_hooks(entries)}, indent=2, ensure_ascii=False) + "\n"
    leaked = [token for token in FORBIDDEN if token in text]
    if leaked:
        sys.stderr.write("gen-settings: generated settings still contain %s (not an absolute path)\n" % leaked)
        raise SystemExit(2)
    return text


def flatten(settings):
    flat = set()
    for event, groups in (settings.get("hooks") or {}).items():
        for group in groups:
            for hook in group.get("hooks", []):
                flat.add((event, group.get("matcher"), hook.get("command"), hook.get("timeout")))
    return flat


def describe(item):
    event, matcher, command, timeout = item
    return "%s matcher=%s%s  %s" % (event, "<none>" if matcher is None else repr(matcher), "" if timeout is None else " timeout=%s" % timeout, command)


def compare(generated_text, existing_path):
    if not os.path.isfile(existing_path):
        return None, [], []
    try:
        with open(existing_path, encoding="utf-8") as f:
            existing = json.load(f)
    except (OSError, ValueError) as e:
        sys.stderr.write("gen-settings: cannot read %s (%s)\n" % (existing_path, e))
        raise SystemExit(2)
    want, have = flatten(json.loads(generated_text)), flatten(existing)
    return True, sorted(want - have, key=str), sorted(have - want, key=str)


def main(argv=None):
    ap = argparse.ArgumentParser(description="generate the project's .claude/settings.json hooks from agent_env.json with absolute paths (dry-run by default; never overwrites)")
    ap.add_argument("project", help="project folder holding agent_env.json")
    ap.add_argument("--standalone", action="store_true", help="also register the plugin hooks (for a project that does not install the plugin); default: only agent_env.json project_hooks")
    ap.add_argument("--write", action="store_true", help="write .claude/settings.json (refused when it exists)")
    ap.add_argument("--out", help="write the generated JSON to this file instead (refused when it exists)")
    ap.add_argument("--print", dest="show", action="store_true", help="print the generated JSON")
    a = ap.parse_args(argv)
    project = os.path.abspath(a.project)
    text = generate(project, a.standalone)
    target = os.path.join(project, ".claude", "settings.json")
    present, missing, extra = compare(text, target)
    print("gen-settings: project=%s mode=%s hooks=%d" % (project, "standalone" if a.standalone else "project-only", len(flatten(json.loads(text)))))
    if a.show:
        sys.stdout.write(text)
    if present is None:
        print("existing %s: none" % target)
    else:
        print("existing %s: %d hooks" % (target, len(flatten(json.load(open(target, encoding="utf-8"))))))
        for item in missing:
            print("  only in generated: " + describe(item))
        for item in extra:
            print("  only in existing : " + describe(item))
        if not missing and not extra:
            print("  hook sets are identical")
    if a.write or a.out:
        dest = a.out if a.out else target
        if os.path.exists(dest):
            sys.stderr.write("gen-settings: %s exists; refusing to overwrite (review the diff above and edit it yourself)\n" % dest)
            return 2
        os.makedirs(os.path.dirname(os.path.abspath(dest)), exist_ok=True)
        with open(dest, "w", encoding="utf-8", newline="\n") as f:
            f.write(text)
        print("written: %s" % dest)
        return 0
    print("dry-run: nothing written")
    return 1 if (missing or extra) else 0


if __name__ == "__main__":
    sys.exit(main())
