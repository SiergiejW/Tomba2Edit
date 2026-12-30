"""Makes room for heavy frames in the drawing buffer (US retail addresses, all full releases).

Everything drawn in a frame goes into one of two 0x14000-byte buffers at 0x800BFE68, used in turn.
The game never checks the size, and Tomba's data comes right after the second one, so a frame over
81,920 bytes breaks the game. The original gets as far as 80,432.

The patch checks the space before each actor's model and before the scenery:

    it fits                 nothing changes, the two buffers take turns
    it does not             wait until the GPU has drawn the last frame, then use its buffer as well
    both buffers are full   leave the remaining actors out of this frame

The scenery comes after the actors, so SCENERY bytes are always kept for it and for the effects.
The packets of a frame are linked by address and do not have to be next to each other.

The routines are stored over the graphics library's debug strings at 0x8001BE58, which the game
never prints. 0x800BF4F4, otherwise unused, holds the end of the buffer in use; its lowest bit is
set once the frame has both.

    python -m game.levels.primitive_buffer MAIN.EXE MAIN.patched.EXE
"""

import struct
import sys
from game.builds import game_build
from gui.i18n import tr as _tr

HEADER = 0x800
LOOP_US, ROUTINE_US = 0x80050C80, 0x8001BE58
ACTOR_US, SCENERY_US = 0x8003CCA4, 0x8003D0BC  # f_DrawActorModelByRenderMode, f_DrawCurrentAreaEnvironment
THRESHOLD = 0x10000  # of the older patch, and still what a view may take without a wait
MODEL = 0x5000  # more than any one actor draws
SCENERY = 0xC000  # kept for the scenery, effects and the status display

STOCK_BYTES = 0x14000
PATCHED_BYTES = 0x28000

_DRAWSYNC, _INPUT, _WORKERS = 0x80080F6C, 0x800788AC, 0x80051E60


def _jal(target):
    return (3 << 26) | ((target >> 2) & 0x3FFFFFF)


STRINGS = (
    b"ResetGraph(%d)...\n\0\0"
    b"SetGraphDebug:level:%d,type:%d reverse:%d\n\0\0"
    b"SetGrapQue(%d)...\n\0\0"
    b"DrawSyncCallback(%08x)...\n\0\0"
    b"SetDispMask(%d)...\n\0DrawSync(%d)...\n\0\0\0\0%s:bad RECT\0(%d,%d)-(%d,%d)\n\0\0\0\0%s:\0"
    b"ClearImage\0\0ClearImage2\0LoadImage\0\0\0StoreImage\0\0MoveImage\0\0\0"
    b"ClearOTag(%08x,%d)...\n\0\0ClearOTagR(%08x,%d)...\n\0DrawOTag(%08x)...\n\0\0"
    b"PutDrawEnv(%08x)...\n\0\0\0\0DrawOTagEnv(%08x,&08x)...\n\0\0PutDispEnv(%08x)...\n\0\0\0\0"
)
# main()'s cursor into the buffer, the frame's start, the buffer; the counter it clears.
_CURSOR, _START, _BUFFER, _COUNTER = 0x800BF544, 0x800BF4F4, 0x800BFE68, 0x800E809C
_AREA = 0x800BF870  # src_CurrentArea
LOOP_STOCK = LOOP_PATCHED = OLD_ROUTINE = ROUTINE_CODE = b""
HOOKS = ()  # (address, the two instructions there, what replaces them)


