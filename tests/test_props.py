import struct
import unittest
from unittest import mock

from game.characters import new_npc
from game.objects import props


class Props(unittest.TestCase):
    def setUp(self):
        self.overlay = bytes(new_npc.REGION_END)
        patcher = mock.patch.object(props.object_copy, "copy_placement", self._copy)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.records = []

    def _copy(self, overlay, exe, table, position, **kw):
        self.records.append((table, position, kw))
        return overlay, exe

    def test_rows_fill_one_block_then_open_another(self):
        overlay, seen = self.overlay, []
        for n in range(props.ROWS + 1):
            overlay, _exe, handler, slot = props.add(
                overlay, b"", 0, (n, 0, 0), props.Prop(18, 4, 1.5, (30, -50, 270))
            )
            seen.append((handler, slot))
        self.assertEqual([slot for _h, slot in seen], list(range(props.ROWS)) + [0])
        self.assertEqual(len({h for h, _s in seen}), 2)
        self.assertEqual(self.records[-1][2]["handler"], seen[-1][0])
        got = props.read(overlay, *seen[0])
        self.assertEqual((got.file, got.group, got.scale), (18, 4, 1.5))
        self.assertEqual(got.turns, (30.0, -50.0, -90.0))
        self.assertTrue(props.is_prop(overlay, seen[0][0]))
        self.assertFalse(new_npc.is_generated(overlay, seen[0][0]))

    def test_write_changes_one_row(self):
        overlay, _e, handler, first = props.add(
            self.overlay, b"", 0, (0, 0, 0), props.Prop(1, 2, 1.0, (0, 0, 0))
        )
        overlay, _e, handler, second = props.add(overlay, b"", 0, (0, 0, 0), props.Prop(1, 3, 1.0, (0, 0, 0)))
        overlay = props.write(overlay, handler, second, props.Prop(5, 6, 0.5, (0, 90, 0)))
        self.assertEqual(props.read(overlay, handler, first), props.Prop(1, 2, 1.0, (0.0, 0.0, 0.0)))
        self.assertEqual(props.read(overlay, handler, second), props.Prop(5, 6, 0.5, (0.0, 90.0, 0.0)))
        self.assertIsNone(props.read(overlay, handler, 7))
        with self.assertRaises(ValueError):
            props.write(overlay, handler, second, props.Prop(1, 1, 0, (0, 0, 0)))

    def test_no_load_delay_hazard(self):
        code = struct.unpack("<53I", props._stub(0x801541A0)[:212])
        for now, after in zip(code, code[1:]):
            if now >> 26 in (0x20, 0x21, 0x23, 0x24, 0x25):
                target = now >> 16 & 31
                reads = {after >> 21 & 31} | (
                    {after >> 16 & 31} if after >> 26 in (0, 4, 5, 0x28, 0x29, 0x2B) else set()
                )
                self.assertFalse(target and target in reads and after, f"{now:08x} {after:08x}")


if __name__ == "__main__":
    unittest.main()
