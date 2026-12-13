import json
import re
import os
import sys

ENV_FILE_NAME = "agent_env.json"
STATE_DIR_NAME = ".agent_state"
PROJECT_ENV = "AGENT_PROJECT_DIR"
PLUGIN_NAME = "agent-harness"
CARD_LINT_OPTIONAL_RULES = ("R3",)
REQUIRED_KEYS = ("workspace_root", "protected_repos", "bank_components", "bank_min_count", "funcmap_components", "since")


def fail(msg):
    sys.stderr.write("BLOCKED by agent_paths: %s\n" % msg)
    raise SystemExit(2)


def project_dir_from_env():
    value = os.environ.get(PROJECT_ENV)
    if not value:
        fail("%s is not set; hooks start through claude/hooks/run_hook.py, which sets it (no default path is assumed)" % PROJECT_ENV)
    return value


def walk_up(start):
    here = os.path.abspath(start)
    while True:
        candidate = os.path.join(here, ENV_FILE_NAME)
        if os.path.isfile(candidate):
            return candidate
        parent = os.path.dirname(here)
        if parent == here:
            return None
        here = parent


def locate_env_file():
    explicit = os.environ.get("AGENT_ENV_FILE")
    if explicit:
        return explicit
    project = os.environ.get("CLAUDE_PROJECT_DIR")
    if project:
        candidate = os.path.join(project, ENV_FILE_NAME)
        return candidate if os.path.isfile(candidate) else None
    return walk_up(os.getcwd())


FILE_TOOLS = ("Edit", "Write", "MultiEdit", "NotebookEdit")


def norm_path(p):
    return os.path.abspath(p).replace("\\", "/").lower().rstrip("/")


def overlaps(a, b):
    return a == b or a.startswith(b + "/") or b.startswith(a + "/")


LEGACY_ALLOWLIST_KEY = "\u0070\u0065\u0072\u0073\u006f\u006e\u0061\u006c\u005f\u0072\u0065\u0070\u006f\u0073"


def push_allowlist(cfg):
    cfg = cfg or {}
    if "push_allowlist" in cfg:
        return cfg.get("push_allowlist") or ()
    return cfg.get(LEGACY_ALLOWLIST_KEY) or ()


def personal_roots(cfg):
    cfg = cfg or {}
    guarded = [norm_path(p) for p in list(cfg.get("protected_repos", ()) or ()) + [cfg.get("workspace_root") or ""] if p]
    roots = [norm_path(p) for p in push_allowlist(cfg) if p]
    return [r for r in roots if not any(overlaps(r, g) for g in guarded)]


def file_target_in_allowlisted_repo(payload, cfg):
    if not isinstance(payload, dict) or payload.get("tool_name") not in FILE_TOOLS:
        return False
    tool_input = payload.get("tool_input") or {}
    path = tool_input.get("file_path") or tool_input.get("notebook_path") or ""
    if not path or not os.path.isabs(path):
        return False
    target = norm_path(path)
    return any(target == r or target.startswith(r + "/") for r in personal_roots(cfg))


def allowlisted_repo_cfg():
    try:
        path = locate_env_file()
        if not path:
            return {}
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return {}


def validate(path):
    try:
        with open(path, encoding="utf-8") as f:
            cfg = json.load(f)
    except (OSError, ValueError) as e:
        fail("cannot read %s (%s)" % (os.path.abspath(path), e))
    if not isinstance(cfg, dict):
        fail("%s is not a JSON object" % os.path.abspath(path))
    missing = [k for k in REQUIRED_KEYS if k not in cfg]
    if missing or not isinstance(cfg["protected_repos"], list):
        fail("%s lacks %s" % (os.path.abspath(path), missing or "a protected_repos list (may be empty)"))
    check_optional(path, cfg)
    return cfg


def check_optional(path, cfg):
    where = os.path.abspath(path)
    for key in ("product_repo", "owner_name", "decision_line_pattern"):
        if key in cfg and not isinstance(cfg[key], str):
            fail("%s: %s must be a string" % (where, key))
    for key in ("ref_topic_order", "card_lint_rules"):
        if key in cfg and not (isinstance(cfg[key], list) and all(isinstance(x, str) for x in cfg[key])):
            fail("%s: %s must be a list of strings" % (where, key))
    bad_rules = [r for r in cfg.get("card_lint_rules", []) if r not in CARD_LINT_OPTIONAL_RULES]
    if bad_rules:
        fail("%s: card_lint_rules has unknown %s (allowed %s)" % (where, bad_rules, list(CARD_LINT_OPTIONAL_RULES)))
    if cfg.get("decision_line_pattern"):
        try:
            re.compile(cfg["decision_line_pattern"])
        except re.error as e:
            fail("%s: decision_line_pattern is not a regex (%s)" % (where, e))
    hooks = cfg.get("project_hooks", [])
    if not isinstance(hooks, list) or not all(isinstance(h, dict) and isinstance(h.get("event"), str) and isinstance(h.get("script"), str) and isinstance(h.get("matcher", ""), str) for h in hooks):
        fail("%s: project_hooks must be a list of {event, matcher, script[, timeout]} objects" % where)
    if "project_hook_runner" in cfg and not (isinstance(cfg["project_hook_runner"], str) and cfg["project_hook_runner"].endswith(".py")):
        fail("%s: project_hook_runner must be a path to a .py file" % where)


def project_root(env_file, cfg):
    return os.path.abspath(cfg.get("repo_root") or os.path.dirname(os.path.abspath(env_file)))


def settings_enable_plugin(project_dir):
    for name in ("settings.json", "settings.local.json"):
        path = os.path.join(project_dir, ".claude", name)
        try:
            with open(path, encoding="utf-8") as f:
                enabled = json.load(f).get("enabledPlugins", {})
        except (OSError, ValueError, AttributeError):
            continue
        if isinstance(enabled, dict) and any(k.startswith(PLUGIN_NAME + "@") and v is True for k, v in enabled.items()):
            return path
    return None


def adopted_evidence():
    start = os.path.abspath(os.environ.get("CLAUDE_PROJECT_DIR") or os.getcwd())
    enabled_in = settings_enable_plugin(start)
    if enabled_in:
        return "%s enables the %s plugin" % (enabled_in, PLUGIN_NAME)
    upper = walk_up(start)
    if upper:
        return "%s exists above %s" % (upper, start)
    return None


def missing_env_message():
    evidence = adopted_evidence()
    if evidence is None:
        return None
    return ("%s was not found, but this project uses the plugin (%s), so every hook would silently do nothing. "
            "Fix: run python <plugin root>/tools/harness.py adopt <project dir> --apply, or set AGENT_ENV_FILE to the real file, "
            "or disable the plugin for this project in .claude/settings.local.json. CLAUDE_PROJECT_DIR=%s"
            % (ENV_FILE_NAME, evidence, os.environ.get("CLAUDE_PROJECT_DIR", "(unset)")))


def boot():
    env_file = locate_env_file()
    if env_file is None:
        message = missing_env_message()
        if message:
            fail(message)
        return None
    cfg = validate(env_file)
    root = project_root(env_file, cfg)
    os.environ["AGENT_ENV_FILE"] = os.path.abspath(env_file)
    os.environ[PROJECT_ENV] = root
    state_dir = os.path.join(root, STATE_DIR_NAME)
    os.environ["AGENT_STATE_DIR"] = state_dir
    try:
        os.makedirs(state_dir, exist_ok=True)
    except OSError as e:
        fail("cannot create the state directory %s (%s); metrics, PAT cache and bypass files live there" % (state_dir, e))
    return root
