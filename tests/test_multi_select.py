"""Selecting several objects in the level view and moving them together."""

from types import SimpleNamespace
import unittest

from gui.level.level_viewer import LevelViewer


class Row(SimpleNamespace):
    def to_record(self):
        self.written = self.x, self.y, self.z


def row(index, x, role="object", movable=True, pickup=None):
    return Row(
        index=index, x=x, y=0.0, z=0.0, angle=0.0, role=role, movable=movable, authored=False,
        pickup=pickup, pickup_parent=None,
    )


class View:
    """The selection part of the viewer, without a window."""

    chosen, toggle = LevelViewer.chosen, LevelViewer.toggle
    group_begin, group_end, _bring_group = LevelViewer.group_begin, LevelViewer.group_end, LevelViewer._bring_group

    def __init__(self, *rows):
        self.instances, self.selected, self.also, self._follow = rows, None, [], None
        self._bring_companions = lambda index: None

    def select(self, index, also=()):
        self.selected, self.also, self._follow = index, [i for i in also if i != index], None


class MultiSelect(unittest.TestCase):
    def view(self):
        return View(row(0, 0.0, role="room"), row(1, 10.0), row(2, 20.0), row(3, 30.0, movable=False))

    def test_ctrl_click_adds_and_removes(self):
        view = self.view()
        view.toggle(1)
        view.toggle(2)
        self.assertEqual(view.chosen(), [2, 1])
        view.toggle(2)
        self.assertEqual(view.chosen(), [1])
        view.toggle(1)
        self.assertEqual(view.chosen(), [])

    def test_the_terrain_is_never_in_a_group(self):
        view = self.view()
        view.select(0)
        view.toggle(1)
        self.assertEqual(view.chosen(), [1])
        view.toggle(0)
        self.assertEqual(view.chosen(), [1])

    def test_the_others_follow_the_first(self):
        view = self.view()
        view.select(1, [2, 3])
        view.group_begin()
        for x in (15.0, 60.0):  # the distance counts from the start of the drag, not from the last step
            view.instances[1].x = x
            view._bring_group(1)
        self.assertEqual([i.x for i in view.instances], [0.0, 60.0, 70.0, 30.0])
        self.assertEqual(view.instances[2].written, (70.0, 0.0, 0.0))

    def test_a_cancelled_drag_puts_all_of_them_back(self):
        view = self.view()
        view.select(1, [2])
        view.group_begin()
        for x in (99.0, 10.0):
            view.instances[1].x = x
            view._bring_group(1)
        self.assertEqual([i.x for i in view.instances], [0.0, 10.0, 20.0, 30.0])

    def test_nothing_follows_outside_a_drag(self):
        view = self.view()
        view.select(1, [2])
        view.instances[1].x = 50.0
        view._bring_group(1)
        self.assertEqual(view.instances[2].x, 20.0)


if __name__ == "__main__":
    unittest.main()
