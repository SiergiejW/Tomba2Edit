# -*- mode: python ; coding: utf-8 -*-
"""PyInstaller build for Tomba2Edit.

    pyinstaller main.spec

PyInstaller does not cross-compile, and cannot: it builds by copying
the interpreter and the compiled extensions off the machine it is run
on. This one spec builds for whichever OS runs it - a .exe on Windows,
a .app on macOS - but the Mac build has to happen on a Mac, with the
same dependencies installed there (PyQt6, PyOpenGL, numpy, pillow).

A macOS build is also for one CPU architecture: the one its Python is.
Built on Apple silicon it will not run on an Intel Mac. `target_arch`
in EXE below can be set to 'universal2' instead, but only if every
wheel on that machine is universal2, which is not a given.

An unsigned .app is refused by Gatekeeper on first open. Either
right-click it and choose Open, or run:

    xattr -dr com.apple.quarantine Tomba2Edit.app

WHAT IS DELIBERATELY LEFT OUT

The build leaves out resources the editor does not use.

    icons/          6.9 MB and 3908 files, of which icons/icons.py
                    names 16, totalling 23 KB - and the old datas list
                    picked the whole folder up twice over. _icon_files()
                    below reads icons.py for the ones it actually asks
                    for, so adding an icon there is enough to get it
                    bundled.
    opengl32sw.dll  21 MB of software OpenGL. Qt falls back to it when
                    the machine has no usable GL driver, which for a
                    viewer built entirely out of GL 3.3 shaders is not
                    worth 21 MB - it would run at seconds per frame if
                    it ran at all. The exception is a virtual machine or
                    a remote desktop session, where there may be no GPU
                    driver to fall back FROM: for a build meant to run
                    in one of those, take "opengl32sw" back out of
                    EXCLUDED_BINARIES.
    Qt6Pdf          PDF rendering and its image plugin.
    Qml/Quick/Svg   the QML runtime. This is a QtWidgets app.

numpy's BLAS (libopenblas, 38 MB) is NOT excluded and cannot be:
numpy imports numpy.linalg during `import numpy`, so a build without it
fails on the first line. It is the single largest thing in the exe and
the only way to be rid of it would be to stop using numpy.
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
    """The icon files icons.py asks for, as (source, destination folder)
    pairs. Read out of the source rather than listed here so the two
    can't drift apart - a missing icon is a blank button in the built
    app and nothing else, which is not a failure anyone would notice
    until a user did."""
    source = os.path.join(BUILD_DIR, "icons", "icons.py")
    with open(source, encoding="utf-8") as f:
        wanted = set(re.findall(r'resource_path\("([^"]+)"\)', f.read()))
    # Art that is reached by path rather than through icons.py, so the
    # scan above cannot see it. The text preview draws its dialogue box
    # over this, in the Translation, MAIN.EXE and BINs tabs alike (see
    # formats/text/font_preview.py) - without it those three came out with a
    # blank panel behind the text in the built exe and nowhere else.
    wanted.add("icons/tomba/txtd_background.jpg")
    # Zippo (gui/widgets/mascot.py loads him by path, like the background):
    # without him the built exe shows blank labels where he stands.
    wanted.add("icons/tomba/zippo.png")
    # The Level Editor's gallery pictures (gui/level/level_gallery.py), by folder.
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
            # Otherwise a blank picture in the built app and nothing else.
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
# Qt6Network is NOT excluded: the update check (gui/updater.py) uses it,
# and Qt6Multimedia.dll links against it, so dropping it makes the
# built exe die on startup with "DLL load failed while importing
# QtMultimedia". libssl/libcrypto are: HTTPS goes through schannel.
EXCLUDED_BINARIES = (
    "opengl32sw",
    "qt6pdf",
    "qt6qml", "qt6quick", "qt6svg", "qt6dbus",
    "libcrypto", "libssl",
)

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
    pack(source.name, source.read_bytes(), "decomp")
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
    # labels/ names files inside TOMBA2.DAT; audio_names/ names the
    # streamed audio; fonts/ is the console's 16x15 font, which is what
    # the Japanese disc draws with (see formats/text/biosfont.py). All three
    # are read beside the executable at runtime (sys._MEIPASS when
    # frozen).
    # decomp/symbols_us.json names handlers and finds each overlay's scene
    # spawner for the level editor (symbols_jp-demo.json the JP demo's own
    # handlers); decomp/builds/ says where each other
    # build keeps those addresses (game/game_build.py). The rest of
    # decomp/ is not read - except MAIN.EXE_US_DECOMP.c, which game/decomp_view.py
    # reads for the editor's Handler code C view and the C of native-code rows.
    datas=resources + _icon_files() + [('labels', 'labels'), ('audio_names', 'audio_names'),
                           ('fonts', 'fonts'),
                           ('formats/text/zh_slots.json', 'formats/text'),
                           ('game/object_turns.json', 'game'),
                           ('game/town_views.json', 'game'),
                           ('decomp/symbols_us.json', 'decomp'),
                           ('decomp/symbols_jp-demo.json', 'decomp'),
                           ('decomp/2Tombi2Decomp.zip', 'decomp'),
                           ('decomp/builds', 'decomp/builds')] + _multimedia_plugins(),
    # QtMultimedia is imported inside the functions that play audio, so
    # the analysis does not always see it; naming it here is what gets
    # its DLLs collected.
    # secrets: numpy.random's compiled part imports it, out of the analysis' sight.
    hiddenimports=['secrets', 'gui', 'PyQt6.QtMultimedia', 'lameenc', 'gui.level.done_worker']
                  + ['gui.level.load_worker', 'gui.level.playtest', 'gui.main_window.gameplay'],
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
    console=True,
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
