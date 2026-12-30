"""Adds extra levels, made from the game's own.

A new level has its own files, textures and overlay, and shares Tomba's costumes with the others. It
keeps the area number of the level it was made from, because the game's code asks for that number
everywhere. MAIN.EXE decides at load time which one to open.

Two unused blocks of MAIN.EXE hold the additions: a table of the levels (TABLE, 64 bytes each) and
the routine that hooks the area loader (CODE).

The crystal, chest, object and music tables are reached through words of MAIN.EXE that all areas
share. Each new level has a list of its own tables (HEADER, in its overlay). They are set when it
loads and restored at the next load. `view` gives the editor a copy of MAIN.EXE with them in place,
and `split` takes an edited one apart again.
"""

from dataclasses import dataclass, replace
import hashlib
import struct

from formats.archive import repacker
from game.builds import build_layouts, game_build
from game.levels import area_settings, clone_environment, town_clone
from game.objects import pickup_edit, placement, warps
from gui.i18n import tr as _tr
from psx import mips

FIRST = town_clone.CHUNK  # the disc's own pages end here
PURIFIED_OFFSET = 22  # a purified area's page = its area's + 22
FIRST_AREA_CHUNK = 4
EXE_BASE = 0x8000F800
TABLE_SIZE, CODE_SIZE = 0x404, 0x310
MARK = b'T2LEVELS'  # at the end of CODE
# page, area | purified << 7, template page, 0x80 if both states open it | 0x40 if time stands still in it,
# arrivals 0-31, arrivals 32-63, name
ROW = struct.Struct('<BBBBII52s')
CAPACITY = 16
HOOK = 0x800453F0  # the area loader's `jal INDEX`
PAGE = 0x800EF478  # the IDX page the game keeps in RAM

# In the overlay: tag; how many words, then the pickup tables the level was given (chests, loose; 0 for
# none); a table with nothing in it; {address, value} rows; two stubs.
TAG = b'T2LEVEL1'
MAX_WORDS = 22


def _rebind(build):
    global BASE, HEADER, COUNT_AT, EMPTY, WORDS_AT, CHESTS, RELEASE, HEADER_END, TABLE, TABLE_END, CODE, CODE_END
    BASE, HEADER = build.overlay_base, town_clone.START
    COUNT_AT, EMPTY, WORDS_AT = HEADER + 8, HEADER + 12, HEADER + 16
    CHESTS = WORDS_AT + 8 * MAX_WORDS  # starts the level's own chest table, then goes
    RELEASE = CHESTS + 40  # lets Tomba go where the boss or door he waits for is not there
    HEADER_END = clone_environment.CONFIG
    TABLE, CODE = build_layouts.SPARE_CODE.get(build.name, ((0, ''), (0, '')))
    TABLE, CODE = TABLE[0], CODE[0]
    TABLE_END, CODE_END = TABLE + TABLE_SIZE, CODE + CODE_SIZE


game_build.on_change(_rebind)

MANAGER = 0x8004CE14  # keeps a crystal / apple table; the record's slot picks it
SPAWN = 0x8004D8D8  # creates a whole table: (selector, 0)
DESTROY = 0x8007A624
GROUND = (3, 3, 9)  # type, pool and kind of an object that draws a level's terrain
FLUSH = (0x80080890, 0x800858F0, 0x800808A0)  # enter critical section, FlushCache, leave
TEXTS = 13  # the number of the dialogue file in an SDAT
SELECTOR = 8  # selector 0 is the pointer array's ninth entry
OUTRO = 21
DOOR_TIME = 120  # ticks; the longest door takes about 50
TOWN_EXIT = 0x0102  # Coal Mining Town's walking exit: area 1, arrival 2

# Which new level Tomba is in, 0 for none: the unused end of the apples' save bits, so it is saved
# with the game and starts at 0.
INSIDE = 0x800BFE33
# src_CurrentArea's fourth byte: the story writes 1 once time stops, the game only asks if it is 0. A level
# with stopped time writes 2, which the loader takes back.
TIME = 0x800BF873
STOPPED = 2
FORCED = 0x80  # in INSIDE: open exactly that page, whoever the arrival belongs to

# Tables a level can have separately.
PRIVATE = (
    (0x800A3EE0, 0x800A3EE0 + 4 * placement.PICKUP_TABLE_COUNT),  # placement.PICKUP_TABLES
    (0x800A4C28, 0x800A4C28 + 4 * placement.AREA_COUNT),  # placement.AREA_TABLES
    (0x80072A78, 0x80072C60),  # section tables, as immediates
    (0x800A4F50, 0x800A4F80),  # music
    (0x800A54A8 - 153 * 8, 0x800A54A8),
)  # where arrivals stand: the records before warps.POINTERS


@dataclass(frozen=True)
class Level:
    chunk: int
    area: int
    purified: bool
    source: int  # the page it was made from
    arrivals: frozenset
    name: str
    always: bool = True  # opens whether the area is cursed or not
    stopped: bool = False  # time stands still in it


def _code(address, rows):
    """Machine code of `rows`. 'name:' defines a label and '@name' uses it. US addresses are used as
    in game_build.localize().
    """
    places, lines = {}, []
    for row in map(game_build.localize, rows):
        if row.endswith(':'):
            places[row[:-1]] = address + 4 * len(lines)
        else:
            lines.append(row)
    out = b''
    for n, row in enumerate(lines):
        for name in sorted(places, key=len, reverse=True):
            row = row.replace('@' + name, hex(places[name]))
        out += struct.pack('<I', mips.assemble(row, address + 4 * n))
    return out


