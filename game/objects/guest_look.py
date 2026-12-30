"""Copies the look of an object from another level: its models, sprites and textures."""

from collections import namedtuple
import struct

from formats.models import smst_edit
from game.builds import game_build
from gui.i18n import tr as _tr

FILES, PARTS, SHEET = 12, 21, 10  # files of a level: its models, its shared parts, its sprites
MODELS_AT, PARTS_AT, SHEET_AT = (
    0x800ECF88,
    0x800ECFAC,
    0x800ECF80,
)  # where the game has those files' addresses
POSES_AT, BLOOMS_AT, BLOOM_POSES_AT = 0x800ECFD0, 0x800ECFD4, 0x800ECFD8
FIRE_POSES_AT, FIRE_PARTS_AT, FIRE_OPEN_AT = 0x800ECFA0, 0x800ECFA4, 0x800ECFA8  # the mine's sea anemone
WIND_PARTS_AT, WIND_OPEN_AT, WIND_WIDE_AT = (
    0x800ECFDC,
    0x800ECFE0,
    0x800ECFE4,
)  # the ranch's; its poses: BLOOM_POSES_AT
PIG_PARTS_AT, PIG_POSES_AT = 0x800ECFB4, 0x800ECFB8  # the big ice pig
CURSOR = 0x800BF544  # where the next packet to draw goes
_BUILD = game_build.Addresses(
    globals(),
    main=(
        "MODELS_AT",
        "PARTS_AT",
        "SHEET_AT",
        "POSES_AT",
        "BLOOMS_AT",
        "BLOOM_POSES_AT",
        "CURSOR",
        "FIRE_POSES_AT",
        "FIRE_PARTS_AT",
        "FIRE_OPEN_AT",
        "WIND_PARTS_AT",
        "WIND_OPEN_AT",
        "WIND_WIDE_AT",
        "PIG_PARTS_AT",
        "PIG_POSES_AT",
    ),
)

