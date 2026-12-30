"""Sizes and limits of the level view, and its line of controls."""

from gui.i18n import tr as _tr
from gui.widgets.camera_controls import CONTROLS_HINT

# World units per GL unit. A room is thousands of units across, so it uses the scale of
# formats/level_collision/scld_render.py and not the smaller one of the SMST viewer.
UNIT_SCALE = 1000.0

# The hourglass drawn on gated or timed objects, in pixels. Drawn as GL triangles, because a
# QPainter changes the OpenGL state. It is placed inside the object, at BADGE_REACH of the distance
# from its centre to the top right corner.
BADGE_WIDTH, BADGE_HEIGHT = 6.0, 8.0
BADGE_REACH = 0.4
BADGE_COLOR = (1.0, 0.84, 0.0)
BADGE_OUTLINE = (0.0, 0.0, 0.0)
MARKER_WIDTH = 2.0

# View units (1000 game units): how far behind code-drawn polygons a real object may be and still win the click.
DRAWN_PICK_SLACK = 0.6

# Maximum distance of a click, in pixels, for picking an object without geometry, because a ray
# rarely hits the lines of a marker.
MARKER_PICK_PIXELS = 18.0
MARKER_SURFACE_SLACK = 0.35  # world units (game units / 1000)


def controls_text():
    *rows, last = _tr(CONTROLS_HINT).split("\n")
    return "\n".join(
        (
            _tr("Left-click: select | click it again: the part under the cursor | F: frame the "
                "selection"),
            _tr("Ctrl+click: select several | Ctrl+D: duplicate"),
            *rows,
            _tr("Num 0-9: change the view") + " | " + last,
        )
    )