def _split(address):
    low = (address & 0xFFFF) - (0x10000 if address & 0x8000 else 0)
    return hex((address - low) >> 16), low


def _loader():
    """(code, where the saved words are kept)."""
    size = 0
    for _ in range(2):  # SAVED is known in the second pass
        saved = CODE + size
        table, tag, page = _split(TABLE), _split(HEADER), _split(PAGE)
        keep, request = _split(saved), _split(town_clone.REQUEST)
        code = _code(
            CODE,
            [
                'addiu sp,sp,-24',
                'sw ra,20(sp)',
                # Restore the previous level's changes to the shared tables.
                f'lui t4,{keep[0]}',
                f'addiu t4,t4,{keep[1]}',
                'lw t5,0(t4)',
                'sw zero,0(t4)',
                'back:',
                'beq t5,zero,@find',
                'addiu t5,t5,-1',
                'lw t6,4(t4)',
                'lw t7,8(t4)',
                'addiu t4,t4,8',
                'beq zero,zero,@back',
                'sw t7,0(t6)',
                # Which page does this arrival open? A warp post names its page itself: FORCED | page.
                'find:',
                'lui t0,0x800c',
                'lbu t1,at@800BF870(t0)',
                'lbu t2,at@800BF871(t0)',
                'lhu t3,at@800BFE56(t0)',
                f'lbu a1,at@{TIME:X}(t0)',
                f'addiu a2,zero,{STOPPED}',
                'bne a1,a2,@time',
                f'lbu t8,{game_build.reach(INSIDE)}(t0)',
                f'sb zero,at@{TIME:X}(t0)',
                'time:',
                'srlv t3,t1,t3',
                'srl v0,t8,7',
                'xori v0,v0,1',
                'andi t8,t8,127',
                'andi t3,t3,1',
                'sll t3,t3,7',
                'or t1,t1,t3',
                f'lui t4,{table[0]}',
                f'addiu t4,t4,{table[1]}',
                'addu t9,zero,zero',
                'row:',
                'lbu t5,0(t4)',
                'lbu t6,1(t4)',
                'beq t5,zero,@none',
                'srl t7,t2,5',
                'lbu a0,3(t4)',
                'nop',
                'or a1,t1,a0',
                'or t6,t6,a0',
                'bne t6,a1,@next',
                'sll t7,t7,2',
                'bne t5,t8,@opens',
                'addu t7,t7,t4',
                'addu t9,t5,zero',
                'addu v1,a0,zero',
                'opens:',
                'lw t7,4(t7)',
                'nop',
                'srlv t7,t2,t7',
                'and t7,t7,v0',
                'bne t7,zero,@load',
                'next:',
                'nop',
                'beq zero,zero,@row',
                f'addiu t4,t4,{ROW.size}',
                # None: a warp within the area, or a saved game, stays in the level it was in.
                'none:',
                'addu a0,v1,zero',
                'bne t9,zero,@load',
                'addu t5,t9,zero',
                'addu a0,zero,zero',
                f'sb zero,{game_build.reach(INSIDE)}(t0)',
                # The older single clone is asked for by its exit.
                f'lui t4,{request[0]}',
                f'lw t5,{request[1]}(t4)',
                'addiu t6,zero,1',
                'bne t5,t6,@plain',
                'lw ra,20(sp)',
                f'sw zero,{request[1]}(t4)',
                f'addiu t5,zero,{FIRST}',
                'load:',
                'lui t0,0x800c',
                f'lbu a1,at@{TIME:X}(t0)',
                'andi a0,a0,64',
                'beq a0,zero,@runs',
                f'addiu a2,zero,{STOPPED}',
                'bne a1,zero,@runs',
                'nop',
                f'sb a2,at@{TIME:X}(t0)',
                'runs:',
                f'sb t5,{game_build.reach(INSIDE)}(t0)',
                'lui a3,0x1f80',
                'lw a3,312(a3)',
                'addiu t3,zero,1',
                'lbu t1,110(a3)',
                'lbu t2,109(a3)',
                'sb t5,110(a3)',
                'sb t3,109(a3)',
                'sb t1,16(sp)',
                f'jal {hex(town_clone.INDEX)}',
                'sb t2,17(sp)',
                'lui a3,0x1f80',
                'lw a3,312(a3)',
                'lbu t1,16(sp)',
                'lbu t2,17(sp)',
                'sb t1,110(a3)',
                'sb t2,109(a3)',
                # The overlay is the page's last trail file.
                f'lui t0,{page[0]}',
                f'addiu t0,t0,{page[1] + repacker.CHUNK_SIZE}',
                'last:',
                'lw a1,-8(t0)',
                'lw a2,-4(t0)',
                'beq a1,zero,@last',
                'addiu t0,t0,-8',
                'lui t2,0x800c',
                'lw t3,at@800BE100(t2)',
                'subu a2,a2,a1',
                'srl a1,a1,11',
                'addu a1,a1,t3',
                f'lui a0,{_split(BASE)[0]}',
                f'jal {hex(town_clone.CD_READ)}',
                f'addiu a0,a0,{_split(BASE)[1]}',
                # Put its own words in, keeping what they replace.
                f'lui t0,{tag[0]}',
                f'lw t1,{tag[1] + 4}(t0)',
                f'lui t2,{hex(TAG[7] << 8 | TAG[6])}',
                f'ori t2,t2,{TAG[5] << 8 | TAG[4]}',
                'bne t1,t2,@done',
                f'addiu t0,t0,{tag[1]}',
                'lbu t5,8(t0)',
                f'lui t4,{keep[0]}',
                f'sw t5,{keep[1]}(t4)',
                f'addiu t4,t4,{keep[1]}',
                'own:',
                'beq t5,zero,@flush',
                'addiu t5,t5,-1',
                'lw t6,16(t0)',
                'lw t7,20(t0)',
                'sw t6,4(t4)',
                'lw t3,0(t6)',
                'sw t7,0(t6)',
                'sw t3,8(t4)',
                'addiu t4,t4,8',
                'beq zero,zero,@own',
                'addiu t0,t0,8',
                'flush:',
                *(line for call in FLUSH for line in (f'jal {hex(call)}', 'nop')),
                'done:',
                'lw ra,20(sp)',
                'nop',
                'jr ra',
                'addiu sp,sp,24',
                'plain:',
                f'j {hex(town_clone.INDEX)}',
                'addiu sp,sp,24',
            ],
        )
        size = len(code)
    if saved + 4 + 8 * MAX_WORDS > CODE_END - len(MARK):
        raise AssertionError('the level loader outgrew its space')
    return code, saved


