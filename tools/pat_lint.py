import argparse
import difflib
import itertools
import json
import os
import re
import sys

sys.dont_write_bytecode = True
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(HERE, "..", "claude", "hooks"))
import pat_router

try:
    import re._parser as SRE
except ImportError:
    import sre_parse as SRE

KNOWN_ACTIONS = ("block", "remind", "enforced", "none")
SUFFIXES = ("", "_b")
WITNESS_CAP = 24
COMBO_CAP = 200
NEGATION = re.compile(r"\bnever\b|\bdo not\b|\bdon't\b|\bmust not\b|\bnot\b|\bno\b|\bwithout\b", re.I)
CLAUSE_SPLIT = re.compile(r"[;,:\n]|\s/\s")
PAT_ID = re.compile(r"PAT-\d{4}")
MIN_COMMON = 5
MIN_COMMON_SHARE = 0.6
CLASS_CHARS = {"CATEGORY_DIGIT": "0", "CATEGORY_NOT_DIGIT": "a", "CATEGORY_SPACE": " ", "CATEGORY_NOT_SPACE": "a", "CATEGORY_WORD": "a", "CATEGORY_NOT_WORD": "/"}
NEGATED_CANDIDATES = "x0 /_a"


def class_member_chars(items):
    chars = []
    for op, arg in items:
        if op == SRE.LITERAL:
            chars.append(chr(arg))
        elif op == SRE.RANGE:
            chars.append(chr(arg[0]))
        elif op == SRE.CATEGORY:
            chars.append(CLASS_CHARS.get(str(arg), "a"))
    return chars


def class_options(items):
    if any(op == SRE.NEGATE for op, _ in items):
        members = [i for i in items if i[0] != SRE.NEGATE]
        for cand in NEGATED_CANDIDATES:
            if not re.fullmatch(class_source(members), cand):
                return [cand]
        return ["x"]
    return class_member_chars(items)[:3] or ["a"]


def class_source(members):
    parts = []
    for op, arg in members:
        if op == SRE.LITERAL:
            parts.append(re.escape(chr(arg)))
        elif op == SRE.RANGE:
            parts.append("%s-%s" % (re.escape(chr(arg[0])), re.escape(chr(arg[1]))))
        elif op == SRE.CATEGORY:
            parts.append({"CATEGORY_DIGIT": r"\d", "CATEGORY_NOT_DIGIT": r"\D", "CATEGORY_SPACE": r"\s", "CATEGORY_NOT_SPACE": r"\S", "CATEGORY_WORD": r"\w", "CATEGORY_NOT_WORD": r"\W"}.get(str(arg), r"\w"))
    return "[" + "".join(parts) + "]"


def sequence_witnesses(sequence):
    results = [""]
    for op, arg in sequence:
        options = item_options(op, arg)
        results = [r + o for r in results for o in options][:WITNESS_CAP]
    return results


def item_options(op, arg):
    if op == SRE.LITERAL:
        return [chr(arg)]
    if op == SRE.NOT_LITERAL:
        return ["y" if arg == ord("x") else "x"]
    if op == SRE.ANY:
        return ["a"]
    if op == SRE.IN:
        return class_options(arg)
    if op == SRE.BRANCH:
        return [w for sub in arg[1] for w in sequence_witnesses(sub)][:WITNESS_CAP]
    if op == SRE.SUBPATTERN:
        return sequence_witnesses(arg[-1])
    if op in (SRE.MAX_REPEAT, SRE.MIN_REPEAT):
        low, high, sub = arg
        base = sequence_witnesses(sub)
        counts = sorted({low, 1 if high >= 1 else 0} if low == 0 else {low})
        return [b * c for b in base for c in counts][:WITNESS_CAP]
    if op == SRE.AT and arg == SRE.AT_BOUNDARY:
        return [" "]
    return [""]


def witnesses(regex, flags=0):
    found = []
    for w in sequence_witnesses(SRE.parse(regex)):
        if w not in found and re.search(regex, w, flags):
            found.append(w)
    return found


def tools_overlap(tools_a, tools_b):
    for w in witnesses(tools_a):
        if re.fullmatch(tools_b, w):
            return w
    for w in witnesses(tools_b):
        if re.fullmatch(tools_a, w):
            return w
    return None


def field_value(field, combo):
    if field in combo:
        return combo[field]
    if field != "any" and "any" in combo:
        return combo["any"]
    if field == "any":
        return " ".join(combo.values())
    return None


def conditions_hold(conds, combo):
    for field, regex in conds:
        value = field_value(field, combo)
        if value is not None and not re.search(regex, value, re.I):
            return False
    return True


def combos_of(conds):
    fields = sorted({f for f, _ in conds})
    per_field = []
    for f in fields:
        merged = []
        for fld, rx in conds:
            if fld == f:
                merged += [w for w in witnesses(rx, re.I) if w not in merged]
        per_field.append(merged or [""])
    return [dict(zip(fields, values)) for values in itertools.islice(itertools.product(*per_field), COMBO_CAP)]


def shared_input(rule_a, rule_b):
    for first, second in ((rule_a, rule_b), (rule_b, rule_a)):
        for combo in combos_of(first["conds"]):
            if conditions_hold(second["conds"], combo):
                return combo
    return None


def overlap(rule_a, rule_b):
    tool = tools_overlap(rule_a["tools"], rule_b["tools"])
    if tool is None:
        return None
    combo = shared_input(rule_a, rule_b)
    if combo is None:
        return None
    return tool, combo


