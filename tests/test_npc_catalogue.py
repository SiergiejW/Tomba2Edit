"""Native NPC recipes must carry complete resources and relocatable clips."""

from dataclasses import replace
from pathlib import Path
import struct
import unittest

from formats.animation.anmp_parser import parse_anmp
from formats.animation.sequences import read_clip
from game.simulation import actor_sim
from game.characters.npc_catalogue import (
    NpcRecipe,
    RecipeError,
    SequenceGraph,
    SequenceRecord,
    catalogue,
    normalize_model_groups,
    sequence_graph,
)
from formats.archive.format_detect import smst_groups
from psx.cpu import Memory


class SequenceGraphTests(unittest.TestCase):
    def fixture(self):
        memory = Memory()
        table, first, shared, terminal = 0x80010000, 0x80010100, 0x80010200, 0x80010300
        memory.load(table, struct.pack('<4I', first, shared, terminal, 0))
        # Preserve both a linked intro and a marked self-loop, as well as
        # payload words that the game can use for sounds and actor logic.
        memory.load(
            first,
            struct.pack('<4H', 0, 0x1234, 0x4567, 0x2003) + struct.pack('<4HI', 1, 8, 9, 0x4004, shared),
        )
        memory.load(shared, struct.pack('<4HI', 2, 10, 11, 0xC005, shared))
        memory.load(terminal, struct.pack('<4H', 3, 12, 13, 0x8000))
        return memory, table, {0, 1, 2, 3}

    def test_shared_native_links_relocate_and_preserve_semantics(self):
        memory, table, poses = self.fixture()
        graph = sequence_graph(memory, table, poses)
        self.assertEqual(graph.clip_count, 3)
        self.assertEqual(len(graph.records), 4)
        self.assertEqual(graph.durations, (12, 5, 1))
        destination = 0x80150000
        data = graph.relocate(destination)
        pointers = struct.unpack_from('<3I', data)
        self.assertEqual(len(data), graph.size)
        for index, (before, after) in enumerate(zip(graph.pointers, pointers)):
            original = read_clip(bytes(memory.ram), 0x80000000, before, poses, index)
            imported = read_clip(data, destination, after, poses, index)
            self.assertEqual(
                [(s.pose, s.payload2, s.payload4, s.flags) for s in original.steps],
                [(s.pose, s.payload2, s.payload4, s.flags) for s in imported.steps],
            )
            self.assertEqual(original.loop_start, imported.loop_start)
            self.assertEqual(original.duration, imported.duration)
        # Intro and the standalone shared clip must link to one copied node.
        self.assertEqual(struct.unpack_from('<I', data, 12 + 8 + 8)[0], pointers[1])
        self.assertEqual(struct.unpack_from('<I', data, pointers[1] - destination + 8)[0], pointers[1])

    def test_unavailable_idle_pose_is_not_a_recipe(self):
        memory, table, _poses = self.fixture()
        with self.assertRaisesRegex(RecipeError, 'idle animation'):
            sequence_graph(memory, table, {1, 2, 3})

    def test_missing_links_and_continuations_are_rejected(self):
        link = SequenceRecord(0x80010100, struct.pack('<4HI', 0, 0, 0, 0x4001, 0x80010200))
        with self.assertRaisesRegex(RecipeError, 'outside'):
            SequenceGraph((link.address,), (link,)).relocate(0x80150000)
        ordinary = SequenceRecord(0x80010100, struct.pack('<4H', 0, 0, 0, 1))
        with self.assertRaisesRegex(RecipeError, 'continuation'):
            SequenceGraph((ordinary.address,), (ordinary,)).relocate(0x80150000)

    def test_alignment_and_overlapping_nodes_are_rejected(self):
        memory, table, poses = self.fixture()
        graph = sequence_graph(memory, table, poses)
        with self.assertRaisesRegex(RecipeError, 'destination'):
            graph.relocate(0x80150001)
        with self.assertRaisesRegex(RecipeError, 'clip limit'):
            sequence_graph(memory, table, poses, max_clips=0)
        terminal = struct.pack('<4H', 0, 0, 0, 0x8001)
        with self.assertRaisesRegex(RecipeError, 'overlap'):
            SequenceGraph(
                (0x80010100,), (SequenceRecord(0x80010100, terminal), SequenceRecord(0x80010104, terminal))
            ).relocate(0x80150000)

    def test_recipe_identity_survives_native_address_changes(self):
        memory, table, poses = self.fixture()
        graph = sequence_graph(memory, table, poses)
        recipe = NpcRecipe(
            'Fixture',
            4,
            0,
            0,
            0,
            0x80120000,
            29,
            18,
            0x80140000,
            30,
            table,
            (80, 160, 128, 224),
            b'model',
            b'animation',
            b'bones',
            graph,
            (4096, 4096, 4096),
            0x800518FC,
        )
        copied_memory = Memory()
        new_table = 0x80150000
        copied_memory.load(new_table, graph.relocate(new_table))
        relocated_graph = sequence_graph(copied_memory, new_table, poses)
        copy = replace(recipe, chunk_index=6, area_index=2, anim_table=new_table, sequences=relocated_graph)
        self.assertEqual(recipe.key, copy.key)
        self.assertNotEqual(recipe.key, replace(copy, model_data=b'changed').key)


