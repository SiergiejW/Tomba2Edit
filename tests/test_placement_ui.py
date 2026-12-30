"""Offscreen placement interactions; no OpenGL rendering is required."""

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import unittest
from types import SimpleNamespace
from unittest.mock import Mock

import numpy as np
from PyQt6.QtCore import QMimeData, QPointF, Qt
from PyQt6.QtGui import QDropEvent
from PyQt6.QtWidgets import QApplication, QSplitter

from game.objects import machines
from gui.level.level_panel import LevelEditorPanel
from gui.level.placing.placement_palette import MIME, OUTSIDE
from test_scene_pickups import pickup, scene

FOES = (
    "armadillo",
    "spiker",
    "banshee",
    "lava_blob",
    "koma_town",
    "koma_mine",
    "koma_ranch",
    "koma_pig",
    "sea_pig",
    "ice_pig",
    "toradako",
    "crab",
    "red_bird",
    "blue_bird",
    "flame",
    "anemone",
    "fire_anemone",
)


class PlacementUiTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.panel = LevelEditorPanel()
        self.panel.scene = scene()
        self.panel.viewer.scene = self.panel.scene
        self.panel._refresh_edited_scene = Mock()
        self.choices = [
            SimpleNamespace(
                reward=4, label="100 AP crystal", category="crystal", item_type="", available=True, reason=""
            ),
            SimpleNamespace(
                reward=5, label="200 AP crystal", category="crystal", item_type="", available=True, reason=""
            ),
            SimpleNamespace(
                reward=30,
                label="Story item",
                category="item",
                item_type="Story / automatic",
                available=True,
                reason="",
            ),
            SimpleNamespace(
                reward=31,
                label="Unavailable local item",
                category="item",
                item_type="Equipment",
                available=False,
                reason="Missing local sequence",
            ),
        ]
        self.panel._catalog = Mock(return_value=self.choices)

    def tearDown(self):
        self.panel._phase_timer.stop()
        self.panel._sprite_timer.stop()
        self.panel.viewer.camera_controls.end_look()
        self.panel.close()
        self.panel.deleteLater()

    def add_chest(self):
        instance = self.panel.scene.add_pickup(pickup())
        self.panel.viewer.selected = instance.index
        return instance

    def fill_options(self, instance):
        self.panel._filling = True
        self.panel._fill_pickup_options(instance)
        self.panel._filling = False

    def test_a_view_sets_the_render_switches_and_they_change_it(self):
        view = self.panel.viewer
        switches = (
            view.texture_mode_action,
            view.colours_action,
            view.wireframe_action,
            view.collider_ids_action,
        )
        for mode, on, lines in (
            (1, (True, False, True, False), False),
            (2, (False, True, False, False), False),
            (3, (False, False, True, False), True),
            (7, (False, False, True, False), True),
            (5, (True, True, False, True), False),
        ):
            view.views.box.setCurrentIndex(mode)
            self.assertEqual(tuple(a.isChecked() for a in switches), on, mode)
            self.assertTrue(view.views.actions[mode].isChecked())
            self.assertEqual(view.views.wire, lines, mode)
        view.wireframe_action.trigger()
        self.assertFalse(view.views.wire)

    def test_a_tick_leaves_the_menu_open(self):
        from PyQt6.QtTest import QTest
        from PyQt6.QtWidgets import QMenu
        from gui.widgets.open_menu import stay_open

        menu = QMenu()
        inner = menu.addMenu("More")
        ticks, plain = [inner.addAction(n) for n in "ab"], inner.addAction("c")
        for tick in ticks:
            tick.setCheckable(True)
        stay_open(menu)
        inner.popup(inner.pos())
        for tick in ticks:
            QTest.mouseClick(inner, Qt.MouseButton.LeftButton, pos=inner.actionGeometry(tick).center())
            self.assertTrue(tick.isChecked())
            self.assertTrue(inner.isVisible())
        QTest.mouseClick(inner, Qt.MouseButton.LeftButton, pos=inner.actionGeometry(plain).center())
        self.assertFalse(inner.isVisible())  # anything but a tick closes it as ever

    def test_reopening_the_files_has_no_level_for_a_moment(self):
        scene, chunk, loading = self.panel.scene, self.panel.chunk, getattr(self.panel, "_loading", False)
        self.addCleanup(lambda: vars(self.panel).update(scene=scene, chunk=chunk, _loading=loading))
        vars(self.panel).update(scene=object(), chunk=None, _loading=False)
        self.panel._undo_changed()  # it once read the memory use of level None

    def test_a_name_far_behind_what_is_drawn_fades(self):
        import numpy as np
        from gui.level.drawing.view_tags import TagOverlay

        near, far = 0.01, 100.0  # an ordinary perspective, looking down -z
        mvp = np.array(
            [
                [1, 0, 0, 0],
                [0, 1, 0, 0],
                [0, 0, (far + near) / (near - far), 2 * far * near / (near - far)],
                [0, 0, -1, 0],
            ]
        )
        z = mvp @ (0, 0, -5, 1)
        front = np.full((8, 8), (z[2] / z[3] + 1) / 2)
        overlay = TagOverlay(self.panel.viewer)
        for at, shown in ((-3, 1.0), (-4, 1.0), (-5, 0.8), (-5.26, 0.4), (-7, None)):
            tags = [((0, 0, at), ("{0} 0.1", "door", True), (1, 1, 1))]
            overlay.sync(tags, 1.0, mvp, 200, 200, lambda: front, 0.2)
            self.assertEqual(
                [round(tag[4], 1) for tag in overlay.shown], [] if shown is None else [shown], at
            )
        for at, shown in ((-4, 1.0), (-6, 0.5), (-8, None)):  # nothing in front: only the distance counts
            overlay.sync([((0, 0, at), "1", (1, 1, 1))], 1.0, mvp, 200, 200)
            self.assertEqual([tag[4] for tag in overlay.shown], [] if shown is None else [shown], at)

    def test_palette_shares_only_viewport_column_and_has_all_presets(self):
        palette = self.panel.palette
        columns = self.panel.viewer.parentWidget()
        self.assertEqual(columns.orientation(), Qt.Orientation.Horizontal)
        viewport_column = columns.parentWidget()
        self.assertIsInstance(viewport_column, QSplitter)
        self.assertEqual(viewport_column.orientation(), Qt.Orientation.Vertical)
        self.assertIs(palette.parentWidget().parentWidget().parentWidget(), viewport_column)
        self.assertEqual(
            [palette.item(i).data(Qt.ItemDataRole.UserRole) for i in range(palette.count())],
            [
                "chest",
                "crystal",
                "item",
                "apple",
                "weapon",
                "npc",
                *FOES,
                "sign",
                "warp_door",
                "laugh_door",
                "cry_door",
                "tiny_door",
                "tunnel",
                "fruit",
                "prop",
                "warp",
                *(key for key in machines.KEYS if key != "fruit" and key not in FOES),
                "save",
            ],
        )
        self.assertTrue(all(not palette.item(i).icon().isNull() for i in range(palette.count())))
        self.assertEqual(palette.horizontalScrollBarPolicy(), Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        self.assertEqual(palette.verticalScrollBarPolicy(), Qt.ScrollBarPolicy.ScrollBarAsNeeded)

    def test_the_levels_own_koma_pig_is_first_and_has_no_plus(self):
        palette = self.panel.palette
        for area, own in (
            (0, "koma_town"),
            (1, "koma_mine"),
            (4, "koma_ranch"),
            (6, "koma_pig"),
            (8, "sea_pig"),
        ):
            palette.set_area(area, True, set(machines.KOMA_PIGS) - {own})
            pigs = [
                (i.data(Qt.ItemDataRole.UserRole), i.data(OUTSIDE))
                for i in map(palette.item, range(palette.count()))
                if i.data(Qt.ItemDataRole.UserRole) in machines.KOMA_PIGS
            ]
            self.assertEqual(pigs[0], (own, False))
            self.assertTrue(all(plus for _key, plus in pigs[1:]))

    def test_chest_options_change_native_kind_and_contents_preserving_flags(self):
        instance = self.add_chest()
        instance.pickup.reward = 0x80
        instance.pickup.config = 0x3004
        self.fill_options(instance)
        self.panel.pickup_kind.setCurrentIndex(self.panel.pickup_kind.findData(2))
        self.panel.pickup_reward.setCurrentIndex(self.panel.pickup_reward.findData(5))
        self.assertEqual(instance.pickup.reward, 0x82)
        self.assertEqual(instance.pickup.config, 0x3005)
        self.assertTrue(self.panel._placement_dirty)
        self.panel._refresh_edited_scene.assert_called_with(instance.index)

    def test_item_category_is_readonly_and_missing_art_is_disabled(self):
        instance = self.panel.scene.add_pickup(pickup(type=0, alloc=5, reward=30, persist=0))
        self.panel.viewer.selected = instance.index
        self.fill_options(instance)
        self.assertFalse(self.panel.pickup_category.isEnabled())
        self.assertEqual(self.panel.pickup_category.currentText(), "Story / automatic")
        self.assertFalse(self.panel.pickup_kind.isEnabled())
        missing = self.panel.pickup_reward.findData(31)
        self.assertGreaterEqual(missing, 0)
        self.assertFalse(self.panel.pickup_reward.model().item(missing).isEnabled())

    def test_rotation_enabled_only_for_authored_chest_mode(self):
        instance = self.add_chest()
        self.panel._show_details(instance.index)
        self.assertFalse(self.panel.boxes["Angle"].isEnabled())
        instance.pickup.behaviour = 4
        self.panel._show_details(instance.index)
        self.assertTrue(self.panel.boxes["Angle"].isEnabled())

    def test_height_box_changes_y_without_reprojecting_xz(self):
        instance = self.add_chest()
        # Some native records retain a small authored offset from the
        # projected collision line. Editing Y must preserve that offset.
        instance.x += 11
        instance.to_record()
        original_xz = instance.pickup.x, instance.pickup.z
        self.panel._show_details(instance.index)
        self.panel.viewer.refresh_instance = Mock()
        self.panel.scene.move_pickup = Mock(wraps=self.panel.scene.move_pickup)
        self.panel.boxes["Y"].setValue(instance.pickup.y - 128)
        self.assertEqual((instance.pickup.x, instance.pickup.z), original_xz)
        self.assertEqual(instance.pickup.y, -628)
        self.assertEqual(self.panel.scene.move_pickup.call_args.kwargs["axis"], "vertical")

    def test_rotation_box_leaves_position_unchanged(self):
        instance = self.add_chest()
        instance.pickup.behaviour = 4
        self.panel._show_details(instance.index)
        original = instance.pickup.position
        self.panel.viewer.refresh_instance = Mock()
        self.panel.scene.move_pickup = Mock(wraps=self.panel.scene.move_pickup)
        self.panel.boxes["Angle"].setValue(90)
        self.assertEqual(instance.pickup.position, original)
        self.assertEqual(instance.pickup.plane, 64)
        self.panel.scene.move_pickup.assert_not_called()

    def drop(self, kind):
        mime = QMimeData()
        mime.setData(MIME, kind.encode("ascii"))
        event = QDropEvent(
            QPointF(10, 20),
            Qt.DropAction.CopyAction,
            mime,
            Qt.MouseButton.LeftButton,
            Qt.KeyboardModifier.NoModifier,
        )
        self.panel.viewer.dropEvent(event)
        return event

    def test_valid_drop_emits_native_preset_and_world_position(self):
        viewer = self.panel.viewer
        viewer.pickup_dropped.disconnect(self.panel._add_pickup)
        emitted = []
        viewer.pickup_dropped.connect(lambda kind, point: emitted.append((kind, point)))
        viewer.placement_point = Mock(return_value=np.array([10.0, 20.0, 30.0]))
        # Preview mode takes nothing; only Edit mode places.
        self.assertTrue(viewer.edit_mode)
        viewer.edit_mode = False
        self.assertFalse(self.drop("chest").isAccepted())
        viewer.edit_mode = True
        event = self.drop("chest")
        self.assertTrue(event.isAccepted())
        self.assertEqual(emitted, [("chest", (10.0, 20.0, 30.0))])
        viewer.loading = True
        self.assertFalse(self.drop("chest").isAccepted())
        viewer.loading = False
        self.assertFalse(self.drop("unknown").isAccepted())
        viewer.placement_point.return_value = None
        self.assertFalse(self.drop("apple").isAccepted())
        self.assertEqual(len(emitted), 1)

    def test_move_cancel_restores_native_position_and_retains_captured_pose(self):
        instance = self.add_chest()
        viewer = self.panel.viewer
        viewer.model_data = {"groups": self.panel.scene.instances}
        original = np.array((instance.x, instance.y, instance.z))
        old_native = instance.pickup.position
        pose = object()
        instance.assembly = pose
        viewer._moving = (instance.index, "free", original, None, None, instance.pickup.plane)
        self.panel.scene.move_pickup(instance, (instance.x, instance.y + 100, instance.z), axis="vertical")
        viewer.refresh_instance = Mock()
        viewer._finish_move(cancel=True)
        self.assertEqual(instance.pickup.position, old_native)
        self.assertIs(instance.assembly, pose)


if __name__ == "__main__":
    unittest.main()