def _build():
    """The loop and the routine with the open build's addresses, or raise."""
    here = game_build.here
    cursor, start, buffer = (game_build.reach(here(a)) & 0xFFFF for a in (_CURSOR, _START, _BUFFER))
    clear = 0xA6C00000 | here(_COUNTER) & 0xFFFF  # sh zero, lo(s6)
    drawsync, pads, workers = map(here, (_DRAWSYNC, _INPUT, _WORKERS))
    # lw cursor; lbu bank; ...; bank * 0x14000 + base; input; workers; DrawSync
    stock = struct.pack(
        "<18I",
        0x8E830000 | cursor,
        0x92240135,
        0x3C02800C,
        clear,
        0xAC430000 | start,
        0x00041880,
        0x00641821,
        0x00031B80,
        0x3C02800C,
        0x24420000 | buffer,
        0x00621821,
        0x00651824,
        _jal(pads),
        0xAE830000 | cursor,
        _jal(workers),
        0x00000000,
        _jal(drawsync),
        0x00002021,
    )
    # counter reset; the routine; input; workers; the old DrawSync stays
    patched = struct.pack(
        "<18I",
        clear,
        _jal(here(ROUTINE_US)),
        0,
        _jal(pads),
        0,
        _jal(workers),
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        _jal(drawsync),
        0x00002021,
    )
    routine = struct.pack(
        "<28I",
        0x3C08800C,  # lui   t0, 0x800C
        0x8D030000 | cursor,  # lw    v1, cursor        where the last frame ended
        0x8D090000 | start,  # lw    t1, start         where it began
        0x3C0A000C,  # lui   t2, 0x000C
        0x254A0000 | buffer,  # addiu t2, t2, lo        the buffer
        0x00695823,  # subu  t3, v1, t1        its length
        0x3C0C0000 | THRESHOLD >> 16,  # lui t4, THRESHOLD
        0x018B602B,  # sltu  t4, t4, t3
        0x1180000B,  # beq   t4, zero, light
        0x00000000,
        0x27BDFFE8,  # heavy: DrawSync(0), then the bottom
        0xAFBF0010,
        _jal(drawsync),
        0x00002021,
        0x8FBF0010,
        0x27BD0018,
        0x3C08800C,
        0x3C03000C,
        0x10000006,  # b     store
        0x24630000 | buffer,
        0x152A0004,  # light: bne t1, t2, store   last was the top half
        0x01401821,  # addu  v1, t2, zero         so take the bottom
        0x3C0C0001,
        0x358C4000,
        0x014C1821,  # addu  v1, t2, t4           otherwise the top
        0xAD030000 | cursor,  # store: sw v1, cursor
        0x03E00008,  # jr    ra
        0xAD030000 | start,
    )  # sw    v1, start
    return stock, patched, routine


def _guards():
    """The routines of the patch and the jumps to them."""
    from game.playtest.test_state import _asm

    here = game_build.here
    cursor, end, buffer = (game_build.halves(here(a))[1] for a in (_CURSOR, _START, _BUFFER))
    actor, scenery = here(ACTOR_US), here(SCENERY_US)
    area = game_build.halves(here(_AREA))
    head = (
        struct.pack("<2I", 0x27BDFFE0, 0xAFB20018),  # addiu sp; sw s2
        struct.pack("<2I", 0x3C020000 | area[0] & 0xFFFF, 0x90430000 | area[1] & 0xFFFF),  # v1 = area
    )
    sync = ["jal " + hex(here(_DRAWSYNC)), "addu a0,zero,zero"]
    base = ["lui t0,0x800C", "lui t1,0xC", f"addiu t1,t1,{buffer}", "lui t3,1", "ori t3,t3,0x4000"]
    rows = [
        # Start of a frame: t1 the bottom buffer, t3 the size of one.
        "addiu sp,sp,-24", "sw ra,16(sp)",
        "lui t0,0x800C", f"lw t2,{end}(t0)", "nop", "andi t4,t2,1",
        "beq t4,zero,turns", "nop",
        *sync,  # the last frame has both
        "turns:", *base, f"lw t2,{end}(t0)", "addu t4,t1,t3",
        "bne t2,t4,bottom", "nop",
        "addu t1,t4,zero",  # it had the bottom one, so take the top
        "bottom:", "addu t2,t1,t3", f"sw t1,{cursor}(t0)", f"sw t2,{end}(t0)",
        "lw ra,16(sp)", "nop", "jr ra", "addiu sp,sp,24",
        "actor:", "addu t9,ra,zero", "jal check", f"ori t7,zero,{MODEL}",
        "bne t4,zero,leave", "addu ra,t9,zero", "HEAD0",
        "leave:", "jr ra", "nop",
        "scenery:", "addu t9,ra,zero", "jal check", f"ori t7,zero,{SCENERY}",
        "addu ra,t9,zero", "HEAD1",
        # t7 bytes wanted. t4: no room for them in both buffers.
        "check:", "lui t0,0x800C", f"lw t2,{end}(t0)", f"lw t1,{cursor}(t0)",
        "beq t2,zero,fits", "andi t3,t2,1",
        "bne t3,zero,both", "addu t4,t1,t7",
        "sltu t4,t2,t4", "beq t4,zero,fits", "nop",
        "addiu sp,sp,-32", "sw ra,16(sp)", "sw a0,20(sp)", "sw t9,24(sp)",
        *sync, *base, f"lw t2,{end}(t0)", "addu t4,t1,t3",
        "beq t2,t4,on", "addu t2,t4,t3",  # from the bottom one straight on into the top
        "addu t2,t4,zero", f"sw t1,{cursor}(t0)",  # from the top one back to the bottom
        "on:", "addiu t2,t2,1", f"sw t2,{end}(t0)",
        "lw ra,16(sp)", "lw a0,20(sp)", "lw t9,24(sp)", "addiu sp,sp,32",
        "fits:", "jr ra", "addu t4,zero,zero",
        "both:", f"ori t4,zero,{SCENERY}", "addu t4,t4,t1", "jr ra", "sltu t4,t2,t4",
    ]  # fmt: skip
    at = here(ROUTINE_US)
    out, labels = [], {}
    for row in rows:
        # The displaced instructions, with the jump back between them.
        if row in ("HEAD0", "HEAD1"):
            back = (actor, scenery)[row == "HEAD1"] + 8
            out += ["nop", f"j {hex(back)}", "nop"]
            labels[row] = sum(not r.endswith(":") for r in out) - 3
            continue
        if row in ("actor:", "scenery:"):
            labels[row] = sum(not r.endswith(":") for r in out)
        out.append(row)
    code = bytearray(_asm(out, at))
    for (first, second), name in zip((struct.unpack("<2I", h) for h in head), ("HEAD0", "HEAD1")):
        struct.pack_into("<I", code, labels[name] * 4, first)
        struct.pack_into("<I", code, labels[name] * 4 + 8, second)
    if len(code) > len(STRINGS):
        raise ValueError("The drawing-buffer routines are too long.")
    jump = lambda name: struct.pack("<2I", 2 << 26 | (at + labels[name] * 4 >> 2) & 0x3FFFFFF, 0)
    return bytes(code), ((actor, head[0], jump("actor:")), (scenery, head[1], jump("scenery:")))


