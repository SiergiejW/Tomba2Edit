# -*- mode: python ; coding: utf-8 -*-
"""PyInstaller build of Tomba2Edit.

    pyinstaller main.spec

It builds for the system it runs on: an .exe on Windows, an .app on macOS, one executable file on
Linux. .github/workflows/mac-linux.yml makes the last two for a release. A Mac build only runs on the
kind of processor of the Python that made it, unless `target_arch` below is 'universal2' and all
installed wheels are too. An unsigned .app has to be opened with right-click > Open the first time, or
after:

    xattr -dr com.apple.quarantine Tomba2Edit.app

Left out to keep the build small:

    icons/          only the files icons/icons.py names are bundled; _icon_files() reads them
    opengl32sw.dll  21 MB of software OpenGL, too slow for this program. A build for a virtual
                    machine without a GPU driver needs it: take it out of EXCLUDED_BINARIES
    Qt6Pdf, Qml, Quick, Svg
                    not used

numpy's BLAS (38 MB) has to stay, because `import numpy` loads it.
"""
import os
import re
import sys

import json
import lzma
import runpy
from pathlib import Path

BUILD_DIR = os.path.abspath(SPECPATH)


def _icon_files():
    """The icon files icons.py asks for, as (source, destination folder) pairs, read from its source
    so that a new icon is bundled without changing this file."""
    source = os.path.join(BUILD_DIR, "icons", "icons.py")
    with open(source, encoding="utf-8") as f:
        wanted = set(re.findall(r'resource_path\("([^"]+)"\)', f.read()))
    # Pictures loaded by path, not through icons.py. This one is behind the text previews
    # (formats/text/font/font_preview.py).
    wanted.add("icons/tomba/txtd_background.jpg")
    # Zippo (gui/widgets/mascot.py).
    wanted.add("icons/tomba/zippo.png")
    # The Level Editor's gallery pictures (gui/level/browser/level_gallery.py), by folder.
    folder = os.path.join(BUILD_DIR, "icons", "level_thumbnails")
    if os.path.isdir(folder):
        wanted.update("icons/level_thumbnails/" + name for name in os.listdir(folder)
                      if name.lower().endswith(".jpg"))
    wanted = sorted(wanted)
    files = []
    for relative in wanted:
        path = os.path.join(BUILD_DIR, relative.replace("/", os.sep))
        if os.path.exists(path):
            files.append((path, os.path.dirname(relative)))
        else:
            raise SystemExit(f"spec: {relative} is not there")
    return files


def _check_python():
    """What the app needs has to be in the Python that builds it."""
    from importlib.util import find_spec
    missing = [m for m in ("PyQt6.QtMultimedia", "PyQt6.QtNetwork", "PyQt6.QtOpenGLWidgets",
                           "OpenGL", "numpy", "PIL") if find_spec(m) is None]
    if missing:
        raise SystemExit("spec: this Python lacks " + ", ".join(missing))
    if find_spec("lameenc") is None:
        print("spec: lameenc not installed - no MP3 export in this build")


_check_python()


# Matched against the name each binary is bundled under, lowercased.
#
# Qt6Network has to stay: the update check (gui/updater.py) and Qt6Multimedia.dll need it.
# libssl/libcrypto can go on Windows and macOS, because HTTPS goes through the system's own TLS.
EXCLUDED_BINARIES = (
    "opengl32sw",
    "qt6pdf",
    "qt6qml", "qt6quick", "qt6svg",
)
# On Linux QtGui needs QtDBus, and HTTPS goes through OpenSSL.
if not sys.platform.startswith("linux"):
    EXCLUDED_BINARIES += ("qt6dbus", "libcrypto", "libssl")

