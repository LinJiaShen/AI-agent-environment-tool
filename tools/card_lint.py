import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import agent_paths as AP

ROOT = AP.AG

QUOTED_NEGATIVE = re.compile(r"\(P\d+:[^)]*\)")
PREFIX_COUNT = re.compile(r"\bfirst\s+(\d+|N)\b", re.I)
N_DEFINITION = re.compile(r"\bN\s*(?:is fixed at|=)\s*(\d+)")
PAREN = re.compile(r"\(([^)]*)\)")
SCOPE_WORD = re.compile(r"^(?:covering|including|incl\.?)\s*", re.I)
RANGE_ITEM = re.compile(r"([A-Za-z]+)(\d+)\s*[–\-~]\s*(?:\1)?(\d+)")
SEED_SUM = re.compile(r"=\s*(\d+)\s*runs?\b")
SEED_TOKEN = re.compile(r"seeds?\s*((?:\d+[,\s]*(?:\([^)]*\))?[,\s]*)+)")
AGGREGATE = re.compile(r"\b(?:max(?:imum)?|min(?:imum)?|mean|average|median|std|standard deviation|swing)\b", re.I)
DEGRADED = re.compile(r"\bdegraded\b", re.I)
SUCCESS = re.compile(r"\bsuccess(?:ful)?\b", re.I)
REQUIRED_READING = re.compile(r"required reading|\bT1\b", re.I)
REPORT_REF = re.compile(r"docs/p2/[\w\-.]+\.md")
CARD_LINES_P90 = 54
WRITES_FROM = "20261201"
CARD_DATE = re.compile(r"_(\d{8})\.md$")
WRITES_LINE = re.compile(r"^\s*WRITES:\s*(.*)$")
CODE_VERB = r"\b(?:modif|chang|edit|implement|refactor|patch|rewrit|fix)\w*"
NEGATED_CODE_TASK = re.compile(r"\b(?:no|not|never|without)\b[^\n,.;]{0,12}(?:\bcode\b|" + CODE_VERB + r")", re.I)
CODE_TASK = re.compile(CODE_VERB + r"[^\n.]{0,20}\b(?:code|function|source|file)s?\b|\bread\b[^\n.]{0,12}\b(?:source|code)\b|\bline by line\b", re.I)
CODE_POINTER = re.compile(r"[\w/\\.\-]+\.(?:c|h|cpp|py|sh|yaml|ps1):\d+|\b\w+\.(?:c|h|cpp|py|sh)\b[^\n]{0,12}\bline\s*\d+|\b[A-Za-z_]\w*\(\)|`[A-Za-z_][A-Za-z0-9_]*_[A-Za-z0-9_]+`|\b[a-z]+_[a-z0-9]+_[a-z0-9_]+\b")


def clean(line):
    return QUOTED_NEGATIVE.sub("", line)


def count_items(text):
    total = 0
    for part in re.split(r"[+,]", text):
        part = part.strip()
        if not part:
            continue
        m = RANGE_ITEM.search(part)
        total += int(m.group(3)) - int(m.group(2)) + 1 if m else 1
    return total


def rule_count_scope(lines):
    out = []
    has_prefix = any(PREFIX_COUNT.search(clean(l)) for l in lines)
    for i, raw in enumerate(lines, 1):
        line = clean(raw)
        nd = N_DEFINITION.search(line)
        if nd:
            n = int(nd.group(1))
            for p in PAREN.findall(line[nd.end():]):
                if not SCOPE_WORD.match(p.strip()):
                    continue
                items = count_items(SCOPE_WORD.sub("", p.strip()))
                if items != n:
                    out.append(("FAIL", "R1", i, "N=%d but the brackets list %d items: %s" % (n, items, p)))
                if has_prefix and re.search(r"\d{4,}", p):
                    out.append(("CHECK", "R1", i, "'first N' is a prefix, but the brackets name specific ids (%s); check by hand that they are exactly the first N (some may not be at the start)" % p))
        m = SEED_SUM.search(line)
        if m and "seed" in line:
            declared = int(m.group(1))
            body = line[:m.start()]
            seeds = 0
            for sm in SEED_TOKEN.finditer(body):
                seeds += len(re.findall(r"\d+", re.sub(r"\([^)]*\)", "", sm.group(1))))
            if seeds and seeds != declared:
                out.append(("FAIL", "R1", i, "declares %d runs but lists %d seeds" % (declared, seeds)))
    return out


def degraded_rows(report_path):
    rows = []
    with open(report_path, encoding="utf-8") as fh:
        for n, l in enumerate(fh, 1):
            if DEGRADED.search(l) and l.lstrip().startswith("|"):
                rows.append((n, l.strip()[:70]))
    return rows


