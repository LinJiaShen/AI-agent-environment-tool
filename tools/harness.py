import os
import runpy
import sys

sys.dont_write_bytecode = True
HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.abspath(os.path.join(HERE, ".."))
sys.path.insert(0, HERE)
import agent_locate

COMMANDS = {
    "query": ("tools/bank/query.py", ()),
    "bank-index": ("tools/bank/gen_index.py", ()),
    "bank-check": ("claude/hooks/bank_check.py", ("--check",)),
    "docs-check": ("claude/hooks/docs_freshness.py", ("--check",)),
    "restamp": ("tools/bank/restamp.py", ()),
    "sync-memory": ("tools/bank/sync_memory.py", ()),
    "report-index": ("tools/index/build_report_index.py", ()),
    "open-items": ("tools/focus/open_items.py", ()),
    "pm-build": ("tools/focus/pm_build.py", ()),
    "runlog": ("tools/runlog/runlog.py", ()),
    "dispatch-sync": ("tools/dispatch/dispatch_log_sync.py", ()),
    "dlog-assert": ("tools/dlog_assert.py", ()),
    "regress": ("tools/regress/run_all.py", ()),
    "pat-lint": ("tools/pat_lint.py", ()),
    "adopt": ("tools/adopt/adopt.py", ()),
    "gen-settings": ("tools/adopt/gen_settings.py", ()),
}
STANDALONE = ("adopt", "gen-settings")


def usage():
    return "usage: harness.py <%s> [args...]\n" % "|".join(sorted(COMMANDS))


def main(argv):
    if len(argv) < 2 or argv[1] not in COMMANDS:
        sys.stderr.write(usage())
        return 2
    rel, default_args = COMMANDS[argv[1]]
    rest = list(argv[2:]) or list(default_args)
    if argv[1] not in STANDALONE and agent_locate.boot() is None:
        sys.stderr.write("harness: no agent_env.json from CLAUDE_PROJECT_DIR or %s upward; this project is not adopted (harness.py adopt <dir> --apply)\n" % os.getcwd())
        return 2
    script = os.path.join(ROOT, rel)
    sys.argv = [script] + rest
    sys.path.insert(0, os.path.dirname(script))
    try:
        runpy.run_path(script, run_name="__main__")
    except SystemExit as e:
        if e.code is None:
            return 0
        if isinstance(e.code, int):
            return e.code
        sys.stderr.write("%s\n" % e.code)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