def clauses(rule_text):
    out = []
    for raw in CLAUSE_SPLIT.split(rule_text):
        raw = raw.strip()
        if not raw:
            continue
        negated = bool(NEGATION.search(raw))
        subject = re.sub(r"\s+", "", NEGATION.sub("", raw)).lower()
        if len(subject) >= MIN_COMMON:
            out.append((negated, subject, raw))
    return out


def same_subject(subject_a, subject_b):
    match = difflib.SequenceMatcher(None, subject_a, subject_b, autojunk=False).find_longest_match(0, len(subject_a), 0, len(subject_b))
    return match.size >= MIN_COMMON and match.size >= MIN_COMMON_SHARE * min(len(subject_a), len(subject_b))


def opposite_clauses(rule_a, rule_b):
    for neg_a, subj_a, raw_a in clauses(rule_a["rule"]):
        for neg_b, subj_b, raw_b in clauses(rule_b["rule"]):
            if neg_a != neg_b and same_subject(subj_a, subj_b):
                return (neg_a, raw_a), (neg_b, raw_b)
    return None


def collect_rules(pat_dir):
    rules, problems = [], []
    for fn in sorted(os.listdir(pat_dir)):
        if not (fn.startswith("PAT-") and fn.endswith(".md")):
            continue
        try:
            meta = pat_router.parse_pat(os.path.join(pat_dir, fn))
        except Exception as e:
            problems.append("PAT-LINT BAD %s: %s" % (fn, e))
            continue
        if meta.get("status") != "active":
            continue
        pat_id = meta.get("id", fn[:8])
        for suffix in SUFFIXES:
            trigger = meta.get("trigger" + suffix, "")
            if not trigger or trigger == "none":
                continue
            action = meta.get("action" + suffix, "")
            if action not in KNOWN_ACTIONS:
                problems.append("PAT-LINT BAD %s trigger%s: action %r is not one of %s, so no hook ever applies it. Fix: set action%s to one of them" % (pat_id, suffix, action, "/".join(KNOWN_ACTIONS), suffix))
                continue
            try:
                tools, conds = pat_router.parse_trigger(trigger)
            except Exception as e:
                problems.append("PAT-LINT BAD %s trigger%s: %s. Fix: write `Tool|Tool :: field~regex` with field in cmd/path/content/any" % (pat_id, suffix, e))
                continue
            rules.append({"pat": pat_id, "suffix": suffix, "action": action, "tools": tools, "conds": conds, "trigger": trigger,
                          "rule": meta.get("rule" + suffix) or meta.get("rule", "")})
    return rules, problems


def conflict_findings(rules):
    findings = []
    for a, b in itertools.combinations(rules, 2):
        if a["pat"] == b["pat"] and a["suffix"] == b["suffix"]:
            continue
        if a["pat"] != b["pat"] and (b["pat"] in PAT_ID.findall(a["rule"]) or a["pat"] in PAT_ID.findall(b["rule"])):
            continue
        shared = overlap(a, b)
        if shared is None:
            continue
        opposite = opposite_clauses(a, b)
        if opposite is None:
            continue
        (neg_a, raw_a), (neg_b, raw_b) = opposite
        tool, combo = shared
        sample = ", ".join("%s=%r" % kv for kv in sorted(combo.items())) or "any input"
        pair = "|".join(sorted({a["pat"], b["pat"]}))
        findings.append((pair, "PAT-LINT CONFLICT %s (trigger%s, %s) vs %s (trigger%s, %s): both fire on tool %s with %s\n"
                         "  %s says %s: %r\n  %s says %s: %r\n"
                         "  Fix: narrow one trigger so the two stop overlapping, or reword one rule so both ask for the same thing; if one rule is meant as the exception, name the other PAT id in its rule text" % (
                             a["pat"], a["suffix"], a["action"], b["pat"], b["suffix"], b["action"], tool, sample,
                             a["pat"], "NOT" if neg_a else "DO", raw_a, b["pat"], "NOT" if neg_b else "DO", raw_b)))
    return findings


def load_known(path):
    if not path:
        return {}
    with open(path, encoding="utf-8") as f:
        data = json.load(f)
    pairs = data.get("pairs")
    if not isinstance(pairs, dict) or any(not isinstance(v, str) or not v.strip() for v in pairs.values()):
        raise ValueError("%s: need {\"pairs\": {\"PAT-A|PAT-B\": \"reason\"}} with a reason for every pair" % path)
    return pairs


def lint(pat_dir, known_file=None):
    rules, problems = collect_rules(pat_dir)
    known = load_known(known_file)
    found = conflict_findings(rules)
    new = [text for pair, text in found if pair not in known]
    acknowledged = [pair for pair, _ in found if pair in known]
    stale = sorted(set(known) - {pair for pair, _ in found})
    lines = list(problems) + new
    lines += ["PAT-LINT STALE known pair %s no longer conflicts. Fix: remove it from %s" % (p, os.path.basename(known_file)) for p in stale]
    summary = "pat-lint: %d active rule triggers in %s, %d new conflict(s), %d known pair(s) acknowledged, %d bad trigger(s), %d stale known" % (
        len(rules), pat_dir, len(new), len(acknowledged), len(problems), len(stale))
    return lines, summary


def main(argv):
    ap = argparse.ArgumentParser(prog="pat-lint")
    ap.add_argument("--pat-dir", default=pat_router.PAT_DIR)
    ap.add_argument("--known", default=None, help="JSON file {\"pairs\": {\"PAT-A|PAT-B\": reason}} of conflicts already handed to the owner")
    a = ap.parse_args(argv)
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    try:
        lines, summary = lint(a.pat_dir, a.known)
    except (OSError, ValueError) as e:
        print("pat-lint: %s" % e, file=sys.stderr)
        return 2
    for line in lines:
        print(line)
    print(summary)
    return 1 if lines else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
