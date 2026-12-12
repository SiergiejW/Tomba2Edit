"""
Fixed-budget editor for MAIN.EXE's string pool (see mainbin_parser.py
for the pool scanner/encoder this builds on).

Each build (English/Spanish/German) relinks the executable at a
different absolute offset, but the pool layout itself is identical: the
same leading pinned fragments at the same file offset, the same
pointer-table structure (at different addresses), and the same single
pinned '!' entry closing the pool. BUILDS below records each build's own
table/pool offsets.
"""

import hashlib
import struct
import bisect

from formats.executable.mainbin_parser import (
    scan_entries, encode_bytes, heuristic_pool_bounds, MainBinParseError)
from gui.i18n import tr as _tr, N_

EXE_HEADER_SIZE = 0x800
RAM_BASE = 0x80010000
T_SIZE_FIELD_OFFSET = 0x1C
SECTOR_SIZE = 2048  # ISO9660 allocates whole sectors regardless of a file's exact byte size

TEXT_REGION_START = 0x680 + EXE_HEADER_SIZE  # 0xE80 - identical across every known build

BUILDS = {
    "en": {
        "label": "English",
        "file_size": 716800,
        "prefix_sha256": "0bcbb30fa93e299480a874c831681da88a8ab1fc9e7ba076e2240a0205b05571",
        "tables": [
            {"range": (0x93054, 0x931c8), "label": N_("System / Menu")},
            {"range": (0x93364, 0x933e4), "label": N_("Area Names")},
            {"range": (0x933e8, 0x93bc4), "label": N_("Item Database")},
            {"range": (0x93bd8, 0x942fc), "label": N_("Quest / Event Log")},
        ],
        "flow_region_start": 0xE92,
        "flow_region_end": 0x521C,
        "scan_end": 0x5224,
    },
    "es": {
        "label": "Spanish",
        "file_size": 718848,
        "prefix_sha256": "d7c44106b2be320600977a65c983ea54e15eaa6fbefbfb0e9e30bf6ed4e4dd9a",
        "tables": [
            {"range": (0x93b60, 0x93ce0), "label": N_("System / Menu")},
            {"range": (0x93e7c, 0x946dc), "label": N_("Area Names / Item Database")},
            {"range": (0x946f0, 0x94e14), "label": N_("Quest / Event Log")},
        ],
        "flow_region_start": 0xE92,
        # The format string and inverted exclamation are used directly by
        # instructions, so keep both at their original addresses.
        "flow_region_end": 0x56C8,
        "scan_end": 0x56DC,
    },
    "de": {
        "label": "German",
        "file_size": 718848,
        "prefix_sha256": "63dcbd62e2bf281c225fac1a5ae97ed1f4f6a511aa9f2718d8ac0e35374d1440",
        "tables": [
            {"range": (0x93930, 0x93ab0), "label": N_("System / Menu")},
            {"range": (0x93c4c, 0x944ac), "label": N_("Area Names / Item Database")},
            {"range": (0x944c0, 0x94be8), "label": N_("Quest / Event Log")},
        ],
        "flow_region_start": 0xE92,
        "flow_region_end": 0x53EC,
        "scan_end": 0x53F4,
    },
}

from formats.executable.additional_layouts import MAIN as _ADDITIONAL_BUILDS
BUILDS.update(_ADDITIONAL_BUILDS)


class MainBinEditError(Exception):
    pass


class UnsupportedExeError(MainBinEditError):
    pass


def _prefix_digest(data):
    prefix = bytearray(data[:EXE_HEADER_SIZE])
    prefix[T_SIZE_FIELD_OFFSET:T_SIZE_FIELD_OFFSET + 4] = b"\x00\x00\x00\x00"
    return hashlib.sha256(bytes(prefix)).hexdigest()