# models: groups of file 12; parts: (file, where its address is) of other files of models; raw: the same of files it
# reads as they are; sprites: numbers in file 10; skin: (texture page, palette,
# u, v, width, height) of what a routine draws by itself; frames: skins of what one draws sprite after sprite (`framed`)
Look = namedtuple("Look", "models parts sprites skin raw frames", defaults=((), (), (), None, (), ()))
_PARTS = ((PARTS, "PARTS_AT"),)
FIRE = tuple((0x0F, 0x383F, 32 * n, 0, 32, 32) for n in range(8))  # of the mine
LOOKS = {
    "swing": Look((0x14,)),
    "rope": Look((2, 3)),
    "board": Look((0, 1)),
    "platform": Look((6,)),
    "lift": Look((0x35, 0x36)),
    "barrel": Look(parts=_PARTS),
    "barrel_swing": Look(parts=_PARTS),
    "seesaw": Look(parts=_PARTS),
    "plant": Look((4, 5)),
    "small_plant": Look((4, 5)),
    # whole, and what it bursts into
    "stone": Look((0x21, 54, 55, 56)),
    "ice": Look((0x24, 0x25, 50, 51, 52), sprites=(0, 13)),
    "fruit": Look((7, 8, 9), raw=((30, "POSES_AT"),)),
    "snowball": Look((0, 1, 31)),
    "egg": Look((6,)),
    "spike": Look((4, 5, 6)),
    "plank": Look((0x16,)),
    "icicle": Look((0x23,)),
    "ap_chest": Look(),
    "flower": Look(parts=((31, "BLOOMS_AT"),), raw=((32, "BLOOM_POSES_AT"),)),
    "bundle": Look(sprites=(15, 16, 17, 18, 19, 20, 21, 28)),
    "chain": Look(skin=(0x0F, 0x3FBF, 0, 228, 16, 16)),
    "anemone": Look(
        parts=((33, "WIND_PARTS_AT"), (34, "WIND_OPEN_AT"), (35, "WIND_WIDE_AT")),
        raw=((32, "BLOOM_POSES_AT"),),
        frames=((0x19, 0x7BE7, 0, 0x70, 0x77, 0x17),),
    ),
    "ice_pig": Look((0x0B,), parts=((23, "PIG_PARTS_AT"),), raw=((24, "PIG_POSES_AT"),)),
    "fire_anemone": Look(
        parts=((19, "FIRE_PARTS_AT"), (20, "FIRE_OPEN_AT"), (21, "PARTS_AT")),
        raw=((18, "FIRE_POSES_AT"),),
        frames=FIRE,
    ),
    "bar": Look((2, 3, 4)),
    "antler": Look((0x31,)),
    "pull_rope": Look((0x1E,)),
    "peg": Look((0x2C,)),
    "vine": Look(tuple(range(0x38, 0x42))),
    "mushroom": Look((0x46,)),
    "hive": Look((0x0C,)),
    "scales": Look(parts=(18,)),
    "armadillo": Look(parts=(25,), raw=(26,)),
    "spiker": Look((0x68,), parts=(21,), raw=(22,)),
    "banshee": Look(parts=(26,), raw=(27,)),
    "lava_blob": Look((0x14, 0x2D, 0x2F)),
    "koma_pig": Look(parts=(24,), raw=(25,)),
    # and the oil it spits
    "toradako": Look(
        parts=(25,), raw=(26,), frames=tuple((0x0F, 0x3DBF, 32 * n, 0, 32, 32) for n in range(8))
    ),
    "red_bird": Look(parts=(20, 21), raw=(22,)),
    "blue_bird": Look(parts=(20,), raw=(22,)),
    "geyser": Look(
        (0x5D,),
        frames=((0x0F, 0x367F, 0, 64, 64, 64), (0x1B, 0x7D2F, 0, 64, 64, 56), (0x1A, 0x7FAD, 0, 0, 80, 64)),
    ),
    "flame": Look(sprites=tuple(range(4, 11))),
    "hammer": Look((0x44,)),
    "ball": Look((0x0B,)),
    "koma_town": Look(parts=(22,), raw=(23,)),
    "koma_mine": Look(parts=(27,), raw=(28,), frames=FIRE),
    "koma_ranch": Look((0x21,), parts=(36,), raw=(37,)),  # 0x21 is what it throws
    "bridge": Look(tuple(range(9))),
    "drum": Look((0, 1)),
    "crab": Look(parts=(23,), raw=(24,)),
    "sea_pig": Look(parts=(21, 25), raw=(26,)),
}
# A file may be its number alone.
# groups: what to put behind the level's models, in order; models: the source's (file, number) of all but the last one,
# parts: (where its address is, the first of its groups, how many) of each file of models, raw: (where its address is,
# its bytes); the last group has a quad per piece of `sheet`, whose pieces start there, or per frame
Ware = namedtuple("Ware", "groups models parts sheet pieces skin raw frames")
NONE = Ware((), (), (), b"", 0, False, (), 0)
QUAD, GROUP = 44, 16


def _quad(number, uvs, palette, page, width, height):
    """A packet with those four corners, standing next to the others."""
    x, out = number * 0x140, bytearray(QUAD)
    out[0:4] = b"\x99\x99\x99\x2c"
    out[4:7] = b"\x99\x99\x99"
    a, b, c, d = uvs
    struct.pack_into("<8H", out, 8, b, palette, c, page, a, d, 0, 0)
    corners = (x, 0), (x + width, 0), (x, height), (x + width, height)
    from formats.models.smst_parser import QUAD_VERTS

    for (oz, oy, ox), (u, v) in zip(QUAD_VERTS, corners):
        struct.pack_into("<h", out, 3 + ox, u)
        struct.pack_into("<h", out, 3 + oy, v)
        struct.pack_into("<h", out, 3 + oz, 0)
    return bytes(out)


