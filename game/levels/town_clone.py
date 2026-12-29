"""Playable copies of a level, reached through Coal Mining Town's exit.

The copy keeps the original's area number: 2 for town collision, 1 for the mine's planes. The portal
asks for one special load. MAIN.EXE loads the original overlay first, whose code then reads the
copy's own IDX page and loads its overlay over itself.
"""

import struct

from formats.archive import repacker
from game.builds import game_build
from game.levels import area_settings
from game.objects import pickup_edit
from psx import mips
from gui.i18n import tr as _tr

CHUNK = 48
TAG = b"T2TOWN01"


def _rebind(build):
    global BASE, START, SIDE, BOOT, PORTALS, END, DISPATCH, REQUEST
    BASE = build.overlay_base
    START = pickup_edit.EVENT_START - pickup_edit.NPC_REGION_SIZE - 0x200
    SIDE = START + 8
    BOOT = START + 0x10
    PORTALS = START + 0xC0
    END = START + 0x180
    DISPATCH = HELPER + 28
    REQUEST = HELPER + 0x34


HELPER, LOADER = 0x80045080, 0x800453F0  # f_QueueResourceLoad; the area loader's `jal INDEX`
MINE_RETURN = 0x8010C46C
INDEX = 0x80044F58
CD_READ = 0x8001DC40
RESOURCE_CODE = bytes.fromhex(
    "e8ffbd27 0c80033c 18e16324 ff00a230 c0100200 21104300 1000bfaf "
    "0000458c 0400468c 1077000c 00000000 1000bf8f 00000000 0800e003 1800bd27"
)
_BUILD = game_build.Addresses(
    globals(), main=("HELPER", "LOADER", "INDEX", "CD_READ"), overlay={"MINE_RETURN": "A01"}
)
game_build.on_change(_rebind)


def pristine(exe):
    """Whether the routine the older clone replaces is still the game's."""
    return game_build.same_code(exe[2048:], 0x80010000, HELPER, struct.unpack("<15I", RESOURCE_CODE))


def _code(address, rows):
    return b"".join(
        struct.pack("<I", mips.assemble(game_build.localize(row), address + i * 4))
        for i, row in enumerate(rows)
    )


def _main(exe, template):
    area_settings.music_offset(exe, 2, False)
    off = HELPER - 0x80010000 + 2048
    hook = LOADER - 0x80010000 + 2048
    if not pristine(exe) or exe[hook : hook + 8] != _code(LOADER, [f"jal {INDEX}", "nop"]):
        raise ValueError(_tr("The area loader has already been modified."))
    out = bytearray(exe)
    # Tail call preserves the original return value and caller's return address.
    code = _code(
        HELPER,
        [
            "andi t0,a1,255",
            "sll t0,t0,3",
            "lui t1,0x800c",
            "addu t1,t0,t1",
            "lw a2,at@800BE118+4(t1)",
            f"j {CD_READ}",
            "lw a1,at@800BE118(t1)",
            "lbu t0,at@800BF870(s0)",
            f"addiu t1,zero,{template}",
            f"bne t0,t1,{INDEX}",
            "nop",
            f"j {BOOT}",
            "nop",
            "nop",
            "nop",
        ],
    )
    out[off : off + 60] = code
    out[hook : hook + 4] = _code(LOADER, [f"jal {DISPATCH}"])
    return bytes(out)


def linked(exe):
    """Whether the loader goes through this module's dispatcher."""
    hook = LOADER - 0x80010000 + 2048
    return exe[hook : hook + 4] == _code(LOADER, [f"jal {DISPATCH}"])


def side(overlay):
    at = START - BASE
    if len(overlay) > at + 8 and overlay[at : at + 8] == TAG and overlay[at + 8] in (0, 1):
        return overlay[at + 8]
    return None


TEMPLATES = {2: "Coal Mining Town", 1: "Large Mine Underground"}


def template_area(overlay):
    """Old town-only clone projects have zero in the template field."""
    at = SIDE - BASE + 1
    return 1 if overlay[at : at + 1] == b"\x01" else 2


