"""Where the program finds its own files, run from source or as a built exe."""

import os
import sys

ROOT = os.path.dirname(os.path.abspath(__file__))
FROZEN = getattr(sys, "frozen", False)


def bundled(*parts):
    """A read-only file shipped with the program, such as an icon or a label set."""
    return os.path.join(getattr(sys, "_MEIPASS", None) or ROOT, *parts)


def beside_app(*parts):
    """A file the program may write. A built exe unpacks to a folder that is wiped on exit,
    so this one stays next to the exe itself."""
    return os.path.join(os.path.dirname(sys.executable) if FROZEN else ROOT, *parts)
