"""The game's System messages, such as "acquired!" and "Max Vitality increased by 1!".

They are in System chunk file 3. The table of offsets starts at byte 16, the text base is that plus
the first u16 in halfwords, and the second u16 is the number of entries. f_QueueResourceMessage
(script command 40, modes 0 and 1) shows one of them.
"""

import struct
from gui.i18n import tr as _tr

RESIDENT_CHUNK = 1
FILE_ID = 3
TABLE = 16


def text_at(blob, base, offset, cells=False):
    """The message `offset` into the text at `base`, control bytes as {$XX} like the TXTD reader.
    The Japanese game counts and stores 16-bit units; `cells` is its 8x8 font."""
    from game.builds import game_build

    if game_build.current().japanese:
        from formats.text import jptext

        text = jptext.decode(blob, base + 2 * offset)[0]
        if not cells:
            return text
        small = jptext.decode_cells(blob, base + 2 * offset)[0]
        return small if small.count("{$") <= text.count("{$") else text  # the Chinese build draws both alike
    from formats.text.tombadict import letters

    at, text = base + offset, []
    while at < len(blob) and blob[at] != 0xFF:
        byte = blob[at]
        text.append(letters[byte] if byte in letters else "{$%02X}" % byte)
        at += 1
    return "".join(text)


def parse(blob):
    """[text] in entry order."""
    room, count = struct.unpack_from("<HH", blob, 0)
    offsets = struct.unpack_from(f"<{count}H", blob, TABLE)
    return [text_at(blob, TABLE + room * 2, offset, True) for offset in offsets]


def load(dat_path, idx_path):
    from gui.level.scene.files import area_files

    start, files = area_files(idx_path, RESIDENT_CHUNK)
    where = {fid: (offset, size) for _, fid, offset, size in files}.get(FILE_ID)
    if where is None:
        raise ValueError(_tr("The System chunk has no message table (file 3)."))
    offset, size = where
    with open(dat_path, "rb") as source:
        source.seek(start + offset)
        return parse(source.read(size))


HINT_FILE_ID = 2


def parse_bank(blob):
    """[text] of the hint / sign / place-name resource (System chunk file 2).
    Unlike file 3 its table has two half-words per entry (offset, a constant),
    f_SpawnMovementHintActor reads text at table + 4 * count (the header's first
    half-word). The doors of a town show their room's name from here."""
    count = struct.unpack_from("<H", blob, 0)[0]
    return [
        text_at(blob, TABLE + count * 4, struct.unpack_from("<H", blob, TABLE + 4 * n)[0])
        for n in range(count)
    ]


def parse_hints(blob):
    """{id: text on one line}."""
    return {n: text.replace("\n", " ") for n, text in enumerate(parse_bank(blob))}


def load_hints(dat_path, idx_path):
    from gui.level.scene.files import area_files

    start, files = area_files(idx_path, RESIDENT_CHUNK)
    where = {fid: (offset, size) for _, fid, offset, size in files}.get(HINT_FILE_ID)
    if where is None:
        raise ValueError(_tr("The System chunk has no hint table (file 2)."))
    offset, size = where
    with open(dat_path, "rb") as source:
        source.seek(start + offset)
        return parse_hints(source.read(size))
