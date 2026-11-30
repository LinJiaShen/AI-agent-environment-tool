# -*- coding: utf-8 -*-
"""restamp.py -- re-record the code_refs shas of ARC / TRB files after you have UPDATED their text to match the changed code.

usage: harness restamp ARC-0003 [TRB-0007 ...]      (or --all)   [--root DIR]
Only run this after reading the new code and fixing the prose: restamping is the statement 'this file still describes the code as it is now'.
Exit 2 (nothing written for that file) when a referenced file/function is gone, ambiguous, or the function map is behind the code
(then run `python tools/funcmap/funcmap.py build`, re-read, and restamp)."""
import os
import sys

sys.dont_write_bytecode = True
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import bank_lib as B  # noqa: E402


def restamp_item(it, root):
    """-> (new_text or None, problems list, changed count)"""
    with open(it["_path"], "rb") as f:
        raw = f.read().decode("utf-8-sig")
    eol = "\r\n" if "\r\n" in raw else "\n"
    lines = raw.split(eol)
    problems, changed = [], 0
    for i, ln in enumerate(lines):
        if not ln.startswith("  - "):
            continue
        item = ln[4:].strip()
        if item not in it["code_refs"]:
            continue
        path, func, old = B.parse_ref(item)
        new, note = B.current_ref_sha(path, func, root)
        if new is None:
            problems.append("%s: %s -> %s" % (it["id"], item, note))
            continue
        if new != old:
            lines[i] = "  - %s%s@%s" % (path, ("::" + func) if func else "", new)
            changed += 1
    return (eol.join(lines) if not problems else None), problems, changed


def main(argv):
    root = B.AG
    if "--root" in argv:
        k = argv.index("--root")
        root = os.path.abspath(argv[k + 1])
        argv = argv[:k] + argv[k + 2:]
    ids = [a for a in argv if not a.startswith("--")]
    if not ids and "--all" not in argv:
        print(__doc__, file=sys.stderr)
        return 2
    items, problems = B.load_bank(root)
    if problems:
        print("bank has schema problems:\n  " + "\n  ".join(problems), file=sys.stderr)
        return 2
    by_id = dict((it["id"], it) for it in items)
    todo = [it for it in items if it.get("code_refs")] if "--all" in argv else []
    for i in ids:
        if i not in by_id:
            print("unknown id %s" % i, file=sys.stderr)
            return 2
        todo.append(by_id[i])
    rc = 0
    for it in todo:
        text, probs, n = restamp_item(it, root)
        if probs:
            print("NOT restamped %s:\n  %s" % (it["id"], "\n  ".join(probs)), file=sys.stderr)
            rc = 2
            continue
        if n:
            with open(it["_path"], "w", encoding="utf-8", newline="") as f:
                f.write(text)
        print("%s: %d code_ref(s) restamped" % (it["id"], n))
    try:                                                   # ARC files feed the code map's source hash: keep it in step
        import importlib.util
        if os.path.isfile(os.path.join(root, "docs", "bank", "codemap.html")):
            spec = importlib.util.spec_from_file_location("codemap_build", os.path.join(root, "tools", "codemap", "build.py"))
            cm = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(cm)
            print("codemap rebuilt: %s" % (cm.build(root)[1],))
    except Exception as e:                                 # noqa: BLE001
        print("codemap NOT rebuilt (%s); run: python tools/codemap/build.py" % e, file=sys.stderr)
        rc = rc or 2
    return rc


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