# Never imported by anything here; a hook or a stray reference can drag
# them in regardless. QtNetwork stays for the reason above.
EXCLUDED_MODULES = [
    "tkinter", "unittest", "pydoc", "doctest", "pdb", "lib2to3",
    "sqlite3", "test", "distutils", "setuptools", "pip",
    # Pillow draws geometry here. Text is rendered by Qt or the game font.
    "PIL._imagingft",
    "matplotlib", "scipy", "pandas",
    # Only there when the building Python has them: numpy, Pillow and packaging
    # ask for these if they can be found, and nothing here does.
    "pkg_resources", "jinja2", "markupsafe", "yaml", "cffi", "pycparser",
    "psutil", "pyparsing",
    # PyOpenGL's optional C half. The editor is run and tested without it.
    "OpenGL_accelerate",
    "PyQt6.QtQml", "PyQt6.QtQuick", "PyQt6.QtPdf",
    "PyQt6.QtWebEngineCore", "PyQt6.QtWebEngineWidgets",
]


def _multimedia_plugins():
    """Qt's audio backends, as (source, destination folder).

    QMediaPlayer and QAudioSink do nothing without one of these: the
    module imports, and then every file silently fails to play. They sit
    in a plugins folder PyInstaller does not pick up on its own."""
    import PyQt6
    root = os.path.join(os.path.dirname(PyQt6.__file__), "Qt6", "plugins",
                        "multimedia")
    if not os.path.isdir(root):
        print("spec: no multimedia plugins found - audio will not play")
        return []
    return [(os.path.join(root, name), os.path.join("PyQt6", "Qt6",
                                                    "plugins", "multimedia"))
            for name in os.listdir(root)]


def _packed_resources():
    """Share English keys across languages. Only decode the selected catalog."""
    root = Path(BUILD_DIR)
    folder = Path(workpath) / "packed"
    folder.mkdir(parents=True, exist_ok=True)
    files = []

    def pack(name, content, destination):
        path = folder / (name + ".xz")
        path.write_bytes(lzma.compress(content))
        files.append((str(path), destination))

    catalogs = {}
    keys = {}
    for path in sorted((root / "gui/i18n/locales").glob("*.py")):
        if path.name.startswith("_"):
            continue
        strings = runpy.run_path(str(path))["STRINGS"]
        catalogs[path.stem] = strings
        keys.update(dict.fromkeys(strings))

    def catalog(name, entries):
        data = json.dumps(entries, ensure_ascii=False, separators=(",", ":"))
        pack(name, data.encode("utf-8"), "gui/i18n/catalogs")

    catalog("keys", list(keys))
    for code, strings in catalogs.items():
        catalog(code, [strings.get(key) for key in keys])
    source = root / "decomp/MAIN.EXE_US_DECOMP.c"
    if source.is_file():
        pack(source.name, source.read_bytes(), "decomp")
    else:  # it is not in the repository
        print(f"spec: {source.name} is missing - this build shows less C code")
    return files, set(catalogs)


def _keep_data(entry):
    name = entry[0].replace("\\", "/")
    if "/translations/" in name and name.endswith(".qm"):
        # gui.i18n.install only loads qtbase for selectable languages.
        match = re.fullmatch(r"qtbase_([a-z]+)(?:_\w+)?\.qm", name.split("/")[-1])
        return bool(match and match[1] in languages)
    return True


def _keep(entry):
    name = entry[0].lower()
    if sys.platform == "win32" and "/plugins/" in name.replace("\\", "/"):
        # qschannelbackend.dll stays: gui/updater.py talks HTTPS to GitHub
        # through Windows' own TLS, so OpenSSL (libssl/libcrypto) can stay out.
        if os.path.basename(name) in {"qpdf.dll", "qsvg.dll", "qsvgicon.dll",
                                     "qopensslbackend.dll", "qcertonlybackend.dll",
                                     "qnetworklistmanager.dll"}:
            return False
    return not any(dropped in name for dropped in EXCLUDED_BINARIES)


# Windows takes the .ico straight; for a Mac bundle PyInstaller wants an
# .icns and will make one from a PNG, so hand it the PNG there.
APP_ICON = os.path.join(BUILD_DIR, "icons", "tomba",
                        "tomba1.png" if sys.platform == "darwin" else "tomba1.ico")


def _native_core():
    """psx/native's compiled CPU, when it was built (python -m psx.native.build)."""
    from glob import glob
    found = [p for name in ("_r3000.", "_spu.") for ext in ("dll", "so", "dylib")
             for p in glob(os.path.join(BUILD_DIR, "psx", "native", name + ext))]
    if not found:
        print("spec: psx/native not built - level loads will be slower")
    return [(p, os.path.join("psx", "native")) for p in found]


