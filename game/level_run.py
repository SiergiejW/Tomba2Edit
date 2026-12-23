"""Temporary disc boot path for the level editor."""
import hashlib
import struct
from dataclasses import dataclass

from game import area_settings, game_build, new_levels, skip_intro, test_state, town_clone, warps
from game.run_layouts import LAYOUTS
from gui.i18n import tr as _tr


INTRO = -1
OUTRO = 21
PURIFIABLE = (1, 2, 4, 5, 6, 7, 8)
# Overlay IDs, not DAT chunks. A01 and A05-A08 have their own stopped-time
# drawers (depth_cue.BLACK) and actor paths. A00/A02/A04 only respond to
# global effects when forced. A09 is the transition scene, not a variant.
NATIVE_STOPPED = (1, 5, 6, 7, 8)
# Verified forced boots with player input on a disposable US retail disc.
# The scene stays in colour. Only shared effects such as music apply.
EXPERIMENTAL_STOPPED = {0: 0, 2: 3, 4: 1}  # overlay -> tested entrance
# Time stops late: a real stopped-time save (DuckStation, A01) has every
# purifiable area's bit set, so each area loads its purified chunk.
STOPPED_PURIFIED = sum(1 << a for a in PURIFIABLE)  # 0x1F6


def purified_mask(area, version):
    """src_PurifiedAreas for a test boot of this version."""
    return 1 << area if version == 1 else STOPPED_PURIFIED if version == 2 else 0


class _IntroSource:
    file = 'SOP.BIN'
    relative = 'BIN/SOP.BIN'


def versions_for(area, build='us-retail'):
    """Boot patch capabilities, including forced states for low-level tests."""
    if build != 'us-retail' and build not in LAYOUTS:
        return ()
    if build.endswith('-demo'):
        return (0,) if area in (INTRO, 0) else ()
    if area in PURIFIABLE:
        return (0, 1, 2)
    if area == 0:
        return (0, 2)
    return (0,) if INTRO <= area <= OUTRO else ()


def _regional_table(main, layout, area):
    base = struct.unpack_from('<I', main, 24)[0] - 2048
    at = layout.pointers - base
    # Distances back from the directory in units of one spawn record.
    demo = game_build.layout_name(main).endswith('-demo')
    distances = (8,) if demo else (153,141,108,99,98,89,80,59,55,30,29,27,25,23,21,18,16,15,14,13,12,6)
    expected = tuple(layout.pointers - n * warps.RECORD for n in distances)
    if at < 2048 or at + 4*len(expected) > len(main) or struct.unpack_from(
            f'<{len(expected)}I', main, at) != expected:
        raise ValueError(_tr("The area's arrival table has an unfamiliar layout."))
    end = layout.pointers if demo else expected[area+1]
    return expected[area]-base, end-base


def arrivals_for(main, area):
    name = game_build.layout_name(main)
    if name in LAYOUTS:
        if area in (INTRO, 3, OUTRO) or not versions_for(area, name):
            return []
        start, end = _regional_table(main, LAYOUTS[name], area)
        rows = []
        for i, offset in enumerate(range(start, end, warps.RECORD)):
            x, y, z, flags = struct.unpack_from('<hhhH', main, offset)
            if name.endswith('-demo'):
                # Both demos use bit 15 for indoors, bits 12..14 for room,
                # a full byte for collision, and bits 8..11 for side/heading/section.
                flags = ((flags & 127) | ((flags & 0xf00) >> 1)
                         | (0x800 | (flags & 0x7000) if flags & 0x8000 else 0))
            rows.append((i, x, y, z, flags, _tr('Entrance')))
        return rows
    if area in range(warps.AREAS):
        return area_settings.arrivals(main, area)
    if not 9 <= area < OUTRO:
        return []
    # The same pointer table continues with the special rooms, arenas and towers.
    # They do not have section names in the resident area directory.
    base = 0x8000F800
    start, end = struct.unpack_from('<II', main, warps.POINTERS - base + 4*area)
    if not 0x800A53B8 <= start < end <= 0x800A5478 or (end-start) % 8:
        raise ValueError(_tr('Unrecognized special area arrival table.'))
    return [(i, *struct.unpack_from('<hhhH', main, address-base), _tr('Entrance'))
            for i, address in enumerate(range(start, end, warps.RECORD))]


