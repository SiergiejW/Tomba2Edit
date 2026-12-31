"""Run with python -m scripts.validate_editor_views from the repository root."""

from dataclasses import replace
import json
from pathlib import Path
import struct
from types import SimpleNamespace
import unittest
from unittest.mock import Mock

import numpy as np
from PyQt6.QtCore import QEvent, QPointF, Qt
from PyQt6.QtGui import QKeyEvent, QMatrix4x4
from PyQt6.QtWidgets import QApplication, QWidget

from formats.animation import clip_edit, sequences
from formats.animation.anmp_parser import frame_size, parse_anmp
from gui.level.browser.level_browser import Thumbnails, level_choices
from gui.level.level_viewer import LevelViewer
from gui.level.drawing.map_symbols import obstruction_fraction
from gui.level.drawing.view_tags import TagOverlay
from gui.widgets.collision_overlay import Lines, Overlay


class AnimationTests(unittest.TestCase):
    def test_padding_and_wide_root(self):
        for tag in (1, 0x81, 0x41, 0xC1):
            size = frame_size(tag)[0]
            blob = struct.pack('<I', tag << 24 | 4) + bytes(range(1, size + 1)) + b'end'
            f = parse_anmp(blob).frames[0]
            self.assertEqual(clip_edit.encode(blob, {0: f}), blob)
            new = replace(f, limbs=[(4095, 200, 4094)])
            result = clip_edit.encode(blob, {0: new})
            self.assertEqual(parse_anmp(result).frames[0], new)
            self.assertEqual(result[-3:], b'end')
            if tag == 0xC1:
                self.assertEqual(result[4:13], blob[4:13])
            if tag == 1:
                self.assertEqual(result[8] & 15, blob[8] & 15)

    def test_no_alias_writes(self):
        blob = struct.pack('<II', 0x81000008, 0x81000008) + bytes(9)
        with self.assertRaises(ValueError):
            clip_edit.encode(blob, {0: parse_anmp(blob).frames[0]})

    def test_repeated_pose_and_json_limits(self):
        f = parse_anmp(struct.pack('<I', 0x81000004) + bytes(9)).frames[0]
        clip = clip_edit.raw_clip([f, f])
        doc = json.loads(json.dumps(clip_edit.motion(clip, {0: f})))
        doc['keys'][1]['limbs'][0][0] = 100
        source, frames = clip_edit.read_motion(doc)
        with self.assertRaises(ValueError):
            clip_edit.fit(clip, {0: f}, source, frames, [0])
        doc['keys'][1]['root'][0] = 2048
        with self.assertRaises(ValueError):
            clip_edit.read_motion(doc)

    @unittest.skipUnless(Path('tomba2/MAIN.EXE').is_file(), 'Local US disc required')
    def test_tabby_on_idle(self):
        data = Path('tomba2/CD/TOMBA2.DAT').read_bytes()
        blob = data[0x91CC:0x21260]
        exe = Path('tomba2/MAIN.EXE').read_bytes()
        anmp = parse_anmp(blob)
        bank = sequences.tomba_bank([('MAIN.EXE', exe)], anmp, 4)
        idle = bank.clips[2]
        frames = {f.index: f for f in anmp.frames}
        source = {f.index: f for f in parse_anmp(data[0x4AF654:0x4B0824]).frames}
        overlay = Path('tomba2/BIN/A0F.BIN').read_bytes()
        banks = sequences.candidate_banks(overlay, 0x80108F9C, set(source))
        tabby = next(b for b in banks if b.address == 0x80129EC8)
        shared = clip_edit.shared(bank, idle, {s.pose for s in idle.steps})
        self.assertEqual(set().union(*shared.values()), {14})
        changes = clip_edit.fit(idle, frames, tabby.clips[2], source, range(17), locked={14})
        self.assertEqual(set(changes), {15, 16, 17, 18})
        result = clip_edit.encode(blob, changes)
        self.assertEqual(len(result), len(blob))
        for f in parse_anmp(result).frames:
            self.assertEqual(f.limbs[15:], frames[f.index].limbs[15:])
            self.assertEqual(f, changes.get(f.index, frames[f.index]))

        # Execute both the native US pose decoder and its sequence advance
        # through two loops, without relying on the Python preview decoder.
        from psx.cpu import CPU

        cpu = CPU()
        mem = cpu.mem
        mem.load(struct.unpack_from('<I', exe, 0x18)[0], exe[0x800:])
        actor, table = 0x80170000, 0x80180000
        mem.load(table, result)
        mem.write(actor + 0x3C, 4, table)
        mem.write(actor + 0x38, 4, idle.steps[0].address)
        mem.write(actor + 0xE, 2, idle.steps[0].ticks)
        mem.write(actor + 9, 1, 17)
        for i in range(17):
            mem.write(actor + 0xC0 + 4 * i, 4, actor + 0x800 + i * 0x80)
        cpu.call(0x80076904, (actor,), sp=0x801FF000)
        for tick in range(idle.duration * 2):
            key = idle.steps[idle.sample(tick % idle.duration)[0]].pose
            f = changes.get(key, frames[key])
            self.assertEqual(struct.unpack('<3h', mem.bytes(actor + 0x88, 6)), tuple(f.translation()))
            for i, limb in enumerate(f.limbs):
                self.assertEqual(struct.unpack('<3H', mem.bytes(actor + 0x808 + i * 0x80, 6)), limb)
            cpu.call(0x80076D68, (actor,), sp=0x801FF000)


class LayoutTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_unique_level_variants(self):
        names = {3: 'Intro', 8: 'Ranch', 10: 'Forest', 30: 'Restored ranch'}
        choices = level_choices(names, 'us-retail')
        self.assertEqual(list(choices), [(3, 0), (8, 0), (8, 2), (30, 1), (10, 0), (10, 2)])
        retail = level_choices({i: str(i) for i in range(3, 26)}, 'us-retail')
        self.assertEqual([i for i, v in retail if v == 2], [4, 5, 6, 8, 9, 10, 11, 12])
        self.assertIn('(', retail[4, 2])
        regional = level_choices({i: str(i) for i in range(3, 26)}, 'jp-retail')
        self.assertEqual([i for i, v in regional if v == 2], [4, 5, 6, 8, 9, 10, 11, 12])
        self.assertEqual(list(level_choices({4: 'Town'}, 'us-demo')), [(4, 0)])

    @unittest.skipUnless(Path('tomba2/MAIN.EXE').is_file(), 'Local US disc required')
    def test_experimental_playtest_uses_gallery_choice(self):
        import sys
        from types import SimpleNamespace
        from unittest.mock import patch
        from PyQt6.QtWidgets import QDialog, QWidget, QComboBox
        from gui.level.playtest import playtest

        panel = QWidget()
        panel.exe_path = 'tomba2/MAIN.EXE'
        panel._theme_settings = SimpleNamespace(
            value=lambda key, default, kind: sys.executable if key == 'playtest/duckstation' else default,
            setValue=lambda *args: None,
        )
        panel.view_box = QComboBox(panel)
        panel.viewer = SimpleNamespace(selected=None)
        panel._instance = lambda _: None
        panel.level_version, panel.linked_clone, panel.new_levels = 2, None, {}
        panel.levels = level_choices({4: 'Town', 6: 'Coal', 8: 'Ranch'}, 'us-retail')
        for area, expected in [(0, 0), (2, 3), (4, 1)]:
            panel.chunk = 4 + area
            panel.scene = SimpleNamespace(build_name='us-retail', area_index=area, planes=[])
            with patch.object(QDialog, 'exec', return_value=1):
                _, run = playtest.options(panel)
            self.assertEqual((run.area, run.version, run.arrival), (area, 2, expected))
        panel.close()

    def test_keypad_only_and_local_zoom(self):
        v = LevelViewer()
        v.resize(1200, 800)
        v.views.frame((1, 2, 3), 5)
        v.keyPressEvent(QKeyEvent(QEvent.Type.KeyPress, Qt.Key.Key_4, Qt.KeyboardModifier.NoModifier))
        self.assertEqual(v.views.mode, 5)
        for key in range(10):
            v.keyPressEvent(QKeyEvent(QEvent.Type.KeyPress, 48 + key, Qt.KeyboardModifier.KeypadModifier))
            self.assertEqual(v.views.mode, key)
        v.views.box.setCurrentIndex(0)
        for key, direction in ((7, (0, -1, 0)), (8, (0, 0, -1)), (9, (-1, 0, 0))):
            pt = v.views.rect(key).center()
            _, ray = v._ray(pt.x(), pt.y())
            self.assertEqual(v.views.active, key)
            np.testing.assert_allclose(ray, direction, atol=1e-5)
        pt = QPointF(170, 170)
        origin, _ = v._ray(pt.x(), pt.y())
        spans = v.views.spans.copy()
        v.views.zoom(pt, 2)
        after, _ = v._ray(pt.x(), pt.y())
        np.testing.assert_allclose(origin[[0, 2]], after[[0, 2]], atol=1e-5)
        self.assertNotEqual(spans[7], v.views.spans[7])
        for key in (8, 9):
            self.assertEqual(spans[key], v.views.spans[key])
        v.close()

    def test_keypad_during_drag_changes_only_the_dragged_view(self):
        v = LevelViewer()
        self.addCleanup(v.close)
        v.resize(1200, 800)
        views, camera = v.views, v.camera_controls
        ticks = lambda: (
            v.texture_mode_action.isChecked(),
            v.colours_action.isChecked(),
            v.wireframe_action.isChecked(),
        )
        press = lambda n: v.keyPressEvent(
            QKeyEvent(QEvent.Type.KeyPress, 48 + n, Qt.KeyboardModifier.KeypadModifier)
        )

        def look(key):
            views.drawing = key
            try:
                return views.look, views.wire
            finally:
                views.drawing = None

        # One perspective view: a quad's or a flat view's number brings only its look.
        for key, wanted in (
            (3, (False, False, True)),
            (4, (True, True, False)),
            (7, (False, False, True)),
            (0, (True, True, False)),
        ):
            camera.camera_mode = True
            press(key)
            self.assertEqual((views.mode, views.quad, ticks()), (5, False, wanted))
        press(2)
        self.assertEqual((views.mode, ticks()), (2, (False, True, False)))
        camera.camera_mode = False

        # A quad: the dragged pane alone, looking around or panning.
        press(4)
        before = ticks()
        views.focus(900, 100)
        camera.camera_mode = True
        views.focus(100, 100)  # the pointer strays over another pane
        self.assertEqual(views.active, 5)
        press(3)
        camera.camera_mode = False
        self.assertEqual((views.mode, ticks()), (4, before))
        self.assertEqual(look(5), ((False, False, True), True))
        self.assertIsNone(views.weather)
        for key in (7, 8, 9):
            self.assertEqual(look(key), ((True, True, False), False))
        views.focus(100, 100)
        views.pan = QPointF(100, 100)
        press(1)
        views.pan = None
        self.assertEqual(look(7), ((True, False, True), False))
        self.assertEqual(look(5), ((False, False, True), True))

        # Pressed without a drag, the same number puts the whole layout back.
        press(4)
        self.assertEqual((views.mode, views.looks), (4, {}))
        views.looks[7] = 3
        v.wireframe_action.setChecked(True)  # a tick goes for every pane
        self.assertEqual(views.looks, {})

    @unittest.skipUnless(Path('tomba2/CD/TOMBA2.IMG').is_file(), 'Local US disc required')
    def test_stills_and_generated_tiles(self):
        shots = Thumbnails('tomba2/CD/TOMBA2.IDX', 'tomba2/CD/TOMBA2.DAT')
        for chunk in (3, 4, 8, 9, 10, 13, 30, 32):
            tile = shots.shot(chunk, False)
            self.assertFalse(tile.isNull())
            self.assertEqual(tile.width(), tile.height())
            if chunk in (9, 10):
                stopped = shots.shot(chunk, True)
                self.assertTrue(stopped.isGrayscale())
                self.assertNotEqual(tile.convertToFormat(stopped.format()), stopped)


class LevelOverlayTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_depth_samples_at_screen_edge(self):
        depth = np.ones((4, 4), dtype=np.float32)
        depth[-1, 0] = 0.25
        # Two columns land on pixel 0 and one falls outside the view.
        self.assertEqual(obstruction_fraction(depth, -1, 0, 2, 4, 0.5, 4, 4), 0.0)
        self.assertEqual(obstruction_fraction(depth, -1, -1, 2, 4, 0.5, 4, 4), 1 / 3)
        self.assertEqual(obstruction_fraction(depth, -5, 0, 2, 4, 0.5, 4, 4), 0.0)

    def test_arrows_crossing_view_survive_culling(self):
        overlay = Overlay()
        lines = Lines()
        lines.arrows = [(-2, -2, 0), (2, -2, 0), (0, 2, 0)]
        overlay.set(lines, 1)
        matrix = QMatrix4x4()
        self.assertTrue(overlay._arrows_visible(matrix))
        matrix.translate(4.0, 0.0, 0.0)
        self.assertFalse(overlay._arrows_visible(matrix))

    def test_collider_labels_across_strips_and_view_changes(self):
        parent = QWidget()
        parent.resize(300, 300)
        overlay = TagOverlay(parent)
        colors = (1.0, 0.0, 0.0)
        tags = [((0, 10, 0), '1', colors), ((0, -10, 0), '2', colors), ((0, 200, 0), 'wall', colors)]
        matrix = np.eye(4)
        matrix[3, 1] = -0.1
        matrix[3, 2] = -1.0  # the camera is one unit away
        overlay.sync(tags, 1000, matrix, 300, 300)
        self.assertEqual([s[2] for s in overlay.shown], ['wall', 'P1'])
        overlay.hide()
        overlay.sync(tags, 1000, matrix, 300, 300)
        self.assertFalse(overlay.isHidden())
        overlay.sync(tags[1:2], 1000, matrix, 300, 300)
        self.assertEqual([s[2] for s in overlay.shown], ['P2'])

    def test_only_visible_warps_request_depth_and_remain_pickable(self):
        v = LevelViewer()
        self.addCleanup(v.close)
        v.resize(800, 600)
        v.scene = SimpleNamespace(markers=lambda hidden: (np.zeros(0), np.zeros(0)))
        warp = SimpleNamespace(x=2000, y=0, z=0, index=0, warp_labels=('Door',))
        v.model_data = {'groups': [warp]}
        v._model_view_projection = QMatrix4x4
        v._read_warp_depth = Mock(return_value=np.ones((4, 4), np.float32))
        v._symbol_depth = None
        v.rebuild_markers()
        v._sync_warp_labels()
        v._read_warp_depth.assert_not_called()
        warp.x = 0
        v.rebuild_markers()
        v._sync_warp_labels()
        v._read_warp_depth.assert_called_once()
        self.assertEqual(v._pick_warp_label(400, 290), 0)
        v.views.box.setCurrentIndex(6)
        v._sync_warp_labels()
        self.assertIsNone(v._pick_warp_label(400, 290))


if __name__ == '__main__':
    unittest.main()
