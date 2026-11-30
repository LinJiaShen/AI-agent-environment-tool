#!/usr/bin/env python3
"""Append every Cursor dispatch (ai-orchestrator runs) to docs/DISPATCH_LOG.md, idempotent by runId.
Also accepts manual entries: dispatch_log_sync.py --manual "<target>" "<title>" <file-with-text>
Run after every dispatch. Iteration numbers are global and monotonic."""
import glob, json, os, re, sys, datetime
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "tools"))
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "runlog"))
import agent_paths as AP
from runlog import FileLock
LOG = AP.DISPATCH_LOG
RUNS = os.path.join(os.path.expanduser("~"), ".ai-orchestrator-mcp", "runs")

def load():
    if not os.path.exists(LOG):
        return ("# DISPATCH_LOG — the verbatim text of every instruction sent to an agent (Leader; append-only; one file, increasing numbers)\n\n"
                "Format: `## #N  <UTC time>  → <target>  [runId/session]  <title>` followed by the instruction text, verbatim. Results and reviews go in the reports, not here.\n"), set(), 0
    s = open(LOG, encoding="utf-8").read()
    ids = set(re.findall(r"\[run (\S+?)\]", s))
    nums = [int(x) for x in re.findall(r"^## #(\d+)", s, re.M)]
    return s, ids, (max(nums) if nums else 0)

CARD_DIR = os.path.join(AP.AG, "docs", "phase3_lineage")
CARD_NAME = re.compile(r"CARD_[A-Za-z0-9_]+")

def card_lint_line(*texts):
    m = next((CARD_NAME.search(t) for t in texts if CARD_NAME.search(t)), None)
    path = os.path.join(CARD_DIR, m.group(0) + ".md") if m else ""
    if not os.path.isfile(path):
        return "card_lint: no card"
    sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "tools"))
    try:
        import card_lint
        res = card_lint.lint_file(path)
    except Exception as e:
        return f"card_lint: ERROR {type(e).__name__}"
    for level in ("FAIL", "WARN", "CHECK"):
        k = sum(1 for r in res if r[0] == level)
        if k:
            return f"card_lint: {level} {k}"
    return "card_lint: OK"

def take_expect(argv):
    if "--expect" not in argv:
        return argv, None
    at = argv.index("--expect")
    if at + 1 >= len(argv) or not argv[at + 1].isdigit():
        sys.stderr.write("dispatch_log_sync: --expect needs a number\n")
        raise SystemExit(2)
    return argv[:at] + argv[at + 2:], int(argv[at + 1])


def main():
    argv, expect = take_expect(sys.argv)
    with FileLock(LOG):
        return sync(argv, expect)


def sync(argv, expect):
    s, ids, n = load()
    if expect is not None and n + 1 != expect:
        sys.stderr.write("dispatch_log_sync: REFUSED: the next entry would be #%d, you expected #%d - someone dispatched in between; nothing written\n" % (n + 1, expect))
        return 1
    added = 0
    if len(argv) >= 5 and argv[1] == "--manual":
        target, title, path = argv[2], argv[3], argv[4]
        text = open(path, encoding="utf-8").read()
        n += 1
        s += f"\n## #{n}  {datetime.datetime.utcnow():%Y-%m-%d %H:%MZ}  → {target}  [manual]  {title}\n\n{card_lint_line(title, text)}\n\n```text\n{text.rstrip()}\n```\n"
        added += 1
    for m in sorted(glob.glob(os.path.join(RUNS, "*", "meta.json"))):
        d = json.load(open(m, encoding="utf-8"))
        rid = d["runId"]
        if rid in ids:
            continue
        n += 1
        st = d["startedAt"].replace("T", " ")[:16] + "Z"
        title = d["prompt"].strip().splitlines()[0][:90]
        s += (f"\n## #{n}  {st}  → Cursor  [run {rid}]  {title}\n\n"
              f"cwd `{d['cwd']}` force={d['force']} status={d['status']} exit={d.get('exitCode')}\n{card_lint_line(title, d['prompt'])}\n\n```text\n{d['prompt'].rstrip()}\n```\n")
        added += 1
    open(LOG, "w", encoding="utf-8").write(s)
    print(f"DISPATCH_LOG: +{added} entries, total #{n}")
    return 0

if __name__ == "__main__":
    sys.exit(main())
