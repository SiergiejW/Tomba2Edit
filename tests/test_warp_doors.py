import struct
import unittest
from pathlib import Path

import numpy as np

from game.builds import game_build
from game.characters import new_npc
from game.levels import new_levels
from game.objects import door_models, object_copy, placement, warp_doors

EXE = Path(__file__).resolve().parent.parent / "tomba2" / "MAIN.EXE"
LOADS = (32, 33, 34, 35, 36, 37, 38)


def reads(word):
    op, rs, rt = word >> 26, word >> 21 & 31, word >> 16 & 31
    if op in (2, 3, 15) or word == 0:
        return set()
    if op == 0:
        return {rt} if word & 63 < 4 else {rs, rt}
    return {rs, rt} if op in (4, 5) or op >= 40 else {rs}


def load_delays(code, base):
    """Addresses of loads whose value the very next instruction run reads."""
    words = struct.unpack(f"<{len(code) // 4}I", code)
    bad = []
    for n, word in enumerate(words):
        if word >> 26 not in LOADS:
            continue
        after = [n + 1]
        if n:
            last = words[n - 1]
            op = last >> 26
            if op in (1, 4, 5, 6, 7):
                jump = last & 0xFFFF
                after.append(n + (jump - 0x10000 if jump & 0x8000 else jump))
                if op == 4 and not last >> 16 & 0x3FF:
                    after.pop(0)
            elif op in (2, 3) or op == 0 and last & 63 in (8, 9):
                after = []
        register = word >> 16 & 31
        bad += [hex(base + 4 * n) for k in after if k < len(words) and register in reads(words[k])]
    return bad


@unittest.skipUnless(EXE.exists(), "needs the extracted game")
class EngineTest(unittest.TestCase):
    def setUp(self):
        game_build.use(str(EXE))

    def test_no_value_is_used_before_it_is_loaded(self):
        base = new_npc.BASE + new_npc.BLOCKS_AT
        for code in (warp_doors._door_code, warp_doors._tunnel_code):
            self.assertEqual(load_delays(code(base), base), [], code.__name__)

    def test_japan_keeps_what_tomba_is_elsewhere(self):
        exe = EXE.parent.parent / "work/version_support/jp-retail/MAIN.EXE"
        if not exe.exists():
            self.skipTest("needs the Japanese release")
        self.assertEqual(game_build.localize("lbu v0, tomba@174(s2)"), "lbu v0, 0x174(s2)")
        game_build.use(str(exe))
        self.assertEqual(game_build.localize("lbu v0, tomba@174(s2)"), "lbu v0, 0x154(s2)")
        self.assertEqual(game_build.tomba_field(0x137), 0x137)

    def test_a_pair_and_a_tunnel_go_in_read_back_and_go(self):
        exe, overlay = EXE.read_bytes(), (EXE.parent / "BIN/A00.BIN").read_bytes()
        table = new_levels.object_tables(exe, 0)[0][0] - placement.OVERLAY_BASE
        count = len(object_copy._rows(overlay, table))
        one = warp_doors.Door(12, 16, warp_doors.TINY, (140, 0), 90.0)
        two = warp_doors.Door(12, 15, 0, (140, 0), 0.0, True, 192)
        spots = [((4000, -900, 4000), ((4000, -900, 3900), 1)), ((8000, -900, 4000), ((8000, -900, 3900), 2))]
        new, exe, rows = warp_doors.add_pair(overlay, exe, [table, table], [one, two], spots)
        self.assertEqual([warp_doors.read(new, *row) for row in rows], [one, two])
        self.assertEqual([tuple(warp_doors.link(new, *row)[:2]) for row in rows], [rows[1], rows[0]])
        table = object_copy.moved_slots(exe)[0][0]
        tunnel = warp_doors.Tunnel(12, 58, 45.0)
        new, exe, handler, slot = warp_doors.add_tunnel(new, exe, table, (6000, -900, 4000), tunnel)
        self.assertEqual(warp_doors.tunnel(new, handler, slot), tunnel)
        self.assertEqual(len(object_copy._rows(new, table)), count + 3)
        out = bytearray(new)
        for row in (*rows, (handler, slot)):
            warp_doors.clear(out, *row)
        self.assertEqual(
            [warp_doors.read(out, *row) for row in rows] + [warp_doors.tunnel(out, handler, slot)], [None] * 3
        )

    def test_a_model_with_its_origin_in_the_middle_is_lifted(self):
        box = lambda low, high: np.array([(0, y, z) for y in (low, high) for z in (-160, 160)], float)
        self.assertEqual(
            [door_models.door(box(low, 200), (12, 1)).lift for low in (0, -3, -144, -158, -200, 8)],
            [0, 0, 144, 160, 200, 0],
        )

    def test_a_door_made_earlier_stays_where_it_is(self):
        overlay = (EXE.parent / "BIN/A00.BIN").read_bytes()
        out, ((handler, slot),) = warp_doors.reserve(overlay, 1)
        old = warp_doors.Door(12, 15, 0, (140, 0), 0.0)
        at = warp_doors._row_at(out, handler, slot)
        out[at : at + warp_doors.ROW.size] = warp_doors._pack(
            old, warp_doors.Link(handler, 1), ((0, 0, 0), 1)
        )
        block = handler - new_npc.BASE
        code = bytes(out[block : block + 64])
        out[block : block + 64] = bytes(64)
        out, _rows = warp_doors.reserve(bytes(out), 1)
        self.assertEqual(bytes(out[block : block + 64]), code)
        self.assertEqual(warp_doors.read(out, handler, slot), old)

    def test_a_seventh_door_takes_new_room(self):
        out, rows = warp_doors.reserve((EXE.parent / "BIN/A00.BIN").read_bytes(), warp_doors.ROWS)
        for handler, slot in rows:
            out[warp_doors._row_at(out, handler, slot) + 3] = warp_doors.USED
        _out, more = warp_doors.reserve(bytes(out), 1)
        self.assertNotIn(more[0][0], {handler for handler, _slot in rows})


if __name__ == "__main__":
    unittest.main()