# These arrival numbers start a scripted walk, ride, or redirect even when
# their XYZ is replaced. Keep them available for ordinary entrance tests.
SCRIPTED = {4: (0, 7, 8), 5: (0, 3, 4), 6: (0, 2), 8: (3, 17)}


def outdoor_arrival(entries, area, point, plane=None):
    """Choose a free-control entry, preferring the object's collision lane."""
    candidates = [r for r in entries if not r[4] & 0x800 and r[0] not in SCRIPTED.get(area, ())]
    if not candidates:
        raise ValueError(_tr('No outdoor entrance is available here.'))
    def rank(row):
        distance = sum((x-y)**2 for x, y in zip(point, row[1:4]))
        return (bool(plane and (row[4] & 0x7f) != plane), distance)
    return min(candidates, key=rank)[0]


def room_arrival(entries, area, room, point):
    try:
        return view_arrival(entries, room, point=point)
    except ValueError:
        return outdoor_arrival(entries, area, point)


def view_arrival(entries, view, preferred=0, point=None):
    """An editor room's scene is native interior ID + 1."""
    if not isinstance(view, int):
        return preferred if 0 <= preferred < len(entries) else 0
    candidates = [r for r in entries if r[4] & 0x800 and (r[4] >> 12) == view - 1]
    if not candidates:
        raise ValueError(_tr('This interior has no verified arrival point in the game table.'))
    if point is None:
        return next((r[0] for r in candidates if r[0] == preferred), candidates[0][0])
    return min(candidates,key=lambda r:sum((a-b)**2 for a,b in zip(point,r[1:4])))[0]


# Offset of the skipped intro routine inside SOP and the character block
# in MAIN. The regional GAME hashes above guard all dispatch sites.
_ROOM_LAYOUT = {
    'us-retail': (0x4b4, 0x800e7e80, 0x8007b04c),
    'jp-retail': (0x4a8, 0x800e9d68, 0x8007b878),
    'us-demo': (0x4dc, 0x800ef050, 0x8007def8),
    'jp-demo': (0x528, 0x800e1f48, 0x80076894),
    'it-retail': (0x4c4, 0x800e8c90, 0x8007bad4),
    'es-retail': (0x4d8, 0x800e89a0, 0x8007b8a8),
    'de-retail': (0x4cc, 0x800e8770, 0x8007b5c0),
    'fr-retail': (0x4cc, 0x800e8a60, 0x8007b8bc),
}


