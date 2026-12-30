"""Exports the script for translation and imports it back.

All text goes to one file, and every entry has an id, so entries can be missing or in another order:

    id      "txtd:00078A08:1:0"   file address, master, entry
            "txt2:000081D4:5"     file address, entry
            "mainexe:000E92"      pool offset
            "sop:000058"          pool offset

The address is the file's place in the DAT, so a file used by four areas appears once.

The formats have the same content: JSON, plain text for reading and editing by hand, and CSV and PO
(translation_tables.py). In plain text only the id line separates entries, because the text itself
contains blank lines.

Tags like {$TAG} must not be translated. They are colours, buttons, line breaks and end marks, and
the import reports entries that lost them.
"""

import json
import os
import re
from formats.text import translation_tables
from gui.i18n import tr as _tr, N_

FORMAT = "tomba2-text"
VERSION = 1
REVIEW = translation_tables.REVIEW

NOTE = N_(
    'Translate the "text" field only. Do not change "id" and "source", and keep every {$TAG} '
    'unchanged. They are colour, button and line-break codes.'
)

# Which kinds there are, and how many numbers follow the address.
KINDS = {"txtd": 2, "txt2": 1, "mainexe": 0, "sop": 0}

_ID_RE = re.compile(r"^(%s)((?::[0-9A-Fa-f]+)+)$" % "|".join(KINDS))

# A block marker has to start with one of the kinds. Any line in brackets is not enough, because the
# game's text also contains such lines, for example the menu words in MAIN.EXE.
_BLOCK_RE = re.compile(r"^\[((?:%s):[^\[\]]*)\]$" % "|".join(KINDS))


class TranslationIOError(ValueError):
    """Raised when a file isn't one of these, or can't be written."""


def make_id(kind, address, *rest):
    """The name one entry travels under."""
    parts = ["%08X" % address] + ["%d" % n for n in rest]
    return "%s:%s" % (kind, ":".join(parts))


def parse_id(text):
    """(kind, address, *rest), or None if that isn't one of ours."""
    match = _ID_RE.match(text.strip())
    if not match:
        return None
    kind = match.group(1)
    numbers = match.group(2).lstrip(":").split(":")
    if len(numbers) != KINDS[kind] + 1:
        return None
    try:
        return (kind, int(numbers[0], 16)) + tuple(int(n, 10) for n in numbers[1:])
    except ValueError:
        return None


# --------------------------------------------------------------------
# Collecting
# --------------------------------------------------------------------


def txtd_records(address, data, label="", only=None):
    """One parsed TXTD (from txtd.preview) as records.

    `only` limits it to a set of (master, entry) locations. The END entries are left out, because
    they are part of the table and not text to translate.
    """
    out = []
    for m_idx, group in enumerate(data.get("entries", [])):
        for e_idx, entry in enumerate(group.get("entries", [])):
            if only is not None and (m_idx, e_idx) not in only:
                continue
            if entry.get("adr") == 0xFFFF and entry.get("extra") == 0xFFFF:
                continue
            record = {
                "id": make_id("txtd", address, m_idx, e_idx),
                "source": entry.get("text", ""),
                "text": entry.get("text", ""),
            }
            if label:
                record["file"] = label
            speaker = entry.get("extra")
            if isinstance(speaker, int):
                record["speaker"] = "%04X" % speaker
            out.append(record)
    return out


def txt2_records(address, data, label="", only=None):
    """One parsed TXT2/TXT1 (txt2.preview's output) as records.

    A gap fragment is text without a pointer. The packer writes it back, so it is exported for
    translation too.
    """
    out = []
    for e_idx, entry in enumerate(data.get("entries", [])):
        if only is not None and e_idx not in only:
            continue
        if entry.get("text") == "END!":
            continue
        record = {
            "id": make_id("txt2", address, e_idx),
            "source": entry.get("text", ""),
            "text": entry.get("text", ""),
        }
        if label:
            record["file"] = label
        if entry.get("is_gap"):
            record["gap"] = True
        out.append(record)
    return out


def pool_records(kind, entries, label=""):
    """MAIN.EXE's or SOP.BIN's string pool as records."""
    out = []
    for entry in entries:
        record = {
            "id": make_id(kind, entry["offset"]),
            "source": entry.get("text", ""),
            "text": entry.get("text", ""),
        }
        if label:
            record["file"] = label
        out.append(record)
    return out


def set_sources(records, originals):
    """Give each record the line the original disc has at its id as `source`; empty where there is none."""
    known = {record["id"]: record["text"] for record in originals}
    for record in records:
        record["source"] = known.get(record["id"], "")
    return records


# --------------------------------------------------------------------
# Files
# --------------------------------------------------------------------


def dump(records, path, build="", note=NOTE):
    """Write records to a file in the format of its extension: .txt, .csv, .po, otherwise JSON."""
    kind = os.path.splitext(path)[1].lower()
    if kind == ".csv":
        translation_tables.write_csv(records, path)
        return len(records)
    if kind in (".po", ".pot"):
        translation_tables.write_po(records, path, build)
        return len(records)
    meta = {"format": FORMAT, "version": VERSION, "build": build, "entries": len(records), "note": note}
    if kind != ".txt":
        blob = dict(meta)
        blob["entries"] = records
        with open(path, "w", encoding="utf-8") as f:
            json.dump(blob, f, ensure_ascii=False, indent=2)
        return len(records)
    with open(path, "w", encoding="utf-8", newline="\n") as f:
        f.write("# %s %d  build=%s  entries=%d\n" % (FORMAT, VERSION, build or "?", len(records)))
        f.write("# %s\n" % note)
        f.write("# One entry per [id] line; its text runs to the next one.\n")
        for record in records:
            f.write("[%s]\n%s\n" % (record["id"], record["text"]))
    return len(records)


