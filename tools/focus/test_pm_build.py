import os
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import pm_build
import docs_freshness as dfz
import datetime

GATE = max(dfz.AP.SINCE["backfill"], "20261028")
_a = datetime.datetime.strptime(GATE, "%Y%m%d")
_b = _a + datetime.timedelta(days=1)
DA, DB = _a.strftime("%Y%m%d"), _b.strftime("%Y%m%d")
DA_DASH, DB_DASH = _a.strftime("%Y-%m-%d"), _b.strftime("%Y-%m-%d")
DA_MD = _a.strftime("%m-%d")

RESULT = """# {name}

para

## Result
line: L-01
card: {card}
outcome: success
reason: mechanism is clear
evidence: V
refuted: none

## Owner decisions
- none
"""

PLAIN = ("# B_" + DB + ": title sentence\n\n## Summary\nall pass, target met\n\n## Owner decisions\n- none\n")
FOCUS = ("| ID | Line | Status | Next | Waiting on | Latest report | Detail |\n|---|---|---|---|---|---|---|\n"
         "| L-01 | line one | old status | next step | Owner | OLD_20261020 | [detail](focus/L-01.md) |\n")
DISPATCH = ("# DISPATCH_LOG\n\n## #1  " + DA_DASH + "  → Claude-Sonnet  [manual]  A\n\n```text\nCARD_A_" + DA + ".md\n```\n"
            "\n## #2  " + DB_DASH + "  → Claude-Sonnet  [manual]  B\n\n```text\ndocs/phase3_lineage/CARD_B_" + DB + ".md\n```\n"
            "\n## #3  2026-10-01  → Claude-Sonnet  [manual]  C\n\n```text\nCARD_C_20261001.md\n```\n"
            "\n## #4  " + DB_DASH + "  → Cursor  [run x]  no card here\n")
RUN_LOG = "\t".join(pm_build.RUN_LOG_COLS) + "\n" + "\t".join(["R1", "t", "CARD_A_" + DA] + ["x"] * 10) + "\n"


def write(root, rel, text):
    path = os.path.join(root, rel)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8", newline="\n") as fh:
        fh.write(text)


def tree(extra=None):
    d = tempfile.mkdtemp()
    write(d, ("docs/p2/A_" + DA + ".md"), RESULT.format(name="A_" + DA, card="CARD_A_" + DA))
    write(d, ("docs/p2/B_" + DB + ".md"), PLAIN)
    write(d, "docs/CURRENT_FOCUS.md", FOCUS + ("B_" + DB + "\n"))
    write(d, "docs/focus/WAITING.md", "# W\n")
    write(d, "docs/focus/PARKED.md", "# P\n")
    write(d, "docs/focus/DECIDED.md", "# D\n")
    write(d, "docs/focus/L-01.md", ("# L-01\n- [x] accept A → answer: A_" + DA + "; mechanism read (V)\n"))
    write(d, "docs/DISPATCH_LOG.md", DISPATCH)
    write(d, "docs/RUN_LOG.tsv", RUN_LOG)
    for rel, text in (extra or {}).items():
        write(d, rel, text)
    return d


def rows(text):
    lines = text.rstrip("\n").split("\n")
    head = lines[0].split("\t")
    return [dict(zip(head, ln.split("\t"))) for ln in lines[1:]]


d = tree()
outs = pm_build.outputs(d)
assert outs == pm_build.outputs(d)

status = {r["card"]: r for r in rows(outs["docs/agentenv/CARD_STATUS.tsv"])}
assert set(status) == {"CARD_A_" + DA, "CARD_B_" + DB, "CARD_C_20261001"}, status
assert status["CARD_A_" + DA]["status"] == "accepted" and status["CARD_A_" + DA]["accepted_by"] == "L-01.md:2(V)"
assert status["CARD_A_" + DA]["runs"] == "1" and status["CARD_A_" + DA]["report_result"] == "success"
assert status["CARD_B_" + DB]["status"] == "delivered, not accepted" and status["CARD_B_" + DB]["scope"] == "post"
assert status["CARD_C_20261001"]["status"] == "dispatched, not delivered" and status["CARD_C_20261001"]["scope"] == "pre"

tl = rows(outs["docs/agentenv/TIMELINE.tsv"])
assert [(r["line"], r["report"], r["result"], r["verified"], r["source"]) for r in tl] == [("L-01", "A_" + DA, "success", "V", "report")], tl

cells = pm_build.focus_cells(d)
assert cells == {"L-01": (("success (V) " + DA_MD + ": mechanism is clear"), "A_" + DA)}, cells
row = [l for l in outs["docs/CURRENT_FOCUS.md"].split("\n") if l.startswith("| L-01")][0].split("|")
assert row[3].strip() == ("success (V) " + DA_MD + ": mechanism is clear") and row[6].strip() == "A_" + DA
assert row[2].strip() == "line one" and row[4].strip() == "next step" and row[5].strip() == "Owner"

assert subprocess.run([sys.executable, os.path.join(HERE, "pm_build.py"), "--root", d, "--write"], capture_output=True).returncode == 0
check = subprocess.run([sys.executable, os.path.join(HERE, "pm_build.py"), "--root", d, "--check"], capture_output=True, text=True)
assert check.returncode == 0 and "fresh" in check.stdout, check.stdout
before = open(os.path.join(d, "docs", "agentenv", "CARD_STATUS.tsv"), "rb").read()
subprocess.run([sys.executable, os.path.join(HERE, "pm_build.py"), "--root", d, "--write"], capture_output=True)
assert before == open(os.path.join(d, "docs", "agentenv", "CARD_STATUS.tsv"), "rb").read()
write(d, "docs/CURRENT_FOCUS.md", open(os.path.join(d, "docs", "CURRENT_FOCUS.md"), encoding="utf-8").read().replace("mechanism is clear", "hand edit"))
assert subprocess.run([sys.executable, os.path.join(HERE, "pm_build.py"), "--root", d, "--check"], capture_output=True).returncode == 1