def _verified_reward_extension(data, build):
    """Recognize the editor's FIRST-layout US reward-table extension.

    That layout grew MAIN.EXE to carry a table at overlay +0x70000 and
    crashes the game (game/pickup_edit.py LEGACY_*); it is recognised only
    so such a project still opens and repair_legacy_layout can fix it. The
    current layout keeps MAIN.EXE at its retail size.
    """
    if build is not BUILDS["en"]:
        return False
    from game import game_build, pickup_edit
    from formats.sprites import pickup_art

    target = game_build.US_OVERLAY_BASE + pickup_edit.LEGACY_OFFSET
    table_at = EXE_HEADER_SIZE + target - RAM_BASE
    tag_at = table_at + pickup_edit.CUSTOM_COUNT * pickup_art.REWARD.size
    end = tag_at + len(pickup_edit.LEGACY_TAG)
    expected = EXE_HEADER_SIZE + ((end - EXE_HEADER_SIZE + 0x7FF) & ~0x7FF)
    if (len(data) != expected
            or struct.unpack_from("<I", data, T_SIZE_FIELD_OFFSET)[0] != expected - EXE_HEADER_SIZE
            or data[tag_at:end] != pickup_edit.LEGACY_TAG
            or any(data[build["file_size"]:table_at])
            or any(data[end:])):
        return False
    for hi_address, hi, lo_address, lo in pickup_edit.REWARD_REFS:
        high = struct.unpack_from("<I", data, EXE_HEADER_SIZE + hi_address - RAM_BASE)[0]
        low = struct.unpack_from("<I", data, EXE_HEADER_SIZE + lo_address - RAM_BASE)[0]
        if (high != (hi & 0xFFFF0000) | ((target + 0x8000) >> 16 & 0xFFFF)
                or low != (lo & 0xFFFF0000) | (target & 0xFFFF)):
            return False
    # This branch accepts only the audited US header, independent of the
    # build currently selected by a different viewer.
    native_at = EXE_HEADER_SIZE + 0x800A29CC - RAM_BASE
    native_size = pickup_edit.NATIVE_REWARDS * pickup_art.REWARD.size
    if data[table_at:table_at + native_size] != data[native_at:native_at + native_size]:
        return False
    template = pickup_art.REWARD.unpack_from(data, native_at + 13 * pickup_art.REWARD.size)
    empty = (0, 0, 0, 0, -1)
    for reward in range(pickup_edit.NATIVE_REWARDS, pickup_edit.CUSTOM_COUNT):
        record = pickup_art.REWARD.unpack_from(data, table_at + reward * pickup_art.REWARD.size)
        if record != empty and (record[:-1] != template[:-1]
                                or not 0 <= record[-1] < pickup_art.ITEM_COUNT):
            return False
    return True


def detect_build(exe_path):
    """Returns the matching entry from BUILDS for exe_path, or raises
    UnsupportedExeError. Call before trusting any offset in this module."""
    with open(exe_path, "rb") as f:
        data = f.read()
    digest = _prefix_digest(data)
    from game import game_build
    layout = game_build.layout_name(data)
    for name, build in BUILDS.items():
        name = {'en': 'us-retail', 'de': 'de-retail', 'es': 'es-retail'}.get(name, name)
        if ((digest == build["prefix_sha256"] or layout == name)
                and (len(data) == build["file_size"] or _verified_reward_extension(data, build))):
            return build
    known = ", ".join(b["label"] for b in BUILDS.values())
    raise UnsupportedExeError(
        _tr("This MAIN.EXE ({0} bytes) doesn't match any build this tool knows the pointer tables for ({1}) - editing it here would risk patching the wrong bytes, so it's refused rather than guessed at.").format(len(data), known)
    )


def verify_supported(exe_path):
    """Raises UnsupportedExeError unless exe_path is a known build."""
    detect_build(exe_path)


def _heuristic_pool_bounds(exe_path):
    """The pool's extent for a build with no known table mapping - see
    mainbin_parser.heuristic_pool_bounds for how it is found and why it
    is only good enough to read, never to edit against."""
    return heuristic_pool_bounds(exe_path, TEXT_REGION_START, probe_len=60000)


def pool_bounds(exe_path):
    """(start, end) of the string pool in this exe, and whether they were
    mapped or worked out. A mapped build's own extent is exact; anything
    else gets _heuristic_pool_bounds."""
    try:
        build = detect_build(exe_path)
        return build.get("text_region_start", TEXT_REGION_START), build["scan_end"], True
    except UnsupportedExeError:
        start, end = _heuristic_pool_bounds(exe_path)
        return start, end, False


def _mainbin_entries(exe_path):
    """scan_entries() against the exe's own file offsets, bounded by the
    detected build's own pool extent - or, for an unmapped build, a
    heuristic estimate (see _heuristic_pool_bounds) good enough to browse
    but not to trust for editing."""
    start, end, mapped = pool_bounds(exe_path)
    entries = scan_entries(exe_path, region_start=start, region_end=end)
    if mapped:
        build = detect_build(exe_path)
        with open(exe_path, 'rb') as source:
            data = source.read()
        by_offset = {e['offset']: e for e in entries}
        for offset, delta, suffix in _interior_references(data, entries, build).values():
            shared = by_offset[offset].setdefault('shared_suffixes', {})
            shared[delta] = suffix
    return entries


