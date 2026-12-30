import struct
import unittest
from pathlib import Path
from psx.mips import Image, assemble, AssemblyError

ROOT = Path(__file__).resolve().parents[1]


class AssembleTests(unittest.TestCase):
    def test_forms(self):
        self.assertEqual(assemble('addiu a1, a1, -31104', 0), 0x24A586 << 8 | 0x80)
        self.assertEqual(assemble('nop', 0), 0)
        self.assertEqual(assemble('lw v0, 116(a0)', 0), 0x8C820074)
        self.assertEqual(assemble('jr ra', 0), 0x03E00008)
        self.assertEqual(assemble('beq v1, zero, 0x8011AC10', 0x8011ABF8), 0x10600005)
        self.assertEqual(assemble('j 0x8011AC54', 0x8011AC08), 0x08046B15)
        with self.assertRaises(AssemblyError):
            assemble('addiu a1, a1, 99999', 0)
        with self.assertRaises(AssemblyError):
            assemble('frobnicate a0', 0)

    @unittest.skipUnless((ROOT / 'tomba2/MAIN.EXE').exists(), 'Local US retail required')
    def test_script_callbacks_round_trip(self):
        data = (ROOT / 'tomba2/MAIN.EXE').read_bytes()
        base = struct.unpack_from('<I', data, 24)[0]
        image = Image(data[0x800:], base)
        for address in range(0x80041098, 0x80044C00, 4):
            ins = image.at(address)
            if ins.name is not None:
                self.assertEqual(assemble(ins.text(), address), ins.word, ins.text())


if __name__ == '__main__':
    unittest.main()
