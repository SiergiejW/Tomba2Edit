"""Narrows the wedge of the level Town draws, for levels denser than Town.

Every frame Town lists the drawmap cells in a triangle in front of the camera and processes every
polygon in them (see formats/level_drawmaps/visibility.py). The triangle is 40 degrees to each side,
but the screen shows only 24.6 (4:3) or 31.4 (16:9). At 32 degrees nothing visible is lost in either
and a dense level runs faster; 28 is safe for 4:3 only.

The angle is set in two places of one routine in A00.BIN: 0x8013F190 for location 1 and 0x8013F244
for the default, in units of 4096 to a turn.

    python -m game.levels.view_wedge A00.BIN A00.narrow.BIN [degrees]
"""

import struct
import sys
from game.builds import game_build
from gui.i18n import tr as _tr

# `addiu rt, zero, 0x1C7`: in A00, and as offsets into the open build's file.
ANGLES = (0x8013F190, 0x8013F244)
SITES = ()


def _rebind(build):
    global SITES
    there = [build.overlay("A00", at) for at in ANGLES]
    SITES = tuple(at - build.overlay_base for at in there) if all(there) else ()


game_build.on_change(_rebind)
STOCK = 0x1C7
NARROW = 0x16C  # 32 degrees


class WedgeError(ValueError):
    """Raised when the overlay is not the open game's A00.BIN."""


def angle(degrees):
    return round(degrees * 4096 / 360)


def half_angle(overlay):
    """The half-angle the overlay sets, or raise if it is not A00.BIN."""
    found = set()
    if not SITES or len(overlay) < max(SITES) + 4:
        raise WedgeError(_tr("this is not this version's A00.BIN"))
    for at in SITES:
        word = struct.unpack_from("<I", overlay, at)[0]
        if word >> 26 != 0x09 or (word >> 21) & 31:
            raise WedgeError(_tr("this is not this version's A00.BIN"))
        found.add(word & 0xFFFF)
    if len(found) != 1:
        raise WedgeError(_tr("the overlay's two half-angles differ"))
    return found.pop()


def narrow(overlay, value=NARROW):
    """`overlay` with the view half-angle set to `value`."""
    half_angle(overlay)
    if not 0 < value <= STOCK:
        raise WedgeError(_tr("the half-angle must not be smaller than the original"))
    out = bytearray(overlay)
    for at in SITES:
        struct.pack_into("<H", out, at, value)
    return bytes(out)


def _main(argv):
    if len(argv) not in (3, 4):
        print(__doc__.strip().splitlines()[-1].strip())
        return 2
    with open(argv[1], "rb") as f:
        overlay = f.read()
    value = angle(float(argv[3])) if len(argv) == 4 else NARROW
    with open(argv[2], "wb") as f:
        f.write(narrow(overlay, value))
    print(f"{argv[2]}: view half-angle {value * 360 / 4096:.1f} degrees")
    return 0


if __name__ == "__main__":
    sys.exit(_main(sys.argv))
