"""Temporary US disc boot path for the level editor."""
import hashlib
import struct
from dataclasses import dataclass

from game import area_settings, skip_intro, test_state, town_clone, warps
from gui.i18n import tr as _tr


@dataclass(frozen=True)
class LevelRun:
    area: int
    arrival: int
    version: int
    clone: bool
    position: tuple = None
    state: object = None

    def patch(self, files, source):
        main = files['MAIN.EXE']
        area_settings.music_offset(main, self.area, False)
        if not 0 <= self.area < warps.AREAS or self.version not in range(3):
            raise ValueError(_tr('Select a main area for Test run.'))
        arrivals = area_settings.arrivals(main, self.area)
        if self.arrival not in range(max(1, len(arrivals))):
            raise ValueError(_tr('Select an arrival point in the destination area.'))
        if self.position is not None:
            if not arrivals or any(not -32768 <= value <= 32767 for value in self.position):
                raise ValueError(_tr('Choose a valid starting position.'))
            address = struct.unpack_from('<I', main, warps.POINTERS - 0x8000F800 + self.area * 4)[0]
            offset = address - 0x8000F800 + self.arrival * warps.RECORD
            main = bytearray(main)
            struct.pack_into('<hhh', main, offset, *self.position)
            files['MAIN.EXE'] = bytes(main)
        if self.state is not None:
            files['MAIN.EXE'] = test_state.patch(files['MAIN.EXE'], self.state)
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
        rows = [] if self.state is None or self.state.is_fresh() else [f'jal 0x{test_state.HELPER:X}', 'nop']
        rows += ['lui t0,0x800c', f'ori t1,zero,{self.area | self.arrival << 8}',
                'sh t1,-1936(t0)', 'addiu t1,zero,4', 'sb t1,-1892(t0)',
                f'ori t1,zero,{1 << self.area if self.version == 1 else 0}', 'sh t1,-426(t0)',
                f'addiu t1,zero,{int(self.version == 2)}', 'sb t1,-1933(t0)']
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
