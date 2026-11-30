import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import agent_locate as L

REQUIRED_KEYS = L.REQUIRED_KEYS
PLUGIN_ROOT = os.path.abspath(os.path.join(HERE, ".."))
ENV_FILE = L.locate_env_file()
if ENV_FILE is None:
    L.fail("no %s found from CLAUDE_PROJECT_DIR or the current directory upward; this project has not been adopted (run harness.py adopt)" % L.ENV_FILE_NAME)
CFG = L.validate(ENV_FILE)
AG = L.project_root(ENV_FILE, CFG)
WORKSPACE = CFG["workspace_root"]
PROTECTED_REPOS = tuple(CFG["protected_repos"])
PRODUCT = CFG.get("product_repo") or (PROTECTED_REPOS[0] if len(PROTECTED_REPOS) == 1 else "")
OWNER = CFG.get("owner_name") or "the project owner"
REF_TOPIC_ORDER = tuple(CFG.get("ref_topic_order", ()))
DECISION_LINE_PATTERN = CFG.get("decision_line_pattern") or ""
CARD_LINT_RULES = tuple(CFG.get("card_lint_rules", ()))
PROJECT_HOOKS = tuple(CFG.get("project_hooks", ()))
PROTECTED_BUILD_OUTPUT_DIRS = tuple(CFG.get("protected_build_output_dirs", ()))
PROTECTED_INPUT_PATTERN = CFG.get("protected_input_pattern", "")
REPORT_INDEX_MIN_FILES = int(CFG.get("report_index_min_files", 500))
PYTHON = CFG.get("python") or "python"
MEMORY_SNAPSHOT = CFG.get("memory_snapshot") is True
COMMENT_BUDGET = CFG.get("comment_budget") is True
BANK_COMPONENTS = tuple(CFG["bank_components"])
BANK_MIN_COUNT = dict(CFG["bank_min_count"])
FUNCMAP_DEFAULT_COMPONENTS = list(CFG["funcmap_components"]["default"])
FUNCMAP_EXTRA_COMPONENTS = list(CFG["funcmap_components"]["extra"])
SINCE = dict(CFG["since"])
STATE_DIR = os.environ.get("AGENT_STATE_DIR") or os.path.join(AG, L.STATE_DIR_NAME)
SETTINGS = os.path.join(AG, ".claude", "settings.json")
SKILL_DIR = os.path.join(AG, ".claude", "skills")
PROJECTS = os.path.join(os.path.expanduser("~"), ".claude", "projects")
PROJECT_DIR_NAME = CFG.get("memory_project_dir") or re.sub(r"[^A-Za-z0-9]", "-", AG)
MEMORY_DIR = os.environ.get("BANK_MEM_DIR", os.path.join(PROJECTS, PROJECT_DIR_NAME, "memory"))
TRANSCRIPT_DIRS = [os.path.join(PROJECTS, n) for n in [PROJECT_DIR_NAME] + list(CFG.get("legacy_transcript_dirs", []))]
RUN_LOG = os.path.join(AG, "docs", "RUN_LOG.tsv")
DISPATCH_LOG = os.path.join(AG, "docs", "DISPATCH_LOG.md")
DATALIB_INDEX = os.path.join(AG, "data_lib", "INDEX.tsv")


def state_file(name):
    return os.path.join(STATE_DIR, name)


def protected_norms():
    return tuple(p.replace("\\", "/").lower().rstrip("/") for p in PROTECTED_REPOS)


