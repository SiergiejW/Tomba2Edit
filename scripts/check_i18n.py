"""Check the UI translations against the labels in the code.

    python scripts/check_i18n.py          summary per language
    python scripts/check_i18n.py pl       list what Polish is missing
    python scripts/check_i18n.py --all    list everything missing

Missing entries show as English, so they are reported but don't fail.
Broken files and entries do (exit code 1).
"""

import ast
import glob
import json
import os
import re
import runpy
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
LOCALES = os.path.join(ROOT, "gui", "i18n", "locales")
# Same in every language.
SKIP = {"BINs", "MAIN.EXE", "OK", "SFX"}
LABEL_CALLS = {
    "QAction",
    "QCheckBox",
    "QGroupBox",
    "QLabel",
    "QPushButton",
    "QRadioButton",
    "addAction",
    "addMenu",
    "addTab",
    "addRow",
    "setWindowTitle",
    "setHorizontalHeaderLabels",
    "setHeaderLabels",
    "setPlaceholderText",
}


def label_names():
    """The names in data/labels/*.json, shown through gui.i18n.label()."""
    kinds = ("Model", "Models", "Animation", "Collision", "Level", "Background", "Text", "Sprites")
    found = set()

    def walk(x):
        if isinstance(x, dict):
            if isinstance(x.get("name"), str) and x["name"]:
                core, _, kind = x["name"].rpartition(" ")
                found.update((core, "{0} " + kind) if kind in kinds and core else (x["name"],))
            for value in x.values():
                walk(value)
        elif isinstance(x, list):
            for value in x:
                walk(value)

    for path in glob.glob(os.path.join(ROOT, "data", "labels", "us-*.json")):
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
        walk(data)
        found.update(v for v in data.get("bins", {}).values() if isinstance(v, str))
    # Names of audio rows, joined as "A / B 01" or "Room (Area)".
    for path in glob.glob(os.path.join(ROOT, "data", "audio_names", "*.json")):
        with open(path, encoding="utf-8") as f:
            names = json.load(f)
        for section in ("dialogue", "music", "sfx"):
            for text in names.get(section, {}).values():
                for part in text.split(" / "):
                    m = re.match(r"^(.*?) \((.*)\)$", part)
                    for piece in (m.groups() if m else (part,)):
                        found.add(re.sub(r" \d+$", "", piece))
    return found


def scan():
    """(keys used by _tr() calls, literal labels nobody wrapped)"""
    keys, unwrapped = set(), []
    paths = [os.path.join(ROOT, "main.py")]
    for folder in ("gui", "formats", "psx", "game"):
        paths += glob.glob(os.path.join(ROOT, folder, "**", "*.py"), recursive=True)
    for path in paths:
        if os.sep + "i18n" + os.sep in path:
            continue
        with open(path, encoding="utf-8") as f:
            tree = ast.parse(f.read())
        for node in ast.walk(tree):
            if not isinstance(node, ast.Call):
                continue
            name = getattr(node.func, "attr", getattr(node.func, "id", None))
            args = [a.value for a in node.args if isinstance(a, ast.Constant)]
            if (
                name in ("_tr", "N_", "make_panel_title", "make_info_label")
                and args
                and args[0]
                and len(args) == len(node.args)
            ):
                keys.add((args[1], args[0]) if len(args) > 1 else args[0])
            elif name in LABEL_CALLS:
                for arg in node.args:
                    for item in arg.elts if isinstance(arg, (ast.List, ast.Tuple)) else [arg]:
                        text = item.value if isinstance(item, ast.Constant) else None
                        # long sentences stay English for now
                        if (
                            isinstance(text, str)
                            and len(text) <= 45
                            and text not in SKIP
                            and sum(c.isalpha() for c in text) > 1
                        ):
                            where = os.path.relpath(path, ROOT)
                            unwrapped.append("%s:%d %r" % (where, item.lineno, text))
    keys |= {("label", name) for name in label_names()}
    return keys, unwrapped


def problems(key, value):
    text = key[1] if isinstance(key, tuple) else key
    if not isinstance(value, str) or not value:
        yield "empty"
        return
    # "&" before a space is the word "and", not a shortcut mark
    mark = re.compile(r"&(?![&\s])")
    if bool(mark.search(text.replace("&&", ""))) != bool(mark.search(value.replace("&&", ""))):
        yield "'&' shortcut mark differs"
    if ("\t" in text) != ("\t" in value):
        yield "tab-separated shortcut differs"
    if text.count("{") != value.count("{") or text.count("%") != value.count("%"):
        yield "placeholders differ"


def main(argv):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    keys, unwrapped = scan()
    failed = False
    files = sorted(glob.glob(os.path.join(LOCALES, "[!_]*.py")))
    for path in files:
        code = os.path.splitext(os.path.basename(path))[0]
        try:
            strings = runpy.run_path(path)["STRINGS"]
        except Exception as error:
            print("%s: cannot load: %s" % (code, error))
            failed = True
            continue
        missing = sorted((k for k in keys - set(strings) if k not in SKIP), key=str)
        stale = sorted(set(strings) - keys - SKIP, key=str)
        bad = ["  %r: %s" % (k, p) for k, v in strings.items() for p in problems(k, v)]
        failed = failed or bool(bad)
        print("%s: %d missing, %d unused, %d broken" % (code, len(missing), len(stale), len(bad)))
        for line in bad:
            print(line)
        if code in argv or "--all" in argv:
            for key in missing:
                print("  missing %r" % (key,))
            for key in stale:
                print("  unused  %r" % (key,))
    print("%d labels, %d languages" % (len(keys), len(files)))
    if unwrapped:
        print("%d labels not wrapped in _tr():" % len(unwrapped))
        for line in unwrapped:
            print("  " + line)
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
