"""Private clone settings and runtime hooks for XA playback and world weather.

The settings are 32 bytes at CONFIG: SETTINGS, then from byte 24 a 1, three tracks, the version mask,
how the areas are used, their number, and the KB a frame may have drawn beyond 68 for the weather to fit."""

import hashlib
import struct

from game.builds import build_layouts, game_build
from game.levels import area_settings, primitive_buffer, town_clone
from gui.i18n import N_, tr as _tr

WEATHER = (N_('Clear'), N_('Snow'), N_('Rain'))
COUNTS = ((0, 0, 0), (170, 342, 684), (16, 32, 64))
EVERYWHERE, ONLY_IN, NOT_IN = range(3)  # what the areas are for
AREA = struct.Struct('<6h')  # x, y (down) and z, each from and to
MAX_AREAS = 8
FREE_KB = 68  # what a frame may have drawn at most, before the weather
PACKET = (0, 16, 40)  # the most bytes one flake or drop draws
LEGACY = 'f1e98c35898b6846815557ace03638c318fda26f44a327592dba2b29f99975a1'
SNOW, RAIN = 0x8013AD90, 0x80116904
DRAW_WORLD, PLAY_TRACK = 0x80081560, 0x800750D8
UNUSED_DRAW_OTAG2 = 0x800839D4
MUSIC_CALL = 0x80074FFC
FRAME_CALL = 0x80050D60


def _rebind(build):
    global START, DRAW, ACTOR, HISTORY, INSIDE, AREAS, SOURCES, CONFIG, OFFSET, DRAW_END, RETAIL_DIGEST
    START = town_clone.START - 0x800
    DRAW = START + 0x100
    ACTOR = START + 0x580
    HISTORY = ACTOR + 0x60
    INSIDE = HISTORY + 4 * max(COUNTS[2])
    AREAS = town_clone.START - MAX_AREAS * AREA.size
    CONFIG = town_clone.START + 0x150
    OFFSET = CONFIG - town_clone.BASE
    DRAW_END = UNUSED_DRAW_OTAG2 + 0xFC
    RETAIL_DIGEST, snow, rain = build_layouts.WEATHER_CODE.get(build.name, ('', '', ''))
    SOURCES = {1: ('A04.BIN', SNOW, 0x388, snow), 2: ('A08.BIN', RAIN, 0x438, rain)}


_BUILD = game_build.Addresses(
    globals(),
    main=('DRAW_WORLD', 'PLAY_TRACK', 'UNUSED_DRAW_OTAG2', 'MUSIC_CALL', 'FRAME_CALL'),
    overlay={'SNOW': 'A04', 'RAIN': 'A08'},
)
game_build.on_change(_rebind)


def drift(weather, wind):
    horizontal, vertical, depth = (-8, 8, -8) if weather == 1 else (-12, 101, 56)
    return horizontal + wind, vertical, depth


def controls(overlay):
    if overlay[OFFSET + 2 : OFFSET + 4] == b'FW':
        intensity, wind = struct.unpack_from('<Bb', overlay, OFFSET + 6)
        if intensity > 2 or abs(wind) > 40:
            raise ValueError(_tr('Invalid weather controls.'))
        return intensity, wind
    return 1, 0


TILES = ((0, 0, 0), (0x60FFFFFF, 0x20002, 0x00010001), (0x60DBB499, 0x80001, 0x00090001))
SETTINGS = struct.Struct('<IbB2xIIII')
MAGIC = 0x57460000
EXE_BASE = 0x8000F800


def read(overlay):
    if (
        town_clone.side(overlay) != 1
        or len(overlay) < OFFSET + SETTINGS.size
        or overlay[town_clone.SIDE - town_clone.BASE + 1] not in (0, 1, 2)
    ):
        raise ValueError(_tr('Select a linked level clone.'))
    block = overlay[OFFSET : OFFSET + SETTINGS.size]
    if not any(block):
        return -1, 0
    signature, track, weather, timer, color, size, speed = SETTINGS.unpack(block)
    area = town_clone.template_area(overlay)
    controls(overlay)
    if (
        signature not in (MAGIC + area, 0x57450000 + area)
        or track not in (-1, *area_settings.TRACKS)
        or weather >= len(WEATHER)
        or timer
        or (color, size, speed) != TILES[weather]
    ):
        raise ValueError(_tr('The clone settings space has been modified.'))
    return track, weather


