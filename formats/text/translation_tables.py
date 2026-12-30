"""The text export as a CSV table (spreadsheets) and as a gettext PO file (Poedit, Weblate).

Both hold the same records as translation_io. In both an empty translation means "not translated yet",
so the import skips it. A text that needs review has the status "review" in CSV and is "fuzzy" in PO.
"""

import csv
import io
import re

REVIEW = "review"
COLUMNS = ("id", "file", "speaker", "source", "text", "status")
BUILD_HEADER = "X-Tomba2-Build"


def _speaker(record):
    return record.get("name") or record.get("speaker", "")


def write_csv(records, path):
    """utf-8 with a BOM: without it Excel reads the letters wrong."""
    with open(path, "w", encoding="utf-8-sig", newline="") as f:
        table = csv.writer(f)
        table.writerow(COLUMNS)
        for record in records:
            table.writerow(
                (
                    record["id"],
                    record.get("file", ""),
                    _speaker(record),
                    record.get("source", ""),
                    record["text"],
                    record.get("status", ""),
                )
            )


def is_csv(raw):
    first = raw.split("\n", 1)[0].lower().replace('"', "")
    return any({"id", "text"} <= {c.strip() for c in first.split(mark)} for mark in ",;\t")


def read_csv(raw):
    """Records of a table with at least the columns id and text. The separator can also be ; or a tab,
    which spreadsheets write in some countries."""
    first = raw.split("\n", 1)[0]
    mark = max(",;\t", key=first.count)
    rows = csv.reader(io.StringIO(raw.replace("\r\n", "\n"), newline=""), delimiter=mark)
    head = [name.strip().lower() for name in next(rows)]
    records = []
    for row in rows:
        cells = dict(zip(head, row))
        if not cells.get("id") or not cells.get("text"):
            continue
        record = {"id": cells["id"].strip(), "text": cells["text"], "source": cells.get("source", "")}
        if "status" in head:
            record["status"] = REVIEW if cells.get("status", "").strip() else ""
        records.append(record)
    return records


_ESCAPES = {"\\": "\\\\", '"': '\\"', "\n": "\\n", "\t": "\\t", "\r": "\\r"}
_PLAIN = {v[1]: k for k, v in _ESCAPES.items()}


def _quoted(keyword, text):
    lines = text.splitlines(keepends=True) if "\n" in text else [text]
    lines = ['"%s"' % "".join(_ESCAPES.get(c, c) for c in line) for line in lines]
    return keyword + " " + ("\n".join(['""'] + lines) if len(lines) > 1 else lines[0]) + "\n"


def write_po(records, path, build=""):
    """The id is the context (msgctxt). A text that is still the original has an empty translation."""
    with open(path, "w", encoding="utf-8", newline="\n") as f:
        f.write('msgid ""\nmsgstr ""\n"Project-Id-Version: Tomba! 2\\n"\n"MIME-Version: 1.0\\n"\n')
        f.write('"Content-Type: text/plain; charset=UTF-8\\n"\n"Content-Transfer-Encoding: 8bit\\n"\n')
        f.write('"%s: %s\\n"\n' % (BUILD_HEADER, build))
        for record in records:
            source = record.get("source") or record["text"]
            if not source:
                continue
            f.write("\n")
            if _speaker(record):
                f.write("#. %s\n" % _speaker(record))
            if record.get("file"):
                f.write("#: %s\n" % record["file"].replace(" ", "_"))
            if record.get("status") == REVIEW:
                f.write("#, fuzzy\n")
            f.write(_quoted("msgctxt", record["id"]) + _quoted("msgid", source))
            f.write(_quoted("msgstr", record["text"] if record["text"] != source else ""))


def is_po(raw):
    return re.search(r'^msgid\s+"', raw, re.MULTILINE) is not None


def read_po(raw):
    """(build, records with a translation)"""
    build, records = "", []
    entry, field, flags = {}, None, ""

    def finish():
        nonlocal build, entry, flags
        if entry.get("msgid") == "" and "msgctxt" not in entry:
            found = re.search(rf"^{BUILD_HEADER}: *(.*)$", entry.get("msgstr", ""), re.MULTILINE)
            build = found.group(1).strip() if found else ""
        elif entry.get("msgctxt") and entry.get("msgstr"):
            records.append(
                {
                    "id": entry["msgctxt"],
                    "text": entry["msgstr"],
                    "source": entry.get("msgid", ""),
                    "status": REVIEW if "fuzzy" in flags else "",
                }
            )
        entry, flags = {}, ""

    for line in raw.split("\n"):
        line = line.strip()
        if line.startswith("#"):
            if "msgstr" in entry:
                finish()
            if line.startswith("#,"):
                flags += line
            field = None
            continue
        match = re.fullmatch(r'(?:(msgctxt|msgid|msgstr)\s+)?"(.*)"', line)
        if not match:
            field = None
            continue
        if match.group(1):
            field = match.group(1)
            if field in entry:
                finish()
            entry[field] = ""
        if field:
            entry[field] += re.sub(r"\\(.)", lambda m: _PLAIN.get(m.group(1), m.group(1)), match.group(2))
    finish()
    return build, records