def _overlay(original, clone, trail_slot, template, patch_exit):
    at = START - BASE
    from game.levels import clone_environment

    settings = clone_environment.OFFSET
    if any(original[settings : settings + 32]):
        clone_environment.settings(original, 2 if not clone and patch_exit else template)
    if (
        (patch_exit and area_settings.town_exit(original) is None)
        or any(original[at:settings])
        or any(original[settings + 32 : END - BASE])
    ):
        raise ValueError("The town exit or its reserved patch space has been modified.")
    if len(original) > pickup_edit.WINDOW_LIMIT:
        raise ValueError("The town overlay exceeds the US runtime allocation.")
    out = bytearray(original.ljust(END - BASE, b"\0"))
    out[at : at + 10] = TAG + bytes([clone, template])
    # The generic IDX reader accepts an explicit page in worker mode 1.
    # Restore the worker's native area/mode before handing off to gameplay.
    trail = game_build.here(0x800EF478) + repacker.HEADER_SIZE + trail_slot * 8
    page, trail = game_build.halves(trail)
    high, request = game_build.halves(REQUEST)
    rows = [
        f"lui t0,{high}",
        f"lw t1,{request}(t0)",
        "nop",
        f"bne t1,zero,{BOOT+28}",
        f"sw zero,{request}(t0)",
        f"j {INDEX}",
        "nop",
    ]
    rows += [
        "addiu sp,sp,-24",
        "sw ra,20(sp)",
        "lui t0,0x1f80",
        "lw t1,0x138(t0)",
        "addiu t2,zero,1",
        "sb t2,109(t1)",
        f"addiu t2,zero,{CHUNK}",
        "sb t2,110(t1)",
        f"jal {INDEX}",
        "nop",
        "lui t0,0x1f80",
        "lw t1,0x138(t0)",
        "addiu t2,zero,2",
        "sb t2,109(t1)",
        f"addiu t2,zero,{template}",
        "sb t2,110(t1)",
        f"lui t0,{page}",
        f"lw t1,{trail}(t0)",
        f"lw a2,{trail+4}(t0)",
        "lui t2,0x800c",
        "subu a2,a2,t1",
        "lw a1,at@800BE100(t2)",
        "srl t1,t1,11",
        "addu a1,a1,t1",
        "lui a0,{}".format(game_build.halves(BASE)[0]),
        "addiu a0,a0,{}".format(game_build.halves(BASE)[1]),
        "lw ra,20(sp)",
        f"j {CD_READ}",
        "addiu sp,sp,24",
    ]
    boot = _code(BOOT, rows)
    assert BOOT + len(boot) <= PORTALS
    out[BOOT - BASE : BOOT - BASE + len(boot)] = boot
    if not patch_exit:
        return bytes(out)
    destination = 0x0102 if template == 1 else 0x0200
    for i, (site, _, _) in enumerate(area_settings.EXIT_SITES):
        entry = PORTALS + i * 48
        reg = "v1" if i == 2 else "v0"
        # Use a data byte for the two sides. All executed words are identical
        # even when the CD reader replaces the overlay at the same address.
        stub = _code(
            entry,
            [
                f"lui t0,{game_build.halves(SIDE)[0]}",
                f"lbu t1,{game_build.halves(SIDE)[1]}(t0)",
                f"lui t0,{high}",
                "xori t1,t1,1",
                f"sw t1,{request}(t0)",
                "lui t0,0x1f80",
                "addiu t1,zero,255",
                "sb t1,511(t0)",
                f"j {site+8}",
                f"addiu {reg},zero,{destination}",
            ],
        )
        out[entry - BASE : entry - BASE + len(stub)] = stub
        out[site - BASE : site - BASE + 4] = _code(site, [f"j {entry}"])
    return bytes(out)


def _arrival_offsets(overlay):
    returning = side(overlay)
    if returning is None:
        raise ValueError(_tr("This exit is not linked to a clone."))
    if returning and template_area(overlay) == 1:
        return [(MINE_RETURN - BASE, "v1")]
    offsets = []
    for index, (site, _, _) in enumerate(area_settings.EXIT_SITES):
        entry = PORTALS + index * 48
        if overlay[site - BASE : site - BASE + 4] != _code(site, [f"j {entry}"]):
            raise ValueError(_tr("The walking exit has changed since it was loaded."))
        offsets.append((entry - BASE + 36, "v1" if index == 2 else "v0"))
    return offsets