def _at(address):
    return address - EXE_BASE


def installed(exe):
    return exe[_at(CODE_END) - len(MARK) : _at(CODE_END)] == MARK


def install(exe):
    """MAIN.EXE with an empty level table and the loader hooked up."""
    code, _saved = _loader()
    if installed(exe):
        out = bytearray(exe)  # an older project's loader, brought up to date
        out[_at(CODE) : _at(CODE_END) - len(MARK)] = code.ljust(CODE_END - CODE - len(MARK), b'\0')
        return bytes(out)
    spare = build_layouts.SPARE_CODE.get(game_build.current().name)
    if not spare or game_build.identify_bytes(exe) is not game_build.current():
        raise ValueError(_tr('New levels are not supported in this version of the game.'))
    hook = exe[_at(HOOK) : _at(HOOK) + 8]
    older = hook == _code(HOOK, [f'jal {hex(town_clone.DISPATCH)}', 'nop'])
    if not older and (
        hook != _code(HOOK, [f'jal {hex(town_clone.INDEX)}', 'nop']) or not town_clone.pristine(exe)
    ):
        raise ValueError(_tr('The area loader has already been modified.'))
    for (start, digest), end in zip(spare, (TABLE_END, CODE_END)):
        if hashlib.sha256(exe[_at(start) : _at(end)]).hexdigest() != digest:
            raise ValueError(_tr('The space for new levels in MAIN.EXE is used by another edit.'))
    out = bytearray(exe)
    out[_at(TABLE) : _at(TABLE_END)] = bytes(TABLE_END - TABLE)
    out[_at(CODE) : _at(CODE_END)] = code.ljust(CODE_END - CODE - len(MARK), b'\0') + MARK
    out[_at(HOOK) : _at(HOOK) + 4] = _code(HOOK, [f'jal {hex(CODE)}'])
    return bytes(out)


def levels(exe):
    """{page: Level}, in the order they were added."""
    out = {}
    if installed(exe):
        for n in range(CAPACITY):
            page, key, source, always, low, high, name = ROW.unpack_from(exe, _at(TABLE) + n * ROW.size)
            if not page:
                break
            mask = low | high << 32
            out[page] = Level(
                page,
                key & 0x7F,
                bool(key & 0x80),
                source,
                frozenset(n for n in range(64) if mask >> n & 1),
                name.rstrip(b'\0').decode('utf-8', 'replace'),
                bool(always & 0x80),
                bool(always & 0x40),
            )
    return out


def for_test(exe, chunk, arrival):
    """MAIN.EXE where `arrival` opens this level, whatever else does."""
    known = levels(exe)
    mine = known[chunk]
    for n, level in known.items():
        if level.area == mine.area:
            known[n] = replace(
                level, arrivals=level.arrivals - {arrival} | ({arrival} if n == chunk else frozenset())
            )
    return write(exe, known.values())


def _name(text):
    """At most 51 bytes of UTF-8, cut between letters."""
    return ' '.join(str(text).split()).encode('utf-8')[:51].decode('utf-8', 'ignore').strip()


def write(exe, rows):
    """MAIN.EXE with exactly these levels. An arrival can open at most one level."""
    rows = list(rows)
    if len(rows) > CAPACITY:
        raise ValueError(_tr("A project can have at most {0} new levels.").format(CAPACITY))
    taken = set()
    out = bytearray(exe)
    out[_at(TABLE) : _at(TABLE_END)] = bytes(TABLE_END - TABLE)
    for n, level in enumerate(rows):
        opens = {
            (level.area, state, arrival)
            for arrival in level.arrivals
            for state in ({False, True} if level.always else {level.purified})
        }
        if opens & taken:
            raise ValueError(_tr('Another new level already opens at that arrival.'))
        taken |= opens
        if not _name(level.name):
            raise ValueError(_tr('Give the level a name.'))
        mask = sum(1 << arrival for arrival in level.arrivals)
        ROW.pack_into(
            out,
            _at(TABLE) + n * ROW.size,
            level.chunk,
            level.area | level.purified << 7,
            level.source,
            0x80 * level.always | 0x40 * level.stopped,
            mask & 0xFFFFFFFF,
            mask >> 32,
            _name(level.name).encode('utf-8'),
        )
    return bytes(out)


def change(exe, chunk, **fields):
    """MAIN.EXE with one level's name or arrivals changed."""
    rows = levels(exe)
    rows[chunk] = replace(rows[chunk], **fields)
    return write(exe, rows.values())


# --- what a level has of its own ---------------------------------------------