def build_reference_index(exe_path, entries):
    """entry_offset (exe-relative) -> list of exe file offsets holding
    a 4-byte pointer to that entry's RAM address, across every known
    table. Empty list means no known table references it."""
    build = detect_build(exe_path)

    with open(exe_path, "rb") as f:
        exe = f.read()

    entry_by_ram = {build.get("ram_base", RAM_BASE) + e["offset"] - EXE_HEADER_SIZE: e for e in entries}
    refs = {e["offset"]: [] for e in entries}
    refs[None] = []

    for table in build["tables"]:
        start, end = table["range"]
        for off in range(start, end + 4, 4):
            v = struct.unpack_from("<I", exe, off)[0]
            e = entry_by_ram.get(v)
            if e is not None:
                refs[e["offset"]].append(off)
            else:
                target = v - build.get("ram_base", RAM_BASE) + EXE_HEADER_SIZE
                if (build['flow_region_start'] <= target < build['flow_region_end']
                        and exe[target] == 0):
                    refs[None].append(off)

    return refs


def _interior_references(exe, entries, build):
    """Pointer slots sharing a suffix of another string (Russian releases)."""
    ordered = sorted(entries, key=lambda e: e['offset'])
    starts = [e['offset'] for e in ordered]
    base = build.get('ram_base', RAM_BASE)-EXE_HEADER_SIZE
    found = {}
    for table in build['tables']:
        for slot in range(table['range'][0], table['range'][1]+4, 4):
            target = struct.unpack_from('<I', exe, slot)[0]-base
            n = bisect.bisect_right(starts, target)-1
            if n < 0:
                continue
            entry = ordered[n]
            delta = target-entry['offset']
            if 0 < delta < entry['length'] and _is_flowable(entry['offset'], build):
                found[slot] = (entry['offset'], delta,
                               bytes(exe[target:target+entry['length']-delta]))
    return found


PINNED_CATEGORY = N_("Pinned")


def categorize_entries(exe_path, entries):
    """{entry_offset: table_label} for every entry - which of BUILDS'
    named tables (see module docstring) references it, or
    PINNED_CATEGORY for the 6 entries with no known reference at all.
    Purely a GUI grouping aid - has no bearing on what's editable
    (that's still _is_flowable/FLOW_REGION_START/END)."""
    build = detect_build(exe_path)

    with open(exe_path, "rb") as f:
        exe = f.read()

    entry_by_ram = {build.get("ram_base", RAM_BASE) + e["offset"] - EXE_HEADER_SIZE: e for e in entries}
    categories = {e["offset"]: PINNED_CATEGORY for e in entries}

    for table in build["tables"]:
        start, end = table["range"]
        for off in range(start, end + 4, 4):
            v = struct.unpack_from("<I", exe, off)[0]
            e = entry_by_ram.get(v)
            if e is not None:
                categories[e["offset"]] = table["label"]

    return categories


def _is_flowable(offset, build):
    if build is None:
        return False
    return build["flow_region_start"] <= offset < build["flow_region_end"]


def compute_pool_state(entries, build, edits=None):
    """Live budget check for the flowable pool - what a tight repack
    would need given `edits` ({offset: new_text}) layered on entries'
    current text. Doesn't touch disk; safe to call on every keystroke.

    Returns {"used", "capacity", "free", "errors": {offset: message}}.
    `free` goes negative on overflow rather than raising. `errors`
    covers text that can't be encoded at all - excluded from `used`."""
    edits = edits or {}
    used = 0
    errors = {}
    suffix_copies = set()
    for e in entries:
        if not _is_flowable(e["offset"], build):
            continue
        text = edits.get(e["offset"], e["text"])
        try:
            encoded = encode_bytes(text)
            used += len(encoded) + 1
            for delta, suffix in e.get('shared_suffixes', {}).items():
                if encoded[delta:] != suffix:
                    suffix_copies.add(suffix)
        except MainBinParseError as ex:
            errors[e["offset"]] = str(ex)
    used += sum(len(suffix)+1 for suffix in suffix_copies)
    capacity = (build["flow_region_end"] - build["flow_region_start"]
                - build.get("blank_reserve", 0))
    return {"used": used, "capacity": capacity, "free": capacity - used, "errors": errors}


