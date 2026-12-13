import collections
import difflib
import json
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import hook_metrics

sys.dont_write_bytecode = True
HERE = os.path.dirname(os.path.abspath(__file__))
ALLOW_FILE = os.environ.get("COMMENT_BUDGET_ALLOW_FILE") or os.path.join(os.environ.get("AGENT_STATE_DIR") or HERE, "ALLOW_COMMENT")
EDIT_TOOLS = ("Edit", "Write", "MultiEdit")
FAMILY_BY_EXTENSION = {".c": "c", ".h": "c", ".cpp": "c", ".hpp": "c", ".cc": "c", ".js": "c",
                       ".py": "py", ".sh": "sh", ".ps1": "ps"}
STRING_RULES = {
    "c": {'"': ("\\", False), "'": ("\\", False), "`": ("\\", True)},
    "py": {'"': ("\\", False), "'": ("\\", False)},
    "sh": {'"': ("\\", True), "'": (None, True)},
    "ps": {'"': ("`", True), "'": (None, True)},
}
BANNER_COMMENT_PATTERNS = (re.compile(r"^//\s*-{3,}"), re.compile(r"^//\s*#ifndef\s+\w+"))
CODING_DECLARATION = re.compile(r"^#.*coding[:=]\s*[-\w.]+")
WHITELIST_TAG = re.compile(r"^(?://+|#+|/\*+)\s*(?:UNIT|ICD|REF|CONST):\s+\S")
WHITELIST_MAX_WIDTH = 100
SYNC_TAG = re.compile(r"^(?://+|#+|/\*+)\s*CONST:\s")
WHITELIST_RULE = ("New comments must be a single line of at most %d characters starting with UNIT: / ICD: / REF: / CONST: (unit or frame / wire or field definition / formula, paper or datasheet source / origin of a magic number); "
                  "say everything else through function and variable naming; when you change code, delete or rewrite the old comments next to it (CONST: included)." % WHITELIST_MAX_WIDTH)
STRING_PREFIX_ONLY = re.compile(r"^\s*[rRbBuUfF]{0,2}$")
HASH_COMMENT_PREDECESSORS = " \t\n;|&("
CONTEXT_LINES = 1
MAX_QUOTED_COMMENTS = 3
MAX_QUOTED_WIDTH = 80
STYLE_QUOTE_NAMING = "Coding style: let function and variable naming carry the intent; before writing a comment, ask whether a better name makes it unnecessary."
STYLE_QUOTE_SYNC = "Coding style: when a code change makes an existing comment wrong, fix the comment in the same change."
BYPASS_HINT = "Leader/%s bypass: create .agent_state/ALLOW_COMMENT (write the reason inside, delete it when done)."

Line = collections.namedtuple("Line", "code comment has_comment exempt")


def normalize_newlines(text):
    return text.replace("\r\n", "\n")


def comment_start(text, index, family):
    if family == "c":
        if text.startswith("//", index):
            return "line", ""
        if text.startswith("/*", index):
            return "block", "*/"
    elif family == "py":
        if text[index] == "#":
            return "line", ""
    else:
        if family == "ps" and text.startswith("<#", index):
            return "block", "#>"
        if text[index] == "#" and (index == 0 or text[index - 1] in HASH_COMMENT_PREDECESSORS):
            return "line", ""
    return None


def find_string_end(text, start, quote, triple, escape_char, multiline):
    closer = quote * 3 if triple else quote
    index = start + len(closer)
    while index < len(text):
        char = text[index]
        if escape_char and char == escape_char:
            index += 2
            continue
        if text.startswith(closer, index):
            return index + len(closer)
        if char == "\n" and not (triple or multiline):
            return index
        index += 1
    return len(text)


def end_of_line(text, index):
    found = text.find("\n", index)
    return len(text) if found == -1 else found


def is_docstring_statement(text, start, end, depth):
    line_start = text.rfind("\n", 0, start) + 1
    continued = line_start >= 2 and text[line_start - 2] == "\\"
    if depth > 0 or continued or not STRING_PREFIX_ONLY.match(text[line_start:start]):
        return False
    rest = text[end:end_of_line(text, end)].strip()
    return rest == "" or rest.startswith("#")