def is_level(overlay):
    at = HEADER - BASE
    return bool(overlay) and overlay[at : at + 8] == TAG


def words(overlay):
    """{address in MAIN.EXE: word} the level puts there."""
    if not is_level(overlay):
        return {}
    count = overlay[COUNT_AT - BASE]
    if count > MAX_WORDS:
        raise ValueError(_tr("The level's own settings are damaged."))
    return dict(struct.unpack_from('<II', overlay, WORDS_AT - BASE + 8 * n) for n in range(count))


def with_words(overlay, own):
    if len(own) > MAX_WORDS:
        raise ValueError(
            _tr("This level already has the maximum number of its own settings ({0}).").format(MAX_WORDS)
        )
    out = bytearray(overlay)
    out[COUNT_AT - BASE] = len(own)
    rows = b''.join(struct.pack('<II', *row) for row in sorted(own.items()))
    out[WORDS_AT - BASE : CHESTS - BASE] = rows.ljust(CHESTS - WORDS_AT, b'\0')
    return bytes(out)


def view(exe, overlay):
    """MAIN.EXE the way the running level sees it."""
    out = bytearray(exe)
    for address, word in words(overlay).items():
        struct.pack_into('<I', out, _at(address), word)
    return bytes(out)


def split(edited, exe, overlay):
    """(MAIN.EXE for everyone, the level's overlay) of an edited view of `exe`."""
    before, own, out = view(exe, overlay), words(overlay), bytearray(edited)
    for start, end in PRIVATE:
        for address in range(start, end, 4):
            at = _at(address)
            if edited[at : at + 4] != before[at : at + 4]:
                (own[address],) = struct.unpack_from('<I', edited, at)
            out[at : at + 4] = exe[at : at + 4]
    return bytes(out), with_words(overlay, own)


def with_start(overlay, exe, numbers, point, plane):
    """The level's overlay with these arrivals standing at `point` on collision plane `plane`."""
    area, base = template_area(overlay), _at(0)
    before = view(exe, overlay)
    first, end = (at + base for at in struct.unpack_from('<II', before, warps.POINTERS + 4 * area + base))
    edited = bytearray(before)
    for number in numbers:
        at = first + warps.RECORD * number
        if not first <= at < end:
            raise ValueError(_tr('This entrance is not in the level.'))
        (flags,) = struct.unpack_from('<H', edited, at + 6)
        struct.pack_into('<3hH', edited, at, *point, flags & 0x780 | plane)
    return split(bytes(edited), exe, overlay)[1]


def own_tables(overlay):
    """{'chest': table, 'loose': table}: the pickup tables the level was given, numbered as in MAIN.EXE."""
    if not is_level(overlay):
        return {}
    at = COUNT_AT - BASE
    return {kind: table for kind, table in zip(('chest', 'loose'), overlay[at + 1 : at + 3]) if table}


def template_area(overlay):
    """The area number a new level's code runs under."""
    return next(
        (address - placement.AREA_TABLES) // 4
        for address in sorted(words(overlay))
        if placement.AREA_TABLES <= address < placement.AREA_TABLES + 4 * placement.AREA_COUNT
    )


def donor(chunk, exe, overlay=b''):
    """The page of the disc `chunk` behaves like: a new level's template, itself for the game's own."""
    if chunk is None or chunk < FIRST:
        return chunk
    level = levels(exe).get(chunk)
    if level is not None:
        return level.source
    return native_chunk(town_clone.template_area(overlay)) if town_clone.side(overlay) == 1 else chunk


def placements(overlay):
    """The objects a new level's own tables place, without the records that start its pickup tables."""
    own = words(overlay)
    addresses = [word for at, word in own.items() if PRIVATE[1][0] <= at < PRIVATE[1][1]]
    for sites in SECTION_SITES.get(template_area(overlay), ()):
        lo = next(at for at in range(sites + 4, sites + 16, 4) if at in own)
        low = own[lo] & 0xFFFF
        addresses.append(((own[sites] & 0xFFFF) << 16) + low - (low >> 15 << 16))
    out = []
    for table, address in enumerate(sorted({a for a in addresses if a})):
        at, rows = address - BASE, []
        while (record := placement._record(overlay, at)) is not None:
            record.index, record.table = len(rows), table
            rows.append(record)
            at += placement.RECORD_SIZE
        if rows:
            rows[-1].last = True
        out += [
            r for r in rows if not (r.kind == 6 and r.alloc == 5 and r.handler in (MANAGER, CHESTS, RELEASE))
        ]
    return out


def from_template(overlay, exe, template, main):
    """[(record, its bytes, the level's table it belongs in), ...]: what the template places that the
    level's own program can run. `exe` is the level's view of MAIN.EXE, `main` the shared one."""
    area, size = template_area(overlay), placement.RECORD_SIZE
    tables = list(zip(object_tables(main, area), object_tables(exe, area)))
    out = []
    for record in placement.records(template):
        code = record.handler - BASE
        if code >= 0 and template[code : code + 64] != overlay[code : code + 64]:
            continue  # made in the editor, only there
        for (old, _sites), (new, _same) in tables:
            start = old - BASE
            if (
                old
                and new
                and 0 <= start <= record.offset
                and not (record.offset - start) % size
                and all(template[at] != placement.END for at in range(start, record.offset, size))
            ):
                out.append((record, bytes(template[record.offset : record.offset + size]), new - BASE))
                break
    return out


# --- making one ----------------------------------------------------------------


def native_chunk(area, purified=False):
    return area + FIRST_AREA_CHUNK + (PURIFIED_OFFSET if purified else 0)


def overlay_name(area):
    return f"A0{'0123456789ABCDEFGHIJKL'[area]}.BIN"