def repack_pool(exe_path, entries, edits, output_path):
    """Rebuild the flowable pool from scratch: every flowable entry's
    current text, packed back-to-back with zero gaps, all table
    references repatched to match. Pinned entries are never touched;
    editing one raises. Raises on a bad build, invalid text, or
    over-budget total (check compute_pool_state first for live
    feedback).

    Returns {"used", "capacity", "free", "entries": [{"offset",
    "old_text", "new_text", "old_pool_offset", "new_pool_offset"}]}."""
    build = detect_build(exe_path)
    flow_start, flow_end = build["flow_region_start"], build["flow_region_end"]
    capacity = flow_end - flow_start - build.get("blank_reserve", 0)

    with open(exe_path, "rb") as f:
        exe = bytearray(f.read())

    by_offset = {e["offset"]: e for e in entries}
    unknown = set(edits) - set(by_offset)
    if unknown:
        raise MainBinEditError(_tr('Unknown entry offset(s): {0}').format(sorted(hex(o) for o in unknown)))

    pinned_edits = {o for o in edits if not _is_flowable(o, build)}
    if pinned_edits:
        raise MainBinEditError(
            _tr('Entry offset(s) {0} have no known table reference and can never be edited - their text/position is fixed, not part of the flowable pool.').format(sorted(hex(o) for o in pinned_edits))
        )

    refs = build_reference_index(exe_path, entries)
    interior = _interior_references(exe, entries, build)
    flowable = [e for e in entries if _is_flowable(e["offset"], build)]

    new_pool = bytearray()
    new_offset_of = {}
    encoded_entries = {}
    for e in flowable:
        text = edits.get(e["offset"], e["text"])
        try:
            encoded = encode_bytes(text)
        except MainBinParseError as ex:
            raise MainBinEditError(_tr('Entry at offset {0:#06x}: {1}').format(e['offset'], ex)) from ex
        new_offset_of[e["offset"]] = flow_start + len(new_pool)
        encoded_entries[e['offset']] = encoded
        new_pool += encoded + b"\x00"

    suffix_targets, copies = {}, {}
    for slot, (entry, delta, suffix) in interior.items():
        if encoded_entries[entry][delta:] == suffix:
            suffix_targets[slot] = new_offset_of[entry]+delta
        else:
            # Editing a parent must not change a different row which shared
            # its old suffix. Give that row its own bytes when sharing ends.
            if suffix not in copies:
                copies[suffix] = flow_start+len(new_pool)
                new_pool += suffix+b'\x00'
            suffix_targets[slot] = copies[suffix]

    used = len(new_pool)
    if used > capacity:
        raise MainBinEditError(
            _tr('Text pool overflow: {0} byte(s) needed, only {1} available ({2} byte(s) over budget). Shorten some entries before saving.').format(used, capacity, used - capacity)
        )
    new_pool += b"\x00" * (flow_end - flow_start - used)
    exe[flow_start:flow_end] = new_pool
    # PAL English/French tables contain shared empty item names. Their old
    # zero bytes are inside the movable pool and must move with it.
    blank_ram = build.get('ram_base', RAM_BASE) + flow_start + used - EXE_HEADER_SIZE
    for slot in refs.get(None, ()):
        exe[slot:slot + 4] = struct.pack('<I', blank_ram)
    for slot, target in suffix_targets.items():
        exe[slot:slot+4] = struct.pack('<I', build.get('ram_base', RAM_BASE)
                                    + target-EXE_HEADER_SIZE)

    report = {"used": used, "capacity": capacity, "free": capacity - used, "entries": []}
    for e in flowable:
        old_offset = e["offset"]
        new_offset = new_offset_of[old_offset]
        new_text = edits.get(old_offset, e["text"])
        new_ram = build.get("ram_base", RAM_BASE) + (new_offset - EXE_HEADER_SIZE)
        packed_ptr = struct.pack("<I", new_ram)
        for slot in refs.get(old_offset, []):
            exe[slot:slot + 4] = packed_ptr
        report["entries"].append({
            "offset": old_offset, "old_text": e["text"], "new_text": new_text,
            "old_pool_offset": old_offset, "new_pool_offset": new_offset,
        })

    with open(output_path, "wb") as f:
        f.write(exe)

    return report