def split_pieces(text, family):
    pieces = []
    pending_start = 0
    depth = 0
    index = 0
    rules = STRING_RULES[family]

    def flush(upto):
        nonlocal depth, pending_start
        chunk = text[pending_start:upto]
        if chunk:
            pieces.append(("code", chunk))
            if family == "py":
                depth = max(0, depth + sum(chunk.count(c) for c in "([{") - sum(chunk.count(c) for c in ")]}"))
        pending_start = upto

    while index < len(text):
        char = text[index]
        found = comment_start(text, index, family)
        if found:
            kind, closer = found
            if kind == "line":
                end = end_of_line(text, index)
            else:
                close_at = text.find(closer, index + 2)
                end = len(text) if close_at == -1 else close_at + len(closer)
            flush(index)
            pieces.append(("comment", text[index:end]))
            index = pending_start = end
            continue
        if family == "ps" and text.startswith(("@'", '@"'), index):
            terminator = "\n" + text[index + 1] + "@"
            close_at = text.find(terminator, index + 2)
            index = len(text) if close_at == -1 else close_at + len(terminator)
            continue
        if char in rules:
            escape_char, multiline = rules[char]
            triple = family == "py" and text.startswith(char * 3, index)
            end = find_string_end(text, index, char, triple, escape_char, multiline)
            flush(index)
            if family == "py" and is_docstring_statement(text, index, end, depth):
                pieces.append(("comment", text[index:end]))
                pending_start = end
            index = end
            continue
        index += 1
    flush(len(text))
    return pieces


def build_lines(pieces):
    codes, comments, has_comment, banner = [[]], [[]], [False], [False]
    for kind, piece in pieces:
        first = len(codes) - 1
        for position, part in enumerate(piece.split("\n")):
            if position:
                codes.append([])
                comments.append([])
                has_comment.append(False)
                banner.append(False)
            if kind == "comment":
                comments[-1].append(part)
                has_comment[-1] = True
            else:
                codes[-1].append(part)
        if kind == "comment" and piece.startswith("/*") and "Copyright" in piece:
            for position in range(first, len(codes)):
                banner[position] = True
    return codes, comments, has_comment, banner


def is_whitelisted_tag(comment):
    return len(comment) <= WHITELIST_MAX_WIDTH and bool(WHITELIST_TAG.match(comment))


def is_exempt_comment(comment, position, family, in_copyright_block):
    if in_copyright_block or is_whitelisted_tag(comment):
        return True
    if family == "c":
        return any(pattern.match(comment) for pattern in BANNER_COMMENT_PATTERNS)
    if position == 0 and comment.startswith("#!"):
        return True
    return family == "py" and position <= 1 and bool(CODING_DECLARATION.match(comment))


def scan(text, family):
    codes, comments, has_comment, banner = build_lines(split_pieces(normalize_newlines(text), family))
    lines = []
    for position in range(len(codes)):
        comment = " ".join(comments[position]).strip()
        exempt = has_comment[position] and is_exempt_comment(comment, position, family, banner[position])
        lines.append(Line(" ".join("".join(codes[position]).split()), comment, has_comment[position], exempt))
    return lines


def counted_comments(lines):
    return [line.comment for line in lines if line.has_comment and not line.exempt]


def comment_line_count(lines):
    return len(counted_comments(lines))


def line_span(fragment):
    return fragment.rstrip("\n").count("\n") + 1


def is_sync_tag(comment):
    return bool(SYNC_TAG and SYNC_TAG.match(comment))


def comments_that_must_follow_code(lines):
    return [line.comment for line in lines if line.has_comment and (not line.exempt or is_sync_tag(line.comment))]


def stale_comments(old_lines, new_lines):
    if [line.code for line in old_lines if line.code] == [line.code for line in new_lines if line.code]:
        return []
    old_comments = comments_that_must_follow_code(old_lines)
    if any(old_comments) and old_comments == comments_that_must_follow_code(new_lines):
        return [comment for comment in old_comments if comment]
    return []


def quote_comments(comments):
    shown = ["`%s`" % comment[:MAX_QUOTED_WIDTH] for comment in comments[:MAX_QUOTED_COMMENTS]]
    return ", ".join(shown) + (" ..." if len(comments) > MAX_QUOTED_COMMENTS else "")


def evaluate_edits(text, edits, family):
    delta_total = 0
    stale = []
    for old, new, replace_all in edits:
        old, new = normalize_newlines(old), normalize_newlines(new)
        if text is not None and old and old in text:
            after = text.replace(old, new) if replace_all else text.replace(old, new, 1)
            before_lines, after_lines = scan(text, family), scan(after, family)
            delta_total += comment_line_count(after_lines) - comment_line_count(before_lines)
            if replace_all:
                old_hunk, new_hunk = scan(old, family), scan(new, family)
            else:
                first = text.count("\n", 0, text.index(old))
                top = max(0, first - CONTEXT_LINES)
                old_hunk = before_lines[top:first + line_span(old) + CONTEXT_LINES]
                new_hunk = after_lines[top:first + line_span(new) + CONTEXT_LINES]
            text = after
        else:
            old_hunk, new_hunk = scan(old, family), scan(new, family)
            delta_total += comment_line_count(new_hunk) - comment_line_count(old_hunk)
        stale += stale_comments(old_hunk, new_hunk)
    return delta_total, stale