def rule_population(lines, text):
    out = []
    agg_lines = [i for i, l in enumerate(lines, 1) if AGGREGATE.search(clean(l)) and SUCCESS.search(clean(l)) and not l.startswith("#")]
    if not agg_lines or DEGRADED.search(text):
        return out
    required = " ".join(l for l in lines if REQUIRED_READING.search(l))
    for rel in sorted(set(REPORT_REF.findall(required))):
        path = os.path.join(ROOT, rel)
        if not os.path.exists(path):
            out.append(("CHECK", "R3", agg_lines[0], "cited report does not exist, cannot look for degraded samples: %s" % rel))
            continue
        rows = degraded_rows(path)
        if rows:
            out.append(("FAIL", "R3", agg_lines[0], "the criterion population (extremes or swing of the successful seeds) contains known degraded samples that are neither excluded nor reported apart; %s line %d: %s" % (rel, rows[0][0], rows[0][1])))
    return out


def rule_length(lines):
    n = sum(1 for l in lines if l.strip())
    if n > CARD_LINES_P90:
        return [("WARN", "R4", 1, "the card has %d non-blank lines, above the P90 of existing cards (%d); long instructions lower the success rate, shorten it" % (n, CARD_LINES_P90))]
    return []


def rule_code_pointer(text):
    if not CODE_TASK.search(NEGATED_CODE_TASK.sub("", text)):
        return []
    if CODE_POINTER.search(text):
        return []
    return [("CHECK", "R5", 1, "the card asks to change or read code but points to no file:line or function name; add the places to change or read")]


def card_date(path):
    m = CARD_DATE.search(os.path.basename(path or ""))
    return m.group(1) if m else None


def card_writes(text):
    for line in text.splitlines():
        m = WRITES_LINE.match(line)
        if m:
            return [g.strip().strip("`") for g in re.split(r",", m.group(1)) if g.strip()]
    return None


def glob_regex(pattern):
    p = pattern.replace("\\", "/")
    parts, i = [], 0
    while i < len(p):
        if p.startswith("**/", i):
            parts.append("(?:.*/)?")
            i += 3
        elif p.startswith("**", i):
            parts.append(".*")
            i += 2
        elif p[i] == "*":
            parts.append("[^/]*")
            i += 1
        elif p[i] == "?":
            parts.append("[^/]")
            i += 1
        else:
            parts.append(re.escape(p[i]))
            i += 1
    return re.compile("".join(parts) + r"\Z", re.I if os.name == "nt" else 0)


def writes_allow(globs, *candidates):
    return any(glob_regex(g).match(c.replace("\\", "/")) for g in globs for c in candidates if c)


def rule_writes(text, path):
    date = card_date(path)
    if date is None or date < WRITES_FROM:
        return []
    globs = card_writes(text)
    if globs is None:
        return [("FAIL", "R6", 1, "a card dated %s or later has no `WRITES:` line; list the file globs this card will write, e.g. `WRITES: docs/reports/<report>.md, scratch/<card>/**`; a project commit tool can refuse paths outside this list" % WRITES_FROM)]
    if not globs:
        return [("FAIL", "R6", 1, "the `WRITES:` line is empty; list at least one file glob")]
    too_broad = [g for g in globs if g.strip("/") in ("*", "**") or ".." in g.split("/")]
    if too_broad:
        return [("FAIL", "R6", 1, "`WRITES:` has a glob that is too broad or contains `..` (%s); the declaration must be able to keep files outside the card out" % ", ".join(too_broad))]
    return []


def enabled_rules():
    return ["R1"] + [r for r in ("R3",) if r in AP.CARD_LINT_RULES] + ["R4", "R5", "R6"]


def rules_label():
    return ", ".join(enabled_rules())


def lint_text(text, path=None):
    lines = text.splitlines()
    out = rule_count_scope(lines)
    if "R3" in AP.CARD_LINT_RULES:
        out += rule_population(lines, text)
    return out + rule_length(lines) + rule_code_pointer(text) + rule_writes(text, path)


def lint_file(path):
    with open(path, encoding="utf-8") as fh:
        text = fh.read()
    return lint_text(text, path)


def main():
    if len(sys.argv) < 2:
        sys.exit("usage: card_lint.py CARD.md [...]")
    sys.stdout.reconfigure(encoding="utf-8")
    failed = False
    for path in sys.argv[1:]:
        res = lint_file(path)
        if not res:
            print("OK    %s (mechanically checked %s; nothing found beyond the 'check by hand' items, which does not mean the card is right)" % (os.path.basename(path), rules_label()))
        for level, rule, line, msg in res:
            print("%-5s %s %s:%d %s" % (level, rule, os.path.basename(path), line, msg))
            failed = failed or level == "FAIL"
    sys.exit(1 if failed else 0)


if __name__ == "__main__":
    main()
