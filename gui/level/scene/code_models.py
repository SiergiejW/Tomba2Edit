"""Keeps the result of reading an area's code, which several scenes share."""

import os

from game.simulation import handler_models

# CodeModels scans MAIN.EXE plus an overlay's call graph. Fresh and
# events-done scenes use the exact same immutable analysis, as do cursed and
# purified chunks sharing an overlay. Keep it once per process/file version.
_CODE_MODELS = {}


def _code_models(exe_path, overlay_path):
    def stamp(path):
        info = os.stat(path)
        return os.path.normcase(os.path.abspath(path)), info.st_size, info.st_mtime_ns

    key = stamp(exe_path), stamp(overlay_path)
    model = _CODE_MODELS.get(key)
    if model is None:
        model = _CODE_MODELS[key] = handler_models.CodeModels(exe_path, overlay_path)
    return model
