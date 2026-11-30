# -*- coding: utf-8 -*-
"""gen_index.py -- (re)write docs/bank/INDEX.md from the bank files.   usage: harness bank-index [--root DIR]
Exit 2 on any schema problem (an index built from a broken bank would hide the break)."""
import os
import sys

sys.dont_write_bytecode = True
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import bank_lib as B  # noqa: E402


def main(argv):
    root = B.AG
    if "--root" in argv:
        root = os.path.abspath(argv[argv.index("--root") + 1])
    items, problems = B.load_bank(root)
    if problems:
        print("bank has schema problems, INDEX.md not written:\n  " + "\n  ".join(problems), file=sys.stderr)
        return 2
    text = B.render_index(items, root)
    path = os.path.join(root, "docs", "bank", "INDEX.md")
    with open(path, "w", encoding="utf-8", newline="\n") as f:
        f.write(text + "\n")
    print("wrote %s (%d files)" % (path, len(items)))
    ref_dir = os.path.join(root, "docs", "bank", "references")
    if os.path.isdir(ref_dir):
        ref_path = os.path.join(ref_dir, "INDEX.md")
        with open(ref_path, "w", encoding="utf-8", newline="\n") as f:
            f.write(B.render_ref_index(items, root) + "\n")
        print("wrote %s" % ref_path)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