# Where the walker (0x80072A78) holds each area's section tables: the `lui` of each lui / addiu pair.
SECTION_SITES = {
    5: (0x80072ABC,),
    1: (0x80072AF0,),
    6: (0x80072B1C, 0x80072B34, 0x80072B40),
    8: (0x80072B68, 0x80072B7C, 0x80072B94, 0x80072BA0),
    21: (0x80072BC0, 0x80072BD4, 0x80072BE8, 0x80072BFC, 0x80072C14, 0x80072C20),
}
_BUILD = game_build.Addresses(
    globals(), main=('HOOK', 'PAGE', 'MANAGER', 'SPAWN', 'DESTROY', 'FLUSH', 'INSIDE', 'SECTION_SITES')
)


def _rebind_private(build):
    global PRIVATE
    PRIVATE = tuple(
        (build.main(start) or 0, (build.main(start) or 0) + end - start) for start, end in _US_PRIVATE
    )


_US_PRIVATE = PRIVATE
game_build.on_change(_rebind_private)


def object_tables(exe, area):
    """[(address, the words of MAIN.EXE that name it), ...]: the area's object tables."""

    def word(at):
        return struct.unpack_from('<I', exe, _at(at))[0]

    pointer = placement.AREA_TABLES + 4 * area
    out = [(word(pointer), (pointer,))]  # an area's first section may be named twice
    for hi in SECTION_SITES.get(area, ()):
        lo = next(at for at in range(hi + 4, hi + 16, 4) if word(at) >> 16 == 0x2442)
        low = word(lo) & 0xFFFF
        out.append((((word(hi) & 0xFFFF) << 16) + low - (low >> 15 << 16), (hi, lo)))
    return out


def _named(exe, sites, address):
    """{site: word} pointing those words at `address`."""
    if len(sites) == 1:
        return {sites[0]: address}
    hi, lo = (struct.unpack_from('<I', exe, _at(at))[0] & 0xFFFF0000 for at in sites)
    return {sites[0]: hi | (address + 0x8000) >> 16, sites[1]: lo | address & 0xFFFF}


def _free_bits(exe, overlays):
    """The first unused save bit of each kind: (crystals and chests, apples)."""
    top = [pickup_edit.NEW_BIT_START, pickup_edit.NEW_BIT_START]
    for view_exe, overlay in overlays:
        for table in pickups(overlay, view_exe):
            for record in table:
                top[record.apple] = max(top[record.apple], record.bit + 1)
    return top


def pickups(overlay, exe):
    """placement.find_pickups for files already in memory."""
    addresses = struct.unpack_from(f'<{placement.PICKUP_TABLE_COUNT}I', exe, _at(placement.PICKUP_TABLES))
    tables = []
    for number, address in enumerate(addresses):
        run, at = [], address - BASE
        while address and at >= 0 and (record := placement._pickup(overlay, at)) is not None:
            record.index, record.table = len(run), number
            run.append(record)
            at += placement.PICKUP_SIZE
        if (
            run
            and at < len(overlay)
            and overlay[at] == placement.END
            and all(placement._ordered(r.bit for r in run if r.apple is which) for which in (True, False))
        ):
            tables.append(run)
    from game.objects import pickup_tables

    return pickup_tables.merged(overlay, tables)


def _exits_restored(overlay):
    """The older clone's walking exits lead through its own code; put the game's back."""
    out = bytearray(overlay)
    if town_clone.side(overlay) is not None:
        for n, (site, _before, _after) in enumerate(area_settings.EXIT_SITES):
            entry = town_clone.PORTALS + n * 48
            if overlay[site - BASE : site - BASE + 4] == _code(site, [f'j {hex(entry)}']):
                out[site - BASE : site - BASE + 4] = _code(
                    site, [f"addiu {'v1' if n == 2 else 'v0'},zero,{TOWN_EXIT}"]
                )
        at = HEADER - BASE
        out[at : HEADER_END - BASE] = bytes(HEADER_END - HEADER)
        out[HEADER_END - BASE + 32 : town_clone.END - BASE] = bytes(town_clone.END - HEADER_END - 32)
    return bytes(out)


