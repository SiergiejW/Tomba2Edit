"""Temporary US disc boot path for the level editor."""
import hashlib
import struct
from dataclasses import dataclass

from game import area_settings, skip_intro, test_state, town_clone, warps
from gui.i18n import tr as _tr


INTRO = -1
OUTRO = 21
PURIFIABLE = (1, 2, 4, 5, 6, 7, 8)


class _IntroSource:
    file = 'SOP.BIN'
    relative = 'BIN/SOP.BIN'


def versions_for(area):
    if area in PURIFIABLE:
        return (0, 1, 2)
    if area == 0:
        return (0, 2)
    return (0,) if INTRO <= area <= OUTRO else ()


def arrivals_for(main, area):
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


def outdoor_arrival(entries, area, point, plane=None):
    """Find an exterior entrance, preferring the object's collision lane.

    Donglin's entrance script redirects slot 0 to 1, ignoring slot 0's XYZ.
    """
    candidates = [r for r in entries if not r[4] & 0x800 and not (area == 6 and r[0] == 0)]
    if not candidates:
        raise ValueError(_tr('No outdoor entrance is available here.'))
    def rank(row):
        distance = sum((x-y)**2 for x, y in zip(point, row[1:4]))
        return (bool(plane and (row[4] & 0x7f) != plane), distance)
    return min(candidates, key=rank)[0]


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

    def patch(self, files, source):
        main = files['MAIN.EXE']
        area_settings.music_offset(main, 0, False)
        if self.version not in versions_for(self.area):
            raise ValueError(_tr('This level does not support that version.'))
        arrivals = arrivals_for(main, self.area)
        if self.arrival not in range(max(1, len(arrivals))):
            raise ValueError(_tr('Select an arrival point in the destination area.'))
        arrival = self.arrival
        if self.interior is not None and not 0 <= self.interior <= 15:
            raise ValueError(_tr('Choose a valid interior.'))
        if self.position is not None or self.interior is not None:
            if not arrivals or (self.position is not None and (len(self.position) != 3 or any(not -32768 <= value <= 32767 for value in self.position))):
                raise ValueError(_tr('Choose a valid starting position.'))
            if self.interior is None and self.area == 6 and arrival == 0 and not arrivals[arrival][4] & 0x800:
                arrival = outdoor_arrival(arrivals, self.area, self.position, self.plane)
            address = struct.unpack_from('<I', main, warps.POINTERS - 0x8000F800 + self.area * 4)[0]
            offset = address - 0x8000F800 + arrival * warps.RECORD
            main = bytearray(main)
            if self.position is not None:
                struct.pack_into('<hhh', main, offset, *self.position)
            if self.interior is not None:
                flags=arrivals[arrival][4] if self.interior_flags is None else self.interior_flags
                if not 0 <= flags <= 0xffff:
                    raise ValueError(_tr('Choose valid interior arrival flags.'))
                struct.pack_into('<H',main,offset+6,(flags&0x7ff)|0x800|(self.interior<<12))
            if self.plane is not None:
                if not 1 <= self.plane <= 127 or self.interior is not None or arrivals[arrival][4] & 0x800:
                    raise ValueError(_tr('Choose a valid outdoor collision plane.'))
                main[offset+6] = (main[offset+6] & 0x80) | self.plane
            files['MAIN.EXE'] = bytes(main)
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
                f'ori t1,zero,{1 << self.area if self.version == 1 else 0}', 'sh t1,-426(t0)',
                f'addiu t1,zero,{int(self.version == 2)}', 'sb t1,-1933(t0)']
        room=(self.interior if self.interior is not None else
              arrivals[arrival][4]>>12 if arrivals and arrivals[arrival][4]&0x800 else None)
        if room is not None:
            # The area controller chooses its initial scene before the player
            # entry routine reads the arrival record. Set both identities now.
            rows+=['addiu t1,zero,1','sb t1,-2026(t0)',f'addiu t1,zero,{room}',
                   'sb t1,-2025(t0)','sb zero,-2024(t0)']
        if self.clone:
            if self.area not in town_clone.TEMPLATES or main[0x35BF0:0x35BF4] != town_clone._code(
                    0x800453F0, [f'jal {town_clone.DISPATCH}']):
                raise ValueError(_tr('Select a linked level clone.'))
            rows.extend(['lui t0,0x8004', 'addiu t1,zero,1', 'sw t1,0x50b4(t0)'])
        rows.extend(['sh zero,78(v1)', 'sh zero,82(v1)', 'j 0x801088b8', 'sh zero,80(v1)'])
        code = town_clone._code(0x80108840, rows)
        offset = 0x80108840 - skip_intro.GAME.base
        game[offset:offset+len(code)] = code
        files['DEMO.BIN'] = bytes(demo)
        files['GAME.BIN'] = bytes(game)
