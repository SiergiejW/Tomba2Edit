"""Editable US retail area music and the Coal Mining Town walking exit."""
import struct

from game import game_build, warps
from gui.i18n import tr as _tr, N_


HEADER = "0bcbb30fa93e299480a874c831681da88a8ab1fc9e7ba076e2240a0205b05571"
TRACK_COUNTS = (5, 5, 5, 4, 4, 5, 3, 1)
TRACKS = tuple(channel * 8 + track for channel, count in enumerate(TRACK_COUNTS)
               for track in range(count))
# Both code paths load their table address immediately before indexing by area.
MUSIC_CODE = bytes.fromhex("03004010 0a80023c fbd30108 684f4224 0a80023c 504f4224 21106200 00005090")


def music_offset(exe, area, purified):
    build = game_build.identify_bytes(exe)
    base = struct.unpack_from('<I', exe, 0x18)[0]
    table = build.main(0x800A4F68 if purified else 0x800A4F50)
    address = build.main(0x80074FD4)
    if not table or not address or not 0 <= area < 21:
        raise ValueError(_tr("This build has no verified area music loader."))
    at = address-base+0x800
    code = exe[at:at+len(MUSIC_CODE)]
    if (len(code) != len(MUSIC_CODE) or code[:4] != MUSIC_CODE[:4]
            or (build.identity and code != MUSIC_CODE) or any(
            game_build._mask(a) != game_build._mask(b)
            for a, b in zip(game_build._words(code), game_build._words(MUSIC_CODE)))):
        raise ValueError(_tr("This build has no verified area music loader."))
    references = game_build.references(game_build._words(code), address)
    target = table-base+0x800+area
    if table not in references.values() or not 0 <= target < len(exe):
        raise ValueError(_tr("This build has no verified area music loader."))
    return target


# Area update and both actor paths implement the same physical exit.
# Validate the instructions around each editable immediate, including its store.
EXIT_SITES = (
    (0x8011262C, bytes.fromhex("370162a00700a2a0"), bytes.fromhex("02243100a4a03200a2a4")),
    (0x801126C8, bytes.fromhex("370162a00700a2a0"), bytes.fromhex("02243100a4a03200a2a4")),
    (0x80112724, bytes.fromhex("08f84224070043a0"), bytes.fromhex("0324310044a0320043a4")),
)


def town_exit(overlay):
    destinations = set()
    for address, prefix, suffix in EXIT_SITES:
        at = address - game_build.US_OVERLAY_BASE
        if overlay[at-8:at] != prefix or overlay[at+2:at+12] != suffix:
            return None
        destinations.add(struct.unpack_from("<H", overlay, at)[0])
    return divmod(destinations.pop(), 256) if len(destinations) == 1 else None


def arrivals(exe, area):
    """Verified ordinary entry records. Area 3 runs a special entry actor."""
    music_offset(exe, area, False)
    if area == 3 or not 0 <= area < warps.AREAS:
        return []
    at = warps.POINTERS - 0x80010000 + 0x800 + area * 4
    start, end = struct.unpack_from("<II", exe, at)
    if not 0x800A4FE0 <= start < end <= 0x800A53B8 or (end-start) % 8:
        raise ValueError(_tr("The area's arrival table has an unfamiliar layout."))
    return warps.spawns(exe, area)[:(end-start)//8]


def redirect_town_exit(overlay, exe, area, arrival):
    if town_exit(overlay) is None:
        raise ValueError(_tr("The walking exit has changed since it was loaded."))
    if not 0 <= arrival < len(arrivals(exe, area)):
        raise ValueError(_tr("Select an arrival point in the destination area."))
    out = bytearray(overlay)
    for address, _, _ in EXIT_SITES:
        struct.pack_into("<H", out, address - game_build.US_OVERLAY_BASE, area * 256 + arrival)
    return bytes(out)


# The initialization call in the unpurified scene controller. The argument
# and following call distinguish each site even after the effect is disabled.
WEATHER = {
    8: (N_("Snow"), 0xDB14, bytes.fromhex("00050424"), bytes.fromhex("21280000 add4010c")),
    12: (N_("Rain"), 0xC570, bytes.fromhex("01090424"), bytes.fromhex("21280000 bc54040c")),
    15: (N_("Snow"), 0x3554, bytes.fromhex("050c0424"), bytes.fromhex("21280000 add4010c")),
}
SPAWN_EFFECT = bytes.fromhex("3dc4000c")


def weather_enabled(overlay, chunk):
    if chunk not in WEATHER:
        return None
    _, at, before, after = WEATHER[chunk]
    if overlay[at-4:at] != before or overlay[at+4:at+12] != after:
        return None
    word = overlay[at:at+4]
    if word in (bytes(4), SPAWN_EFFECT):
        return word == SPAWN_EFFECT
    return None


def set_weather(overlay, chunk, enabled):
    if weather_enabled(overlay, chunk) is None:
        raise ValueError(_tr("This level has an unfamiliar weather controller."))
    at = WEATHER[chunk][1]
    return overlay[:at] + (SPAWN_EFFECT if enabled else bytes(4)) + overlay[at+4:]