def _room_boot(files, source, name, game, setup, point, flags, area, room):
    """Request the native room handoff after transient state is cleared.

    Run setup from the skipped prologue in SOP. Its old 120 bytes in GAME
    then hold two one-shot callbacks. The second runs after the room's
    actor controller, which can move the player back to the doorway.
    """
    layout = LAYOUTS.get(name)
    base = layout.overlay if layout else skip_intro.GAME.base
    offset = layout.story if layout else 0x2618
    start = base + offset
    current = layout.current if layout else 0x800bf870
    intro, player, update = _ROOM_LAYOUT[name]
    sop = bytearray(files.get('SOP.BIN') or source(_IntroSource()))
    # Keep clear of the optional inventory routine and data at intro..+0x380.
    at = intro + 0x400
    signature = bytes.fromhex('1000bf8f000000000800e003')
    if name.endswith('-demo'):
        signature = bytes.fromhex('0000000001000224')
    if sop[at:at+len(signature)] != signature or at+len(setup) > len(sop):
        raise ValueError(_tr('Unrecognized intro overlay for this disc.'))
    jump = struct.unpack_from('<I', game, offset+104)[0]
    # US skip-intro already replaced this jal, so use its verified original.
    controller = test_state.HELPER if not layout else 0x80000000 | ((jump & 0x3ffffff) << 2)
    target = controller + 0x400
    sop[at:at+len(setup)] = setup
    files['SOP.BIN'] = bytes(sop)
    # The town and side-scrolling controllers have separate camera calls.
    camera = {'us-demo': 0x418, 'jp-demo': 0x424}.get(name)
    if camera is None:
        camera = (0x1098 if area in (2, 7) else 0x9e4)
        if name not in ('us-retail', 'jp-retail'):
            camera += 0x84
    def destination(index):
        call, delay = struct.unpack_from('<II', game, index)
        if call >> 26 != 3 or delay:
            raise ValueError(_tr('Unrecognized room controller.'))
        return 0x80000000 | ((call & 0x3ffffff) << 2)

    def hi(addr):
        return (addr + 32768) >> 16

    def lo(addr):
        return ((addr + 32768) & 65535) - 32768

    flag = start + 116
    transition = current - 88
    # Load the flag page in the original call's empty delay slot. Both
    # helpers tail-call the game and leave the caller's return address intact.
    page = f'lui t0,{hi(flag)}'
    rows = [f'j {target}', 'nop',
            f'lbu t1,{lo(flag)}(t0)', f'lui t2,{hi(transition)}',
            f'beq t1,zero,{start+28}', f'sb zero,{lo(flag)}(t0)',
            f'sb t1,{lo(transition)}(t2)', f'j {destination(camera)}', 'nop']
    game[camera:camera+8] = town_clone._code(base+camera, [f'jal {start+8}', page])
    hook = start + len(rows)*4
    calls = [i+8 for i in range(0, len(game)-16, 4)
             if struct.unpack_from('<I', game, i)[0] == 0x0c000000 | ((update & 0xffffff) >> 2)]
    if not calls or len({destination(i) for i in calls}) != 1:
        raise ValueError(_tr('Unrecognized room controller.'))
    hud = destination(calls[0])
    for i in calls:
        game[i:i+8] = town_clone._code(base+i, [f'jal {hook}', page])
    # Let the scripted walk through the door finish. Consume the counter
    # once, and only restore XYZ if the requested room is still active.
    rows += [f'lbu t1,{lo(flag+1)}(t0)', f'lui t2,{hi(transition)}',
             f'beq t1,zero,{hook+72}', 'addiu t1,t1,-1',
             f'bne t1,zero,{hook+72}', f'sb t1,{lo(flag+1)}(t0)',
             f'lhu t3,{lo(transition-2)}(t2)', f'addiu t1,zero,{1 + (room << 8)}',
             f'bne t1,t3,{hook+72}', f'lui t2,{hi(player)}']
    for axis, value in enumerate(point):
        rows += [f'lui t1,{value & 65535}', f'sw t1,{lo(player+44+4*axis)}(t2)']
    rows += [f'addiu t1,zero,{flags & 127}', f'sb t1,{lo(player+42)}(t2)', f'j {hud}', 'nop']
    code = town_clone._code(start, rows)
    if len(code) != flag-start:
        raise ValueError(_tr('Unrecognized room controller.'))
    game[offset:offset+len(code)] = code
    # The demo Windmill remains in the outdoor update loop even inside.
    # Never leave a pending reposition for the next door the player uses.
    delay = 18 if area in (2, 7) else 32
    if name.endswith('-demo') and room == 2:
        delay = 0
    elif (area, room) in ((4, 1), (5, 2)):
        delay = 64
    game[offset+116:offset+120] = bytes((1, delay, 0, 0))