def make_overlay(exe, overlay, area, bare, others=()):
    """The new level's overlay. `others` are [(MAIN.EXE view, overlay)] of every level on the disc,
    whose save bits its own crystals and chests must not share."""
    from game.objects import pickup_tables

    size = HEADER_END - BASE
    exe, own, given = view(exe, overlay), words(overlay), own_tables(overlay)
    overlay = _exits_restored(overlay)
    if len(overlay) > pickup_edit.WINDOW_LIMIT:
        raise ValueError(_tr("This level already uses all the memory available for a level."))
    out = bytearray(overlay.ljust(size, b'\0'))
    region = slice(HEADER - BASE, size)
    if any(out[region]) and not is_level(overlay):
        raise ValueError(_tr("The space for the level's settings is used by another edit."))
    stub = bytes(out[CHESTS - BASE : size])
    out[region] = bytes(size - (HEADER - BASE))
    out[HEADER - BASE : COUNT_AT - BASE] = TAG
    struct.pack_into('<I', out, EMPTY - BASE, 0xFFFFFFFF)

    # Its tables stay where this overlay has them, whatever the original's are changed to.
    tables = pickups(overlay, exe)
    bits = _free_bits(exe, others) if tables and not bare else None
    for table in tables:
        extra = table[0].table >= placement.PICKUP_TABLE_COUNT
        if extra and bare:
            continue
        site = placement.PICKUP_TABLES + 4 * table[0].table
        if not extra:
            (own[site],) = struct.unpack_from('<I', exe, _at(site))
        if bare:
            own[site] = EMPTY
            continue
        for record in table:
            bit = bits[record.apple]
            if bit >= pickup_edit.BANK_BITS:
                raise ValueError(
                    _tr(
                        "The save file does not have enough space for that many more crystals "
                        "and chests. Start from the bare terrain instead."
                    )
                )
            bits[record.apple] += 1
            struct.pack_into('<h', out, record.offset + 10, bit)

    # A table of each kind it has none of, for the ones added in the editor.
    starts, stays, doors = b'', set(), False
    if bare:
        from game.levels import bare_level

        placed = [
            row
            for address, _sites in object_tables(exe, area)
            if address
            for row in _placed(overlay, address - BASE)
        ]
        lists, stays, doors = bare_level.strip(exe, overlay, area, placed, MANAGER)
        out[: HEADER - BASE] = lists[: HEADER - BASE].ljust(HEADER - BASE, b'\0')
        out[size:] = lists[size:]
        out = bytearray(pickup_tables.without(out))
    if given:
        out[CHESTS - BASE : size] = stub
    if bare:
        # Tomba arrives at a boss or through a door in state 4, action 0 or 0x21, which that object
        # ends. A walk-in (other actions) ends by itself. A door that is still there gets its time first.
        code = _code(
            RELEASE,
            [
                'lui v0,hi@800E7E80',
                'lbu v1,lo@800E7E80+4(v0)',
                'addiu a1,zero,4',
                'beq v1,zero,@later',
                'addiu a2,zero,1',
                'bne v1,a1,@done',
                'lbu v1,lo@800E7E80+5(v0)',
                'lhu t0,80(a0)',
                'beq v1,zero,@free',
                'addiu a1,zero,33',
                'bne v1,a1,@later',
                'nop',
                'free:',
                'addiu t0,t0,1',
                'sh t0,80(a0)',
                f'slti v1,t0,{DOOR_TIME if doors else 1}',
                'bne v1,zero,@later',
                'lui a3,0x1f80',
                'sw a2,lo@800E7E80+4(v0)',
                'sb a2,lo@800E7E80(v0)',
                'sb zero,311(a3)',
                'lui v0,0x800c',
                'sb zero,at@800BF80E(v0)',
                'done:',
                f'j {hex(DESTROY)}',
                'nop',
                'later:',
                'jr ra',
                'nop',
            ],
        )
        assert RELEASE + len(code) <= HEADER_END
        out[RELEASE - BASE : RELEASE - BASE + len(code)] = code
        starts = _record(0, RELEASE)
    used = {table[0].table for table in tables} | set(given.values())
    free = (n for n in range(SELECTOR, placement.PICKUP_TABLE_COUNT) if n not in used)
    kinds = set(given) | {'loose' if pickup_edit.table_kind(t) == 'loose' else 'chest' for t in tables}
    for kind in ('chest', 'loose'):
        if kind in (given if bare else kinds):
            starts += _start(kind, given[kind]) if bare else b''
            continue
        given[kind] = number = next(free)
        own[placement.PICKUP_TABLES + 4 * number] = EMPTY
        starts += _start(kind, number)
        if kind == 'chest':
            code = _code(
                CHESTS,
                [
                    'addiu sp,sp,-24',
                    'sw ra,20(sp)',
                    'sw a0,16(sp)',
                    f'addiu a0,zero,{number - SELECTOR}',
                    f'jal {hex(SPAWN)}',
                    'addu a1,zero,zero',
                    'lw a0,16(sp)',
                    'lw ra,20(sp)',
                    f'j {hex(DESTROY)}',
                    'addiu sp,sp,24',
                ],
            )
            assert CHESTS + len(code) <= RELEASE
            out[CHESTS - BASE : CHESTS - BASE + len(code)] = code
    out[COUNT_AT - BASE + 1 : COUNT_AT - BASE + 3] = bytes(given.get(kind, 0) for kind in ('chest', 'loose'))

    from formats.level_collision import town_collision
    from game.objects import object_copy

    taken = [(pickup_edit.CUSTOM_OFFSET, pickup_edit.TABLES_OFFSET), town_collision.window(overlay) or (0, 0)]
    taken += [
        (t[0].offset, t[0].offset + pickup_edit.TABLE_CAPACITY)
        for t in tables
        if t[0].table < placement.PICKUP_TABLE_COUNT
    ] + pickup_tables.spans(out)
    objects = {}
    for address, sites in object_tables(exe, area):
        objects.setdefault(address, []).append(sites)
    # A level sets its table pointers itself, so each table needs no more space than the game's.
    room_of = {
        address: max(object_copy.slot_bytes(object_copy.table_number(exe, sites[0])) for sites in named)
        for address, named in objects.items()
    }
    taken += [(address - BASE, address - BASE + room_of[address]) for address in objects]
    for address, named in objects.items():
        slot = room_of[address]
        rows, at, ground = b'', address - BASE, b''
        while address and overlay[at] != placement.END:
            row = overlay[at : at + placement.RECORD_SIZE]
            rows += row
            record = placement._record(overlay, at)
            if record is not None and ((record.type, record.alloc, record.kind) == GROUND or at in stays):
                ground += row
            at += placement.RECORD_SIZE
        room = len(rows)
        rows = starts + ground if bare else rows + starts
        if address and len(rows) <= room:
            out[address - BASE : address - BASE + room] = rows.ljust(room, b'\xff')
        elif starts:
            # Longer than it was: into the reserved window, like an object added in the editor.
            at = pickup_edit.TABLES_OFFSET
            if not at <= address - BASE < pickup_edit.WINDOW_LIMIT:
                while over := [end for low, end in taken if at < end and at + slot > low]:
                    at = (max(over) + 15) & ~15
                address = BASE + at
                taken.append((at, at + slot))
            at = address - BASE
            if at + slot > clone_environment.START - BASE or len(rows) >= slot:
                raise ValueError(_tr("There is no space for another object table in the free RAM."))
            out[at : at + slot] = (rows + b'\xff').ljust(slot, b'\0')
        for sites in named if address else ():
            own.update(_named(exe, sites, address))
    made = bytes(out)
    if bare:
        from game.characters import new_npc

        made = new_npc.without_unreached(made)
    from game.objects import machines

    taken = set().union(*(machines.gifts(other) for _exe, other in others), machines.gifts(made))
    made, top = machines.renumber(made, max(taken, default=pickup_edit.NEW_BIT_START - 1) + 1)
    if top > pickup_edit.BANK_BITS:
        raise ValueError(_tr("The save file does not have enough space for that many more hidden "
                             "items."))
    return with_words(made, own)