resources, languages = _packed_resources()
a = Analysis(
    ['main.py'],
    pathex=['.'],
    binaries=_native_core(),
    # data/labels/ names files inside TOMBA2.DAT; data/audio_names/ names the
    # streamed audio; data/fonts/ is the console's 16x15 font, which is what
    # the Japanese disc draws with (see formats/text/font/biosfont.py). All three
    # are read beside the executable at runtime (sys._MEIPASS when
    # frozen).
    # decomp/symbols_us.json names handlers and finds each overlay's scene
    # spawner for the level editor (symbols_jp-demo.json the JP demo's own
    # handlers); decomp/builds/ says where each other
    # build keeps those addresses (game/builds/game_build.py). The rest of
    # decomp/ is not read - except MAIN.EXE_US_DECOMP.c, which game/native_code/decomp_view.py
    # reads for the editor's Handler code C view and the C of native-code rows.
    datas=resources + _icon_files() + [('data', 'data'),
                           ('formats/text/zh_slots.json', 'formats/text'),
                           ('game/objects/object_turns.json', 'game/objects'),
                           ('game/levels/town_views.json', 'game/levels'),
                           ('decomp/symbols_us.json', 'decomp'),
                           ('decomp/symbols_jp-demo.json', 'decomp'),
                           ('decomp/2Tombi2Decomp.zip', 'decomp'),
                           ('scripts/ghidra/tomba2_names.tsv', 'scripts/ghidra'),
                           ('decomp/builds', 'decomp/builds')] + _multimedia_plugins(),
    # QtMultimedia is imported inside the functions that play audio, so
    # the analysis does not always see it; naming it here is what gets
    # its DLLs collected.
    # secrets: numpy.random's compiled part imports it, out of the analysis' sight.
    hiddenimports=['secrets', 'gui', 'PyQt6.QtMultimedia', 'lameenc', 'gui.level.loading.done_worker']
                  + ['gui.level.loading.load_worker', 'gui.level.playtest.playtest', 'gui.main_window.gameplay'],
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=EXCLUDED_MODULES,
    noarchive=False,
    optimize=0,
)

a.datas = [entry for entry in a.datas if _keep_data(entry)]
a.binaries = [entry for entry in a.binaries if _keep(entry)]

pyz = PYZ(a.pure)

# PyInstaller's onefile mode unpacks the whole program into a temporary
# folder on every launch. Measured on an Apple M5 Pro, from the click to
# a window on screen: 3.9-4.1 seconds that way, 0.7 with the directory
# build below - and PyInstaller 6.22 warns that onefile has no business
# inside a macOS .app at all, which its 7.0 turns into an error. Windows
# keeps the single executable its releases have always been, so this is
# the Mac build only.
ONEDIR = sys.platform == "darwin"

exe = EXE(
    pyz,
    a.scripts,
    [] if ONEDIR else a.binaries,
    [] if ONEDIR else a.datas,
    [],
    name='Tomba2Edit',
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=True,
    upx_exclude=[],
    runtime_tmpdir=None,
    console=False,  # the output is in Settings > Console
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
    icon=APP_ICON,
    exclude_binaries=ONEDIR,
)

if ONEDIR:
    # What the .app below wraps: the executable and everything it loads,
    # side by side instead of packed into it.
    contents = COLLECT(
        exe,
        a.binaries,
        a.datas,
        strip=False,
        upx=True,
        upx_exclude=[],
        name='Tomba2Edit',
    )
else:
    contents = exe

if sys.platform == "darwin":
    # macOS wants a bundle rather than a bare executable, or it has
    # nowhere to put the icon and Gatekeeper has nothing to check.
    app = BUNDLE(
        contents,
        name='Tomba2Edit.app',
        icon=APP_ICON,
        bundle_identifier='club.tomba.tomba2edit',
        info_plist={
            'NSHighResolutionCapable': True,
            'LSMinimumSystemVersion': '11.0',
        },
    )
