"""The disc gets the drawing-buffer patch when objects were added to a level, and only then."""

import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from game.builds import game_build
from game.levels import primitive_buffer
from gui.main_window import disc

GAME = Path(__file__).resolve().parents[1] / "tomba2"
Window = next(c for c in vars(disc).values() if hasattr(c, "_make_room_for_objects"))


class Reader:
    root_lba = root_size = 0

    def __init__(self, _track):
        pass

    def find_files(self, _lba, _size, names):
        return {name: (100, 1000) for name in names}


@unittest.skipUnless((GAME / "MAIN.EXE").exists(), "needs the extracted game")
class AddedObjects(unittest.TestCase):
    def setUp(self):
        game_build.use(str(GAME / "MAIN.EXE"))
        track = tempfile.NamedTemporaryFile(delete=False)
        track.write(b"disc")
        track.close()
        self.addCleanup(Path(track.name).unlink)
        self.track = track.name
        self.window = SimpleNamespace(mainexe_viewer=SimpleNamespace(exe_path=str(GAME / "MAIN.EXE")))

    def room(self, files):
        with patch("disc.iso9660.ISO9660Reader", Reader):
            Window._make_room_for_objects(self.window, files, self.track)
        return files

    def test_a_longer_level_program_gets_the_patch(self):
        files = self.room({"A0D.BIN": bytes(2000)})
        self.assertTrue(primitive_buffer.is_applied(files["MAIN.EXE"]))

    def test_nothing_else_does(self):
        for files in ({"A0D.BIN": bytes(1000)}, {"GAME.BIN": bytes(2000)}, {}):
            self.assertNotIn("MAIN.EXE", self.room(dict(files)))

    def test_a_changed_program_is_left_alone(self):
        changed = bytearray((GAME / "MAIN.EXE").read_bytes())
        at = 0x800 + primitive_buffer.LOOP - 0x80010000
        changed[at : at + 4] = b"\xff" * 4
        files = self.room({"A0D.BIN": bytes(2000), "MAIN.EXE": bytes(changed)})
        self.assertEqual(files["MAIN.EXE"], bytes(changed))


if __name__ == "__main__":
    unittest.main()
