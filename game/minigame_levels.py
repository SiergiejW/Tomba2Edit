"""Separate values for each level of Kujara Washing and each stage of Berry Nuts (US retail).

The game has ten washing levels (0x800BF9CA counts 0-9) but one time limit, a target speed worked
out as (level + 3), and six open / shut rows of which level 7 on share the last. Berry Nuts is one
field played for two goals with one time limit. The edit gives every level a record of its own, read
by short stubs that take the place of routines nothing in the game's files calls."""
from game import game_build
from psx import mips
import struct

BASE = game_build.US_OVERLAY_BASE
LEVELS = 10

# A05: three unused movement helpers, 0x80126788..0x80126924.
TABLE = 0x80126788
RECORD = struct.Struct('<HBBHH')            # frames, speed, skill, open, shut
CODE = TABLE + LEVELS * RECORD.size
TIME_AT, SKILL_AT, START_AT = 0x80122120, 0x80125D34, 0x8012D12C
OLD_ROWS = 0x8013F218                       # {open, shut} of levels 1-6
SPEED_SITES = ((0x8012D13C, 'addiu v0,a0,{0}'), (0x8012D148, 'addiu v0,a0,{0}'))
SPEED_BONUS = 3
# A0K: an unused result actor, 0x80111E70..0x80111EE4.
BERRY_CODE, BERRY_AT = 0x80111E70, 0x80114B88


def _split(address):
    low = (address & 0xFFFF) - (0x10000 if address & 0x8000 else 0)
    return (address - low) >> 16, low


def _assemble(address, lines):
    """{address: word} of `lines`; `name:` marks a place that `@name` refers to."""
    places, rows = {}, []
    for line in lines:
        if line.endswith(':'):
            places[line[:-1]] = address + 4 * len(rows)
        else:
            rows.append(line)
    out = {}
    for n, row in enumerate(rows):
        for name, place in places.items():
            row = row.replace('@' + name, hex(place))
        out[address + 4 * n] = mips.assemble(row, address + 4 * n)
    return out, address + 4 * len(rows)


def _washing_code():
    """({address: word}, the stubs' first and last address) of the ten-record edit."""
    high, low = _split(TABLE)
    words, at = {}, CODE
    entry = {}
    for name, lines in (
            ('time', ('lui v0,0x800c', 'lbu v0,-1590(v0)', f'lui v1,{high}', 'sll v0,v0,3', 'addu v1,v1,v0',
                      f'j {TIME_AT + 8}', f'lhu v0,{low}(v1)')),
            # v1 already holds which Kujara this is.
            ('skill', (f'lui a0,{high}', 'sll v0,v0,3', 'addu a0,a0,v0', f'lbu v0,{low + 3}(a0)',
                       'nop', 'sb v0,27(s0)', f'j {SKILL_AT + 8}', 'sll v0,v1,1')),
            # Targets 1, 2 and 4 travel 360 units at speed * 384, the tall ones 480 at speed * 512.
            ('start', (f'lui a3,{high}', 'sll v0,a0,3', 'addu a3,a3,v0', f'lbu a1,{low + 2}(a3)',
                       'addiu v0,zero,240', 'beq a1,zero,@out', 'sh a1,74(s0)', 'lbu v1,3(s0)',
                       'div v0,a1', 'sltiu v0,v1,2', 'bne v0,zero,@short', 'addiu v0,zero,3',
                       'beq v1,v0,@short', 'sll v0,a1,9', 'beq zero,zero,@both', 'nop',
                       'short:', 'sll v0,a1,7', 'sll v1,a1,8', 'addu v0,v0,v1',
                       'both:', 'sh v0,74(s0)', 'mflo v1', 'sh v1,100(s0)', 'sh zero,66(s0)', 'sh zero,14(s0)',
                       'sb s2,71(s0)', f'lhu v0,{low + 4}(a3)', 'nop', 'mult v0,v1', 'mflo v0',
                       'sh v0,64(s0)', 'out:', 'j 0x8012D1F8', 'nop'))):
        entry[name] = at
        code, at = _assemble(at, lines)
        words.update(code)
    assert at <= 0x80126924
    end = at
    rows = _split(TABLE + 4)
    for address, line in (
            (TIME_AT, f"j {entry['time']}"), (SKILL_AT, f"j {entry['skill']}"), (SKILL_AT + 4, 'nop'),
            (START_AT, f"j {entry['start']}"), (START_AT + 4, 'nop'),
            (0x8012D124, 'nop'), (0x8012D21C, 'lh a0,74(s0)'),          # level 1 moves too, if it has a speed
            (0x8012CAB0, f'slti v0,s1,{LEVELS}'), (0x8012CABC, f'addiu s1,zero,{LEVELS - 1}'),
            (0x8012CC20, f'lui v1,{rows[0]}'), (0x8012CC28, f'addiu v1,v1,{rows[1]}'), (0x8012CC38, 'sll v0,s1,3'),
            (0x8012CD94, f'lui v1,{rows[0]}'), (0x8012CD98, f'addiu v1,v1,{rows[1]}'), (0x8012CD9C, 'sll v0,s1,3')):
        words[address] = mips.assemble(line, address)
    return words, CODE, end


