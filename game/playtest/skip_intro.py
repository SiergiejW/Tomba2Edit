"""Boot mods: skip the logo and opening movie, or skip the story intro.

Every release has the same code in these places, so it is found by its instructions rather than by
address. Addresses below are US retail's. See docs/skip-intro.md.

LOGOS: boot straight to the title screen
    The boot executable named in SYSTEM.CNF (loaded at 0x80010000) shows "SCEA
    presents" and loops on 0x8001138C, which plays \\MOVIE\\LOGO.STR until it
    returns nonzero. The call becomes `addiu v0, zero, 1`, which ends the loop at
    once. The presentation renderer, where there is one, starts in its finished
    state (3), so it still clears the screen and restores the display.
    DEMO.BIN (the title overlay, 0x80106228) state 1 calls the movie player
    0x80106F80 for \\MOVIE\\OP.STR in the same way and gets the same change.
    Demos still run when the title screen is left idle.

STORY: New Game goes straight to the first area
    GAME.BIN (0x80106228) runs its top state from the main worker's +0x48/+0x4A.
    New Game (0x801086E0) sets (2,0). Its handler (0x8010882C) calls SOP.BIN's
    intro controller (0x80109450) every frame, until SOP's last state zeroes worker
    +0x4E..+0x54 and adds one to +0x4C. Then (2,0) moves on to (2,1), the area load
    that Load Game also uses. The patch sets the same values as SOP's last state and continues
    from there.
"""

from dataclasses import dataclass
import re
import struct

from game.builds import game_build
from gui.i18n import tr as _tr


class SkipIntroError(ValueError):
    """A file this patch doesn't recognise."""


class NoLogo(SkipIntroError):
    """A boot executable that plays no logo movie: some translations and the
    US demo start through a program of their own."""


DONE = 0x24020001  # addiu v0, zero, 1
STORY_DONE = (0x8E030138, 0, 0xA460004E, 0xA4600052)  # lw v1,312(s0); nop; sh zero,78(v1); sh zero,82(v1)
INTRO = 0x80109450  # SOP's controller
# DEMO.BIN's movie player, which the patch leaves no trace of.
PLAYERS = {
    'de-retail': 0x80109780,
    'es-retail': 0x801099B0,
    'eu-retail': 0x801095E0,
    'fr-retail': 0x80109A70,
    'it-retail': 0x80109CA0,
    'jp-demo': 0x80025B40,
    'jp-retail': 0x80108710,
    'proto-0928': 0x80106CF8,
    'proto-1111': 0x80106E68,
    'us-demo': 0x8010D738,
    'us-retail': 0x80106F80,
}
ANY = (0, 0)
JAL = (0x0C000000, 0xFC000000)
J = (0x08000000, 0xFC000000)
STORY_AT = 28  # words from the handler's start to its SOP call


def find(words, pattern):
    """Where `pattern` - words, or (value, mask) - occurs, as word indexes."""
    tests = [p if isinstance(p, tuple) else (p, 0xFFFFFFFF) for p in pattern]
    key, first = next((i, v) for i, (v, m) in enumerate(tests) if m == 0xFFFFFFFF)
    return [
        i - key
        for i, w in enumerate(words)
        if w == first
        and key <= i <= len(words) - len(tests) + key
        and all(words[i - key + k] & m == v for k, (v, m) in enumerate(tests))
    ]


def words_of(data, header=0):
    return struct.unpack_from(f'<{(len(data) - header) // 4}I', data, header)


def target(word):
    return 0x80000000 | (word & 0x3FFFFFF) << 2


def jal(address):
    return 0x0C000000 | address >> 2 & 0x3FFFFFF


def title_call(words):
    """DEMO.BIN's `jal` to the opening movie (or what replaced it)."""
    found = [
        i
        for i in find(
            words,
            (
                ANY,
                0x00002021,
                (0x10400000, 0xFFFF0000),
                (0x3C020000, 0xFFFE0000),
                0x8E030138,
                0,
                0x94620048,
                0xA460004A,
                0x24420001,
            ),
        )
        if words[i] == DONE or words[i] & JAL[1] == JAL[0]
    ]
    return found[0] if len(found) == 1 else None


