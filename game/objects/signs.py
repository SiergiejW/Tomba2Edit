"""Signposts: objects run by the resident handler 0x80073CD8 (kind 15).

When Tomba reads one, the handler spawns a message actor (0x8007E110) that shows entry `table[slot]`
of the sign bank, System chunk file 2. The bank has a 4-byte table at +16 (offset, aux), text at 16
+ 4 * first u16, and 0xFF after each entry. The id table is at 0x800A4CA8 in MAIN.EXE, a halfword
per slot.

The shared bank cannot grow, so a signpost with its own text is a small block in the area's NPC
region. It sets the game's pointer to its own one-entry bank, runs the real handler as slot 33
(whose id is 0) and puts the pointer back. The message window keeps the pointers it opened with.
"""

import struct
from game.builds import game_build
from gui.i18n import tr as _tr

HANDLER = 0x80073CD8
ID_TABLE = 0x800A4CA8
SIGN_CHUNK, SIGN_FILE = 1, 2
SLOTS = range(0, 34)


def sign_bank(dat_path, idx_path):
    """[text] for every entry of the sign bank, control bytes as {$XX}."""
    from gui.level.scene.files import area_files
    from formats.text import system_messages

    start, files = area_files(idx_path, SIGN_CHUNK)
    where = {fid: (offset, size) for _, fid, offset, size in files}.get(SIGN_FILE)
    if where is None:
        raise ValueError(_tr('The System chunk has no sign bank (file 2).'))
    with open(dat_path, 'rb') as source:
        source.seek(start + where[0])
        return system_messages.parse_bank(source.read(where[1]))


def sign_id(exe, slot):
    """The sign bank entry a signpost of scene-record `slot` shows, or None."""
    if slot not in SLOTS:
        return None
    main = struct.unpack_from('<I', exe, 24)[0]
    at = ID_TABLE - main + 0x800 + 2 * slot
    return struct.unpack_from('<h', exe, at)[0] if at + 2 <= len(exe) else None


def sign_text(exe, bank, slot):
    """(id, text) of the sign for `slot`, or None."""
    number = sign_id(exe, slot)
    if number is None or not 0 <= number < len(bank):
        return None
    return number, bank[number]


BANK_POINTER = 0x800ECF60  # where the game keeps the sign bank's address
OWN_SLOT = 33  # no area uses it, and its table id is 0
BOX = 0x02FF  # the second table halfword retail signs have
MARK = b"T2SIGN1\0"
MARK_AT, BANK_AT = 0x40, 0x50
LINE, LINES = 40, 4
JP_LINE = 20  # kanji are two Latin letters wide
_BUILD = game_build.Addresses(globals(), main=("HANDLER", "ID_TABLE", "BANK_POINTER"))


def encode(text):
    """The game's bytes for `text`, its end mark included, or ValueError naming what it can't show."""
    from formats.text.tombadict import letters

    japanese = game_build.current().japanese
    width = JP_LINE if japanese else LINE
    codes = {}
    for byte, letter in letters.items():
        codes.setdefault(letter, byte)
    lines = text.strip().replace("\r", "").split("\n")
    if not lines[0]:
        raise ValueError(_tr("A signpost needs some text."))
    if len(lines) > LINES or any(len(line) > width for line in lines):
        raise ValueError(_tr("A signpost can have {0} lines of {1} characters.").format(LINES, width))
    joined = "\n".join(lines)
    if japanese:
        from formats.text import jptext

        # This font has the full-width letters only.
        return jptext.encode(joined.translate({c: c + 0xFEE0 for c in range(0x21, 0x7F)}))
    unknown = sorted({c for c in joined if c not in codes})
    if unknown:
        raise ValueError(_tr("The game's font has no ") + " ".join(map(repr, unknown)))
    return bytes(codes[c] for c in joined) + b"\xff"


def _stub(address):
    from psx import mips

    bank = address + BANK_AT
    high = (BANK_POINTER + 0x8000) >> 16
    low = BANK_POINTER - (high << 16)
    rows = (
        "addiu sp, sp, -0x18",
        "sw ra, 0x10(sp)",
        "sw s0, 0x14(sp)",
        f"lui v0, {high:#x}",
        f"lw s0, {low}(v0)",
        f"lui v1, {(bank + 0x8000) >> 16:#x}",
        f"addiu v1, v1, {bank - (((bank + 0x8000) >> 16) << 16)}",
        f"jal {HANDLER:#x}",
        f"sw v1, {low}(v0)",
        f"lui v0, {high:#x}",
        f"sw s0, {low}(v0)",
        "lw ra, 0x10(sp)",
        "lw s0, 0x14(sp)",
        "jr ra",
        "addiu sp, sp, 0x18",
    )
    return struct.pack(f"<{len(rows)}I", *(mips.assemble(row, address + 4 * n) for n, row in enumerate(rows)))


def _block(address, text):
    from game.characters import new_npc

    raw = encode(text)
    out = bytearray(new_npc.BLOCK)
    code = _stub(address)
    out[: len(code)] = code
    out[MARK_AT : MARK_AT + len(MARK)] = MARK
    struct.pack_into("<H", out, BANK_AT, 1)
    struct.pack_into("<2H", out, BANK_AT + 16, 0, BOX)
    out[BANK_AT + 20 : BANK_AT + 20 + len(raw)] = raw
    return bytes(out)


def custom_text(overlay, handler):
    """The text of a signpost made here whose handler is `handler`, else None."""
    from formats.text.tombadict import letters
    from game.characters import new_npc

    at = handler - new_npc.BASE
    if at < new_npc.BLOCKS_AT or at + new_npc.BLOCK > min(len(overlay), new_npc.REGION_END):
        return None
    if overlay[at + MARK_AT : at + MARK_AT + len(MARK)] != MARK:
        return None
    start = at + BANK_AT + 20
    if game_build.current().japanese:
        from formats.text import jptext

        return jptext.decode(overlay, start, at + new_npc.BLOCK)[0]
    return "".join(letters.get(b, "?") for b in overlay[start : overlay.index(0xFF, start)])


def set_text(overlay, handler, text):
    """The overlay with the custom signpost at `handler` saying `text`."""
    from game.characters import new_npc

    if custom_text(overlay, handler) is None:
        raise ValueError(_tr("That signpost's text was not made in the editor."))
    out = bytearray(overlay)
    at = handler - new_npc.BASE
    out[at : at + new_npc.BLOCK] = _block(handler, text)
    return bytes(out)


def add_sign(overlay, exe, source, position, text, record=None):
    """(overlay, MAIN.EXE) with a new signpost saying `text` at `position`.
    `source` is the overlay offset of one of the area's signpost records, or a
    table without one with the `record` to use."""
    from game.characters import new_npc
    from game.objects import object_copy

    out = new_npc._editable_overlay(overlay)
    free = [n for n in range(new_npc.MAX_NPCS) if n not in new_npc.used_blocks(out)]
    if not free:
        raise ValueError(_tr("There is no space for another custom signpost in this area."))
    at = new_npc.BLOCKS_AT + free[0] * new_npc.BLOCK
    handler = new_npc.BASE + at
    out[at : at + new_npc.BLOCK] = _block(handler, text)
    return object_copy.copy_placement(
        bytes(out), exe, source, position, slot=OWN_SLOT, handler=handler, record=record
    )
