"""Builds one area's scene from another save in a process of its own.

"All" needs the area run from several saves - a fresh game, a typical one, a
finished one - and the runs share nothing. This is one of the others: started by
LevelScene.load, it builds the scene and leaves it in game/scene_cache.py,
where the load that started it picks it up. Nothing is handed back, so there
is nothing to go wrong between the two: if this never finishes, the load
simply builds it itself.

usage: python -m gui.level.done_worker <dat> <idx> <chunk> <overlay> <exe> <progress> <fast> <pid of the caller>
"""
import os
import sys
import threading
import time


def _end_with(parent):
    """The load that wanted this run is gone (cancelled): stop too."""
    if sys.platform == "win32":
        import ctypes
        kernel = ctypes.WinDLL("kernel32")
        kernel.OpenProcess.restype = ctypes.c_void_p
        kernel.WaitForSingleObject.argtypes = (ctypes.c_void_p, ctypes.c_uint32)
        handle = kernel.OpenProcess(0x00100000, False, parent)     # SYNCHRONIZE
        if handle:
            kernel.WaitForSingleObject(handle, 0xFFFFFFFF)
    else:
        try:
            while True:
                os.kill(parent, 0)
                time.sleep(1)
        except OSError:
            pass
    os._exit(1)


def main(argv):
    root = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    if root not in sys.path:
        sys.path.insert(0, root)
    dat_path, idx_path, chunk, overlay_path, exe_path, progress, fast, parent = argv
    threading.Thread(target=_end_with, args=(int(parent),), daemon=True).start()
    from gui import i18n
    # Rows are matched by their labels, so the run speaks the caller's language.
    i18n.use(os.environ.get("TOMBA2EDIT_LANGUAGE") or i18n.saved_language())
    from formats.text import translation
    try:
        translation.open_disc(os.path.dirname(dat_path), exe_path)
    except Exception as exc:                    # only the captions' letters depend on it
        print(f"character table: {exc}", file=sys.stderr)
    from gui.level.level_scene import LevelScene
    LevelScene().load(dat_path, idx_path, int(chunk), overlay_path, exe_path, progress,
                      fast=bool(int(fast)))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