def story_handler(words):
    """GAME.BIN's (2,0) handler, or None."""
    found = find(
        words,
        (
            0x8E030138,
            0xAFBF0024,
            0x9464004C,
            0,
            (0x10800000, 0xFFFF0000),
            0x24020001,
            (0x10820000, 0xFFFF0000),
            0,
            J,
            0,
            0x9463004E,
            0,
        ),
    )
    return found[0] if len(found) == 1 else None


@dataclass(frozen=True)
class Patch:
    kind: str  # logo, title or story
    file: str  # name on the disc

    @property
    def relative(self):
        """Position of the file in a project."""
        return ("BIN/" + self.file) if self.file.upper().endswith(".BIN") else self.file

    def sites(self, data):
        """[(offset, the game's words, the patch's)], the most important first."""
        found = getattr(self, '_' + self.kind)(data)
        if not found:
            raise SkipIntroError(_tr("{0} differs from the original in this version of the game.").format(self.file))
        return found

    def _logo(self, data):
        if data[:8] != b'PS-X EXE':
            return None
        words = words_of(data, 0x800)
        base = struct.unpack_from('<I', data, 24)[0]
        loops = [
            i for i in find(words, (ANY, 0, 0x1040FFFD)) if words[i] == DONE or words[i] & JAL[1] == JAL[0]
        ]
        if not loops:
            raise NoLogo(_tr('{0} plays no logo movie.').format(self.file))
        at = loops[0]
        # The player is the routine after the one that calls it in a loop.
        player = next(
            (n for n in range(at, len(words)) if words[n] >> 16 == 0x27BD and words[n] & 0x8000), None
        )
        if len(loops) > 1 or player is None or words[at] not in (DONE, jal(base + player * 4)):
            return None
        out = [(0x800 + at * 4, (jal(base + player * 4),), (DONE,))]
        for n in find(words, (ANY, 0x02A0A021, 0x02A0B821)):
            if words[n] in (0x0000A821, 0x24150003):
                out.append(
                    (0x800 + n * 4, (0x0000A821,), (0x24150003,))
                )  # addu s5,zero,zero / addiu s5,zero,3
        return out

    def _title(self, data):
        at = title_call(words_of(data))
        player = PLAYERS.get(game_build.current().name)
        return None if at is None or not player else [(at * 4, (jal(player),), (DONE,))]

    def _story(self, data):
        words = words_of(data)
        at = story_handler(words)
        if at is None:
            return None
        return [((at + STORY_AT) * 4, (jal(game_build.here(INTRO, 'SOP')), 0, words[at + 8], 0), STORY_DONE)]

    def is_applied(self, data):
        """True if patched, False if as shipped; raises for anything else."""
        offset, stock, patched = self.sites(data)[0]
        here = struct.unpack_from(f'<{len(stock)}I', data, offset)
        if here not in (stock, patched):
            raise SkipIntroError(
                _tr("{0} at 0x{1:X} is neither the original code nor the patch: ").format(self.file, offset)
                + " ".join(f"{w:08X}" for w in here)
            )
        return here == patched

    def apply(self, data, on=True):
        self.is_applied(data)
        out = bytearray(data)
        for offset, stock, patched in self.sites(data):
            struct.pack_into(f'<{len(stock)}I', out, offset, *(patched if on else stock))
        return bytes(out)


TITLE = Patch('title', 'DEMO.BIN')
GAME = Patch('story', 'GAME.BIN')
STORY = (GAME,)
SOP = Patch('story', 'SOP.BIN')  # only names the file, for a test run


def logos(boot):
    """The patches of the title mod on a disc whose boot executable is `boot`."""
    return (Patch('logo', boot), TITLE)


def boot_name(system_cnf):
    """The executable a SYSTEM.CNF starts, or None."""
    found = re.search(rb'BOOT\s*=\s*cdrom\d*:[\\/]*([^;\s]+)', system_cnf or b'', re.I)
    return re.split(r'[\\/]', found[1].decode('ascii', 'replace'))[-1].upper() if found else None
