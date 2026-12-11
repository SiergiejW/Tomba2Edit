"""Private clone settings and US runtime hooks for XA playback and world weather."""
import hashlib
import struct

from game import area_settings, town_clone
from gui.i18n import N_, tr as _tr


WEATHER = (N_('Clear'), N_('Snow'), N_('Rain'))
LEGACY = 'f1e98c35898b6846815557ace03638c318fda26f44a327592dba2b29f99975a1'
START = town_clone.START - 0x800
DRAW = START + 0x100
ACTOR = START + 0x580
HISTORY = ACTOR + 0x60
SOURCES = {
    1: ('A04.BIN', 0x8013AD90, 0x388, 'f258810c3af19e27a4479aea50817100b33d6f92226accae882872726d53a9aa'),
    2: ('A08.BIN', 0x80116904, 0x438, '09ac06b3b700f7749699554815d493754ec89d6b931882a850970f75435ce42d'),
}
COUNTS = ((0, 0, 0), (170, 342, 684), (16, 32, 64))


def drift(weather, wind):
    horizontal, vertical, depth = (-8, 8, -8) if weather == 1 else (-12, 101, 56)
    return horizontal + wind, vertical, depth


def controls(overlay):
    if overlay[OFFSET+2:OFFSET+4] == b'FW':
        intensity, wind = struct.unpack_from('<Bb', overlay, OFFSET+6)
        if intensity > 2 or abs(wind) > 40:
            raise ValueError(_tr('Invalid weather controls.'))
        return intensity, wind
    return 1, 0


TILES = ((0, 0, 0), (0x60FFFFFF, 0x20002, 0x00010001),
         (0x60DBB499, 0x80001, 0x00090001))
CONFIG = town_clone.START + 0x150
OFFSET = CONFIG - town_clone.BASE
SETTINGS = struct.Struct('<IbB2xIIII')
MAGIC = 0x57460000
EXE_BASE = 0x8000F800
UNUSED_DRAW_OTAG2 = 0x800839D4
DRAW_END = 0x80083AD0
RETAIL_DIGEST = '5c1fe5e12a32cf4a6eb924a1e8d6971d4f334a64990b1a577905cd229e922cd0'
MUSIC_CALL = 0x80074FFC
FRAME_CALL = 0x80050D60


def read(overlay):
    if (town_clone.side(overlay) != 1 or len(overlay) < OFFSET + SETTINGS.size
            or overlay[town_clone.SIDE - town_clone.BASE + 1] not in (0, 1, 2)):
        raise ValueError(_tr('Select a linked level clone.'))
    block = overlay[OFFSET:OFFSET + SETTINGS.size]
    if not any(block):
        return -1, 0
    signature, track, weather, timer, color, size, speed = SETTINGS.unpack(block)
    area = town_clone.template_area(overlay)
    controls(overlay)
    if (signature not in (MAGIC + area, 0x57450000 + area)
            or track not in (-1, *area_settings.TRACKS) or weather >= len(WEATHER)
            or timer or (color, size, speed) != TILES[weather]):
        raise ValueError(_tr('The clone settings space has been modified.'))
    return track, weather