def evaluate_write(old_text, content, family):
    new_lines = scan(content, family)
    if old_text is None:
        return comment_line_count(new_lines), [], True
    old_lines = scan(old_text, family)
    old_raw = normalize_newlines(old_text).split("\n")
    new_raw = normalize_newlines(content).split("\n")
    matcher = difflib.SequenceMatcher(None, old_raw, new_raw, autojunk=False)
    stale = []
    for group in matcher.get_grouped_opcodes(CONTEXT_LINES):
        stale += stale_comments(old_lines[group[0][1]:group[-1][2]], new_lines[group[0][3]:group[-1][4]])
    return comment_line_count(new_lines) - comment_line_count(old_lines), stale, False


def read_existing(path):
    if not hook_metrics.isfile(path):
        return None
    return hook_metrics.read_bytes(path).decode("utf-8", errors="replace")


def explain(path, delta, stale, is_new_file):
    reasons = []
    if delta > 0 and is_new_file:
        reasons.append("%s is a new file: only the file-header template banner is allowed, but it has %d other comment lines. %s Rename instead of commenting." % (path, delta, STYLE_QUOTE_NAMING))
    elif delta > 0:
        reasons.append("%s adds %d net comment lines. %s Rename instead of commenting: move what the comment says into function/variable names, then delete the comment." % (path, delta, STYLE_QUOTE_NAMING))
    if stale:
        reasons.append("%s changes code in a hunk but leaves its comment word for word: %s. %s Delete that comment (preferred) or rewrite it." % (path, quote_comments(stale), STYLE_QUOTE_SYNC))
    if reasons:
        reasons.append(WHITELIST_RULE)
    return reasons


def edited_code_family(payload):
    if payload.get("tool_name") not in EDIT_TOOLS:
        return None
    path = (payload.get("tool_input") or {}).get("file_path") or ""
    return FAMILY_BY_EXTENSION.get(os.path.splitext(path)[1].lower())


def announce_rule():
    sys.stdout.write(json.dumps({"hookSpecificOutput": {"hookEventName": "PreToolUse", "additionalContext": "comment_budget: " + WHITELIST_RULE}}))


def decide(payload):
    tool = payload.get("tool_name", "")
    if tool not in EDIT_TOOLS:
        return False, ""
    tool_input = payload.get("tool_input") or {}
    path = tool_input.get("file_path") or ""
    family = FAMILY_BY_EXTENSION.get(os.path.splitext(path)[1].lower())
    if not family:
        return False, ""
    existing = read_existing(path)
    if existing is not None:
        existing = normalize_newlines(existing)
    if tool == "Write":
        delta, stale, is_new_file = evaluate_write(existing, tool_input.get("content") or "", family)
    else:
        if tool == "Edit":
            edits = [(tool_input.get("old_string") or "", tool_input.get("new_string") or "", bool(tool_input.get("replace_all")))]
        else:
            edits = [(item.get("old_string") or "", item.get("new_string") or "", bool(item.get("replace_all"))) for item in tool_input.get("edits") or []]
        delta, stale = evaluate_edits(existing, edits, family)
        is_new_file = False
    reasons = explain(path, delta, stale, is_new_file)
    return bool(reasons), " ".join(reasons + [BYPASS_HINT % owner_name()]) if reasons else ""


def warn(message):
    sys.stderr.buffer.write((message + "\n").encode("utf-8"))
    sys.stderr.buffer.flush()


def owner_name():
    try:
        import agent_paths
    except (SystemExit, ImportError):
        return "the project owner"
    return agent_paths.OWNER


def project_opted_in():
    if os.environ.get("COMMENT_BUDGET_FORCE") == "1":
        return True
    try:
        import agent_paths
    except SystemExit:
        return False
    return agent_paths.COMMENT_BUDGET


def main():
    if not project_opted_in():
        return 0
    try:
        payload = json.loads(sys.stdin.buffer.read().decode("utf-8"))
        if not isinstance(payload, dict):
            raise ValueError("hook input is not a JSON object")
    except Exception as error:
        warn("BLOCKED by hook comment_budget.py: unreadable hook input (%s)" % error)
        return 2
    sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "tools"))
    import agent_locate
    if agent_locate.file_target_in_allowlisted_repo(payload, agent_locate.allowlisted_repo_cfg()):
        return 0
    if os.path.exists(ALLOW_FILE) and payload.get("tool_name") in EDIT_TOOLS:
        warn("comment_budget: bypassed by %s" % ALLOW_FILE)
        return 0
    block, reason = decide(payload)
    if block:
        warn("BLOCKED by hook comment_budget.py: " + reason)
        return 2
    if edited_code_family(payload):
        announce_rule()
    return 0


if __name__ == "__main__":
    try:
        import hook_metrics
        hook_metrics.install("comment_budget")
    except Exception:
        pass
    sys.exit(main())
