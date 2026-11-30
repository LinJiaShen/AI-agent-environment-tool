import argparse
import os
import shutil
import sys

sys.dont_write_bytecode = True
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import bank_lib as B


def sync(claude_dir, root):
    added, changed, removed, readme_stale = B.sync_diff(claude_dir, root)
    dst = B.memory_snapshot_dir(root)
    os.makedirs(dst, exist_ok=True)
    for name in added + changed:
        shutil.copyfile(os.path.join(claude_dir, name + ".md"), os.path.join(dst, name + ".md"))
    for name in removed:
        os.remove(os.path.join(dst, name + ".md"))
    if readme_stale:
        with open(os.path.join(dst, B.MEM_README_FILE), "wb") as f:
            f.write(B.render_memory_readme(claude_dir, B.claude_memory_names(claude_dir)).encode("utf-8"))
    return added, changed, removed, readme_stale


def main(argv=None):
    ap = argparse.ArgumentParser(description="Mirror the Claude memory directory into docs/bank/memory (add, update, delete; idempotent). The Claude directory is only read.")
    ap.add_argument("--claude-dir", default=B.CLAUDE_MEM_DIR)
    ap.add_argument("--root", default=B.AG)
    ap.add_argument("--check", action="store_true", help="report the difference and exit 1 instead of writing")
    a = ap.parse_args(argv)
    if not B.AP.MEMORY_SNAPSHOT:
        sys.stderr.write("sync_memory: refused - agent_env.json has no \"memory_snapshot\": true; the Claude memory directory may hold private notes and docs/bank is git-tracked\n")
        return 2
    try:
        if a.check:
            diff = B.sync_diff(a.claude_dir, a.root)
        else:
            diff = sync(a.claude_dir, a.root)
    except B.BankError as e:
        print("sync_memory: %s" % e, file=sys.stderr)
        return 2
    added, changed, removed, readme_stale = diff
    verb = "differs" if a.check else "done"
    print("sync_memory %s: added %d, updated %d, removed %d, README %s" % (verb, len(added), len(changed), len(removed), "stale" if readme_stale else "current"))
    for tag, names in (("added", added), ("updated", changed), ("removed", removed)):
        for n in names:
            print("  %s %s" % (tag, n))
    return 1 if a.check and (added or changed or removed or readme_stale) else 0


if __name__ == "__main__":
    sys.exit(main())
