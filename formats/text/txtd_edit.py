"""Adds entries to a TXTD file's structure (txtd.preview()) and empties its texts.

The game finds a text by its master and its number in it, so entries are only added at the end of a
master, before its END mark, and only taken from there.
"""

import re

SILENT = 0x00FF  # `extra` whose low byte names no voice clip
MOST = 1000  # entries txtd.preview() reads of a master
_ENDING = re.compile(r"\{\$END\}\n\n(?:\{\$FF\})?\Z")


def is_end(entry):
    return entry.get("adr") == 0xFFFF and entry.get("extra") == 0xFFFF


def empty_text(data):
    """A text with nothing in it, closed the way this file's texts are."""
    for group in data.get("entries", ()):
        for entry in group["entries"]:
            found = None if is_end(entry) else _ENDING.search(entry["text"])
            if found:
                return found[0]
    return "{$END}\n\n{$FF}"


def count(group):
    """The entries of a master without its END mark."""
    rows = group["entries"]
    return len(rows) - bool(rows and is_end(rows[-1]))


def add_entry(data, master):
    """Add an empty entry without a voice to the master with that number. Returns its number there."""
    group = data["entries"][master]
    number = count(group)
    if len(group["entries"]) >= MOST:
        raise ValueError(number)
    group["entries"].insert(number, {"adr": 0, "extra": SILENT, "text": empty_text(data)})
    group["entry_amount"] = len(group["entries"])
    return number


def remove_entry(data, master):
    """Take the last entry of that master away."""
    group = data["entries"][master]
    del group["entries"][count(group) - 1]
    group["entry_amount"] = len(group["entries"])


def blank(data):
    """Empty every dialogue text. The first master holds the signs' arrows and symbols, which stay."""
    text = empty_text(data)
    for group in data["entries"][1:]:
        for entry in group["entries"]:
            if not is_end(entry):
                entry["text"], entry["extra"] = text, SILENT
