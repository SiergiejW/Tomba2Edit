"""Rows of the object list: their names, keys and the parts listed under an object."""

import re

from PyQt6.QtCore import Qt

from gui.i18n import tr as _tr

# How many of an interior's rows the Rooms box names.
ROOM_NAMES = 3


def room_row_name(instance):
    """A short name for what a room row is: a chest's contents, a model's
    given name, else its handler's decomp name made readable."""
    if instance.pickup is not None:
        return instance.label.replace("⧖ ", "")
    label = instance.label.replace("⧖ ", "").replace(_tr("{0} (draws nothing)").format(""), "")
    label = re.sub(r"(?:interior|room) \d+: ", "", label)
    handler = re.search(r"\bf_(?:Update|Handle)?([A-Za-z0-9]+?)(?:Actor)?\b", label)
    if handler:
        return re.sub(r"(?<=[a-z])(?=[A-Z0-9])", " ", handler.group(1)).lower()
    model = re.match(r"(.+?) \((.+)\)$", label)
    if model and not model.group(1).startswith(("id ", "trail ")):
        return model.group(1)  # a model somebody named
    if model:
        inner = re.search(r"(0x[0-9A-F]{8})", model.group(2))
        return f"{model.group(1)}" + (f" {inner.group(1)}" if inner else "")
    return label


ROLE = Qt.ItemDataRole.UserRole

# A chest is listed under the moving object it stands in or on. The object can be at most this wide,
# which excludes rooms, and the chest can be at most this far above or below its box.
NEST_MAX_SIZE = 4000.0
NEST_SLACK = 150.0

# A part of an instance gets a row of its own under it: a door in the interior it is built into. Its
# key is negative, so it is never equal to an instance index.
PART_STRIDE = 4096


class PartRow:
    """One source of a multi-part instance, listed beneath it."""

    flip = None
    role = "part"

    def __init__(self, instance, part, label):
        self.instance, self.part, self.label = instance, part, label
        self.index = -(1 + instance.index * PART_STRIDE + part)


def part_key(instance_index, part):
    return -(1 + instance_index * PART_STRIDE + part)


def part_of_key(key):
    """(instance index, part number) of a part row's key."""
    n = -key - 1
    return n // PART_STRIDE, n % PART_STRIDE


# Maximum number of frames rendered for a moving background. Each frame is the whole map cut tile by
# tile, so this limits the loading time.
MAX_PHASES = 24
