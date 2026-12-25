"""The Laughing and Crying Fruits of Donglin Forest: placed objects of its own program (overlay A06).

A record's slot says which: the high half is the face (0 plain, 1 laughing, 2 crying), the low half an
entry of two tables - whether the door hangs on a rope, and the height a hanging one comes back from.
"""
import struct

from game import game_build, placement
from gui.i18n import N_, tr as _tr

AREA = 6
HANDLER = 0x80129C50
HANGS, HEIGHTS = 0x80148034, 0x80148044
_BUILD = game_build.Addresses(globals(), overlay={"HANDLER": "A06", "HANGS": "A06", "HEIGHTS": "A06"})

FACES = (N_("Fruit with a face"), N_("Laughing Fruit"), N_("Crying Fruit"))
ROPE = 700                          # how far above a hanging door its rope starts
LIFT = 256                          # how high above the floor one hangs


def name(slot):
    face = slot >> 4
    return _tr(FACES[face]) if face < len(FACES) else None


def hangs(overlay, slot, tables=None):
    """Whether that one is on a rope. tables: where HANGS is, when it is not where Donglin Forest has it."""
    return bool(overlay[(tables or HANGS) - placement.OVERLAY_BASE + (slot & 15)])


def slot(overlay, face, rope, height, tables=None):
    """The slot of such a door standing at `height`."""
    if not HANGS or not HEIGHTS:
        raise ValueError(_tr("These fruits were not found in this version of the game."))
    at = (tables or HANGS) - placement.OVERLAY_BASE
    hangs = overlay[at:at + 16]
    heights = struct.unpack_from("<16h", overlay, at + HEIGHTS - HANGS)
    fits = [n for n in range(16) if bool(hangs[n]) == rope and (not rope or heights[n] != -1)]
    if not fits:
        raise ValueError(_tr("These fruits were not found in this version of the game."))
    # A hanging door drops back in from above, so from the lowest height that is above it.
    return face << 4 | min(fits, key=lambda n: (heights[n] > height, abs(heights[n] - height)) if rope else n)