def load(path):
    """(meta, records) from any of the formats. Raises TranslationIOError.

    The format is detected from the contents, because translators often return the file under
    another name.
    """
    try:
        with open(path, "r", encoding="utf-8-sig") as f:
            raw = f.read()
    except OSError as exc:
        raise TranslationIOError(str(exc)) from exc
    except UnicodeDecodeError as exc:
        raise TranslationIOError(
            _tr("{0} is not saved as UTF-8. Save it again with the UTF-8 encoding.").format(os.path.basename(path))
        ) from exc
    if raw.lstrip()[:1] == "{":
        return _load_json(raw, path)
    if translation_tables.is_csv(raw):
        return {"format": FORMAT}, translation_tables.read_csv(raw)
    if not raw.startswith("#") and translation_tables.is_po(raw) or path.lower().endswith((".po", ".pot")):
        build, records = translation_tables.read_po(raw)
        return {"format": FORMAT, "build": build}, records
    return _load_text(raw, path)


def _load_json(raw, path):
    try:
        blob = json.loads(raw)
    except ValueError as exc:
        raise TranslationIOError(
            _tr('{0} is not valid JSON: {1}').format(os.path.basename(path), exc)
        ) from exc
    if not isinstance(blob, dict) or not isinstance(blob.get("entries"), list):
        raise TranslationIOError(
            _tr('{0} has no "entries" list - this is not a text export from this tool.').format(
                os.path.basename(path)
            )
        )
    records = []
    for item in blob["entries"]:
        if not isinstance(item, dict) or "id" not in item:
            continue
        record = {"id": str(item["id"]), "text": item.get("text", ""), "source": item.get("source", "")}
        if "status" in item:
            record["status"] = item["status"]
        records.append(record)
    meta = {k: v for k, v in blob.items() if k != "entries"}
    return meta, records


def _load_text(raw, path):
    meta = {}
    records = []
    current = None
    body = []
    for line in raw.split("\n"):
        if current is None and line.startswith("#"):
            head = re.match(r"^#\s*%s\s+(\d+)\s+build=(\S+)" % FORMAT, line)
            if head:
                meta = {"format": FORMAT, "version": int(head.group(1)), "build": head.group(2)}
            continue
        match = _BLOCK_RE.match(line)
        if match:
            if current is not None:
                records.append({"id": current, "text": "\n".join(body), "source": ""})
            current = match.group(1)
            body = []
        elif current is not None:
            body.append(line)
    if current is not None:
        # Every block except the last ends at the next marker line, which also consumes the newline
        # that dump() writes after the text. For the last block that newline has to be removed here,
        # so that entries that really end in a newline keep theirs.
        if raw.endswith("\n") and body and body[-1] == "":
            body.pop()
        records.append({"id": current, "text": "\n".join(body), "source": ""})
    if not records:
        raise TranslationIOError(
            _tr('{0} holds no [id] blocks - this is not a text export from this tool.').format(
                os.path.basename(path)
            )
        )
    return meta, records


# --------------------------------------------------------------------
# Applying
# --------------------------------------------------------------------


def group_by_kind(records):
    """{kind: {key: text}} with every id parsed, plus the ids that are
    not ours at all. The key is (address, *rest)."""
    grouped = {}
    bad = []
    for record in records:
        parsed = parse_id(record["id"])
        if parsed is None:
            bad.append(record["id"])
            continue
        kind, key = parsed[0], parsed[1:]
        grouped.setdefault(kind, {})[key] = record.get("text", "")
    return grouped, bad


def apply_txtd(data, address, texts):
    """Put `texts` ({(address, master, entry): text}) into a parsed TXTD.

    Returns (changed locations, ids not found in this file). Entries whose text is unchanged are not
    counted, so they are not marked as edited.
    """
    changed = set()
    missed = []
    groups = data.get("entries", [])
    for key, text in texts.items():
        if key[0] != address:
            continue
        _addr, m_idx, e_idx = key
        try:
            entry = groups[m_idx]["entries"][e_idx]
        except (IndexError, KeyError, TypeError):
            missed.append(make_id("txtd", *key))
            continue
        if entry.get("text") != text:
            entry["text"] = text
            changed.add((m_idx, e_idx))
    return changed, missed


def apply_txt2(data, address, texts):
    """The same for a parsed TXT2/TXT1."""
    changed = set()
    missed = []
    entries = data.get("entries", [])
    for key, text in texts.items():
        if key[0] != address:
            continue
        _addr, e_idx = key
        if e_idx >= len(entries):
            missed.append(make_id("txt2", *key))
            continue
        entry = entries[e_idx]
        if entry.get("text") != text:
            entry["text"] = text
            changed.add(e_idx)
    return changed, missed


def apply_pool(entries, texts):
    """The same for a MAIN.EXE or SOP.BIN pool, keyed by offset.

    Returns ({offset: text} for the ones that changed, missed ids)."""
    changed = {}
    missed = []
    by_offset = {e["offset"]: e for e in entries}
    for key, text in texts.items():
        offset = key[0]
        entry = by_offset.get(offset)
        if entry is None:
            missed.append("%08X" % offset)
            continue
        if entry.get("text") != text:
            changed[offset] = text
    return changed, missed
