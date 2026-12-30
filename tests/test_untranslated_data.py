"""The value behind a list entry is compared in code, so it must never be translated."""

import ast
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DATA = {'addItem': 1, 'insertItem': 2, 'setItemData': 1, 'findData': 0}


def translated(node):
    return any(isinstance(n, ast.Call) and getattr(n.func, 'id', None) == '_tr' for n in ast.walk(node))


class UntranslatedDataTest(unittest.TestCase):
    def test_list_values(self):
        wrong = []
        for folder in ('gui', 'formats', 'game'):
            for path in (ROOT / folder).rglob('*.py'):
                if 'locales' in path.parts:
                    continue
                for node in ast.walk(ast.parse(path.read_text(encoding='utf-8'))):
                    if not isinstance(node, ast.Call) or not isinstance(node.func, ast.Attribute):
                        continue
                    at = DATA.get(node.func.attr)
                    if at is None or len(node.args) <= at:
                        continue
                    if node.func.attr == 'setItemData' and len(node.args) > 2:
                        continue  # a tooltip or another role
                    if translated(node.args[at]) and not (
                        node.func.attr == 'insertItem' and len(node.args) == 2
                    ):
                        wrong.append(f'{path.relative_to(ROOT)}:{node.lineno}')
        self.assertEqual(wrong, [])


if __name__ == '__main__':
    unittest.main()