def _effect(weather, intensity, wind, donor):
    """Relocate the selected retail draw function and give it private actor state."""
    block = bytearray(town_clone.START - START)
    if not weather:
        return block
    name, source, length, digest = SOURCES[weather]
    offset = source - town_clone.BASE
    routine = bytearray(donor[offset:offset+length])
    if hashlib.sha256(routine).hexdigest() != digest:
        raise ValueError(_tr('This effect requires the original US draw routine in {0}.').format(name))
    for index, (word,) in enumerate(struct.iter_unpack('<I', routine)):
        if word >> 26 == 2:
            target = 0x80000000 | ((word & 0x3ffffff) << 2)
            if not source <= target < source + length:
                raise ValueError('Unexpected weather jump')
            struct.pack_into('<I', routine, index*4, word + (DRAW-source)//4)
    count = COUNTS[weather][intensity]
    if weather == 1:
        routine[0x8013B008-source:0x8013B00C-source] = town_clone._code(0, ['addiu v0,zero,1'])
        struct.pack_into('<h', block, ACTOR-START+0x52, count-1)
    else:
        for address, instruction in (
                (0x8011691C, f'addiu s4,v0,{HISTORY & 0xffff}'),
                (0x80116934, f'addiu t3,zero,{count}'),
                (0x80116A8C, 'lui a0,0x7d2b'), (0x80116A90, 'ori a0,a0,0x89dd')):
            routine[address-source:address-source+4] = town_clone._code(address, [instruction])
        block[HISTORY-START:HISTORY-START+4*count] = bytes.fromhex('ff7fff7f') * count
    block[DRAW-START:DRAW-START+length] = routine
    rows = ['addiu sp,sp,-24', 'sw ra,20(sp)', 'sw a0,16(sp)',
            'lui a0,0x8015', f'addiu a0,a0,{ACTOR & 0xffff}']
    for field, delta in zip((44,46,48), drift(weather, wind)):
        rows.extend([f'lh t0,{field}(a0)', 'nop', f'addiu t0,t0,{delta}', f'sh t0,{field}(a0)'])
    rows.extend([f'jal {DRAW}', 'nop', 'lw a0,16(sp)', 'lw ra,20(sp)',
                 'j 0x80081560', 'addiu sp,sp,24'])
    code = town_clone._code(START, rows)
    block[:len(code)] = code
    return block


def _runtime():
    """Only call the loaded effect outside rooms and with free GPU packet space."""
    base = CONFIG & 0xffff
    guard = [
        'lui t0,0x8015', 'lui t1,0x800c', 'lbu t2,-1936(t1)',
        f'lui t3,{MAGIC >> 16}', 'or t3,t3,t2', f'lw t4,{base}(t0)']
    music = UNUSED_DRAW_OTAG2
    play = music + (len(guard) + 6) * 4
    select_track = guard + [
        f'lb t5,{base+4}(t0)', f'bne t3,t4,{play}', 'nop', f'bltz t5,{play}',
        'nop', 'addu s0,t5,zero', 'j 0x800750d8', 'addu a0,s0,zero']
    frame = music + len(select_track) * 4
    assert play == frame - 8
    draw = DRAW_END - 8
    setup = guard + [
        'lbu t5,-2026(t1)', f'bne t3,t4,{draw}', f'lbu t6,{base+5}(t0)',
        f'bne t5,zero,{draw}', 'lbu t3,309(s1)', f'beq t6,zero,{draw}',
        'lw t4,-2748(t1)', 'sll t3,t3,14', 'sll t2,t3,2', 'addu t3,t3,t2',
        'lui t2,0xc', 'addiu t2,t2,-408', 'addu t2,t2,t3', 'subu t3,t4,t2',
        'srl t3,t3,10', 'sltiu t3,t3,68', f'beq t3,zero,{draw}', 'nop',
        f'lw t4,{START & 0xffff}(t0)', 'lui t3,0x27bd', 'ori t3,t3,0xffe8',
        f'bne t4,t3,{draw}', 'nop', f'j {START}', 'nop']
    code = town_clone._code(music, select_track + setup)
    assert music + len(code) <= draw, len(code)
    code = code.ljust(draw - music, b'\0') + town_clone._code(draw, ['j 0x80081560', 'nop'])
    return code, music, frame


def edit(exe, overlay, track, weather, donor=None, intensity=1, wind=0):
    _, previous = read(overlay)
    if intensity not in range(3) or wind not in range(-40, 41):
        raise ValueError(_tr('Invalid weather controls.'))
    if track not in (-1, *area_settings.TRACKS) or weather not in range(len(WEATHER)):
        raise ValueError(_tr('Choose a valid music track and weather effect.'))
    area = town_clone.template_area(overlay)
    area_settings.music_offset(exe, area, False)
    loader = 0x800453F0
    if exe[loader-EXE_BASE:loader-EXE_BASE+8] != town_clone._code(loader, [f'jal {town_clone.DISPATCH}', 'nop']):
        raise ValueError(_tr('Select a linked level clone.'))
    code, music, frame = _runtime()
    start = UNUSED_DRAW_OTAG2 - EXE_BASE
    current = exe[start:DRAW_END - EXE_BASE]
    installed = current == code or hashlib.sha256(current).hexdigest() == LEGACY
    if not installed and hashlib.sha256(current).hexdigest() != RETAIL_DIGEST:
        raise ValueError(_tr('The clone runtime space has been modified.'))
    main = bytearray(exe)
    calls = ((MUSIC_CALL, 0x800750D8, music, 'addiu a1,zero,1'),
             (FRAME_CALL, 0x80081560, frame, 'addiu a0,a0,8188'))
    for site, original, target, delay in calls:
        offset = site - EXE_BASE
        expected = target if installed else original
        if exe[offset:offset+8] != town_clone._code(site, [f'jal {expected}', delay]):
            raise ValueError(_tr('The music or rendering call has been modified.'))
        main[offset:offset+4] = town_clone._code(site, [f'jal {target}'])
    main[start:start+len(code)] = code
    clone = bytearray(overlay)
    region = slice(START-town_clone.BASE, town_clone.START-town_clone.BASE)
    if any(clone[region]) and overlay[OFFSET+2:OFFSET+4] != b'FW':
        raise ValueError(_tr('The weather space is already used by another edit.'))
    if donor is None and weather:
        if weather != previous or overlay[OFFSET+2:OFFSET+4] != b'FW' or controls(overlay) != (intensity, wind):
            raise ValueError(_tr('Missing weather source.'))
    else:
        clone[region] = _effect(weather, intensity, wind, donor)
    SETTINGS.pack_into(clone, OFFSET, MAGIC + area, track, weather, 0, *TILES[weather])
    struct.pack_into('<Bb', clone, OFFSET+6, intensity, wind)
    return bytes(main), bytes(clone)