class ModelGroupTests(unittest.TestCase):
    def test_a_body_is_as_solid_as_its_actor_draws_it(self):
        from game.characters.npc_catalogue import bake_blend

        tri, quad = bytearray(36), bytearray(44)
        tri[3], quad[3] = 0x36, 0x3E  # both semi-transparent
        model = struct.pack('<HHI', 0, 1, 8) + struct.pack('<HH12x', 1, 1) + tri + quad
        codes = lambda blob: (blob[24 + 3], blob[24 + 36 + 3])
        self.assertEqual(codes(bake_blend(model, None)), (0x36, 0x3E))
        solid = bake_blend(model, False)
        self.assertEqual(codes(solid), (0x34, 0x3C))
        self.assertEqual(codes(bake_blend(solid, True)), (0x36, 0x3E))
        self.assertEqual([a for a, b in zip(model, solid) if a != b], [0x36, 0x3E])

    def test_alternate_body_groups_keep_exact_original_packets(self):
        # Empty model groups still have their native 16-byte headers. The
        # reserved words distinguish the source bytes without inventing
        # geometry or rewriting any UVs, CLUTs, vertices or packet flags.
        payloads = [struct.pack('<4I', 0, i + 1, 0, 0) for i in range(4)]
        source = struct.pack('<HH4I', 0, 4, 20, 36, 52, 68) + b''.join(payloads)
        result = normalize_model_groups(source, (0, 3, 2))
        groups = list(smst_groups(result))
        self.assertEqual(len(groups), 4)
        self.assertEqual([result[g[1] : g[1] + g[4]] for g in groups], [payloads[i] for i in (0, 3, 2, 1)])
        self.assertEqual(normalize_model_groups(source, (0, 1, 2)), source)
        with self.assertRaisesRegex(RecipeError, 'mapping'):
            normalize_model_groups(source, (0, 5))


ROOT = Path(__file__).resolve().parents[1]
EXE, OVERLAY, DAT, IDX = (
    ROOT / 'tomba2/MAIN.EXE',
    ROOT / 'tomba2/BIN/A00.BIN',
    ROOT / 'tomba2/CD/TOMBA2.DAT',
    ROOT / 'tomba2/CD/TOMBA2.IDX',
)


@unittest.skipUnless(all(p.is_file() for p in (EXE, OVERLAY, DAT, IDX)), 'Local US retail required')
class RetailCatalogueTests(unittest.TestCase):
    def test_interior_trail_models_and_main_sequences_are_complete(self):
        recipes = catalogue(EXE, OVERLAY, DAT, IDX, 4)
        names = {r.name: r for r in recipes}
        self.assertTrue({'Ark', 'Win', 'Zippo', 'Kainen', 'Fisherman'} <= names.keys())
        self.assertEqual((names['Ark'].scene, names['Ark'].parts, names['Ark'].trail_index), (2, 15, 26))
        self.assertEqual((names['Win'].scene, names['Win'].parts, names['Win'].trail_index), (3, 17, 28))
        self.assertEqual((names['Zippo'].layout, names['Zippo'].anim_table), (0x800A4BC8, 0x8001B860))
        self.assertEqual(names['Zippo'].scale, (0xC00, 0xC00, 0xC00))
        self.assertEqual(names['Fisherman'].sequences.clip_count, 16)
        # Slot 15 initially holds a 400-byte scratch placeholder, whereas
        # recipes must carry each character's fully loaded TRAIL model.
        self.assertGreater(len(names['Ark'].model_data), 400)
        self.assertGreater(len(names['Win'].model_data), 400)
        overlay = OVERLAY.read_bytes()
        with DAT.open('rb') as source:
            for recipe in recipes:
                self.assertEqual(len(recipe.bones_data), recipe.parts * 8)
                if recipe.layout >= actor_sim.OVERLAY_BASE:
                    at = recipe.layout - actor_sim.OVERLAY_BASE
                    self.assertEqual(recipe.bones_data, overlay[at : at + recipe.parts * 8])
                poses = {f.index for f in parse_anmp(recipe.animation_data).frames}
                destination = 0x80150000
                sequences = recipe.sequences.relocate(destination)
                for index in range(recipe.sequences.clip_count):
                    pointer = struct.unpack_from('<I', sequences, index * 4)[0]
                    clip = read_clip(sequences, destination, pointer, poses, index)
                    self.assertEqual(clip.duration, recipe.sequences.durations[index])
                if recipe.trail_index is not None:
                    trail = actor_sim.World._trail(str(IDX), recipe.chunk_index)
                    start, end = trail[recipe.trail_index : recipe.trail_index + 2]
                    source.seek(start)
                    self.assertEqual(recipe.model_data, source.read(end - start))

    @unittest.skipUnless((ROOT / 'tomba2/BIN/A02.BIN').is_file(), 'Local A02 required')
    def test_charles_initial_body_uses_its_native_alternate_hands(self):
        recipes = catalogue(EXE, ROOT / 'tomba2/BIN/A02.BIN', DAT, IDX, 6)
        charles = next(r for r in recipes if r.name == 'Charles')
        self.assertEqual(charles.handler, 0x8011C52C)
        self.assertEqual(charles.parts, 15)
        self.assertEqual((charles.model_groups[4], charles.model_groups[7]), (16, 17))
        source = list(smst_groups(charles.source_model_data))
        imported = list(smst_groups(charles.model_data))
        for index, source_group in enumerate(charles.model_groups):
            before, after = source[source_group], imported[index]
            self.assertEqual(
                charles.source_model_data[before[1] : before[1] + before[4]],
                charles.model_data[after[1] : after[1] + after[4]],
            )
        self.assertGreater(charles.sequences.clip_count, 1)


if __name__ == '__main__':
    unittest.main()
