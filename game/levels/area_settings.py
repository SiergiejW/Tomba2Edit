"""Editable area music and the Coal Mining Town walking exit."""

import struct

from game.builds import game_build
from game.objects import warps
from gui.i18n import tr as _tr, N_

HEADER = "0bcbb30fa93e299480a874c831681da88a8ab1fc9e7ba076e2240a0205b05571"
TRACK_COUNTS = (5, 5, 5, 4, 4, 5, 3, 1)
US_TRACKS = tuple(channel * 8 + track for channel, count in enumerate(TRACK_COUNTS) for track in range(count))
# The Japanese BGM.XA holds the same 32 pieces in another order: in that of US_TRACKS, where each one is.
JP_ORDER = (
    41,
    0,
    9,
    33,
    57,
    8,
    49,
    42,
    1,
    52,
    17,
    18,
    10,
    11,
    35,
    48,
    25,
    27,
    3,
    40,
    32,
    24,
    19,
    56,
    16,
    2,
    50,
    51,
    26,
    43,
    34,
    58,
)
US_STOPPED = 42  # what plays while time is stopped
TRACKS, SAME_IN_US, STOPPED = US_TRACKS, {n: n for n in US_TRACKS}, US_STOPPED


def _rebind(build):
    global TRACKS, SAME_IN_US, STOPPED
    order = JP_ORDER if build.japanese else US_TRACKS
    SAME_IN_US = dict(zip(order, US_TRACKS))
    TRACKS, STOPPED = tuple(sorted(order)), order[US_TRACKS.index(US_STOPPED)]


game_build.on_change(_rebind)
# Both code paths load their table address immediately before indexing by area.
MUSIC_CODE = bytes.fromhex("03004010 0a80023c fbd30108 684f4224 0a80023c 504f4224 21106200 00005090")


def music_offset(exe, area, purified):
    build = game_build.identify_bytes(exe)
    base = struct.unpack_from('<I', exe, 0x18)[0]
    table = build.main(0x800A4F68 if purified else 0x800A4F50)
    address = build.main(0x80074FD4)
    if not table or not address or not 0 <= area < 21:
        raise ValueError(_tr("This build has no verified area music loader."))
    at = address - base + 0x800
    code = exe[at : at + len(MUSIC_CODE)]
    if (
        len(code) != len(MUSIC_CODE)
        or code[:4] != MUSIC_CODE[:4]
        or (build.identity and code != MUSIC_CODE)
        or any(
            game_build._mask(a) != game_build._mask(b)
            for a, b in zip(game_build._words(code), game_build._words(MUSIC_CODE))
        )
    ):
        raise ValueError(_tr("This build has no verified area music loader."))
    references = game_build.references(game_build._words(code), address)
    target = table - base + 0x800 + area
    if table not in references.values() or not 0 <= target < len(exe):
        raise ValueError(_tr("This build has no verified area music loader."))
    return target


# Area update and both actor paths implement the same physical exit.
# Validate the instructions around each editable immediate, including its store.
EXIT_SITES = (
    (0x8011262C, bytes.fromhex("370162a00700a2a0"), bytes.fromhex("02243100a4a03200a2a4")),
    (0x801126C8, bytes.fromhex("370162a00700a2a0"), bytes.fromhex("02243100a4a03200a2a4")),
    (0x80112724, bytes.fromhex("070043a0"), bytes.fromhex("0324310044a0320043a4")),
)


_BUILD = game_build.Addresses(globals(), overlay={"EXIT_SITES": "A02"})


def town_exit(overlay):
    destinations = set()
    for address, prefix, suffix in EXIT_SITES:
        at = address - game_build.current().overlay_base
        if at < 8 or overlay[at - len(prefix) : at] != prefix or overlay[at + 2 : at + 12] != suffix:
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
    # The records lie in one run that ends where the pointers to them begin.
    first, last = (warps.POINTERS - n * warps.RECORD for n in (153, 30))
    if not first <= start < end <= last or (end - start) % 8:
        raise ValueError(_tr("The area's arrival table has an unknown layout."))
    return warps.spawns(exe, area)[: (end - start) // 8]


def redirect_town_exit(overlay, exe, area, arrival):
    if town_exit(overlay) is None:
        raise ValueError(_tr("The walking exit has changed since it was loaded."))
    if not 0 <= arrival < len(arrivals(exe, area)):
        raise ValueError(_tr("Select an arrival point in the destination area."))
    out = bytearray(overlay)
    for address, _, _ in EXIT_SITES:
        struct.pack_into("<H", out, address - game_build.current().overlay_base, area * 256 + arrival)
    return bytes(out)


# The initialization call in the unpurified scene controller. The argument
# and following call distinguish each site even after the effect is disabled.
WEATHER = {  # chunk: name, overlay, the call, the word before it, what the next call reaches
    8: (N_("Snow"), "A04", 0x80116AB0, bytes.fromhex("00050424"), (0x800752B4, "MAIN")),
    12: (N_("Rain"), "A08", 0x8011550C, bytes.fromhex("01090424"), (0x801152F0, "A08")),
    15: (N_("Snow"), "A0B", 0x8010C4F0, bytes.fromhex("050c0424"), (0x800752B4, "MAIN")),
}
SPAWN_EFFECT = 0x800310F4


def _weather_site(chunk):
    """(offset of the call, the call as shipped, the words after it) in this build, or None."""
    build = game_build.current()
    _, image, address, _, (follows, where) = WEATHER[chunk]
    places = build.overlay(image, address), build.main(SPAWN_EFFECT), build.address(follows, where)
    if not all(places):
        return None
    call, following = (struct.pack("<I", 0x0C000000 | (p & 0x0FFFFFFF) >> 2) for p in places[1:])
    return places[0] - build.overlay_base, call, bytes.fromhex("21280000") + following


def weather_enabled(overlay, chunk):
    site = _weather_site(chunk) if chunk in WEATHER else None
    if site is None:
        return None
    at, call, after = site
    if overlay[at - 4 : at] != WEATHER[chunk][3] or overlay[at + 4 : at + 12] != after:
        return None
    word = overlay[at : at + 4]
    if word in (bytes(4), call):
        return word == call
    return None


def set_weather(overlay, chunk, enabled):
    if weather_enabled(overlay, chunk) is None:
        raise ValueError(_tr("This level has an unknown weather controller."))
    at, call, _ = _weather_site(chunk)
    return overlay[:at] + (call if enabled else bytes(4)) + overlay[at + 4 :]
