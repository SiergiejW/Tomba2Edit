"""Boot mods: skip the logo and opening movie, skip the story intro.

US retail only. Each patch is a few words, checked against retail before
it is written. See docs/skip-intro.md.

LOGOS - boot straight to the title screen
    SCUS_944.54 (loaded at 0x80010000) shows "SCEA presents" and then
    loops on 0x8001138C, which plays \\MOVIE\\LOGO.STR (Whoopee Camp)
    until it returns nonzero. Then it LoadExecs MAIN.EXE. The call becomes
    `addiu v0, zero, 1`, so the loop ends at once. The presentation renderer starts in its finished state (3), so it
    still clears the BIOS framebuffer and restores the display.
    DEMO.BIN (title overlay, 0x80106228) state 1 calls the movie player
    0x80106F80 (\\MOVIE\\OP.STR, about a minute) until it returns 1, then
    shows the New Game / Load Game menu. The same one-word change goes
    straight to the menu. Attract demos still run when the title is
    left idle; only the FMV between them is gone.

STORY - New Game goes straight to the first area
    GAME.BIN (0x80106228) runs the top-level state from the main worker's
    +0x48/+0x4A. New Game (0x801086E0) sets (2,0). Its handler (0x8010882C)
    calls SOP.BIN's intro controller (0x80109450) once a frame until SOP's
    last state zeroes worker +0x4E..+0x54 and bumps +0x4C. Then (2,0)
    moves on to (2,1), the area load Load Game also uses. The patch does
    what SOP leaves behind and falls into that "intro done" path.
"""
from dataclasses import dataclass
import struct
from gui.i18n import tr as _tr, N_


class SkipIntroError(ValueError):
    """A file this patch doesn't recognise."""


@dataclass(frozen=True)
class Patch:
    file: str           # name on the disc
    base: int           # RAM address of file offset `header`
    header: int         # bytes before the loaded image (0x800 for a PS-X EXE)
    size: int           # retail file size
    address: int
    retail: tuple       # words
    patched: tuple
    text: tuple         # patched words as assembly

    companion: object = None

    @property
    def offset(self):
        return self.address - self.base + self.header

    @property
    def relative(self):
        """Where the file lives in a project."""
        return ("BIN/" + self.file) if self.file.upper().endswith(".BIN") else self.file

    def words(self, data):
        n = len(self.retail)
        return struct.unpack_from(f"<{n}I", data, self.offset)

    def is_applied(self, data):
        """True if patched, False if retail; raises for anything else."""
        if len(data) != self.size:
            raise SkipIntroError(_tr('{0} is {1:,} bytes, not the US retail {2:,}.').format(self.file, len(data), self.size))
        here = self.words(data)
        if here == self.retail:
            return False
        if here == self.patched:
            return True
        raise SkipIntroError(_tr('{0} at 0x{1:08X} is neither retail nor the patch: ').format(self.file, self.address)
                             + " ".join(f"{w:08X}" for w in here))

    def apply(self, data, on=True):
        self.is_applied(data)
        out = bytearray(self.companion.apply(data, on) if self.companion else data)
        struct.pack_into(f"<{len(self.retail)}I", out, self.offset,
                         *(self.patched if on else self.retail))
        return bytes(out)


PRESENTS = Patch("SCUS_944.54", 0x80010000, 0x800, 167936, 0x80010E8C,
                 (0x0000A821,), (0x24150003,), ("addiu s5, zero, 3",))
SCUS = Patch("SCUS_944.54", 0x80010000, 0x800, 167936, 0x800112BC,
             (0x0C0044E3,),                 # jal 0x8001138C (LOGO.STR player)
             (0x24020001,), ("addiu v0, zero, 1",), PRESENTS)
DEMO = Patch("DEMO.BIN", 0x80106228, 0, 5372, 0x8010641C,
             (0x0C041BE0,),                 # jal 0x80106F80 (OP.STR player)
             (0x24020001,), ("addiu v0, zero, 1",))
GAME = Patch("GAME.BIN", 0x80106228, 0, 11636, 0x801088A8,
             (0x0C042514, 0, 0x08042232, 0),   # jal SOP 0x80109450 / nop / j 0x801088C8 / nop
             (0x8E030138, 0, 0xA460004E, 0xA4600052),
             ("lw v1, 312(s0)", "nop", "sh zero, 78(v1)", N_("sh zero, 82(v1)")))

LOGOS = (SCUS, DEMO)
STORY = (GAME,)
