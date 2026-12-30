import os
import tempfile
import unittest

from game import labels


class PoseNamesTest(unittest.TestCase):
    def test_round_trip(self):
        key = labels.content_key(b"anmp bytes")
        other = labels.content_key(b"another anmp")
        label_set = labels.LabelSet(name="t", build="custom")
        label_set.rename_pose(key, 3, "  Jump  ")
        label_set.rename_pose(key, 0, "Stand")
        label_set.rename_pose(other, 3, "Other")
        label_set.rename_pose(other, 3, "")
        with tempfile.TemporaryDirectory() as folder:
            path = os.path.join(folder, "x.json")
            labels.save(label_set, path)
            loaded = labels.load(path)
        self.assertEqual(loaded.pose_name(key, 3), "Jump")
        self.assertEqual(loaded.pose_name(key, 0), "Stand")
        self.assertEqual(loaded.pose_name(key, 1), "")
        self.assertEqual(loaded.pose_name(other, 3), "")
        self.assertNotIn(other, loaded.poses)


if __name__ == "__main__":
    unittest.main()