def areas(overlay):
    """(how they are used, [(x1, x2, y1, y2, z1, z2)]) of the places with weather, y down as in the game."""
    how, count = overlay[OFFSET + 29 : OFFSET + 31] or (0, 0)
    if not how:
        return EVERYWHERE, []
    if how not in (ONLY_IN, NOT_IN) or count > MAX_AREAS:
        raise ValueError(_tr('Invalid weather controls.'))
    at = AREAS - town_clone.BASE
    return how, [AREA.unpack_from(overlay, at + n * AREA.size) for n in range(count)]


def _inside():
    """v0 = whether there is weather where Tomba is."""
    from game.playtest.test_state import _asm

    config, listed = game_build.halves(CONFIG), game_build.halves(AREAS)
    tomba = [game_build.halves(game_build.here(game_build.TOMBA + at)) for at in (0x2E, 0x32, 0x36)]
    rows = [
        f'lui t0,{config[0]}',
        f'lbu t1,{config[1] + 29}(t0)',
        f'lbu t2,{config[1] + 30}(t0)',
        'beq t1,zero,done',
        'addiu v0,zero,1',
        'srl t8,t1,1',
    ]
    for register, (high, low) in zip(('t4', 't5', 't6'), tomba):
        rows += [f'lui {register},{high}', f'lh {register},{low}({register})']
    rows += [f'lui t7,{listed[0]}', f'addiu t7,t7,{listed[1]}', 'each:', 'beq t2,zero,out', 'addiu t2,t2,-1']
    for n, register in enumerate(('t4', 't5', 't6')):
        rows += [
            f'lh a0,{4 * n}(t7)',
            f'lh a1,{4 * n + 2}(t7)',
            f'slt a0,{register},a0',
            f'slt a1,a1,{register}',
            'or a0,a0,a1',
            'bne a0,zero,further',
            'nop',
        ]
    rows += [
        'jr ra',  # in this one
        'xori v0,t8,1',
        'further:',
        'beq zero,zero,each',
        f'addiu t7,t7,{AREA.size}',
        'out:',
        'addu v0,t8,zero',
        'done:',
        'jr ra',
        'nop',
    ]
    return _asm(rows, INSIDE)


