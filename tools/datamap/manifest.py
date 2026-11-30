import datetime
import json
import os

NAME = "_MANIFEST.json"
UNKNOWN = "UNKNOWN"
FIELDS = ("card", "purpose", "created", "expires")
TEMPLATE = '{\n "card": "CARD_<NAME>_<YYYYMMDD>",\n "purpose": "<what this directory is for, one line>",\n "created": "<YYYY-MM-DD>",\n "expires": ""\n}'
NOT_ALLOWED = ("baseline", "frozen", "archive", "archived", "status", "keep", "retired")


def _date(v):
    try:
        datetime.datetime.strptime(v, "%Y-%m-%d")
        return True
    except (TypeError, ValueError):
        return False


def validate(obj):
    if not isinstance(obj, dict):
        return ["manifest is not a JSON object"]
    out = []
    for k in FIELDS:
        if k not in obj:
            out.append("missing field %r" % k)
        elif not isinstance(obj[k], str):
            out.append("field %r must be a string" % k)
    for k in obj:
        if k not in FIELDS:
            hint = "; baseline/archive status is derived from BASELINES.md and datalib references, never self-declared" if k.lower() in NOT_ALLOWED else ""
            out.append("unknown field %r (allowed: %s)%s" % (k, ", ".join(FIELDS), hint))
    if out:
        return out
    if not obj["card"].strip():
        out.append("card is empty")
    if not obj["purpose"].strip():
        out.append("purpose is empty (write %s if it cannot be inferred)" % UNKNOWN)
    if not _date(obj["created"]):
        out.append("created must be YYYY-MM-DD, got %r" % obj["created"])
    if obj["expires"] and not _date(obj["expires"]):
        out.append("expires must be empty or YYYY-MM-DD, got %r" % obj["expires"])
    return out


def parse(text):
    try:
        obj = json.loads(text)
    except ValueError as e:
        return None, ["not valid JSON: %s" % e]
    return obj, validate(obj)


def load(directory):
    path = os.path.join(directory, NAME)
    if not os.path.isfile(path):
        return None, ["no %s" % NAME]
    with open(path, "rb") as f:
        return parse(f.read().decode("utf-8-sig"))


def is_unknown(obj):
    return isinstance(obj, dict) and (obj.get("purpose", "").strip().upper().startswith(UNKNOWN) or obj.get("card", "").strip().upper() == UNKNOWN)
