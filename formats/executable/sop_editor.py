"""Edits the intro text in BIN/SOP.BIN without making it longer.

The 12 lines are reached through REF_TABLE, a list with one address per animation frame. Most frames
repeat a line's address; the ones between lines share an address that points at an empty string.
Repacking updates every reference and keeps one zero byte for that empty string.
"""

import hashlib
import struct

from formats.executable.mainbin_parser import (
    scan_entries,
    encode_bytes,
    heuristic_pool_bounds,
    MainBinParseError,
)
from gui.i18n import tr as _tr

TEXT_REGION_START = 0x58  # fixed header size, identical across every known build

# How many characters fit on the screen. A line can fit the pool and still run off both edges. Found
# by testing in the game: 39 characters fit and 40 are cut off.
SCREEN_CHAR_LIMIT = 39

BUILDS = {
    "en": {
        "label": "English",
        "file_size": 17660,
        "prefix_sha256": "937a5f1eaebd6d9026206e3d2136e358843b176d037c7de4de05a19ebd103869",
        "ram_base": 0x80108F9C,
        "flow_region_end": 0x1C8,
        "ref_table": (0x4384, 0x43EC),
    },
    "de": {
        "label": "German",
        "file_size": 17696,
        "prefix_sha256": "e3e51320baafff8c79993f4d8a166fd5ae5ac7afb07574de572ccf0ef04193b1",
        "ram_base": 0x80109F24,
        "flow_region_end": 0x1E0,
        "ref_table": (0x43A8, 0x4410),
    },
    "es": {
        "label": "Spanish",
        "file_size": 17708,
        "prefix_sha256": "37af70a0028b2a93a5401d7d99f0333cfd486bdea4a26cf1e8b2d87b3a0eeeba",
        "ram_base": 0x8010A154,
        "flow_region_end": 0x1EC,
        "ref_table": (0x43B4, 0x441C),
    },
    # ram_base is the value that makes all 27 references land on the start of a line; ref_table is
    # the run of those references; flow_region_end is where the code after them starts.
    #
    # blank_reserve is 0 because this build has no blank slot: its pause is a real line with one
    # ideographic space. Its fourteen lines fill the pool completely.
    "jp": {
        "label": "Japanese",
        "file_size": 18732,
        "prefix_sha256": "c10ab4a129742f44400a6612f74ce8402bc42dffc9ab3b1e95afdc158ee2ef82",
        "ram_base": 0x8010A750,
        "flow_region_end": 0x1BC,
        "ref_table": (0x47B4, 0x481C),
        "blank_reserve": 0,
    },
}

from formats.executable.additional_layouts import SOP as _ADDITIONAL_BUILDS

BUILDS.update(_ADDITIONAL_BUILDS)


class SopEditError(Exception):
    pass


class UnsupportedSopError(SopEditError):
    pass


def detect_build(sop_path):
    """Returns the matching entry from BUILDS for sop_path, or raises
    UnsupportedSopError."""
    with open(sop_path, "rb") as f:
        data = f.read()
    digest = hashlib.sha256(data[:TEXT_REGION_START]).hexdigest()
    for build in BUILDS.values():
        if len(data) == build["file_size"] and digest == build["prefix_sha256"]:
            return build
    known = ", ".join(b["label"] for b in BUILDS.values())
    raise UnsupportedSopError(
        _tr(
            "This SOP.BIN ({0} bytes) doesn't match any supported build ({1}). It cannot be "
            "edited here, because the file could be damaged."
        ).format(len(data), known)
    )


def verify_supported(sop_path):
    """Raises UnsupportedSopError unless sop_path is a known build."""
    detect_build(sop_path)


def _heuristic_scan_end(sop_path):
    """Where the story text ends, for a build whose layout isn't mapped
    (the prototypes, the Japanese disc). The start is not guessed: 0x58
    is the header size and holds on every SOP.BIN seen, prototypes
    included. See mainbin_parser.heuristic_pool_bounds."""
    _start, end = heuristic_pool_bounds(sop_path, TEXT_REGION_START, probe_len=4000)
    return end


def sop_entries(sop_path):
    """The story's lines, in file order, as [{"offset", "length", "text"}]. For an unmapped build
    the end is estimated (see _heuristic_scan_end), which is only good enough for viewing, not
    for editing.
    """
    try:
        region_end = detect_build(sop_path)["flow_region_end"]
    except UnsupportedSopError:
        region_end = _heuristic_scan_end(sop_path)
    return scan_entries(sop_path, region_start=TEXT_REGION_START, region_end=region_end)


def build_reference_index(sop_path, entries):
    """entry_offset -> [file offsets of the 4-byte pointers to that entry] in the scroll animation's
    table. The "blank" slots are listed under None, so that repack_pool can move them together.

    Raises SopEditError if a pointer leads anywhere but to a known line or the blank, since the
    table is then not understood.
    """
    build = detect_build(sop_path)
    with open(sop_path, "rb") as f:
        data = f.read()

    entry_by_ram = {build["ram_base"] + e["offset"]: e for e in entries}
    refs = {e["offset"]: [] for e in entries}
    blank_slots = []
    blank_value = None

    start, end = build["ref_table"]
    for off in range(start, end + 4, 4):
        v = struct.unpack_from("<I", data, off)[0]
        e = entry_by_ram.get(v)
        if e is not None:
            refs[e["offset"]].append(off)
            continue
        if blank_value is None:
            blank_value = v
        elif v != blank_value:
            raise SopEditError(
                f"Reference table slot at {off:#06x} points somewhere unexpected "
                f"({v:#010x}) - doesn't match any known line or the expected shared "
                f"blank address ({blank_value:#010x}). Refusing to edit rather than "
                f"risk missing a reference this tool doesn't understand."
            )
        blank_slots.append(off)

    refs[None] = blank_slots
    return refs