def _placed(overlay, at):
    out = []
    while (record := placement._record(overlay, at)) is not None:
        out.append(record)
        at += placement.RECORD_SIZE
    return out


def _start(kind, table):
    """The object record that brings up one of the level's own pickup tables."""
    return _record(table - SELECTOR, MANAGER if kind == 'loose' else CHESTS)


def _record(slot, handler):
    return placement.RECORD.pack(0, 5, 0, 0, 0, 6, slot, 0, 0, 0, handler)


def _without_poles(geometry, idx, page):
    from game.levels import bare_level

    span = _file_span(geometry, idx, page, game_build.slot(8))
    if span is None:
        return geometry
    start, end = span
    return geometry[:start] + bare_level.without_poles(geometry[start:end]) + geometry[end:]


def _file_span(geometry, idx, page, slot):
    """(start, end) of a page's file with that number in its SDAT, or None."""
    at = page * repacker.CHUNK_SIZE
    (count,) = struct.unpack_from('<I', idx, at + 16)
    entries = [(v >> 24, v & 0xFFFFFF) for v in struct.unpack_from(f'<{count}I', idx, at + 20)]
    start = next((where for number, where in entries if number == slot), None)
    if start is None:
        return None
    return start, min((where for _n, where in entries if where > start), default=len(geometry))


def _blank_texts(geometry, idx, page):
    """The SDAT with empty dialogue texts, in files of the same size."""
    import os
    import tempfile

    from formats.text import txtd, txtd_edit, txtd_packer

    span = _file_span(geometry, idx, page, game_build.slot(TEXTS))
    if span is None:
        return geometry
    handle, path = tempfile.mkstemp()
    try:
        with os.fdopen(handle, 'wb') as out:
            out.write(geometry)
        data = txtd.preview(path, span[0], verbose=False)
    finally:
        os.unlink(path)
    txtd_edit.blank(data)
    packed = txtd_packer.pack_txtd(data)
    if len(packed) > span[1] - span[0]:
        return geometry
    return geometry[: span[0]] + packed.ljust(span[1] - span[0], b'\0') + geometry[span[1] :]


def _repack(dat, idx, img, page, overlay, poles=True, texts=True):
    """The three archives with page `page` copied to a new last page."""
    chunks = repacker._idx_chunks_from_bytes(idx, len(dat))
    source = chunks[page]
    split_at = max(c['dat_end'] for c in chunks)
    if (
        split_at % 2048
        or len(img) % 2048
        or source['img_end'] > len(img)
        or source['dat_start'] >= source['dat_end']
        or any(s < split_at for c in chunks for s, _e in c['trail_ranges'] if s)
    ):
        raise ValueError(_tr('The game archives do not have the expected sector layout.'))
    # The new SDAT goes before the trail files, where a repack expects every SDAT.
    geometry = dat[source['dat_start'] : source['dat_end']]
    if not poles:
        geometry = _without_poles(geometry, idx, page)
    if not texts:
        geometry = _blank_texts(geometry, idx, page)
    data = bytearray(dat[:split_at] + geometry + dat[split_at:])
    data = bytearray(repacker.pad_to_sector(data))
    move = lambda pair: (pair[0] + len(geometry), pair[1] + len(geometry)) if pair[0] else (0, 0)
    for c in chunks:
        c['trail_ranges'] = [move(pair) for pair in c['trail_ranges']]
    twin = {page, page + PURIFIED_OFFSET, page - PURIFIED_OFFSET}
    everyone = {pair for n, c in enumerate(chunks) if n not in twin for pair in c['trail_ranges']}
    files = list(source['trail_ranges'])
    if page >= FIRST:  # its last file is its overlay, replaced below
        files[max(n for n, (start, _end) in enumerate(files) if start)] = (0, 0)
    trails, last = [], -1
    for n, (start, end) in enumerate(files):
        if start and (start, end) not in everyone:  # its own room file, not a costume all levels share
            blob = bytes(data[start:end])
            start, end = len(data), len(data) + len(blob)
            data.extend(repacker.pad_to_sector(blob))
        trails.append((start, end))
        last = n if start else last
    slot = last + 1
    if slot >= len(trails):
        raise ValueError(_tr("There is no space for another file in this level."))
    trails[slot] = (len(data), len(data) + len(overlay))
    data.extend(repacker.pad_to_sector(overlay))
    textures = img[source['img_start'] : source['img_end']]
    chunks.append(
        dict(
            source,
            dat_start=split_at,
            dat_end=split_at + len(geometry),
            img_start=len(img),
            img_end=len(img) + len(textures),
            trail_ranges=trails,
        )
    )
    index = repacker._idx_bytes_from_chunks(chunks, idx + bytes(repacker.CHUNK_SIZE))
    repacker._idx_chunks_from_bytes(index, len(data))
    return bytes(data), index, img + textures


