"""Which skeleton an animation belongs on, as approved by a person.

Measuring how well a bone table fits a model picks the wrong one about a quarter of the time, for
example between costumes of one character. This module applies the choices made with the ANMP
viewer's Approve button. Anything not approved still goes through game_rest.best_for.

A choice is stored under the names of the animation and the model, because the same character has
different addresses in the cursed and purified area. The bone table is also stored by content and
not by offset, for the same reason.
"""

import re

import resources
from formats.animation import skeleton_tree as skeleton
from gui.i18n import tr as _tr

FILE = "animation_pairings.txt"

# OK | <animation> | ANMP 0x.. | area N | model <name> @ 0x.. | skeleton
# Type X | <source> 0x.. | N bones | ...
_LINE = re.compile(
    r"^(OK|PROBLEM)\s*\|\s*(?P<anim>.+?)\s*\|\s*ANMP\s+0x[0-9A-Fa-f]+\s*\|"
    r"\s*area\s+(?P<area>\d+)\s*\|\s*model\s+(?P<model>.+?)\s+@\s+"
    r"0x[0-9A-Fa-f]+\s*\|\s*skeleton\s+(?P<skel>.*)$"
)

_TABLE = re.compile(r"(MAIN\.EXE|overlay)\s+0x([0-9A-Fa-f]+)\s*\|\s*(\d+)\s+bones")


def path():
    """Beside the program, the same place the viewer writes it."""
    return resources.beside_app(FILE)


def subject(text):
    """A row's name with its index prefix and extension taken off.

    "27-51234 Phams Daughter 01 Model.SMST" and
    "27-508D0 Phams Daughter 01 Model.SMST" are the same character in
    two halves of one area, so both have to key the same."""
    if not text:
        return ""
    text = text.strip()
    text = re.sub(r"^[0-9A-Fa-f]+-[0-9A-Fa-f]+\s+", "", text)
    text = re.sub(r"^[0-9A-Fa-f]{6}-[0-9A-Fa-f]{6}\s+", "", text)
    text = re.sub(r"\.[A-Za-z]{3,4}$", "", text)
    for tail in (_tr(" Model"), _tr(" Animation")):
        if text.endswith(tail):
            text = text[: -len(tail)]
    return " ".join(text.lower().split())


def load(where=None):
    """{(animation, model): (source, offset, bones, area)} from OK lines.

    PROBLEM lines are read too but not returned, because they mark a wrong pairing.
    """
    votes = {}
    where = {}
    try:
        with open(where or path(), encoding="utf-8") as f:
            lines = f.readlines()
    except OSError:
        return {}
    for raw in lines:
        found = _LINE.match(raw.strip())
        if not found or found.group(1) != "OK":
            continue
        table = _TABLE.search(found.group("skel"))
        if not table:
            continue
        key = (subject(found.group("anim")), subject(found.group("model")))
        # The area is stored so that the offset can be read from the right overlay later. It is not
        # part of the vote: the same choice made in the cursed and the purified area counts as one
        # answer.
        answer = (table.group(1), int(table.group(2), 16), int(table.group(3)))
        votes.setdefault(key, {})
        votes[key][answer] = votes[key].get(answer, 0) + 1
        where.setdefault(key, {}).setdefault(answer, int(found.group("area")))

    # The file is append-only and one pairing can be approved more than once. The most frequent
    # answer is used, and the newest one if there is a tie.
    known = {}
    for key, answers in votes.items():
        best = max(answers, key=lambda a: answers[a])
        known[key] = best + (where[key][best],)
    return known


def resolve(known, sources_of):
    """Turn the recorded offsets into the tables they point at.

    An offset only means something in the overlay it was read from. The magic flower's table is at
    0x41B20 in one area and at 0x2A274 in another, with the same records. So each table is read in
    the area it was approved in and looked for by content afterwards.

    `sources_of(area)` is whatever load_sources gives for that area.
    """
    out = {}
    for key, (source, offset, bones, area) in known.items():
        for label, data in sources_of(area) or ():
            if label != source:
                continue
            try:
                table = skeleton.read_table(data, offset, bones)
            except Exception:
                break
            out[key] = (bones, tuple(tuple(int(v) for v in row) for row in table))
            break
    return out


def find(known, animation, model):
    """What was approved for this pairing, or None."""
    return known.get((subject(animation), subject(model)))
