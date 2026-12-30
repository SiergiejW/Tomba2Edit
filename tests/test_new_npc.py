import struct
import tempfile
import unittest
from pathlib import Path

from game.builds import game_build
from game.characters import new_npc as N
from game.events import event_script as e
from game.simulation import actor_sim
from psx import mips

ROOT = Path(__file__).resolve().parents[1]
EXE, OVERLAY, DAT, IDX = (
    ROOT / 'tomba2/MAIN.EXE',
    ROOT / 'tomba2/BIN/A00.BIN',
    ROOT / 'tomba2/CD/TOMBA2.DAT',
    ROOT / 'tomba2/CD/TOMBA2.IDX',
)
KAINEN = 0x8011D578


class NewNpcHandlerTests(unittest.TestCase):
    def test_lifecycle_dispatch_respects_ps1_load_delay(self):
        address, actor = 0x801541A0, 0x800F0000
        model = N.ModelChoice('Fixture', 0x80121978, 29, 18, 0x8014C02C, 30, 0x8014E4EC)
        code = N.handler_code(address, model, address + N.CODE_SIZE)
        instructions = {
            address + offset: mips.Instruction(address + offset, struct.unpack_from('<I', code, offset)[0])
            for offset in range(0, len(code), 4)
        }
        branches = [i for i in instructions.values() if i.name in ('beq', 'bne')]
        destinations = dict(zip((i.target for i in branches[:3]), ('initialize', 'run', 'return')))

        def dispatch(phase, incoming_v0):
            # Run the real generated prefix with the R3000's one-instruction
            # load delay. The editor CPU applies loads immediately, which
            # previously hid the branch reading the caller's callback address.
            registers = [0] * 32
            registers[2], registers[4] = incoming_v0, actor
            pc, next_pc, pending_load = address, address + 4, None
            for _ in range(32):
                if pc in destinations:
                    return destinations[pc]
                ins = instructions[pc]
                pc, next_pc = next_pc, next_pc + 4
                previous_load, pending_load = pending_load, None
                if ins.name == 'lbu':
                    self.assertEqual(registers[ins.rs] + ins.imm, actor + 4)
                    pending_load = ins.rt, phase
                elif ins.name == 'addu':
                    registers[ins.rd] = registers[ins.rs] + registers[ins.rt]
                elif ins.name == 'addiu':
                    registers[ins.rt] = registers[ins.rs] + ins.imm
                elif ins.name in ('beq', 'bne'):
                    equal = registers[ins.rs] == registers[ins.rt]
                    if equal == (ins.name == 'beq'):
                        next_pc = ins.target
                elif ins.name == 'jal':
                    self.assertEqual(ins.target, 0x8007A624)
                    return 'destroy'
                else:
                    self.assertIn(ins.name, ('sw', 'sll'))
                if previous_load is not None:
                    register, value = previous_load
                    registers[register] = value
                registers[0] = 0
            self.fail('Generated handler did not dispatch its lifecycle state')

        for phase, expected in (
            (0, 'initialize'),
            (1, 'run'),
            (3, 'destroy'),
            (2, 'return'),
            (255, 'return'),
        ):
            for incoming_v0 in (address, 0, 1, 3):
                with self.subTest(phase=phase, incoming_v0=incoming_v0):
                    self.assertEqual(dispatch(phase, incoming_v0), expected)


@unittest.skipUnless(EXE.exists() and OVERLAY.exists() and DAT.exists(), 'Local US retail required')
class NewNpcTests(unittest.TestCase):
    def world(self, overlay_path):
        w = actor_sim.World(str(EXE), str(overlay_path), str(DAT), str(IDX), 4, 4)
        w.static_edit = True
        w.start_workers()
        return w

    def test_add_spawn_talk_and_edit(self):
        game_build.use(str(EXE))
        exe, data = EXE.read_bytes(), OVERLAY.read_bytes()
        w = self.world(OVERLAY)
        spawner = actor_sim.find_scene_spawner(data)
        table = w._scene_tables(spawner)[0]
        w.enter_scene(spawner, 4, 0)
        w.run(12, workers=False)
        choices = N.model_choices(exe, data, {a.handler for a in w.actors if a.parts})
        kainen = next(c for c in choices if c.handler == KAINEN)
        self.assertEqual((kainen.file_id, kainen.parts, kainen.anim_file), (24, 13, 25))
        new, handler, variant = N.add_npc(data, table - N.BASE, 0, kainen, (14000, -2400, 6200))
        self.assertEqual(len(N.read_list(new, struct.unpack_from('<I', new, table - N.BASE)[0])), 18)
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / 'A00.BIN'
            path.write_bytes(new)
            w2 = self.world(path)
            w2.enter_scene(spawner, 4, 0)
            w2.run(30, workers=False)
            actor = next(a for a in w2.actors if a.handler == handler)
            read, ad = w2.mem.read, actor.address
            self.assertEqual((len(actor.parts), read(ad + 4, 1), read(ad + 3, 1)), (13, 1, variant))
            w2.mem.write(ad + 0x2B, 1, 3)
            w2.run(3, workers=False)
            self.assertEqual(read(ad + 5, 1), 1)  # talk started the script
            binding = e.discover(exe, new, handler)[0]
            commands = e.read_graph(e.reader(exe, new), binding.script)
            self.assertEqual([c.opcode for c in commands], [31, 0, 30])
            commands[1].set_operands([1, 17, 0])
            staged = e.stage(exe, new, binding, commands)
            again = e.discover(exe, staged, handler)[0]
            self.assertEqual(e.read_graph(e.reader(exe, staged), again.script)[1].operands[1], 17)


if __name__ == '__main__':
    unittest.main()