def overlay_range(idx, chunk):
    """Where a new level's overlay is in the DAT: its page's last trail file."""
    page = idx[chunk * repacker.CHUNK_SIZE + repacker.HEADER_SIZE : (chunk + 1) * repacker.CHUNK_SIZE]
    return next(((s, e) for s, e in reversed(list(struct.iter_unpack('<II', page))) if s), None)


def stored_overlay(dat, idx, chunk):
    where = overlay_range(idx, chunk)
    return dat[where[0] : where[1]] if where else None


def chunk_bytes(idx, chunk):
    """(img start, img end, dat start, dat end) of a page."""
    return struct.unpack_from('<4I', idx, chunk * repacker.CHUNK_SIZE)


def available():
    """Whether the open build has room for the table and the loader."""
    return bool(TABLE and CODE)


def supported(chunk):
    """Can this page of the disc be a template?"""
    return FIRST_AREA_CHUNK <= chunk < FIRST_AREA_CHUNK + placement.AREA_COUNT + PURIFIED_OFFSET


def add(dat, idx, img, exe, overlays, source, name, arrivals=(), bare=False, always=True, stopped=False, texts=True):
    """{file name: bytes} with a new level made from page `source`. Without `texts` its dialogue is empty.

    `overlays` are the game's own, {'A00.BIN': bytes, ...}."""
    known = levels(exe)
    pages = len(idx) // repacker.CHUNK_SIZE
    template = known.get(source)
    if template:
        area, purified, base_page = template.area, template.purified, template.source
        overlay = stored_overlay(dat, idx, source)
    else:
        purified = source >= FIRST_AREA_CHUNK + placement.AREA_COUNT
        area = source - FIRST_AREA_CHUNK - (PURIFIED_OFFSET if purified else 0)
        base_page = source
        if not supported(source) or not 0 <= area < placement.AREA_COUNT:
            raise ValueError(_tr('This level cannot be copied.'))
        overlay = overlays[overlay_name(area)]
    if bare and area == OUTRO:
        raise ValueError(_tr('The ending is one scripted scene: it can only be copied whole.'))
    start = chunk_bytes(idx, source)
    if start[2] >= start[3]:
        raise ValueError(_tr('This level cannot be copied.'))
    if pages > 255 or pages < FIRST:
        raise ValueError(_tr('The game archives do not have the expected sector layout.'))
    main = install(exe)
    others = [(main, data) for data in overlays.values()]
    for chunk in known:
        data = stored_overlay(dat, idx, chunk)
        others.append((view(main, data), data))
    from game.levels import bare_level

    made = make_overlay(main, overlay, area, bare, others)
    data, index, textures = _repack(dat, idx, img, source, made, not bare or area != bare_level.RANCH, texts)
    main = write(
        main,
        [
            *known.values(),
            Level(pages, area, purified, base_page, frozenset(arrivals), name, always, stopped),
        ],
    )
    return {'TOMBA2.DAT': data, 'TOMBA2.IDX': index, 'TOMBA2.IMG': textures, 'MAIN.EXE': main}


def _without(data, ranges):
    """(`data` less these sector ranges, a function from old address to new)."""
    ranges = sorted(
        {(start, start + (end - start + 2047) // 2048 * 2048) for start, end in ranges if end > start}
    )
    out, at = bytearray(), 0
    for start, end in ranges:
        out += data[at:start]
        at = max(at, end)
    out += data[at:]
    return bytes(out), lambda address: address - sum(
        min(end, address) - start for start, end in ranges if start < address
    )


def remove(dat, idx, img, exe, chunk):
    """{file name: bytes} without the level on page `chunk`. The pages after it move down one."""
    known = levels(exe)
    if chunk not in known:
        raise ValueError(_tr('Only levels added to the project can be removed.'))
    chunks = repacker._idx_chunks_from_bytes(idx, len(dat))
    gone = chunks.pop(chunk)
    used = {pair for c in chunks for pair in c['trail_ranges']}
    dat, there = _without(
        dat,
        [(gone['dat_start'], gone['dat_end'])]
        + [pair for pair in set(gone['trail_ranges']) - used if pair[0]],
    )
    img, picture = _without(img, [(gone['img_start'], gone['img_end'])])
    for c in chunks:
        size, pixels = c['dat_end'] - c['dat_start'], c['img_end'] - c['img_start']
        if c['dat_start']:
            c['dat_start'] = there(c['dat_start'])
            c['dat_end'] = c['dat_start'] + size
        if c['img_end']:
            c['img_start'] = picture(c['img_start'])
            c['img_end'] = c['img_start'] + pixels
        c['trail_ranges'] = [(there(s), there(s) + e - s) if s else (0, 0) for s, e in c['trail_ranges']]
    page = repacker.CHUNK_SIZE
    index = repacker._idx_bytes_from_chunks(chunks, idx[: chunk * page] + idx[(chunk + 1) * page :])
    repacker._idx_chunks_from_bytes(index, len(dat))
    main = write(exe, [replace(level, chunk=n - (n > chunk)) for n, level in known.items() if n != chunk])
    return {'TOMBA2.DAT': dat, 'TOMBA2.IDX': index, 'TOMBA2.IMG': img, 'MAIN.EXE': main}