# What stands at those places on the disc (the time and speed values are read, not compared).
_WASHING_RETAIL = {
    SKILL_AT: 'sb v0,27(s0)', SKILL_AT + 4: 'sll v0,v1,1', START_AT: 'lbu v1,3(s0)', START_AT + 4: 'nop',
    0x8012D124: 'beq a0,zero,0x8012D1F8', 0x8012D21C: 'nop', 0x8012D25C: 'beq a0,zero,0x8012D328',
    0x8012CAB0: 'slti v0,s1,6', 0x8012CABC: 'addiu s1,zero,5',
    0x8012CC20: 'lui v1,0x8014', 0x8012CC28: 'addiu v1,v1,-3560', 0x8012CC38: 'sll v0,s1,2',
    0x8012CD94: 'lui v1,0x8014', 0x8012CD98: 'addiu v1,v1,-3560', 0x8012CD9C: 'sll v0,s1,2',
    # The first and last words of the helpers the table replaces.
    TABLE: 'addu a3,a0,zero', 0x80126920: 'sh v0,78(a2)',
}


def _word(data, address):
    return struct.unpack_from('<I', data, address - BASE)[0]


def _is(data, places):
    return all(_word(data, at) == (mips.assemble(v, at) if isinstance(v, str) else v) for at, v in places.items())


def _immediate(data, address, line):
    """The number in `line` ('addiu v0,zero,{0}') as it stands in `data`."""
    word = _word(data, address)
    value = struct.unpack('<h', struct.pack('<H', word & 0xFFFF))[0]
    if word != mips.assemble(line.format(value), address):
        raise ValueError('The minigame code has been modified.')
    return value


def read_washing(data):
    """[(seconds, speed, open, shut, skill)] of levels 1-10."""
    words, _, _ = _washing_code()
    if _is(data, words):
        rows = [RECORD.unpack_from(data, TABLE - BASE + n * RECORD.size) for n in range(LEVELS)]
        return [(frames // 30, speed, opened, shut, skill + 1) for frames, speed, skill, opened, shut in rows]
    if not _is(data, _WASHING_RETAIL):
        raise ValueError('The Kujara Washing code has been modified.')
    seconds, over = divmod(_immediate(data, TIME_AT, 'addiu v0,zero,{0}'), 30)
    bonus = {_immediate(data, at, line) for at, line in SPEED_SITES}
    if over or len(bonus) != 1:
        raise ValueError('The Kujara Washing values do not agree.')
    bonus = bonus.pop()
    out = []
    for level in range(LEVELS):
        # Level 1's row is blank: its targets stand still. It is shown level 2's.
        opened, shut = struct.unpack_from('<2h', data, OLD_ROWS - BASE + 4 * min(max(level, 1), 5))
        out.append((seconds, level + bonus if level else 0, opened, shut, level + 1))
    return out


def patch_washing(data, rows):
    if list(map(tuple, rows)) == read_washing(data):
        return bytes(data)
    out = bytearray(data)
    words, start, end = _washing_code()
    for address, word in words.items():
        struct.pack_into('<I', out, address - BASE, word)
    for n, (seconds, speed, opened, shut, skill) in enumerate(rows):
        RECORD.pack_into(out, TABLE - BASE + n * RECORD.size, seconds * 30, speed, skill - 1, opened, shut)
    return bytes(out)


def _berry_code(quest, harvest):
    code, end = _assemble(BERRY_CODE, (
        'lbu v1,138(a0)', 'addiu at,zero,255', 'beq v1,at,@done', f'addiu v1,zero,{harvest}',      # the quest is over
        f'addiu v1,zero,{quest}', 'done:', f'j {BERRY_AT + 8}', 'sw v1,-1960(v0)'))
    assert end <= 0x80111EE4
    return code | {BERRY_AT: mips.assemble(f'j {BERRY_CODE}', BERRY_AT)}


def read_berry_times(data):
    """(quest seconds, harvest and free play seconds)."""
    try:
        frames = (_immediate(data, BERRY_CODE + 16, 'addiu v1,zero,{0}'),
                  _immediate(data, BERRY_CODE + 12, 'addiu v1,zero,{0}'))
        if not _is(data, _berry_code(*frames)):
            raise ValueError
    except ValueError:
        if not _is(data, {BERRY_CODE: 'addiu sp,sp,-24', BERRY_CODE + 0x70: 'addiu sp,sp,24',
                          BERRY_AT + 4: 'sw v1,-1960(v0)'}):
            raise ValueError('The Berry Nuts code has been modified.') from None
        frames = (_immediate(data, BERRY_AT, 'addiu v1,zero,{0}'),) * 2
    if any(f % 30 for f in frames):
        raise ValueError('The Berry Nuts time limit is not a whole number of seconds.')
    return tuple(f // 30 for f in frames)


def patch_berry_times(data, quest, harvest):
    if (quest, harvest) == read_berry_times(data):
        return bytes(data)
    out = bytearray(data)
    for address, word in _berry_code(quest * 30, harvest * 30).items():
        struct.pack_into('<I', out, address - BASE, word)
    return bytes(out)