def _corner(u, v):
    return min(u, 255) | min(v, 255) << 8


def _kept(file):
    """(number of a file, where the game has its address)."""
    from game.objects import guests

    return (file[0], globals()[file[1]]) if isinstance(file, tuple) else (file, guests.FILES_AT + 4 * file)


def ware(look, files):
    """The Ware of a Look. files(number): the bytes of that file of the level it comes from."""
    models = smst_edit.bodies_of(files(FILES)) if look.models else []
    if any(n >= len(models) for n in look.models):
        raise ValueError(_tr("Objects cannot be copied to other levels in this version of the "
                             "game."))
    groups = [models[n] for n in look.models]
    names, parts = [(FILES, n) for n in look.models], []
    for file, where in map(_kept, look.parts):
        bodies = smst_edit.bodies_of(files(file))
        parts.append((where, len(groups), len(bodies)))
        names += [(file, n) for n in range(len(bodies))]
        groups += bodies
    raw = tuple((where, files(file) + bytes(-len(files(file)) % 4)) for file, where in map(_kept, look.raw))
    quads, sheet, pieces = [], b"", 0
    if look.sprites:
        source, count = files(SHEET), max(look.sprites) + 1
        table, body = bytearray(4 * count), bytearray()
        for n in look.sprites:
            amount, offset = struct.unpack_from("<HH", source, 4 * n)
            struct.pack_into("<HH", table, 4 * n, amount, len(table) + len(body))
            body += source[offset : offset + 16 * amount]
        sheet, pieces = bytes(table + body), len(table)
        for at in range(0, len(body), 16):
            tl, palette, tr, page, bl, size, br = struct.unpack_from("<7H", body, at)
            width, height = size & 0xFF, size >> 8
            # an edge at 256 is written 0
            uvs = [
                _corner(
                    *(
                        (256 if not v and base else v)
                        for v, base in ((c & 0xFF, tl & 0xFF), (c >> 8, tl >> 8))
                    )
                )
                for c in (tl, tr, bl, br)
            ]
            quads.append(_quad(len(quads), uvs, palette & 0x7FFF, page, width, height))
    for page, palette, u, v, width, height in (*((look.skin,) if look.skin else ()), *look.frames):
        quads.append(
            _quad(
                len(quads),
                [
                    _corner(u, v),
                    _corner(u + width, v),
                    _corner(u, v + height),
                    _corner(u + width, v + height),
                ],
                palette,
                page,
                width,
                height,
            )
        )
    extra = [struct.pack("<HH12x", 0, len(quads)) + b"".join(quads)] if quads else []
    return Ware(
        (*groups, *extra),
        tuple(names),
        tuple(parts),
        sheet,
        pieces,
        look.skin is not None,
        raw,
        len(look.frames),
    )