@dataclass(frozen=True)
class LevelRun:
    area: int
    arrival: int
    version: int
    clone: bool
    position: tuple = None
    state: test_state.State = None
    plane: int = None
    interior: int = None
    interior_flags: int = None
    chunk: int = None                   # a level the project adds

    def patch(self, files, source):
        main = files['MAIN.EXE']
        name = game_build.layout_name(main)
        layout = LAYOUTS.get(name)
        if not layout:
            area_settings.music_offset(main, 0, False)
        if not name or self.version not in versions_for(self.area, name):
            raise ValueError(_tr('This level does not support that version.'))
        arrivals = arrivals_for(main, self.area)
        if self.arrival not in range(max(1, len(arrivals))):
            raise ValueError(_tr('Select an arrival point in the destination area.'))
        arrival = self.arrival
        if self.interior is not None and not 0 <= self.interior <= (7 if name.endswith('-demo') else 15):
            raise ValueError(_tr('Choose a valid interior.'))
        if self.interior is None and self.position is None and arrivals and arrivals[arrival][4] & 0x800:
            # An indoor arrival chosen from the exterior list needs the same
            # room handoff as a test launched while viewing that interior.
            from dataclasses import replace
            row = arrivals[arrival]
            return replace(self, position=row[1:4], interior=row[4] >> 12,
                           interior_flags=row[4] & 0x7ff).patch(files, source)
        if self.position is not None or self.interior is not None:
            if not arrivals or (self.position is not None and (len(self.position) != 3 or any(not -32768 <= value <= 32767 for value in self.position))):
                raise ValueError(_tr('Choose a valid starting position.'))
            if self.interior is not None and self.position is not None:
                arrival = room_arrival(arrivals, self.area, self.interior+1, self.position)
            elif self.position is not None and arrival in SCRIPTED.get(self.area, ()):
                arrival = outdoor_arrival(arrivals, self.area, self.position, self.plane)
            if layout:
                start, _ = _regional_table(main, layout, self.area)
            else:
                start = struct.unpack_from('<I', main, warps.POINTERS - 0x8000F800 + self.area * 4)[0] - 0x8000F800
            offset = start + arrival * warps.RECORD
            main = bytearray(main)
            if self.position is not None:
                struct.pack_into('<hhh', main, offset, *self.position)
            if self.interior is not None:
                flags=arrivals[arrival][4] if self.interior_flags is None else self.interior_flags
                if not 0 <= flags <= 0xffff:
                    raise ValueError(_tr('Choose valid interior arrival flags.'))
                if name.endswith('-demo'):
                    flags = (flags & 127) | ((flags & 0x780) << 1) | 0x8000
                else:
                    flags = (flags & 0x7ff) | 0x800
                struct.pack_into('<H', main, offset+6, flags | (self.interior << 12))
            if self.plane is not None:
                if not 1 <= self.plane <= 127 or self.interior is not None or arrivals[arrival][4] & 0x800:
                    raise ValueError(_tr('Choose a valid outdoor collision plane.'))
                main[offset+6] = (main[offset+6] & 0x80) | self.plane
            files['MAIN.EXE'] = bytes(main)
        if self.chunk is not None:
            if self.chunk not in new_levels.levels(main):
                raise ValueError(_tr('This level is not in the project any more.'))
            files['MAIN.EXE'] = main = new_levels.for_test(bytes(main), self.chunk, arrival)
        if layout:
            self._regional(files, source, name, layout, arrival, arrivals)
            return
        if self.area != INTRO and self.state is not None and not self.state.is_fresh():
            sop = files.get('SOP.BIN') or source(_IntroSource())
            files['SOP.BIN'] = test_state.patch(sop, self.state, main)
        for patch in skip_intro.LOGOS + skip_intro.STORY:
            data = files.get(patch.file) or source(patch)
            files[patch.file] = patch.apply(data)
        demo = bytearray(files['DEMO.BIN'])
        game = bytearray(files['GAME.BIN'])
        if (hashlib.sha256(skip_intro.DEMO.apply(demo, False)).hexdigest() !=
                '4886af583d2da08209f3eebd54a1e22166812a2cec2eeded0789f4127c6da405'
                or hashlib.sha256(skip_intro.GAME.apply(game, False)).hexdigest() !=
                'de8e50da368f717087e9918b6c42efdeea05ecc9cf9adc5fe54fcc28a71bae41'):
            raise ValueError(_tr('Test run requires the US retail title and game loaders.'))
        branch = town_clone._code(0x8010641C, ['j 0x80106518', 'lw a1,312(s0)'])
        demo[skip_intro.DEMO.offset:skip_intro.DEMO.offset+8] = branch
        if self.area == INTRO:
            files['DEMO.BIN'] = bytes(demo)
            files['GAME.BIN'] = skip_intro.GAME.apply(game, False)
            return
        rows = [] if self.state is None or self.state.is_fresh() else [f'jal 0x{test_state.HELPER:X}', 'nop']
        rows += ['lui t0,0x800c', f'ori t1,zero,{self.area | arrival << 8}',
                'sh t1,-1936(t0)', 'addiu t1,zero,4', 'sb t1,-1892(t0)',
                f'ori t1,zero,{purified_mask(self.area, self.version)}', 'sh t1,-426(t0)',
                f'addiu t1,zero,{int(self.version == 2)}', 'sb t1,-1933(t0)']
        if self.version == 2:
            rows += ['addiu t1,zero,255', 'sb t1,-1548(t0)']  # Cappers removed (0x800BF9F4)
        room=(self.interior if self.interior is not None else
              arrivals[arrival][4]>>12 if arrivals and arrivals[arrival][4]&0x800 else None)
        if room is not None:
            # The area controller chooses its initial scene before the player
            # entry routine reads the arrival record. Set both identities now.
            rows+=['addiu t1,zero,1','sb t1,-2026(t0)',f'addiu t1,zero,{room}',
                   'sb t1,-2025(t0)','sb zero,-2024(t0)']
        if self.clone:
            if self.area not in town_clone.TEMPLATES or not new_levels.installed(main) and main[
                    0x35BF0:0x35BF4] != town_clone._code(0x800453F0, [f'jal {town_clone.DISPATCH}']):
                raise ValueError(_tr('Select a linked level clone.'))
            rows.extend(['lui t0,0x8004', 'addiu t1,zero,1', 'sw t1,0x50b4(t0)'])
        rows.extend(['sh zero,78(v1)', 'sh zero,82(v1)', 'j 0x801088b8', 'sh zero,80(v1)'])
        code = town_clone._code(0x80108840, rows)
        offset = 0x80108840 - skip_intro.GAME.base
        if self.interior is not None and self.position is not None:
            _room_boot(files, source, name, game, code, self.position,
                       arrivals[arrival][4] if self.interior_flags is None else self.interior_flags,
                       self.area, self.interior)
        else:
            game[offset:offset+len(code)] = code
        files['DEMO.BIN'] = bytes(demo)
        files['GAME.BIN'] = bytes(game)

    def _regional(self, files, source, name, layout, arrival, arrivals):
        if self.clone or (self.state is not None and not self.state.is_fresh()):
            raise ValueError(_tr('Custom Tomba state and level clones require US retail.'))
        title = bytearray(files.get('DEMO.BIN') or source(skip_intro.DEMO))
        game = bytearray(files.get('GAME.BIN') or source(skip_intro.GAME))
        if (hashlib.sha256(title).hexdigest() != layout.title_hash or
                hashlib.sha256(game).hexdigest() != layout.game_hash):
            raise ValueError(_tr('The title or game loader does not match this disc version.'))
        base = layout.overlay
        if name == 'jp-retail':
            rows = [f'j {base+0x2e8}', 'lw a1,312(s0)']
        elif name.endswith('-demo'):
            target = 0x278 if name == 'us-demo' else 0x1cc
            rows = [f'j {base+target}', 'addiu v1,zero,5']
        else:
            # PAL state 8 opens another menu. Go directly to new game (5).
            rows = ['lw v1,312(s0)', 'addiu v0,zero,5', 'sh v0,72(v1)',
                    'sb zero,104(v1)', 'lui v0,0x1f80', f'j {base+0x7d8}', 'sb zero,308(v0)']
        code = town_clone._code(base+layout.title, rows)
        title[layout.title:layout.title+len(code)] = code
        files['DEMO.BIN'] = bytes(title)
        if self.area == INTRO:
            return
        # Address all fields relative to this build's current-area byte.
        current = layout.current
        rows = [f'lui t0,{(current+0x8000)>>16}', f'addiu t0,t0,{((current+32768)&65535)-32768}',
                f'ori t1,zero,{self.area | arrival << 8}', 'sh t1,0(t0)',
                'addiu t1,zero,4', 'sb t1,44(t0)']
        if not name.endswith('-demo'):
            rows += [f'ori t1,zero,{purified_mask(self.area, self.version)}', 'sh t1,1510(t0)',
                     f'addiu t1,zero,{int(self.version == 2)}', 'sb t1,3(t0)']
            if self.version == 2:
                rows += ['addiu t1,zero,255', 'sb t1,388(t0)']  # Cappers removed
        room = self.interior
        if room is None and arrivals and arrivals[arrival][4] & 0x800:
            room = arrivals[arrival][4] >> 12
        if room is not None:
            rows += ['addiu t1,zero,1','sb t1,-90(t0)',f'addiu t1,zero,{room}',
                     'sb t1,-89(t0)','sb zero,-88(t0)']
        start = base + layout.story
        rows += ['sh zero,78(v1)', 'sh zero,82(v1)', f'j {start+120}', 'sh zero,80(v1)']
        code = town_clone._code(start, rows)
        if self.interior is not None and self.position is not None:
            _room_boot(files, source, name, game, code, self.position,
                       arrivals[arrival][4] if self.interior_flags is None else self.interior_flags,
                       self.area, self.interior)
        else:
            game[layout.story:layout.story+len(code)] = code
        files['GAME.BIN'] = bytes(game)
