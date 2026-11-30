#!/usr/bin/env python3
"""dlog_assert.py <expected_last_number>   -- assert that the last entry of docs/DISPATCH_LOG.md is #<expected_last_number>.
Run before a dispatch so that two concurrent dispatches do not take the same number (the card step is: assert, dispatch, then
python docs/phase3_lineage/tools/dispatch_log_sync.py).  Read-only.  Exit 0 = match, 1 = mismatch, 2 = usage/log problem."""
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import agent_paths as AP

LOG = AP.DISPATCH_LOG


def last_number(path):
    nums = []
    with open(path, encoding="utf-8", errors="strict", newline="") as f:
        for line in f:
            m = re.match(r"^## #(\d+)\b", line)
            if m:
                nums.append(int(m.group(1)))
    if not nums:
        raise ValueError("no '## #N' entries found in %s" % path)
    return max(nums)


def main(argv):
    if len(argv) != 2 or not argv[1].isdigit():
        sys.stderr.write(__doc__ + "\n")
        return 2
    try:
        last = last_number(LOG)
    except Exception as e:
        sys.stderr.write("dlog_assert: cannot read log: %s\n" % e)
        return 2
    want = int(argv[1])
    if last != want:
        sys.stderr.write("dlog_assert: MISMATCH: log ends at #%d, you expected #%d - someone dispatched in between; re-read the log\n" % (last, want))
        return 1
    print("dlog_assert: OK, log ends at #%d; your next dispatch will be #%d" % (last, last + 1))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
