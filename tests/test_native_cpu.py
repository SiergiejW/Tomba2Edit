"""The C core must leave exactly the state psx/cpu.py leaves."""

import random
import struct
import unittest

from psx import native
from psx.cpu import CPU, PASS, EmuError

CODE, DATA = 0x80010000, 0x80020000
BASES = {26: DATA, 27: 0x1F800100, 28: 0x1F801814, 29: 0x807FFFFC, 30: 0x1F8003FE}
LOADS = (32, 33, 34, 35, 36, 37, 38, 50)
STORES = (40, 41, 42, 43, 46, 58)
ALU = (0, 2, 3, 4, 6, 7, 16, 17, 18, 19, 24, 25, 26, 27, 32, 33, 34, 35, 36, 37, 38, 39, 42, 43, 12)
COMMANDS = (0x01, 0x30, 0x06, 0x12, 0x3D, 0x3E, 0x28, 0x0C, 0x2D, 0x2E, 0x1B, 0x10, 0x2A, 0x11)
EDGES = (0, 1, 2, 0x7FFF, 0x8000, 0xFFFF, 0x7FFFFFFF, 0x80000000, 0xFFFFFFFF)


def value(rng):
    return rng.choice((rng.choice(EDGES), rng.getrandbits(32), rng.getrandbits(12)))


def instruction(rng, left):
    """One random instruction; `left` is how many follow, to bound branches."""
    free = lambda: rng.randrange(0, 26)
    rs, rt, rd = rng.randrange(32), free(), free()
    kind = rng.choice("aaiimmggcb")
    if kind == "a":
        return rs << 21 | rng.randrange(32) << 16 | rd << 11 | rng.randrange(32) << 6 | rng.choice(ALU)
    if kind == "i":
        return rng.randrange(8, 16) << 26 | rs << 21 | rt << 16 | rng.getrandbits(16)
    if kind == "m":
        op = rng.choice(LOADS + STORES)
        base = rng.choice(list(BASES))
        reg = rng.randrange(32) if op in STORES or op == 50 else rt
        return op << 26 | base << 21 | reg << 16 | rng.randrange(-32, 32) & 0xFFFF
    if kind == "g":
        sub = rng.choice((0, 2, 4, 6))
        reg = rt if sub in (0, 2) else rng.randrange(32)
        return 18 << 26 | sub << 21 | reg << 16 | rng.randrange(32) << 11
    if kind == "c":
        bits = rng.getrandbits(1) << 19 | rng.getrandbits(1) << 10 | rng.getrandbits(6) << 13
        return 18 << 26 | 1 << 25 | bits | rng.choice(COMMANDS)
    if left < 3:
        return 0
    op = rng.choice((1, 4, 5, 6, 7))
    if op == 1:
        rt = rng.choice((0, 1, 16, 17))
    elif rng.random() < 0.3:
        rt = rs
    return op << 26 | rs << 21 | rt << 16 | rng.randrange(1, left - 1)


def machine(seed, capture, hooked):
    rng = random.Random(seed)
    cpu = CPU()
    count = 60
    words = [instruction(rng, count - n) for n in range(count)] + [0x03E00008, 0]
    cpu.mem.load(CODE, struct.pack(f"<{len(words)}I", *words))
    cpu.mem.load(DATA - 0x100, rng.randbytes(0x200))
    cpu.mem.load(0x1F800000, rng.randbytes(0x400))
    cpu.r[1:26] = [value(rng) for _ in range(25)]
    for n, base in BASES.items():
        cpu.r[n] = base
    for n in range(32):
        cpu.gte.write_data(n, value(rng))
        cpu.gte.write_ctrl(n, value(rng))
    if capture:
        cpu.gte.capture = {}
    cpu.mem.watch = 0x1F800120
    seen = []
    if hooked:

        def hook(c, at, skip):
            seen.append((at, list(c.r)))
            c.r[3] = (c.r[3] + 1) & 0xFFFFFFFF
            return 7 if skip else PASS

        for k in range(4, count, 9):
            cpu.hooks[CODE + 4 * k] = lambda c, at=k, skip=k % 2: hook(c, at, skip and at > 30)
    return cpu, seen


def outcome(cpu, seen, run):
    cpu.r[31] = 0xFFFFFFF0
    try:
        run(cpu)
        error = None
    except EmuError as e:
        error = str(e)
    return {
        "error": error,
        "r": cpu.r,
        "hi": cpu.hi,
        "lo": cpu.lo,
        "d": cpu.gte.d,
        "c": cpu.gte.c,
        "capture": cpu.gte.capture,
        "steps": cpu.steps,
        "ram": bytes(cpu.mem.ram),
        "scratch": bytes(cpu.mem.scratch),
        "unmapped": cpu.mem.unmapped,
        "watched": cpu.mem.watch_hit,
        "hooks": seen,
    }


@unittest.skipIf(native.library() is None, "psx/native is not built")
class NativeCpuTest(unittest.TestCase):
    def test_random_programs(self):
        library = native.library()
        for seed in range(600):
            capture, hooked = seed % 3 == 1, seed % 3 == 2
            budget = 40 if seed % 20 == 0 else 1000
            python = outcome(*machine(seed, capture, hooked), lambda c: c._run_python(CODE, budget))
            fast = outcome(*machine(seed, capture, hooked), lambda c: c._run_native(library, CODE, budget))
            for key, wanted in python.items():
                self.assertEqual(fast[key], wanted, f"seed {seed}: {key}")


if __name__ == "__main__":
    unittest.main()