def framed(address, draw, stream, ware, first, each=8):
    """Code that lets `draw` draw an actor's sprite, once or several times, and gives it the texture of its frame.
    stream: where the frames are, `each` bytes long, that the actor points into at 0x60."""
    from game.objects.machines import _assemble, _halves

    (models, model), (cursor, at), (high, low), (d_high, d_low) = map(
        _halves, (MODELS_AT, CURSOR, stream, draw)
    )
    spots = (0x10, 0xC, 0x0101), (0x8, 0x14, 0xFF), (0xC, 0x1C, -0xFF), (0x12, 0x24, -0x0101)
    return _assemble(
        [
            "addiu sp, sp, -0x20",
            "sw ra, 0x10(sp)",
            "sw s0, 0x14(sp)",
            "sw s1, 0x18(sp)",
            f"lui s1, {cursor:#x}",
            "lw v0, 0x60(a0)",
            f"lw s1, {at}(s1)",
            f"lui t0, {high:#x}",
            f"addiu t0, t0, {low}",
            f"lui t9, {d_high:#x}",
            f"addiu t9, t9, {d_low}",
            "jalr ra, t9",
            "subu s0, v0, t0",
            f"lui t1, {cursor:#x}",
            f"lw t1, {at}(t1)",
            "sltiu t0, s0, %d" % (each * ware.frames),
            "beq t1, s1, END",
            f"lui t1, {models:#x}",
            "beq t0, zero, END",
            f"lw t1, {model}(t1)",
            f"srl s0, s0, {each.bit_length() - 1}",
            f"addiu t2, zero, {QUAD}",
            "mult s0, t2",
            f"lw t4, {4 * (first + len(ware.groups))}(t1)",
            "mflo t2",
            "addu t4, t4, t1",
            "addu t4, t4, t2",
            f"lui t3, {cursor:#x}",
            f"lw t3, {at}(t3)",
            "SPRITE:",
            *(
                line
                for source, to, by in spots
                for line in (
                    f"lhu t5, {GROUP + source}(t4)",
                    "nop",
                    f"addiu t5, t5, {by}",
                    f"sh t5, {to:#x}(s1)",
                )
            ),
            f"lhu t5, {GROUP + 0xA}(t4)",
            f"lhu t6, {GROUP + 0xE}(t4)",
            "lhu t7, 0x16(s1)",
            "sh t5, 0xe(s1)",
            "andi t7, t7, 0x60",  # how it blends
            "or t6, t6, t7",
            "sh t6, 0x16(s1)",
            "addiu s1, s1, 40",
            "bne s1, t3, SPRITE",
            "nop",
            "END:",
            "lw ra, 0x10(sp)",
            "lw s0, 0x14(sp)",
            "lw s1, 0x18(sp)",
            "jr ra",
            "addiu sp, sp, 0x20",
        ],
        address,
    )


def shifted(stream, count, origin, ware, first, frame=0):
    """Code, for within a routine, that leads the `count` packets at `stream`, 36 bytes each, to where the texture of
    a ware's `frame` is. origin: how far into them one is told of that texture's upper left corner."""
    from game.objects.machines import _halves

    (models, model), (high, low), at = _halves(MODELS_AT), _halves(stream), GROUP + QUAD * frame
    return [
        f"lui t1, {models:#x}",
        f"lw t1, {model}(t1)",
        f"lui t0, {high:#x}",
        f"lw t4, {4 * (first + len(ware.groups))}(t1)",
        f"addiu t0, t0, {low}",
        "addu t4, t4, t1",
        f"lhu t5, {at + 0x10}(t4)",
        f"lhu t6, {origin}(t0)",
        f"lhu t7, {at + 0xA}(t4)",
        f"lhu t8, {at + 0xE}(t4)",
        "subu t5, t5, t6",
        "andi t8, t8, 0x1f",
        f"addiu t2, zero, {count}",
        "MOVE:",
        *(
            line
            for at in (0, 4, 8, 10)
            for line in (f"lhu t6, {at}(t0)", "nop", "addu t6, t6, t5", f"sh t6, {at}(t0)")
        ),
        "sh t7, 2(t0)",
        "lhu t6, 6(t0)",
        "addiu t2, t2, -1",
        "andi t6, t6, 0xffe0",
        "or t6, t6, t8",
        "sh t6, 6(t0)",
        "bne t2, zero, MOVE",
        "addiu t0, t0, 36",
    ]


def size(ware):
    """How many bytes `code` takes."""
    return len(code(0x80100000, 0x80100000, ware, 0, 0x80100000)[0])


