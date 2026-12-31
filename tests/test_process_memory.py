"""Another process's memory is found, read and changed, as Live Reload does it with the emulator."""

import subprocess
import sys
import unittest

from gui.level.playtest import process_memory

SIZE = 40 << 20
CHILD = f"""
import ctypes, sys
data = ctypes.create_string_buffer({SIZE})
ctypes.memmove(ctypes.addressof(data) + 5000, b"TOMBA disc image", 16)
print("ready", flush=True)
sys.stdin.readline()
print(data[5000:5016].decode(), flush=True)
"""


@unittest.skipUnless(process_memory.SUPPORTED, "not on this system")
class ProcessMemory(unittest.TestCase):
    def change(self, command):
        child = subprocess.Popen(command, stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)
        try:
            self.assertEqual(child.stdout.readline().strip(), "ready")
            for memory in process_memory.memories(child):
                for start, _size in memory.regions(SIZE):
                    at = memory.read(start, 0x4000).find(b"TOMBA disc image")
                    if at >= 0:
                        memory.write(start + at, b"PIGS!")
                        self.assertEqual(memory.read(start + at, 10), b"PIGS! disc")
            out, _ = child.communicate("\n", timeout=20)
            self.assertEqual(out.strip(), "PIGS! disc image")
        finally:
            child.kill()
            child.wait()
            child.stdout.close()

    def test_a_program_it_started(self):
        self.change([sys.executable, "-c", CHILD])

    @unittest.skipUnless(sys.platform.startswith("linux"), "AppImages are for Linux")
    def test_a_program_started_by_another(self):
        self.change(["sh", "-c", '"$0" -c "$1"; true', sys.executable, CHILD])


if __name__ == "__main__":
    unittest.main()
