"""A click hands its slot a bool: no menu entry may take it for something else."""

import ast
import os
import re
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from gui.main_window.project import ProjectMixin

ROOT = Path(__file__).resolve().parents[1]
FLAGS = {"checked", "_checked", "on", "_on", "_", "visible", "shown", "enabled"}


class MenuSlots(unittest.TestCase):
    def test_no_optional_argument_swallows_the_click(self):
        wrong = []
        for path in (ROOT / "gui").rglob("*.py"):
            if "locales" in path.parts:
                continue
            text = path.read_text(encoding="utf-8")
            names = set(
                re.findall(r"triggered\.connect\(self\.(\w+)\)|addAction\([^\n]*, self\.(\w+)\)", text)
            )
            names = {a or b for a, b in names} - {"close"}
            for source in (
                [path, *(ROOT / "gui/main_window").glob("*.py")] if "main_window" in path.parts else [path]
            ):
                for node in ast.walk(ast.parse(source.read_text(encoding="utf-8"))):
                    if isinstance(node, ast.FunctionDef) and node.name in names:
                        first = [a.arg for a in node.args.args if a.arg != "self"][:1]
                        if first and first[0] not in FLAGS:
                            wrong.append((path.name, node.name, first[0]))
        self.assertEqual(wrong, [])


class WorkFolders(unittest.TestCase):
    def test_old_ones_go_and_the_ones_in_use_stay(self):
        class Window(ProjectMixin):
            WORK_PREFIX, TEMP_PREFIXES = "tomba2project-", ("Tomba2Test-",)

        with tempfile.TemporaryDirectory() as root:
            for name in ("tomba2project-old", "Tomba2Test-old", "tomba2project-new", "someone-else"):
                folder = Path(root, name)
                folder.mkdir()
                (folder / "file").write_text("x")
                if not name.endswith("new"):
                    os.utime(folder, (time.time() - 1e6,) * 2)
            with patch("tempfile.gettempdir", return_value=root):
                Window._sweep_stale_work_dirs()
            self.assertEqual(sorted(os.listdir(root)), ["someone-else", "tomba2project-new"])


if __name__ == "__main__":
    unittest.main()