def _effect(weather, intensity, wind, donor, mask=3, where=(EVERYWHERE, ())):
    """Relocate the selected retail draw function and give it private actor state."""
    block = bytearray(town_clone.START - START)
    if not weather:
        return block
    name, source, length, digest = SOURCES[weather]
    offset = source - town_clone.BASE
    routine = bytearray(donor[offset : offset + length])
    if hashlib.sha256(routine).hexdigest() != digest:
        raise ValueError(_tr('This effect needs the original draw routine in {0}.').format(name))
    for index, (word,) in enumerate(struct.iter_unpack('<I', routine)):
        if word >> 26 == 2:
            target = 0x80000000 | ((word & 0x3FFFFFF) << 2)
            if not source <= target < source + length:
                raise ValueError('Unexpected weather jump')
            struct.pack_into('<I', routine, index * 4, word + (DRAW - source) // 4)
    count = COUNTS[weather][intensity]
    if weather == 1:
        routine[0x278:0x27C] = town_clone._code(0, ['addiu v0,zero,1'])
        struct.pack_into('<h', block, ACTOR - START + 0x52, count - 1)
    else:
        for at, instruction in (
            (0x18, f'addiu s4,v0,{game_build.halves(HISTORY)[1]}'),
            (0x30, f'addiu t3,zero,{count}'),
            (0x188, 'lui a0,0x7d2b'),
            (0x18C, 'ori a0,a0,0x89dd'),
        ):
            routine[at : at + 4] = town_clone._code(source + at, [instruction])
        block[HISTORY - START : HISTORY - START + 4 * count] = bytes.fromhex('ff7fff7f') * count
    block[DRAW - START : DRAW - START + length] = routine
    # psx.mips takes variable shifts in encoding order (rd, shift register, value).
    rows = [
        'addiu sp,sp,-24',
        'sw ra,20(sp)',
        'sw a0,16(sp)',
        'lui t1,0x800c',
        'lbu t2,at@800BF873(t1)',
        'lbu t3,at@800BF870(t1)',
        'lhu t4,at@800BFE56(t1)',
        f'bne t2,zero,{START+0xc0}',
        'nop',
        'srlv t4,t3,t4',
        'andi t4,t4,1',
        f'addiu t5,zero,{mask}',
        'srlv t5,t4,t5',
        'andi t5,t5,1',
        f'beq t5,zero,{START+0xc0}',
        'nop',
        f'jal {INSIDE}',
        'nop',
        f'beq v0,zero,{START+0xc0}',
        'nop',
        f'lui a0,{game_build.halves(ACTOR)[0]}',
        f'addiu a0,a0,{game_build.halves(ACTOR)[1]}',
    ]
    for field, delta in zip((44, 46, 48), drift(weather, wind)):
        rows.extend([f'lh t0,{field}(a0)', 'nop', f'addiu t0,t0,{delta}', f'sh t0,{field}(a0)'])
    rows.extend([f'jal {DRAW}', 'nop', 'lw a0,16(sp)', 'lw ra,20(sp)', f'j {DRAW_WORLD}', 'addiu sp,sp,24'])
    code = town_clone._code(START, rows)
    assert len(code) <= 0xC0
    block[: len(code)] = code
    code = _inside()
    assert INSIDE + len(code) <= AREAS
    block[INSIDE - START : INSIDE - START + len(code)] = code
    for n, area in enumerate(where[1]):
        AREA.pack_into(block, AREAS - START + n * AREA.size, *area)
    none = ['lw a0,16(sp)', 'lw ra,20(sp)', f'j {DRAW_WORLD}', 'addiu sp,sp,24']
    block[0xC0:0xD0] = town_clone._code(START + 0xC0, none)
    return block


def _runtime(first=False):
    """Only call the loaded effect outside rooms and with free GPU packet space.

    `first` is the version that took the buffer in use from the frame's number. With primitive_buffer's
    patch the two stop taking turns after a frame that needed both, and the weather was gone from then on."""
    high, base = game_build.halves(CONFIG)
    guard = [
        f'lui t0,{high}',
        'lui t1,0x800c',
        'lbu t2,at@800BF870(t1)',
        f'lui t3,{MAGIC >> 16}',
        'or t3,t3,t2',
        f'lw t4,{base}(t0)',
    ]
    music = UNUSED_DRAW_OTAG2
    play = music + (len(guard) + 17) * 4
    select_track = guard + [
        f'lbu t6,{base+24}(t0)',
        f'bne t3,t4,{play}',
        f'lb t5,{base+4}(t0)',
        f'beq t6,zero,{play-12}',
        'lbu t6,at@800BF873(t1)',
        'lhu t7,at@800BFE56(t1)',
        f'bne t6,zero,{play-24}',
        'addiu t6,zero,2',
        'srlv t7,t2,t7',
        'andi t6,t7,1',
        'nop',
        'addu t0,t0,t6',
        f'lb t5,{base+25}(t0)',
        'nop',
        f'bltz t5,{play}',
        'nop',
        'addu s0,t5,zero',
        f'j {PLAY_TRACK}',
        'addu a0,s0,zero',
    ]
    frame = music + len(select_track) * 4
    assert play == frame - 8
    draw = DRAW_END - 8
    buffer = (0, 0) if first else game_build.halves(game_build.here(0x800BFE68) & 0x1FFFFFFF)
    used = [  # t3: KB drawn in this half of the buffer
        f'beq t6,zero,{draw}',
        'lw t4,at@800BF544(t1)',
        f'lui t2,{buffer[0]}',
        f'addiu t2,t2,{buffer[1]}',
        'subu t3,t4,t2',
        'lui t2,1',
        'ori t2,t2,0x4000',
        'sltu t4,t3,t2',
        f'bne t4,zero,{frame + (len(guard) + 16) * 4}',
        f'lbu t5,{base+31}(t0)',
        'subu t3,t3,t2',
        'srl t3,t3,10',
        f'addiu t5,t5,{FREE_KB}',
        'sltu t3,t3,t5',
        f'beq t3,zero,{draw}',
        f'lhu t4,{START + 2 - (high << 16)}(t0)',
        'ori t3,zero,0x27bd',
        f'bne t4,t3,{draw}',
        'nop',
        f'j {START}',
        'nop',
    ]
    setup = guard + [
        'lbu t5,at@800BF816(t1)',
        f'bne t3,t4,{draw}',
        f'lbu t6,{base+5}(t0)',
        f'bne t5,zero,{draw}',
        'nop',
        *used,
    ]
    before = guard + [
        'lbu t5,at@800BF816(t1)',
        f'bne t3,t4,{draw}',
        f'lbu t6,{base+5}(t0)',
        f'bne t5,zero,{draw}',
        'lbu t3,309(s1)',
        f'beq t6,zero,{draw}',
        'lw t4,at@800BF544(t1)',
        'sll t3,t3,14',
        'sll t2,t3,2',
        'addu t3,t3,t2',
        'lui t2,0xc',
        'addiu t2,t2,-408',
        'addu t2,t2,t3',
        'subu t3,t4,t2',
        'srl t3,t3,10',
        'sltiu t3,t3,68',
        f'beq t3,zero,{draw}',
        'nop',
        f'lw t4,{START - (high << 16)}(t0)',
        'lui t3,0x27bd',
        'ori t3,t3,0xffe8',
        f'bne t4,t3,{draw}',
        'nop',
        f'j {START}',
        'nop',
    ]
    code = town_clone._code(music, select_track + (before if first else setup))
    assert music + len(code) <= draw, len(code)
    code = code.ljust(draw - music, b'\0') + town_clone._code(draw, [f'j {DRAW_WORLD}', 'nop'])
    return code, music, frame


def settings(overlay, area):
    block = overlay[OFFSET : OFFSET + 32]
    if not any(block):
        return (-1, -1, -1), 0, 3
    if town_clone.side(overlay) == 1:
        track, weather = read(overlay)
    elif len(block) == 32 and struct.unpack_from('<I', block)[0] == MAGIC + area:
        track, weather = struct.unpack_from('<bB', block, 4)
    else:
        raise ValueError(_tr('The weather space is already used by another edit.'))
    if not block[24]:
        return (track,) * 3, weather, 3
    tracks = struct.unpack_from('<bbb', block, 25)
    if (
        block[24] != 1
        or weather >= len(WEATHER)
        or block[28] not in (1, 2, 3)
        or any(value not in (-1, *area_settings.TRACKS) for value in tracks)
    ):
        raise ValueError(_tr('Invalid weather controls.'))
    return tracks, weather, block[28]


def edit(
    exe, overlay, track, weather, donor=None, intensity=1, wind=0, *, area=None, tracks=None, mask=3, where=None
):
    is_clone = area is None
    if is_clone:
        read(overlay)
        area = town_clone.template_area(overlay)
    elif area not in range(9) or town_clone.side(overlay) == 1:
        raise ValueError(_tr('Select a main area.'))
    _, previous, previous_mask = settings(overlay, area)
    had = areas(overlay)
    how, boxes = had if where is None else where
    boxes = [tuple(box) for box in boxes] if how else []
    if how not in (EVERYWHERE, ONLY_IN, NOT_IN) or len(boxes) > MAX_AREAS or how and not boxes:
        raise ValueError(_tr('Add from 1 to {0} areas.').format(MAX_AREAS))
    if any(not -0x8000 <= low <= high <= 0x7FFF for box in boxes for low, high in zip(box[::2], box[1::2])):
        raise ValueError(_tr('An area has to go from a lower to a higher number.'))
    if tracks is None:
        tracks = (track,) * 3
    if (
        len(tracks) != 3
        or any(value not in (-1, *area_settings.TRACKS) for value in tracks)
        or mask not in (1, 2, 3)
    ):
        raise ValueError(_tr('Invalid level version settings.'))
    if intensity not in range(3) or wind not in range(-40, 41):
        raise ValueError(_tr('Invalid weather controls.'))
    if track not in (-1, *area_settings.TRACKS) or weather not in range(len(WEATHER)):
        raise ValueError(_tr('Choose a valid music track and weather effect.'))
    area_settings.music_offset(exe, area, False)
    loader = town_clone.LOADER
    from game.levels import new_levels

    if (
        is_clone
        and not new_levels.installed(exe)
        and exe[loader - EXE_BASE : loader - EXE_BASE + 8]
        != town_clone._code(loader, [f'jal {town_clone.DISPATCH}', 'nop'])
    ):
        raise ValueError(_tr('Select a linked level clone.'))
    code, music, frame = _runtime()
    start = UNUSED_DRAW_OTAG2 - EXE_BASE
    current = exe[start : DRAW_END - EXE_BASE]
    older = hashlib.sha256(current).hexdigest() in (
        LEGACY,
        'de263d3d06fba4b743003e4f1c24411c14ebf44d2e8b7f502d4282bcdaa00218',
    )
    installed = older or current in (code, _runtime(first=True)[0])
    if not installed and hashlib.sha256(current).hexdigest() != RETAIL_DIGEST:
        raise ValueError(_tr('The clone runtime space has been modified.'))
    main = bytearray(exe)
    calls = (
        (MUSIC_CALL, PLAY_TRACK, music, 'addiu a1,zero,1'),
        (FRAME_CALL, DRAW_WORLD, frame, 'addiu a0,a0,8188'),
    )
    for site, original, target, delay in calls:
        offset = site - EXE_BASE
        expected = target if installed else original
        if older and site == FRAME_CALL:
            expected = music + 56
        if exe[offset : offset + 8] != town_clone._code(site, [f'jal {expected}', delay]):
            raise ValueError(_tr('The music or rendering call has been modified.'))
        main[offset : offset + 4] = town_clone._code(site, [f'jal {target}'])
    main[start : start + len(code)] = code
    clone = bytearray(overlay.ljust(OFFSET + 32, b'\0'))
    region = slice(START - town_clone.BASE, town_clone.START - town_clone.BASE)
    if any(clone[region]) and overlay[OFFSET + 2 : OFFSET + 4] != b'FW':
        raise ValueError(_tr('The weather space is already used by another edit.'))
    if donor is None and weather:
        if (
            weather != previous
            or mask != previous_mask
            or (how, boxes) != had
            or overlay[OFFSET + 2 : OFFSET + 4] != b'FW'
            or controls(overlay) != (intensity, wind)
        ):
            raise ValueError(_tr('Missing weather source.'))
    else:
        clone[region] = _effect(weather, intensity, wind, donor, mask, (how, boxes))
    SETTINGS.pack_into(clone, OFFSET, MAGIC + area, track, weather, 0, *TILES[weather])
    struct.pack_into('<Bb', clone, OFFSET + 6, intensity, wind)
    need = COUNTS[weather][intensity] * PACKET[weather] + 64
    spare = (primitive_buffer.STOCK_BYTES - need) // 1024 - FREE_KB
    struct.pack_into('<BbbbBBBB', clone, OFFSET + 24, 1, *tracks, mask, how, len(boxes), spare)
    return bytes(main), bytes(clone)


def upgrade(exe):
    """MAIN.EXE with the present runtime in place of the first one; any other is returned as it is."""
    start = UNUSED_DRAW_OTAG2 - EXE_BASE
    if not DRAW_WORLD or exe[start : DRAW_END - EXE_BASE] != _runtime(first=True)[0]:
        return exe
    code = _runtime()[0]
    return bytes(exe[:start]) + code + bytes(exe[start + len(code) :])