def code(address, routine, ware, first, draw=0):
    """(bytes for `address`, {a file's address in the game: that of its stand-in}): code that runs `routine` for an
    actor, giving it its looks before its first frame. first: the number the first of the ware's groups has here;
    draw: for a skin, the routine that draws the actor."""
    from game.objects.machines import _assemble, _halves

    far = lambda register, to: [
        f"lui {register}, {_halves(to)[0]:#x}",
        f"addiu {register}, {register}, {_halves(to)[1]}",
    ]
    models, last = _halves(MODELS_AT), 4 * (first + len(ware.groups))
    uvs = (
        ["lhu t5, 0x10(t4)", "lhu t6, 8(t4)"],
        ["lhu t5, 0xc(t4)", "lhu t6, 0x12(t4)"],
        ["lhu t5, 0xa(t4)", "lhu t6, 0xe(t4)"],
    )
    put = lambda base, spots: [
        line
        for pair, (a, b) in zip(uvs, spots)
        for line in (*pair, f"sh t5, {a:#x}({base})", f"sh t6, {b:#x}({base})")
    ]
    pieces = (len(ware.sheet) - ware.pieces) // 16

    def lines(parts, sheet):
        out = []
        if ware.skin:
            out += [
                "addiu sp, sp, -0x18",
                "sw ra, 0x10(sp)",
                "sw s0, 0x14(sp)",
                *far("t9", routine),
                "jalr ra, t9",
                "addu s0, a0, zero",
                "lbu v0, 0xb(s0)",
                "addiu v1, zero, 2",
                "bne v0, v1, END",
                f"lui t1, {models[0]:#x}",
                f"lw t1, {models[1]}(t1)",
                "addiu v0, zero, 0x20",
                f"lw t4, {last}(t1)",
                "sb v0, 0xb(s0)",
                "addu t4, t4, t1",
                f"addiu t4, t4, {GROUP}",
                *far("t0", draw),
                "sw t0, 0x18(s0)",
                *put("s0", ((0x64, 0x66), (0x68, 0x6A), (0x62, 0x60))),
                "END:",
                "lw ra, 0x10(sp)",
                "lw s0, 0x14(sp)",
                "jr ra",
                "addiu sp, sp, 0x18",
            ]
            return out
        out += ["lbu t0, 4(a0)", f"lui t1, {models[0]:#x}", "bne t0, zero, GO", f"lw t1, {models[1]}(t1)"]
        for (_where, begin, count), at in zip(ware.parts, parts):
            out += [
                *far("t3", at),
                "addu t4, t3, zero",
                f"addiu t2, zero, {count}",
                f"addiu t6, t1, {4 * (first + begin)}",
                f"PART{begin}:",
                "lw t5, 4(t6)",
                "addiu t6, t6, 4",
                "addu t5, t5, t1",
                "subu t5, t5, t3",
                "sw t5, 4(t4)",
                "addiu t2, t2, -1",
                f"bne t2, zero, PART{begin}",
                "addiu t4, t4, 4",
            ]
        if pieces:
            out += [
                *far("t3", sheet + ware.pieces),
                f"lw t4, {last}(t1)",
                f"addiu t2, zero, {pieces}",
                "addu t4, t4, t1",
                f"addiu t4, t4, {GROUP}",
                "PIECE:",
                *put("t3", ((0, 4), (8, 12), (2, 6))),
                f"addiu t4, t4, {QUAD}",
                "addiu t2, t2, -1",
                "bne t2, zero, PIECE",
                "addiu t3, t3, 16",
            ]
        return out + ["GO:", *far("t9", routine), "jr t9", "nop"]

    if ware == NONE:
        return b"", {}
    begin = at = address + len(_assemble(lines([address] * len(ware.parts), address), address))
    parts, instead = [], {}
    for where, _begin, count in ware.parts:
        parts.append(at)
        instead[where] = at
        at += 4 * (count + 1)
    sheet = at
    if ware.sheet:
        instead[SHEET_AT] = sheet
    data = _assemble(lines(parts, sheet), address) + bytes(sheet - begin) + ware.sheet
    data += bytes(-len(data) % 4)
    for where, raw in ware.raw:
        instead[where] = address + len(data)
        data += raw
    return data, instead