def linked_arrival(overlay):
    target = 2 if side(overlay) else template_area(overlay)
    arrivals = set()
    for offset, register in _arrival_offsets(overlay):
        word = overlay[offset : offset + 4]
        if len(word) != 4 or word != _code(BASE + offset, [f"addiu {register},zero,{target*256+word[0]}"]):
            raise ValueError(_tr("This overlay has an unknown walking exit."))
        arrivals.add(word[0])
    if len(arrivals) != 1:
        raise ValueError(_tr("The walking exits have different arrival points."))
    return arrivals.pop()


def link_arrivals(exe, town, clone, outbound, inbound):
    template = template_area(clone)
    if side(town) != 0 or side(clone) != 1 or template_area(town) != template:
        raise ValueError(_tr("The two exits belong to different links."))
    result = []
    for overlay, area, arrival in ((town, template, outbound), (clone, 2, inbound)):
        linked_arrival(overlay)
        if not 0 <= arrival < len(area_settings.arrivals(exe, area)):
            raise ValueError(_tr("Select an arrival point in the destination area."))
        edited = bytearray(overlay)
        for offset, _register in _arrival_offsets(overlay):
            edited[offset] = arrival
        result.append(bytes(edited))
    return tuple(result)


def build(dat, idx, img, exe, overlay, mine_overlay=None):
    """Return a self-contained patched project file set without touching inputs."""
    if len(idx) != CHUNK * 2048:
        raise ValueError(_tr("Cloning needs a 48-page US project without an existing clone."))
    template = 1 if mine_overlay is not None else 2
    if template == 1:
        # Plane 16 in the mine has a native return boundary to town arrival 0.
        off = MINE_RETURN - BASE
        if mine_overlay[off : off + 4] != _code(MINE_RETURN, ["addiu v1,zero,512"]):
            raise ValueError("The mine's return boundary has an unfamiliar destination.")
    main = _main(exe, template)
    chunks = repacker._idx_chunks_from_bytes(idx, len(dat))
    town = chunks[4 + template]
    split = max(c["dat_end"] for c in chunks)
    source_trails = [(s, e) for s, e in town["trail_ranges"] if s]
    if (
        split % 2048
        or len(img) % 2048
        or town["img_end"] > len(img)
        or any(s < split for c in chunks for s, e in c["trail_ranges"] if s)
        or any(s % 2048 for s, e in source_trails)
    ):
        raise ValueError(_tr("The town archives do not have the expected sector layout."))
    # Place private SDAT before all TRAILs to preserve the editor's repack layout.
    geometry = dat[town["dat_start"] : town["dat_end"]]
    data = bytearray(repacker.pad_to_sector(dat[:split] + geometry + dat[split:]))
    for c in chunks:
        c["trail_ranges"] = [
            (s + len(geometry), e + len(geometry)) if s else (0, 0) for s, e in c["trail_ranges"]
        ]
    trails = []
    for s, e in source_trails:
        trails.append((len(data), len(data) + e - s))
        data.extend(repacker.pad_to_sector(dat[s:e]))
    source = _overlay(overlay, 0, len(trails), template, True)
    originals = {"A02.BIN": source}
    if template == 1:
        originals["A01.BIN"] = _overlay(mine_overlay, 0, len(trails), template, False)
    clone = _overlay(mine_overlay if template == 1 else overlay, 1, len(trails), template, template == 2)
    trails.append((len(data), len(data) + len(clone)))
    data.extend(repacker.pad_to_sector(clone))
    textures = img[town["img_start"] : town["img_end"]]
    chunks.append(
        dict(
            town,
            dat_start=split,
            dat_end=split + len(geometry),
            img_start=len(img),
            img_end=len(img) + len(textures),
            trail_ranges=trails,
        )
    )
    index = repacker._idx_bytes_from_chunks(chunks, idx + bytes(2048))
    repacker._idx_chunks_from_bytes(index, len(data))
    return {
        "TOMBA2.IDX": index,
        "TOMBA2.DAT": bytes(data),
        "TOMBA2.IMG": img + textures,
        "MAIN.EXE": main,
        **originals,
    }


def clone_record(idx):
    if len(idx) != (CHUNK + 1) * 2048:
        return None
    pairs = struct.iter_unpack("<II", idx[CHUNK * 2048 + repacker.HEADER_SIZE :])
    return next(reversed([(s, e) for s, e in pairs if s]), None)