def _is_flowable(offset, entries):
    """Every line except the trailing filler fragment (see module
    docstring) - matches whichever entry build_reference_index() found
    no reference for, by construction the last one in file order."""
    return bool(entries) and offset != entries[-1]["offset"]


def compute_pool_state(entries, build, edits=None):
    """How full the text pool would be with `edits` ({offset: new_text}) applied. Does not touch the
    disk, so it can run on every key press.

    One byte is kept as zero for the "blank" pause to point at (see the module docstring), unless
    the build has none (blank_reserve).

    Returns {"used", "capacity", "free", "errors": {offset: message}}. `free` goes negative when it
    does not fit.
    """
    edits = edits or {}
    used = 0
    errors = {}
    for e in entries:
        if not _is_flowable(e["offset"], entries):
            continue
        text = edits.get(e["offset"], e["text"])
        try:
            used += len(encode_bytes(text)) + 1
        except MainBinParseError as ex:
            errors[e["offset"]] = str(ex)
    raw_capacity = (entries[-1]["offset"] if entries else build["flow_region_end"]) - TEXT_REGION_START
    capacity = raw_capacity - build.get("blank_reserve", 1)
    return {"used": used, "capacity": capacity, "free": capacity - used, "errors": errors}


def repack_pool(sop_path, entries, edits, output_path):
    """Rebuild the story text: every line packed without gaps and every reference pointed at its new
    place, with the "blank" one on a zero byte kept for it. The filler at the end is never
    touched.

    Raises SopEditError for an unknown build, an edit of the filler, invalid text, a total that does
    not fit (see compute_pool_state) or a reference table that is not understood (see
    build_reference_index).

    Returns {"used", "capacity", "free", "entries": [{"offset", "old_text", "new_text",
    "old_pool_offset", "new_pool_offset"}]}.
    """
    build = detect_build(sop_path)

    with open(sop_path, "rb") as f:
        data = bytearray(f.read())

    by_offset = {e["offset"]: e for e in entries}
    unknown = set(edits) - set(by_offset)
    if unknown:
        raise SopEditError(_tr('Unknown entry offset(s): {0}').format(sorted(hex(o) for o in unknown)))

    pinned_edits = {o for o in edits if not _is_flowable(o, entries)}
    if pinned_edits:
        raise SopEditError(
            _tr(
                "Entry offset(s) {0} have no known reference and cannot be edited. They are "
                "alignment padding and not displayed text."
            ).format(sorted(hex(o) for o in pinned_edits))
        )

    refs = build_reference_index(sop_path, entries)
    flowable = [e for e in entries if _is_flowable(e["offset"], entries)]
    flow_end_usable = entries[-1]["offset"] if len(entries) > len(flowable) else build["flow_region_end"]
    raw_capacity = flow_end_usable - TEXT_REGION_START
    capacity = raw_capacity - build.get("blank_reserve", 1)

    new_pool = bytearray()
    new_offset_of = {}
    for e in flowable:
        text = edits.get(e["offset"], e["text"])
        try:
            encoded = encode_bytes(text)
        except MainBinParseError as ex:
            raise SopEditError(_tr('Line at offset {0:#06x}: {1}').format(e['offset'], ex)) from ex
        new_offset_of[e["offset"]] = TEXT_REGION_START + len(new_pool)
        new_pool += encoded + b"\x00"

    used = len(new_pool)
    if used > capacity:
        raise SopEditError(
            _tr(
                'Text pool overflow: {0} byte(s) needed, only {1} available ({2} byte(s) over budget - one byte of the raw {3}-byte span is always reserved for the shared blank reference). Shorten some lines before saving.'
            ).format(used, capacity, used - capacity, raw_capacity)
        )
    new_pool += b"\x00" * (raw_capacity - used)
    data[TEXT_REGION_START:flow_end_usable] = new_pool
    # pinned filler keeps its original bytes untouched - nothing written there

    blank_target = TEXT_REGION_START + used  # first byte of trailing padding - guaranteed 0x00
    blank_ram = build["ram_base"] + blank_target
    for slot in refs.get(None, []):
        data[slot : slot + 4] = struct.pack("<I", blank_ram)

    report = {"used": used, "capacity": capacity, "free": capacity - used, "entries": []}
    for e in flowable:
        old_offset = e["offset"]
        new_offset = new_offset_of[old_offset]
        new_text = edits.get(old_offset, e["text"])
        new_ram = build["ram_base"] + new_offset
        packed_ptr = struct.pack("<I", new_ram)
        for slot in refs.get(old_offset, []):
            data[slot : slot + 4] = packed_ptr
        report["entries"].append(
            {
                "offset": old_offset,
                "old_text": e["text"],
                "new_text": new_text,
                "old_pool_offset": old_offset,
                "new_pool_offset": new_offset,
            }
        )

    with open(output_path, "wb") as f:
        f.write(data)

    return report