def _rebind(build):
    global LOOP, ROUTINE, LOOP_STOCK, LOOP_PATCHED, OLD_ROUTINE, ROUTINE_CODE, HOOKS
    LOOP, ROUTINE = build.main(LOOP_US) or 0, build.main(ROUTINE_US) or 0
    try:
        LOOP_STOCK, LOOP_PATCHED, OLD_ROUTINE = _build()
        ROUTINE_CODE, HOOKS = _guards()
    except ValueError:
        LOOP = 0


game_build.on_change(_rebind)


def supported():
    return bool(LOOP and ROUTINE)


class PatchError(ValueError):
    """Raised when the patch does not support this executable."""


def _offsets(exe):
    if exe[:8] != b"PS-X EXE":
        raise PatchError(_tr("this is not a PS-X executable"))
    if not supported():
        raise PatchError(
            _tr(
                "this version of the game builds its frames differently, so the frame-buffer patch does not fit it"
            )
        )
    load = struct.unpack_from("<I", exe, 0x18)[0]
    return HEADER + LOOP - load, HEADER + ROUTINE - load


def _put(out, address, data):
    at = HEADER + address - struct.unpack_from("<I", out, 0x18)[0]
    out[at : at + len(data)] = data


def _has(exe, address, data):
    at = HEADER + address - struct.unpack_from("<I", exe, 0x18)[0]
    return bytes(exe[at : at + len(data)]) == data


def _older(exe):
    """Whether it has the first version, which only looked at the size of the last frame."""
    return _has(exe, LOOP, LOOP_PATCHED) and _has(exe, ROUTINE, OLD_ROUTINE)


def is_applied(exe):
    _offsets(exe)
    return (
        _has(exe, LOOP, LOOP_PATCHED)
        and _has(exe, ROUTINE, ROUTINE_CODE)
        and all(_has(exe, address, new) for address, _old, new in HOOKS)
    )


def apply(exe):
    """`exe` with the patch. A file that already has it is returned unchanged."""
    if is_applied(exe):
        return bytes(exe)
    stock = _has(exe, LOOP, LOOP_STOCK) and _has(exe, ROUTINE, STRINGS)
    if not (stock or _older(exe)) or not all(_has(exe, address, old) for address, old, _new in HOOKS):
        raise PatchError(
            _tr("main()'s loop is not at 0x{0:08X} as this version of the game has it").format(LOOP)
        )
    out = bytearray(exe)
    _put(out, LOOP, LOOP_PATCHED)
    _put(out, ROUTINE, ROUTINE_CODE)
    for address, _old, new in HOOKS:
        _put(out, address, new)
    return bytes(out)


def remove(exe):
    """`exe` with the stock code and the strings back."""
    _offsets(exe)
    if _has(exe, LOOP, LOOP_STOCK):
        return bytes(exe)
    if not is_applied(exe) and not _older(exe):
        raise PatchError(_tr("this executable does not contain the patch"))
    out = bytearray(exe)
    _put(out, LOOP, LOOP_STOCK)
    _put(out, ROUTINE, STRINGS)
    for address, old, _new in HOOKS:
        _put(out, address, old)
    return bytes(out)


def _main(argv):
    if len(argv) != 3:
        print(__doc__.strip().splitlines()[-1].strip())
        return 2
    with open(argv[1], "rb") as f:
        exe = f.read()
    with open(argv[2], "wb") as f:
        f.write(apply(exe))
    print(f"{argv[2]}: heavy frames may use {PATCHED_BYTES:,} bytes")
    return 0


if __name__ == "__main__":
    sys.exit(_main(sys.argv))
