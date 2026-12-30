"""Which file of a release the updater takes, and unpacking it over the installed program."""

import hashlib
import io
import os
from pathlib import Path
import tarfile
import tempfile
import unittest
from unittest import mock

from gui import updater

NAMES = (
    "Tomba2Edit.exe",
    "Tomba2Edit-macOS-arm64.zip",
    "Tomba2Edit-macOS-x86_64.zip",
    "Tomba2Edit-Linux-x86_64.tar.gz",
)
RELEASE = {"assets": [{"name": name} for name in NAMES]}


class Assets(unittest.TestCase):
    def chosen(self, system, machine, release=RELEASE):
        with (
            mock.patch.object(updater.sys, "platform", system),
            mock.patch.object(updater.platform, "machine", lambda: machine),
        ):
            found = updater._asset(release)
        return found and found["name"]

    def test_each_system_gets_its_own_file(self):
        self.assertEqual(self.chosen("win32", "AMD64"), NAMES[0])
        self.assertEqual(self.chosen("darwin", "arm64"), NAMES[1])
        self.assertEqual(self.chosen("darwin", "x86_64"), NAMES[2])
        self.assertEqual(self.chosen("linux", "x86_64"), NAMES[3])

    def test_no_file_for_this_system(self):
        self.assertIsNone(self.chosen("linux", "aarch64"))
        self.assertIsNone(self.chosen("darwin", "arm64", {"assets": [{"name": NAMES[0]}]}))


class Checksum(unittest.TestCase):
    def problem(self, data, **asset):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "Tomba2Edit.new"
            path.write_bytes(data)
            return updater._problem(path, asset)

    def test_only_the_published_file_is_installed(self):
        digest = "sha256:" + hashlib.sha256(b"new").hexdigest()
        self.assertIsNone(self.problem(b"new", size=3, digest=digest))
        self.assertIn("checksum", self.problem(b"bad", size=3, digest=digest))
        self.assertIn("incomplete", self.problem(b"ne", size=3, digest=digest))
        self.assertIn("no checksum", self.problem(b"new", size=3))
        self.assertIn("no checksum", self.problem(b"new", size=3, digest="md5:00"))


class Linux(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.folder = Path(temp.name)
        self.target = self.folder / "Tomba2Edit"
        self.target.write_bytes(b"old")
        self.archive = self.folder / "Tomba2Edit.new"

    def unpack(self):
        with mock.patch.object(updater.sys, "platform", "linux"):
            return updater._unpacked(self.archive, self.target)

    def test_the_program_is_unpacked_beside_the_old_one(self):
        with tarfile.open(self.archive, "w:gz") as tar:
            member = tarfile.TarInfo("Tomba2Edit")
            member.size = 3
            tar.addfile(member, io.BytesIO(b"new"))
        ready = self.unpack()
        self.assertEqual(ready.read_bytes(), b"new")
        self.assertTrue(os.access(ready, os.X_OK))
        self.assertEqual(sorted(os.listdir(self.folder)), ["Tomba2Edit", "Tomba2Edit.ready"])

    def test_a_broken_download_changes_nothing(self):
        self.archive.write_bytes(b"not an archive")
        with self.assertRaises(OSError):
            self.unpack()
        self.assertEqual(os.listdir(self.folder), ["Tomba2Edit"])


if __name__ == "__main__":
    unittest.main()
