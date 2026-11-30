import datetime
import json
import os

FIELDS = ("path", "date", "reason", "card", "replaced_by", "backup", "purged")
QUARANTINE_REL = "scratchpad/_quarantine"


def tsv_path(ag):
    return os.path.join(ag, "docs", "agentenv", "TOMBSTONES.tsv")


def cell(v):
    return " ".join(str(v).replace("\t", " ").splitlines()).strip()


def rel_of(ag, p):
    try:
        return os.path.relpath(os.path.abspath(p), os.path.abspath(ag)).replace("\\", "/")
    except ValueError:
        return os.path.abspath(p).replace("\\", "/")


def key(p):
    return p.replace("\\", "/").rstrip("/").lower() if os.name == "nt" else p.replace("\\", "/").rstrip("/")


def read(ag):
    path = tsv_path(ag)
    if not os.path.isfile(path):
        return []
    with open(path, "rb") as f:
        lines = f.read().decode("utf-8-sig").replace("\r\n", "\n").split("\n")
    if lines[0].split("\t") != list(FIELDS):
        raise ValueError("%s: header must be %s" % (path, "\t".join(FIELDS)))
    rows = []
    for n, ln in enumerate(lines[1:], 2):
        if not ln:
            continue
        c = ln.split("\t")
        if len(c) != len(FIELDS):
            raise ValueError("%s line %d: %d columns, expected %d" % (path, n, len(c), len(FIELDS)))
        rows.append(dict(zip(FIELDS, c)))
    return rows


def write(ag, rows):
    path = tsv_path(ag)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "wb") as f:
        f.write(("\n".join(["\t".join(FIELDS)] + ["\t".join(cell(r.get(k, "")) for k in FIELDS) for r in rows]) + "\n").encode("utf-8"))
    os.replace(tmp, path)


def add(ag, new_rows):
    rows = read(ag)
    rows.extend(new_rows)
    write(ag, rows)


def remove(ag, pred):
    rows = read(ag)
    keep = [r for r in rows if not pred(r)]
    write(ag, keep)
    return len(rows) - len(keep)


def lookup(rows, rel):
    k = key(rel)
    for r in rows:
        t = key(r["path"])
        if k == t or k.startswith(t + "/"):
            return r
    return None


def retired_text(r):
    s = "%s retired %s (card %s): %s" % (r["path"], r["date"], r["card"], r["reason"])
    if r["replaced_by"]:
        s += "; replaced by %s" % r["replaced_by"]
    if r["backup"]:
        s += "; backup %s%s" % (r["backup"], " (purged %s)" % r["purged"] if r["purged"] else "")
    return s


def in_quarantine(ag, p):
    rel = key(rel_of(ag, p))
    q = key(QUARANTINE_REL)
    if not rel.startswith(q + "/"):
        return None
    parts = rel[len(q) + 1:].split("/")
    day = parts[0]
    orig = ""
    mp = os.path.join(ag, QUARANTINE_REL, day, "manifest.json")
    if len(parts) > 1 and os.path.isfile(mp):
        try:
            with open(mp, "r", encoding="utf-8") as f:
                m = json.load(f)
            for e in m.get("entries", []):
                if e.get("slot", "").lower() == parts[1]:
                    orig = e.get("original", "")
        except (ValueError, OSError):
            pass
    return "%s is inside the quarantine (moved %s%s); the original is retired, read the tombstone in docs/agentenv/TOMBSTONES.tsv or restore it" % (
        p, day, ", original %s" % orig if orig else "")


def age_days(day):
    return (datetime.date.today() - datetime.datetime.strptime(day, "%Y%m%d").date()).days
