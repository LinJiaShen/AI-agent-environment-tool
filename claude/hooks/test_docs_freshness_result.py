import os
import sys
import datetime
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import docs_freshness as dfz

GATE = dfz.RESULT_SECTION_SINCE
NEW_DATE = GATE
OLD_DATE = (datetime.datetime.strptime(GATE, "%Y%m%d") - datetime.timedelta(days=1)).strftime("%Y%m%d")

GOOD_TEMPLATE = """# R title

first paragraph

## Result
line: L-01
card: CARD_NEW_@NEW@
outcome: failure
reason: the solver erased the threshold
evidence: V
refuted: PAT-0001

## Owner decisions
- none
"""

GOOD = GOOD_TEMPLATE.replace("@NEW@", NEW_DATE)

ROWS = "| ID | Line |\n|---|---|\n| L-01 | line one |\n"
WAITING = "# W\n"
PARKED = "# P\n"
DECIDED = "# D\n"


def write(path, text):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8", newline="\n") as fh:
        fh.write(text)


def tree(report_name, report_text):
    d = tempfile.mkdtemp()
    write(os.path.join(d, "docs", "p2", report_name), report_text)
    write(os.path.join(d, "docs", "agentenv", "REPORT_INDEX.tsv"), report_name)
    write(os.path.join(d, "docs", "CURRENT_FOCUS.md"), "see %s\n" % report_name[:-3] + ROWS)
    write(os.path.join(d, "docs", "focus", "WAITING.md"), WAITING)
    write(os.path.join(d, "docs", "focus", "PARKED.md"), PARKED)
    write(os.path.join(d, "docs", "focus", "DECIDED.md"), DECIDED)
    return d


def result_problems(text, name="NEW_%s.md" % NEW_DATE):
    return [f for f in dfz.findings(tree(name, text)) if "Result" in f and "Owner decisions" not in f]


assert result_problems(GOOD) == [], result_problems(GOOD)

assert result_problems(GOOD.replace("## Result\n", "## Conclusion\n"))
wrong_section = GOOD.replace("## Result\n", "## What we did\n")
p = result_problems(wrong_section)
assert len(p) == 1 and "another section" in p[0], p

bracketed = result_problems(GOOD.replace("outcome: failure", "outcome: failure (partly, see below)"))
assert len(bracketed) == 1 and "brackets" in bracketed[0], bracketed
assert result_problems(GOOD.replace("evidence: V", "evidence: V (this round)"))
assert result_problems(GOOD.replace("outcome: failure", "outcome: passed"))

for key in ("line", "card", "reason", "evidence", "refuted"):
    stripped = "\n".join(l for l in GOOD.split("\n") if not l.startswith(key + ":"))
    p = result_problems(stripped)
    assert len(p) == 1 and "missing key `%s`" % key in p[0], (key, p)

assert result_problems(GOOD.replace("line: L-01", "line: L-99"))
assert result_problems(GOOD.replace("card: CARD_NEW_" + NEW_DATE, "card: NEW"))
assert result_problems(GOOD.replace("reason: the solver erased the threshold", "reason:"))
assert result_problems(GOOD.replace("evidence: V\n", "evidence: V\nevidence: H\n"))

assert result_problems("# old\n\nno section\n", "OLD_%s.md" % OLD_DATE) == []
assert result_problems("# new\n\nno section\n", "NEW_%s.md" % NEW_DATE)
missing = result_problems("# new\n\nno section\n", "NEW_%s.md" % NEW_DATE)
assert len(missing) == 1 and "Fix:" in missing[0], missing
for key in dfz.RESULT_KEYS:
    assert "`%s: " % key in missing[0], (key, missing)
assert "Fix:" in dfz.parse_result("", None)[1][0]

kv, errs = dfz.parse_result(GOOD, {"L-01"})
assert errs == [] and kv["outcome"] == "failure" and kv["refuted"] == "PAT-0001", (kv, errs)
kv, errs = dfz.parse_result("", None)
assert errs and kv == {}

print("test_docs_freshness_result: all pass")