backfill = subprocess.run([sys.executable, os.path.join(HERE, "pm_build.py"), "--root", d, "--backfill"], capture_output=True, text=True)
assert backfill.returncode == 0 and "1 reports" in backfill.stdout, backfill.stdout
again = subprocess.run([sys.executable, os.path.join(HERE, "pm_build.py"), "--root", d, "--backfill"], capture_output=True, text=True)
assert again.returncode == 2 and "--force" in again.stderr
bf = rows(open(os.path.join(d, "scratchpad", "pmauto", "backfill.tsv"), encoding="utf-8").read())
assert bf[0]["report"] == "B_" + DB and bf[0]["result"] == "success" and bf[0]["source"] == "heuristic" and "line" in bf[0]["status"], bf
assert bf[0]["card"] == "CARD_B_" + DB

write(d, "scratchpad/pmauto/backfill.tsv", "\t".join(pm_build.BACKFILL_COLS) + ("\nB_" + DB + "\tL-01\tCARD_B_" + DB + "\tsuccess\treason\tH\t\tleader\tinferred\n"))
tl = rows(pm_build.outputs(d)["docs/agentenv/TIMELINE.tsv"])
assert [(r["report"], r["source"], r["verified"]) for r in tl] == [("A_" + DA, "report", "V"), ("B_" + DB, "backfill:leader", "H")], tl
assert pm_build.focus_cells(d)["L-01"][1] == "B_" + DB

write(d, "scratchpad/pmauto/backfill.tsv", "\t".join(pm_build.BACKFILL_COLS) + ("\nB_" + DB + "\tL-01\tCARD_B_" + DB + "\tsuccess\treason\t?\t\tdraft\tinferred\n"))
assert pm_build.focus_cells(d)["L-01"][1] == "A_" + DA

cited = tree({("docs/p2/OTHER_" + DB + ".md"): "# OTHER\n\ncard `docs/phase3_lineage/CARD_C_20261001.md`\n",
              "docs/focus/L-01.md": ("# L-01\n- [x] accept A → answer: A_" + DA + ("; mechanism read (V)\n- [ ] B_" + DB + " to accept\nOTHER_" + DB + " read\n"))})
st = {r["card"]: r for r in pm_build.card_status(cited, pm_build.timeline(cited, pm_build.line_ids(cited)))}
assert st["CARD_C_20261001"]["reports"] == "OTHER_" + DB and st["CARD_C_20261001"]["status"] == "presumed accepted", st["CARD_C_20261001"]
assert st["CARD_B_" + DB]["status"] == "delivered, not accepted", st["CARD_B_" + DB]
assert st["CARD_A_" + DA]["status"] == "accepted"
arch = tree({"docs/focus/L-01.md": ("# L-01\n- [x] accept A → answer: A_" + DA + "; mechanism read (V)\n- [x] CARD_C_20261001 → answer: archived, not delivered, no rerun (V)\n")})
st = {r["card"]: r for r in pm_build.card_status(arch, pm_build.timeline(arch, pm_build.line_ids(arch)))}
assert st["CARD_C_20261001"]["status"] == "archived" and st["CARD_A_" + DA]["status"] == "accepted", st

write(d, "scratchpad/pmauto/backfill.tsv", "\t".join(pm_build.BACKFILL_COLS) + ("\nB_" + DB + "\tL-01\n"))
bad = subprocess.run([sys.executable, os.path.join(HERE, "pm_build.py"), "--root", d], capture_output=True, text=True)
assert bad.returncode == 2 and "columns" in bad.stderr, bad.stderr
write(d, "scratchpad/pmauto/backfill.tsv", "\t".join(pm_build.BACKFILL_COLS) + ("\nB_" + DB + "\tL-77\tc\tsuccess\tr\tV\t\tleader\tinferred\n"))
assert subprocess.run([sys.executable, os.path.join(HERE, "pm_build.py"), "--root", d], capture_output=True).returncode == 2
os.remove(os.path.join(d, "scratchpad", "pmauto", "backfill.tsv"))

broken = tree({("docs/p2/A_" + DA + ".md"): RESULT.format(name="A", card="CARD_A_" + DA).replace("outcome: success", "outcome: success (roughly)")})
res = subprocess.run([sys.executable, os.path.join(HERE, "pm_build.py"), "--root", broken], capture_output=True, text=True)
assert res.returncode == 2 and "invalid" in res.stderr, res.stderr
nolog = tree({"docs/DISPATCH_LOG.md": "nothing\n"})
assert subprocess.run([sys.executable, os.path.join(HERE, "pm_build.py"), "--root", nolog], capture_output=True).returncode == 2
badrun = tree({"docs/RUN_LOG.tsv": "wrong header\n"})
assert subprocess.run([sys.executable, os.path.join(HERE, "pm_build.py"), "--root", badrun], capture_output=True).returncode == 2

stub = tree({"tools/focus/pm_build.py": ("def focus_cells(ag):\n    return {'L-01': ('S', 'R_" + DA + "')}\n")})
sys.modules.pop("pm_build")
found = dfz.generated_cell_findings(stub)
assert len(found) == 1 and "generated columns" in found[0], found
write(stub, "docs/CURRENT_FOCUS.md", FOCUS.replace("old status", "S").replace("OLD_20261020", "R_" + DA))
sys.modules.pop("pm_build")
assert dfz.generated_cell_findings(stub) == []

print("test_pm_build: all pass")
