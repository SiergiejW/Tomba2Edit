"""Builds one area's scene from another save, in a separate process.

"All" shows an area as it is in a fresh game, a typical one and a finished one. LevelScene.load
starts this for the others, and picks the result up from game/simulation/scene_cache.py. If it never
finishes, the load builds the scene itself.

usage: python -m gui.level.loading.done_worker <dat> <idx> <chunk> <overlay> <exe> <progress> <fast> <pid of the caller>
"""

import os
import sys
import threading
import time


def _end_with(parent):
    """The load that started this process was cancelled, so stop."""
    if sys.platform == "win32":
        import ctypes

        kernel = ctypes.WinDLL("kernel32")
        kernel.OpenProcess.restype = ctypes.c_void_p
        kernel.WaitForSingleObject.argtypes = (ctypes.c_void_p, ctypes.c_uint32)
        handle = kernel.OpenProcess(0x00100000, False, parent)  # SYNCHRONIZE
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
    dat_path, idx_path, chunk, overlay_path, exe_path, progress, fast, parent = argv
    threading.Thread(target=_end_with, args=(int(parent),), daemon=True).start()
    from gui import i18n

    # Rows are matched by their labels, so this process uses the caller's language.
    i18n.use(os.environ.get("TOMBA2EDIT_LANGUAGE") or i18n.saved_language())
    from formats.text import translation

    try:
        translation.open_disc(os.path.dirname(dat_path), exe_path)
    except Exception as exc:  # only the captions' letters depend on it
        print(f"character table: {exc}", file=sys.stderr)
    from gui.level.level_scene import LevelScene

    LevelScene().load(dat_path, idx_path, int(chunk), overlay_path, exe_path, progress, fast=bool(int(fast)))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
