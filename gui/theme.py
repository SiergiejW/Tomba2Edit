"""The program's looks, chosen in Settings > Theme.

    modern          charcoal panels as rounded cards, one accent colour, pill tabs, tree
                    lines, thin scrollbars and coloured dots for the level list's rows
                    (gui/widgets/dot_delegate.py)
    modern_bright   the same, light
    dark            the platform's own palette, unchanged
    bright          the same native style with a light palette
    grey            Serious Editor classic: Qt's "Windows" style in the Windows system
                    colours, Microsoft Sans Serif 8pt, flat toolbars, white menu bar

Every colour in the modern themes that is not grey comes from ACCENT below.

Windows draws popup menus by its own dark mode setting, not Qt's palette, so a small QSS rule for
QMenu makes them follow the theme.

Toolbars, overlay labels and panel captions are styled here by object name, so changing the theme
restyles them at once. Arrows, ticks, tree lines and grips are drawn into PNGs when a modern theme
is applied, because QSS cannot draw them and the build leaves out Qt's SVG module.
"""

# ---------------------------------------------------------------------------
# The modern themes' one colour. Any "#rrggbb": selected tab, focus ring,
# selection, ticks, the underline on a button that is on.
ACCENT = "#DB5986"
# ---------------------------------------------------------------------------

import os
import tempfile

from PyQt6.QtCore import QPointF, QRectF, Qt
from PyQt6.QtGui import QColor, QFont, QImage, QPainter, QPalette, QPen
from PyQt6.QtWidgets import QApplication, QStyleFactory
from gui.i18n import N_

THEMES = ("grey", "modern", "modern_bright", "modern_pink", "modern_berry", "dark", "bright")
DEFAULT_THEME = "grey"
LABELS = {
    "grey": N_("Grey (default)"),
    "dark": N_("Classic Dark"),
    "bright": N_("Classic Bright"),
    "modern": N_("Modern Dark"),
    "modern_bright": N_("Modern Bright"),
    "modern_pink": N_("Strawberry Custard"),
    "modern_berry": N_("Dark Strawberry"),
}
# What is behind the model in a 3D view, by the theme it belongs to. Every theme starts with its own.
BACKGROUNDS = {
    "grey": N_("Blue mist"),
    "modern": N_("Dark mist"),
    "modern_bright": N_("Bright mist"),
    "modern_pink": N_("Colourful sky"),
    "modern_berry": N_("Night sky"),
    "white": N_("Plain white"),
    "black": N_("Plain black"),
}
PLAIN = {"white": (1.0, 1.0, 1.0), "black": (0.0, 0.0, 0.0)}  # without mist or sky

_native_palette = None
_native_style = None
_native_font = None
_style_in_use = None
_current_theme = DEFAULT_THEME
_OWN_BACKGROUND = {"grey": "modern_pink"}  # theme -> one of BACKGROUNDS, where it is not its own
_background = ""  # one of BACKGROUNDS, or that of the theme
own_colours = {}  # {background: {part of it: "#rrggbb"}}, see gui/dialogs/background_colours.py
show_grid = True  # the grid on the floor of the 3D views

# Object names the stylesheets below key on.
VIEWER_TOOLBAR = "viewerToolbar"
VIEWER_OVERLAY = "viewerOverlay"
PANEL_TITLE = "panelTitle"
# A widget property naming the formats/audio/transport_icons.py glyph it shows, so a
# theme switch can repaint it in the new colours.
GLYPH_PROPERTY = "themeGlyph"
# The object name of the script editors (MAIN.EXE, SOP, TXT2, TXTD). The modern stylesheet uses it
# to set their fixed-width font. See SCRIPT_FONT.
SCRIPT_EDITOR = "scriptEditor"
# What those editors are set to in code, and what the classic
# themes therefore show. Kept here so the two agree.
SCRIPT_FONT = '"Courier New", Consolas, monospace'

# For the two classic themes: closer menu bar entries with a visible hover, and the look of the
# viewers' toolbars, overlays and captions.
_BASE_QSS = """
QMenuBar::item {
    background-color: transparent;
    padding: 4px 6px;
    margin: 0px;
}
QMenuBar::item:selected, QMenuBar::item:pressed {
    background-color: palette(highlight);
    color: palette(highlighted-text);
}
QToolBar#viewerToolbar QToolButton {
    background-color: rgba(255, 255, 255, 128);
    color: black;
    border: none;
    padding: 5px;
    margin: 2px;
    border-radius: 4px;
}
QToolBar#viewerToolbar QToolButton:hover {
    background-color: rgba(255, 255, 255, 180);
}
QToolBar#viewerToolbar QToolButton[mode="true"]:checked {
    background-color: rgba(255, 255, 255, 240);
}
QLabel#viewerOverlay {
    /* its colours come from gui/widgets/halo.py */
    background-color: transparent;
    padding: 4px 6px;
    font-family: Consolas, monospace;
    font-size: 11px;
}
QLabel#viewerOverlay[stacked="true"] {
    padding: 1px 6px;
}
QLabel#panelTitle {
    color: #b8b8b8;
    font-size: 11px;
    padding: 2px 4px;
}
"""

# Test run: green in every theme, grey only while it can't be used.
_RUN_QSS = """
QToolBar#viewerToolbar QToolButton[run="true"]:enabled {
    background-color: #2e8b45;
    color: #ffffff;
}
QToolBar#viewerToolbar QToolButton[run="true"]:enabled:hover {
    background-color: #37a553;
}
QToolBar#viewerToolbar QToolButton[run="true"]:enabled:pressed {
    background-color: #256f37;
}
"""

# Windows' native style colours QMenu popups and selections by the system's light or dark mode and
# not by QPalette. These colour overrides make "bright" use its palette.
_BRIGHT_MENU_QSS = _BASE_QSS + """
QToolBar#viewerToolbar QToolButton[mode="true"]:checked {
    background-color: #cce4f7;
}
QMenu {
    background-color: #ffffff;
    color: #202020;
}
QMenu::item:selected {
    background-color: #3399ff;
    color: #ffffff;
}
QTreeView::item:selected, QListView::item:selected, QTableView::item:selected {
    background-color: #3399ff;
    color: #ffffff;
}
QTreeView::item:hover, QListView::item:hover, QTableView::item:hover {
    background-color: #f0f0f2;
}
"""

# --- grey (Serious Editor) ------------------------------------------------

# Serious Editor (Croteam's MFC level editor) as it runs today: classic
# 3D controls in the Windows system colours (COLOR_3DFACE etc.), the MS Sans
# Serif dialog font, flat toolbars, a white menu bar, sunken status panes.
# Colours sampled from a screenshot of it.
_GREY = {
    "face": "#f0f0f0",  # COLOR_3DFACE
    "light": "#ffffff",  # COLOR_3DHILIGHT: bevel top-left
    "midlight": "#e3e3e3",  # COLOR_3DLIGHT
    "dark": "#a0a0a0",  # COLOR_3DSHADOW: bevel bottom-right, grey text
    "shadow": "#696969",  # COLOR_3DDKSHADOW
    "select": "#0078d7",  # COLOR_HIGHLIGHT
    "tip": "#ffffe1",  # COLOR_INFOBK
    "menu_hover": "#91c9f7",
    "bar_hover": "#e5f3ff",
    "bar_hover_line": "#cce8ff",
}
# MS Sans Serif's TrueType cut; what MFC dialogs get on current Windows.
_GREY_FONT = ("Microsoft Sans Serif", 8)
_GREY_MENU_FONT = '"Segoe UI"'

_SUNKEN = f"{_GREY['dark']} {_GREY['light']} {_GREY['light']} {_GREY['dark']}"
_RAISED = f"{_GREY['light']} {_GREY['dark']} {_GREY['dark']} {_GREY['light']}"

# Bevels, tree +/- boxes, tabs and frames come from Qt's "Windows" style;
# this covers what it can't: menus, flat toolbars, status panes, captions.
_GREY_QSS = f"""
QMenuBar {{
    background-color: #ffffff;
    font-family: {_GREY_MENU_FONT};
    font-size: 9pt;
}}
QMenuBar::item {{
    background-color: transparent;
    border: 1px solid transparent;
    padding: 2px 6px;
    margin: 0px;
}}
QMenuBar::item:selected {{
    background-color: {_GREY["bar_hover"]};
    border-color: {_GREY["bar_hover_line"]};
}}
QMenuBar::item:pressed {{
    background-color: {_GREY["bar_hover_line"]};
    border-color: #99d1ff;
}}
QMenu {{
    background-color: #f2f2f2;
    border: 1px solid #cccccc;
    font-family: {_GREY_MENU_FONT};
    font-size: 9pt;
    padding: 2px;
}}
QMenu::item {{
    background: transparent;
    padding: 3px 24px 3px 26px;
}}
QMenu::item:selected {{
    background-color: {_GREY["menu_hover"]};
    color: #000000;
}}
QMenu::item:disabled {{
    color: #6d6d6d;
}}
QMenu::separator {{
    height: 1px;
    background: #d7d7d7;
    margin: 3px 2px 3px 26px;
}}
QToolTip {{
    background-color: {_GREY["tip"]};
    color: #000000;
    border: 1px solid #000000;
    padding: 1px 2px;
}}

/* flat MFC toolbars: bare icons, raised on hover, sunken when on */
QToolBar {{
    background-color: {_GREY["face"]};
    border: none;
    border-bottom: 1px solid {_GREY["dark"]};
    padding: 1px 2px;
    spacing: 0px;
}}
QToolBar::separator {{
    width: 2px;
    margin: 2px 3px;
    border-left: 1px solid {_GREY["dark"]};
    border-right: 1px solid {_GREY["light"]};
}}
QToolBar QToolButton {{
    background-color: transparent;
    color: #000000;
    border: 1px solid transparent;
    border-radius: 0px;
    padding: 2px 3px;
    margin: 0px;
}}
QToolBar QToolButton:hover {{
    border-color: {_RAISED};
}}
QToolBar QToolButton:pressed, QToolBar QToolButton:checked {{
    background-color: #fafafa;
    border-color: {_SUNKEN};
    padding: 3px 2px 1px 4px;
}}
QToolBar QToolButton:disabled {{
    color: {_GREY["dark"]};
}}
QToolBar#viewerToolbar {{
    background-color: {_GREY["face"]};
    border-bottom: 1px solid {_GREY["dark"]};
}}
QToolBar#viewerToolbar QToolButton[mode="true"]:checked {{
    background-color: #ffffff;
}}
QLabel#viewerOverlay {{
    background-color: transparent;
    border: none;
    padding: 2px 4px;
}}
QLabel#panelTitle {{
    color: #000000;
    padding: 3px 2px 1px 2px;
}}

/* status bar: message bare on the left, sunken panes on the right */
QStatusBar {{
    background-color: {_GREY["face"]};
}}
QStatusBar::item {{
    border: 1px solid;
    border-color: {_SUNKEN};
}}
QStatusBar QLabel {{
    padding: 0px 3px;
}}
"""


def _grey_palette():
    g = _GREY
    p = QPalette()
    R = QPalette.ColorRole
    for role, colour in (
        (R.Window, g["face"]),
        (R.Button, g["face"]),
        (R.WindowText, "#000000"),
        (R.ButtonText, "#000000"),
        (R.Text, "#000000"),
        (R.Base, "#ffffff"),
        (R.AlternateBase, "#f7f7f7"),
        (R.Light, g["light"]),
        (R.Midlight, g["midlight"]),
        (R.Mid, g["dark"]),
        (R.Dark, g["dark"]),
        (R.Shadow, g["shadow"]),
        (R.Highlight, g["select"]),
        (R.HighlightedText, "#ffffff"),
        (R.ToolTipBase, g["tip"]),
        (R.ToolTipText, "#000000"),
        (R.PlaceholderText, "#6d6d6d"),
        (R.Link, "#0066cc"),
        (R.LinkVisited, "#800080"),
    ):
        p.setColor(role, QColor(colour))
    D = QPalette.ColorGroup.Disabled
    # Classic disabled text: 3D shadow grey with a white emboss.
    for role in (R.Text, R.WindowText, R.ButtonText):
        p.setColor(D, role, QColor(g["dark"]))
    p.setColor(D, R.Base, QColor(g["face"]))
    p.setColor(QPalette.ColorGroup.Inactive, R.Highlight, QColor(g["select"]))
    p.setColor(QPalette.ColorGroup.Inactive, R.HighlightedText, QColor("#ffffff"))
    return p


_classic = None


def _classic_style():
    """Qt's "Windows" style, but a drop-down list's field is white like an
    edit box (Windows draws CBS_DROPDOWNLIST that way); Qt fills it with the
    button face. The arrow button keeps the face."""
    global _classic
    from PyQt6.QtWidgets import QProxyStyle, QStyle, QStyleOptionComboBox

    class ClassicStyle(QProxyStyle):
        def drawComplexControl(self, control, option, painter, widget=None):
            if control == QStyle.ComplexControl.CC_ComboBox and not option.editable:
                field = QStyleOptionComboBox(option)
                field.palette = QPalette(option.palette)
                for group in (
                    QPalette.ColorGroup.Active,
                    QPalette.ColorGroup.Inactive,
                    QPalette.ColorGroup.Disabled,
                ):
                    field.palette.setColor(
                        group, QPalette.ColorRole.Button, option.palette.color(group, QPalette.ColorRole.Base)
                    )
                field.subControls = option.subControls & ~QStyle.SubControl.SC_ComboBoxArrow
                super().drawComplexControl(control, field, painter, widget)
                arrow = QStyleOptionComboBox(option)
                arrow.subControls = option.subControls & QStyle.SubControl.SC_ComboBoxArrow
                super().drawComplexControl(control, arrow, painter, widget)
                return
            super().drawComplexControl(control, option, painter, widget)

    # A reference is kept here, because Qt owns the C++ object but the Python overrides belong to
    # this one.
    _classic = ClassicStyle(QStyleFactory.create("windows"))
    return _classic


def _grey_toolbars(app, on):
    """Under grey, text-under-icon toolbars become one compact MFC row:
    16px icon, caption beside it. Restored when leaving grey."""
    from PyQt6.QtCore import QSize
    from PyQt6.QtWidgets import QToolBar

    for bar in app.allWidgets():
        if not isinstance(bar, QToolBar) or bar.objectName() == VIEWER_TOOLBAR:
            continue
        saved = bar.property("_greySaved")
        if on and saved is None:
            if bar.toolButtonStyle() != Qt.ToolButtonStyle.ToolButtonTextUnderIcon:
                continue
            bar.setProperty("_greySaved", (bar.toolButtonStyle(), QSize(bar.iconSize())))
            bar.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
            bar.setIconSize(QSize(16, 16))
        elif not on and saved is not None:
            bar.setToolButtonStyle(saved[0])
            bar.setIconSize(saved[1])
            bar.setProperty("_greySaved", None)


# --- modern ---------------------------------------------------------------


# The greys of each modern theme, by what they are for.
_GREYS = {
    "modern": {
        "ground": "#111111",  # the window behind everything
        "panel": "#161616",  # a pane: tree, list, editor
        "card": "#1c1c1c",  # a raised block inside a pane
        "raised": "#232323",  # a control's own face
        "hover": "#2a2a2a",
        "line": "#2a2a2a",  # borders
        "line_strong": "#3c3c3c",  # borders that must be seen: splitters
        "text": "#e8e8e8",
        "dim": "#8c8c8c",  # captions
        "faint": "#5a5a5a",  # disabled
    },
    "modern_bright": {
        "ground": "#f3f3f4",
        "panel": "#ffffff",
        "card": "#fafafa",
        "raised": "#ffffff",
        "hover": "#ebebed",
        "line": "#e0e0e3",
        "line_strong": "#c4c4ca",
        "text": "#1c1c1e",
        "dim": "#6c6c72",
        "faint": "#a8a8ae",
    },
    # Pink, with yellow as the second colour: alternating rows, the played part of a seek bar, a
    # waveform. The neutral colours are slightly warm, to match the pink.
    "modern_pink": {
        "ground": "#fcdce9",  # a pink you can see, not an off-white
        "panel": "#fff4f8",
        "card": "#ffeec2",  # the custard
        "raised": "#fffafc",
        "hover": "#fbcede",
        "line": "#f3b9d1",
        "line_strong": "#e07ba7",
        "text": "#3f1d2b",
        "dim": "#8a4a63",
        "faint": "#c986a2",
    },
    "modern_berry": {
        "ground": "#190f20",
        "panel": "#20142a",
        "card": "#2b1a38",
        "raised": "#332044",
        "hover": "#412855",
        "line": "#462c5a",
        "line_strong": "#7d4690",
        "text": "#f5e8fb",
        "dim": "#b797c8",
        "faint": "#745c85",
    },
}

# Not a modern theme (it has no modern stylesheet), but colours() supports it, so that the piano
# roll and the waveform match it.
_OTHER_COLOURS = {
    "grey": {
        "ground": "#f0f0f0",
        "panel": "#ffffff",
        "card": "#f0f0f0",
        "raised": "#f0f0f0",
        "hover": "#e5f3ff",
        "line": "#a0a0a0",
        "line_strong": "#696969",
        "text": "#000000",
        "dim": "#6d6d6d",
        "faint": "#a0a0a0",
    }
}

# A theme can have its own accent; the others use ACCENT above.
_ACCENTS = {"modern_pink": "#e2447d", "modern_berry": "#e85aa8", "grey": "#0078d7"}
# The second colour, for themes that have one - see colours()["accent2"]. Otherwise it is the
# accent.
_ACCENTS_2 = {"modern_pink": "#f5b31a", "modern_berry": "#f0b84a"}

# A 3D view's ground, per theme.
_VIEW_GROUND = {
    "modern": (0.0, 0.0, 0.0),
    "modern_bright": (0.9, 0.9, 0.92),
    "modern_pink": (0.94, 0.9, 0.92),
    "modern_berry": (0.07, 0.05, 0.1),
    "grey": (0.3, 0.3, 0.3),
}

# The themes in colours() with dark text on a light background. Listed by name, because the list
# also sets the shading direction of widgets that are not painted by this module.
_BRIGHT_MODERN = {"modern": False, "modern_bright": True, "modern_pink": True, "modern_berry": False, "grey": True}


def _mix(a, b, t):
    """`a` moved `t` of the way to `b`, as #rrggbb."""
    a, b = QColor(a), QColor(b)
    return QColor(
        round(a.red() + (b.red() - a.red()) * t),
        round(a.green() + (b.green() - a.green()) * t),
        round(a.blue() + (b.blue() - a.blue()) * t),
    ).name()


def _rgba(colour, alpha):
    """`colour` with `alpha` (0-255), as a QSS rgba()."""
    q = QColor(colour)
    return f"rgba({q.red()}, {q.green()}, {q.blue()}, {alpha})"


def colours(name=None):
    """{role: "#rrggbb"} for a modern theme - its greys and ACCENT, with what
    ACCENT implies: a hover shade, a selection tint, and text that reads on
    it. The current theme's by default; "modern"'s under a classic one."""
    name = name or _current_theme
    if name not in _GREYS and name not in _OTHER_COLOURS:
        name = "modern"
    c = dict(_GREYS.get(name) or _OTHER_COLOURS[name])
    wanted = _ACCENTS.get(name, ACCENT)
    accent = QColor(wanted) if QColor(wanted).isValid() else QColor("#f28c28")
    bright = _BRIGHT_MODERN.get(name, False)
    c["accent"] = accent.name()
    c["accent_hover"] = _mix(c["accent"], "#000000" if bright else "#ffffff", 0.15)
    # A selected row: the accent, faint, over the pane.
    c["accent_dim"] = _mix(c["panel"], c["accent"], 0.18 if bright else 0.22)
    # A row under the mouse. Deliberately far weaker than accent_dim:
    # at the same strength the two are indistinguishable at a glance
    # and a list looks like it has two rows selected.
    c["row_hover"] = _mix(c["panel"], c["text"], 0.06)
    second = _ACCENTS_2.get(name)
    c["accent2"] = QColor(second).name() if second and QColor(second).isValid() else c["accent"]
    luminance = (0.299 * accent.red() + 0.587 * accent.green() + 0.114 * accent.blue()) / 255
    c["accent_text"] = "#141414" if luminance > 0.55 else "#ffffff"
    return c


def _glyphs(name, c):
    """{glyph: path} of the PNGs the stylesheet needs, drawn in `c`'s colours."""
    folder = os.path.join(tempfile.gettempdir(), "tomba2edit-theme", name)
    os.makedirs(folder, exist_ok=True)
    paths = {}

    def image(glyph, width, height, draw):
        path = os.path.join(folder, f"{glyph}.png")
        picture = QImage(width, height, QImage.Format.Format_ARGB32)
        picture.fill(Qt.GlobalColor.transparent)
        painter = QPainter(picture)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        draw(painter)
        painter.end()
        picture.save(path)
        paths[glyph] = path.replace("\\", "/")

    def stroke(colour, width=2.6):
        pen = QPen(QColor(colour), width)
        pen.setCapStyle(Qt.PenCapStyle.RoundCap)
        pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
        return pen

    def polyline(points, colour, width=2.6):
        def draw(painter):
            painter.setPen(stroke(colour, width))
            painter.drawPolyline([QPointF(x, y) for x, y in points])

        return draw

    # Chevrons and a tick, drawn at 2x and shown at 7-9 px.
    for suffix, colour in (("", c["dim"]), ("_hot", c["text"])):
        image("down" + suffix, 18, 18, polyline(((3, 6), (9, 12), (15, 6)), colour))
        image("up" + suffix, 18, 18, polyline(((3, 12), (9, 6), (15, 12)), colour))
    image("tick", 18, 18, polyline(((3.5, 9.5), (7.5, 13.5), (14.5, 5)), c["accent_text"]))

    # Tree lines. Stretched over the branch cell as border-images, so they
    # are drawn on a 20x20 grid with the line through the middle; a 1px
    # line stays 1px because the cell is about that size.
    line = QColor(c["line_strong"])
    size, mid = 20, 10

    def lines(*segments):
        def draw(painter):
            painter.setRenderHint(QPainter.RenderHint.Antialiasing, False)
            painter.setPen(QPen(line, 1))
            for x1, y1, x2, y2 in segments:
                painter.drawLine(x1, y1, x2, y2)

        return draw

    image("vline", size, size, lines((mid, 0, mid, size)))
    image("branch_more", size, size, lines((mid, 0, mid, size), (mid, mid, size, mid)))
    image("branch_end", size, size, lines((mid, 0, mid, mid), (mid, mid, size, mid)))

    # An expandable row's arrow, on a disc of the pane's colour so a line
    # running behind it doesn't cross it.
    def arrow(points, with_line):
        def draw(painter):
            if with_line:
                lines(*with_line)(painter)
                painter.setRenderHint(QPainter.RenderHint.Antialiasing)
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor(c["panel"]))
            painter.drawEllipse(QRectF(mid - 6, mid - 6, 12, 12))
            painter.setPen(stroke(c["dim"], 1.6))
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawPolyline([QPointF(x, y) for x, y in points])

        return draw

    closed = ((mid - 2, mid - 4), (mid + 2, mid), (mid - 2, mid + 4))
    opened = ((mid - 4, mid - 2), (mid, mid + 2), (mid + 4, mid - 2))
    image("closed", size, size, arrow(closed, ()))
    image("open", size, size, arrow(opened, ()))
    image("closed_more", size, size, arrow(closed, ((mid, 0, mid, size),)))
    image("open_more", size, size, arrow(opened, ((mid, 0, mid, size),)))
    image("closed_end", size, size, arrow(closed, ((mid, 0, mid, mid),)))
    image("open_end", size, size, arrow(opened, ((mid, 0, mid, mid),)))

    # Splitter grips: three dots along the handle.
    # On the handle's own grey, so in the page's colour to stand out.
    image("grip_vertical_bar", 4, 32, _grip(c["ground"], vertical=True))
    image("grip_horizontal_bar", 32, 4, _grip(c["ground"], vertical=False))
    return paths


def _grip(colour, vertical):
    """Three dots down (vertical) or across a splitter handle."""

    def draw(painter):
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(colour))
        for n in range(3):
            centre = 6 + n * 10
            x, y = (2, centre) if vertical else (centre, 2)
            painter.drawEllipse(QRectF(x - 1.6, y - 1.6, 3.2, 3.2))

    return draw


def _modern_qss(name):
    c = colours(name)
    g = _glyphs(name, c)
    return f"""
* {{
    font-family: "Segoe UI", "Inter", "Helvetica Neue", Arial, sans-serif;
    font-size: 12px;
    color: {c["text"]};
    outline: 0;
}}
QMainWindow, QDialog {{
    background-color: {c["ground"]};
}}
QWidget {{
    background-color: {c["ground"]};
    selection-background-color: {c["accent_dim"]};
    selection-color: {c["text"]};
}}
QToolTip {{
    background-color: {c["raised"]};
    color: {c["text"]};
    border: 1px solid {c["line_strong"]};
    border-radius: 6px;
    padding: 6px 8px;
}}

/* menus */
QMenuBar {{
    background-color: {c["ground"]};
    border-bottom: 1px solid {c["line"]};
    padding: 2px 6px;
}}
QMenuBar::item {{
    background: transparent;
    color: {c["dim"]};
    padding: 5px 10px;
    margin: 2px 1px;
    border-radius: 12px;
}}
QMenuBar::item:selected, QMenuBar::item:pressed {{
    background-color: {c["hover"]};
    color: {c["text"]};
}}
QMenu {{
    background-color: {c["card"]};
    border: 1px solid {c["line_strong"]};
    border-radius: 8px;
    padding: 5px;
}}
QMenu::item {{
    background: transparent;
    padding: 6px 22px 6px 12px;
    border-radius: 5px;
}}
QMenu::item:selected {{
    background-color: {c["hover"]};
}}
QMenu::item:disabled {{
    color: {c["faint"]};
}}
QMenu::separator {{
    height: 1px;
    background: {c["line"]};
    margin: 5px 8px;
}}
QMenu::indicator {{
    width: 12px;
    height: 12px;
    margin-left: 4px;
}}
QMenu::indicator:checked {{
    background-color: {c["accent"]};
    border-radius: 6px;
}}

/* tabs: pills, the chosen one in the accent */
QTabWidget::pane {{
    border: none;
    border-top: 1px solid {c["line"]};
    background: {c["ground"]};
}}
QTabBar {{
    background: transparent;
    qproperty-drawBase: 0;
}}
QTabBar::tab {{
    background: transparent;
    color: {c["dim"]};
    font-weight: 600;
    padding: 6px 14px;
    margin: 5px 2px;
    border-radius: 13px;
    min-width: 20px;
}}
QTabBar::tab:hover {{
    background-color: {c["hover"]};
    color: {c["text"]};
}}
QTabBar::tab:selected {{
    background-color: {c["accent"]};
    color: {c["accent_text"]};
}}
QTabBar::scroller {{
    width: 36px;
}}
QTabBar QToolButton {{
    background-color: {c["raised"]};
    border: 1px solid {c["line"]};
    border-radius: 6px;
}}

/* buttons */
QPushButton {{
    background-color: {c["raised"]};
    color: {c["text"]};
    border: 1px solid {c["line"]};
    border-radius: 6px;
    padding: 5px 12px;
    min-height: 16px;
}}
QPushButton:hover {{
    background-color: {c["hover"]};
    border-color: {c["line_strong"]};
}}
QPushButton:pressed {{
    background-color: {c["card"]};
}}
QPushButton:checked {{
    background-color: {c["raised"]};
    border-bottom: 2px solid {c["accent"]};
}}
QPushButton:default {{
    border-color: {c["accent"]};
    color: {c["accent"]};
}}
QPushButton:disabled {{
    color: {c["faint"]};
    background-color: {c["card"]};
    border-color: {c["card"]};
}}
/* a player's glyph button (formats/audio/transport_icons.py): square, round */
QPushButton[themeGlyph] {{
    padding: 4px;
    border-radius: 15px;
    min-width: 22px;
    min-height: 22px;
}}
QPushButton[themeGlyph="play"], QPushButton[themeGlyph="pause"],
QToolButton[themeGlyph="play"], QToolButton[themeGlyph="pause"],
QToolButton[themeGlyph="play"]:checked, QToolButton[themeGlyph="pause"]:checked {{
    background-color: {c["accent"]};
    border-color: {c["accent"]};
}}
QPushButton[themeGlyph="play"]:hover, QPushButton[themeGlyph="pause"]:hover,
QToolButton[themeGlyph="play"]:hover, QToolButton[themeGlyph="pause"]:hover {{
    background-color: {c["accent_hover"]};
    border-color: {c["accent_hover"]};
}}
QToolButton {{
    background-color: transparent;
    color: {c["text"]};
    border: 1px solid transparent;
    border-radius: 6px;
    padding: 4px 6px;
}}
QToolButton:hover {{
    background-color: {c["hover"]};
    border-color: {c["line"]};
}}
QToolButton:checked {{
    background-color: {c["raised"]};
    border-color: {c["line"]};
    border-bottom: 2px solid {c["accent"]};
}}
/* zoom controls stand on a picture or in a group box: neither shows a see-through button */
QWidget#zoomButtons QToolButton {{
    background-color: {c["raised"]};
    border: 1px solid {c["line"]};
    padding: 0px;
    font-weight: 600;
}}
QWidget#zoomButtons QToolButton:hover {{
    background-color: {c["hover"]};
    border-color: {c["line_strong"]};
}}
QToolButton:disabled {{
    color: {c["faint"]};
}}
QToolBar {{
    background-color: {c["ground"]};
    border: none;
    border-bottom: 1px solid {c["line"]};
    spacing: 4px;
    padding: 3px;
}}
QToolBar::separator {{
    background: {c["line"]};
    width: 1px;
    margin: 4px 6px;
}}

/* fields */
QLineEdit, QComboBox, QPlainTextEdit, QTextEdit {{
    background-color: {c["panel"]};
    color: {c["text"]};
    border: 1px solid {c["line"]};
    border-radius: 6px;
    padding: 4px 8px;
    min-height: 18px;
    selection-background-color: {c["accent"]};
    selection-color: {c["accent_text"]};
}}
/* spin boxes sit in tight form rows: less padding, or the digits clip */
QAbstractSpinBox, QSpinBox, QDoubleSpinBox {{
    background-color: {c["panel"]};
    color: {c["text"]};
    border: 1px solid {c["line"]};
    border-radius: 6px;
    padding: 1px 4px 1px 8px;
    min-height: 20px;
    selection-background-color: {c["accent"]};
    selection-color: {c["accent_text"]};
}}
QLineEdit:hover, QSpinBox:hover, QDoubleSpinBox:hover, QComboBox:hover,
QPlainTextEdit:hover, QTextEdit:hover {{
    border-color: {c["line_strong"]};
}}
QLineEdit:focus, QSpinBox:focus, QDoubleSpinBox:focus, QComboBox:focus,
QPlainTextEdit:focus, QTextEdit:focus {{
    border-color: {c["accent"]};
}}
QLineEdit:disabled, QSpinBox:disabled, QDoubleSpinBox:disabled,
QComboBox:disabled {{
    color: {c["faint"]};
    background-color: {c["ground"]};
}}
QComboBox {{
    padding-right: 22px;
}}
QComboBox::drop-down {{
    border: none;
    width: 20px;
}}
QComboBox::down-arrow {{
    image: url({g["down"]});
    width: 9px;
    height: 9px;
    margin-right: 8px;
}}
QComboBox::down-arrow:hover, QComboBox::down-arrow:on {{
    image: url({g["down_hot"]});
}}
QComboBox {{
    combobox-popup: 0;
}}
/* the pickers that choose what a whole tab shows: accent-edged, bold */
QComboBox#prominentPicker {{
    background-color: {c["raised"]};
    border: 1px solid {c["line_strong"]};
    font-weight: 600;
}}
QComboBox#prominentPicker:hover {{
    border-color: {c["accent"]};
}}
QComboBox#prominentPicker:disabled {{
    border-color: {c["line"]};
    background-color: {c["ground"]};
}}
QLabel#prominentPickerLabel {{
    color: {c["dim"]};
    font-weight: 600;
}}
QComboBoxPrivateContainer {{
    background-color: {c["card"]};
    border: 1px solid {c["line_strong"]};
}}
QComboBox QAbstractItemView {{
    background-color: {c["card"]};
    border: 1px solid {c["line_strong"]};
    border-radius: 6px;
    padding: 4px;
    selection-background-color: {c["hover"]};
    selection-color: {c["text"]};
}}
QSpinBox::up-button, QSpinBox::down-button,
QDoubleSpinBox::up-button, QDoubleSpinBox::down-button {{
    border: none;
    background: transparent;
    width: 16px;
}}
QSpinBox::up-arrow, QDoubleSpinBox::up-arrow {{
    image: url({g["up"]});
    width: 7px;
    height: 7px;
}}
QSpinBox::down-arrow, QDoubleSpinBox::down-arrow {{
    image: url({g["down"]});
    width: 7px;
    height: 7px;
}}
QSpinBox::up-arrow:hover, QDoubleSpinBox::up-arrow:hover {{
    image: url({g["up_hot"]});
}}
QSpinBox::down-arrow:hover, QDoubleSpinBox::down-arrow:hover {{
    image: url({g["down_hot"]});
}}
QSpinBox::up-arrow:disabled, QDoubleSpinBox::up-arrow:disabled,
QSpinBox::down-arrow:disabled, QDoubleSpinBox::down-arrow:disabled {{
    image: none;
}}
QCheckBox, QRadioButton {{
    background: transparent;
    spacing: 7px;
}}
QCheckBox::indicator, QRadioButton::indicator {{
    width: 14px;
    height: 14px;
    border: 1px solid {c["line_strong"]};
    background-color: {c["panel"]};
}}
QCheckBox::indicator {{
    border-radius: 4px;
}}
QRadioButton::indicator {{
    border-radius: 8px;
}}
QCheckBox::indicator:checked, QRadioButton::indicator:checked {{
    background-color: {c["accent"]};
    border-color: {c["accent"]};
}}
QCheckBox::indicator:checked {{
    image: url({g["tick"]});
}}
QSlider::groove:horizontal {{
    height: 4px;
    background: {c["line"]};
    border-radius: 2px;
}}
QSlider::sub-page:horizontal {{
    background: {c["accent"]};
    border-radius: 2px;
}}
QSlider::handle:horizontal {{
    background: {c["text"]};
    width: 12px;
    height: 12px;
    margin: -4px 0;
    border-radius: 6px;
}}
QProgressBar {{
    background-color: {c["panel"]};
    border: 1px solid {c["line"]};
    border-radius: 6px;
    text-align: center;
    color: {c["dim"]};
}}
QProgressBar::chunk {{
    background-color: {c["accent"]};
    border-radius: 5px;
}}

/* lists, trees, tables: a pane with rows that light up */
QTreeView, QListView, QTableView, QTreeWidget, QListWidget, QTableWidget {{
    background-color: {c["panel"]};
    alternate-background-color: {c["card"]};
    border: 1px solid {c["line"]};
    border-radius: 8px;
    padding: 3px;
    gridline-color: {c["line"]};
}}
QTreeView::item, QListView::item, QTableView::item {{
    padding: 3px 4px;
    /* Transparent rather than none: the selected row draws a border,
       and without the space already reserved the text jumps a pixel
       the moment a row is clicked. */
    border: 1px solid transparent;
    border-radius: 5px;
}}
QTreeView::item:hover, QListView::item:hover, QTableView::item:hover {{
    background-color: {c["row_hover"]};
}}
QTreeView::item:selected, QListView::item:selected, QTableView::item:selected,
QTreeView::item:selected:hover, QListView::item:selected:hover,
QTableView::item:selected:hover {{
    background-color: {c["accent_dim"]};
    border-color: {c["accent"]};
    color: {c["text"]};
}}

/* tree structure lines */
QTreeView::branch {{
    background: transparent;
}}
QTreeView::branch:has-siblings:!adjoins-item {{
    border-image: url({g["vline"]}) 0;
}}
QTreeView::branch:has-siblings:adjoins-item {{
    border-image: url({g["branch_more"]}) 0;
}}
QTreeView::branch:!has-children:!has-siblings:adjoins-item {{
    border-image: url({g["branch_end"]}) 0;
}}
QTreeView::branch:has-children:!has-siblings:closed {{
    border-image: none;
    image: url({g["closed_end"]});
}}
QTreeView::branch:has-children:has-siblings:closed {{
    border-image: none;
    image: url({g["closed_more"]});
}}
QTreeView::branch:has-children:!has-siblings:open {{
    border-image: none;
    image: url({g["open_end"]});
}}
QTreeView::branch:has-children:has-siblings:open {{
    border-image: none;
    image: url({g["open_more"]});
}}

QHeaderView {{
    background-color: {c["panel"]};
    border: none;
}}
QHeaderView::section {{
    background-color: {c["panel"]};
    color: {c["dim"]};
    font-size: 11px;
    font-weight: 700;
    border: none;
    border-bottom: 1px solid {c["line"]};
    border-right: 1px solid {c["line"]};
    padding: 5px 8px;
}}
QHeaderView::section:last {{
    border-right: none;
}}
QTableCornerButton::section {{
    background-color: {c["panel"]};
    border: none;
}}

/* group boxes: a card with a small caption */
QGroupBox {{
    background-color: {c["card"]};
    border: 1px solid {c["line"]};
    border-radius: 8px;
    margin-top: 16px;
    padding: 10px 8px 8px 8px;
}}
QGroupBox::title {{
    subcontrol-origin: margin;
    subcontrol-position: top left;
    left: 4px;
    padding: 0 4px;
    color: {c["dim"]};
    font-size: 11px;
    font-weight: 700;
    background: transparent;
}}
QGroupBox QWidget {{
    background-color: transparent;
}}
QGroupBox QLineEdit, QGroupBox QAbstractSpinBox, QGroupBox QSpinBox,
QGroupBox QDoubleSpinBox, QGroupBox QComboBox, QGroupBox QPlainTextEdit,
QGroupBox QTextEdit {{
    background-color: {c["panel"]};
}}
QGroupBox QPushButton {{
    background-color: {c["raised"]};
}}
QComboBox QAbstractItemView::item:disabled {{
    color: {c["faint"]};
}}
/* the open list of a drop-down is a child of the group too, but covers what is under it */
QGroupBox QComboBoxPrivateContainer, QGroupBox QComboBox QAbstractItemView {{
    background-color: {c["card"]};
}}

QScrollArea {{
    border: none;
    background: transparent;
}}
QLabel {{
    background: transparent;
}}
QStatusBar {{
    background-color: {c["ground"]};
    color: {c["dim"]};
    border-top: 1px solid {c["line"]};
}}
QStatusBar QLabel {{
    color: {c["dim"]};
    padding: 0 6px;
}}
QStatusBar::item {{
    border: none;
}}

/* splitters: a visible bar with a grip, lit when grabbed */
QSplitter::handle {{
    background-color: {c["line_strong"]};
    border-radius: 4px;
    margin: 1px;
}}
QSplitter::handle:horizontal {{
    width: 8px;
    image: url({g["grip_vertical_bar"]});
}}
QSplitter::handle:vertical {{
    height: 8px;
    image: url({g["grip_horizontal_bar"]});
}}
QSplitter::handle:hover {{
    background-color: {c["dim"]};
}}
QSplitter::handle:pressed {{
    background-color: {c["accent"]};
}}

/* scrollbars: thin, no arrows */
QScrollBar:vertical {{
    background: transparent;
    width: 10px;
    margin: 2px;
}}
QScrollBar:horizontal {{
    background: transparent;
    height: 10px;
    margin: 2px;
}}
QScrollBar::handle:vertical {{
    background: {c["line_strong"]};
    border-radius: 3px;
    min-height: 28px;
}}
QScrollBar::handle:horizontal {{
    background: {c["line_strong"]};
    border-radius: 3px;
    min-width: 28px;
}}
QScrollBar::handle:hover {{
    background: {c["dim"]};
}}
QScrollBar::add-line, QScrollBar::sub-line {{
    width: 0;
    height: 0;
}}
QScrollBar::add-page, QScrollBar::sub-page {{
    background: transparent;
}}

/* the 3D views' own chrome */
/* see-through, so the level shows behind; stacked bars sit flush */
QToolBar#viewerToolbar {{
    background-color: transparent;
    border: none;
    padding: 1px 4px;
    spacing: 2px;
}}
QToolBar#viewerToolbar QToolButton {{
    background-color: {_rgba(c["ground"], 90)};
    color: {c["text"]};
    border: 1px solid transparent;
    border-bottom: 2px solid transparent;
    border-radius: 7px;
    padding: 4px 8px;
    margin: 1px 1px;
    font-size: 11px;
}}
QToolBar#viewerToolbar QToolButton:hover {{
    background-color: {_rgba(c["hover"], 190)};
    color: {c["text"]};
}}
/* on: lifted, with an accent underline - the accent kept to a stroke */
QToolBar#viewerToolbar QToolButton:checked {{
    background-color: {_rgba(c["raised"], 170)};
    color: {c["text"]};
    border: 1px solid {_rgba(c["line"], 170)};
    border-bottom: 2px solid {c["accent"]};
}}
QToolBar#viewerToolbar QToolButton:checked:hover {{
    background-color: {_rgba(c["hover"], 210)};
}}
QToolBar#viewerToolbar QToolButton[mode="true"]:checked {{
    background-color: {_rgba(_mix(c["raised"], "#ffffff", 0.7 if is_bright() else 0.22), 235)};
}}
QLabel#viewerOverlay {{
    background-color: transparent;
    padding: 6px 8px;
    font-family: Consolas, "Cascadia Mono", monospace;
    font-size: 11px;
}}
QLabel#viewerOverlay[stacked="true"] {{
    padding: 2px 8px;
}}
QLabel#panelTitle {{
    color: {c["dim"]};
    font-size: 11px;
    font-weight: 600;
    padding: 6px 4px 3px 4px;
}}

/* The script editors - MAIN.EXE, SOP, TXT2, TXTD.

   They are set to Courier New 12pt bold in code, which is what the
   classic themes show. The universal font rule at the top of this
   sheet is a stylesheet, and a stylesheet beats setFont(), so under a
   modern theme they silently lost it and came out in the UI's own
   proportional face. That is the wrong font for the job: these boxes
   hold text on a fixed byte budget, where a space and two spaces have
   to be told apart and columns have to line up. Put it back. */
QTextEdit#{SCRIPT_EDITOR}, QPlainTextEdit#{SCRIPT_EDITOR} {{
    font-family: {SCRIPT_FONT};
    font-size: 12pt;
    font-weight: bold;
}}
"""


def _bright_palette():
    p = QPalette()
    p.setColor(QPalette.ColorRole.Window, QColor("#f0f0f0"))
    p.setColor(QPalette.ColorRole.WindowText, QColor("#202020"))
    p.setColor(QPalette.ColorRole.Base, QColor("#ffffff"))
    p.setColor(QPalette.ColorRole.AlternateBase, QColor("#f0f0f0"))
    p.setColor(QPalette.ColorRole.Text, QColor("#202020"))
    p.setColor(QPalette.ColorRole.Button, QColor("#f0f0f0"))
    p.setColor(QPalette.ColorRole.ButtonText, QColor("#202020"))
    p.setColor(QPalette.ColorRole.ToolTipBase, QColor("#ffffff"))
    p.setColor(QPalette.ColorRole.ToolTipText, QColor("#202020"))
    p.setColor(QPalette.ColorRole.Highlight, QColor("#3399ff"))
    p.setColor(QPalette.ColorRole.HighlightedText, QColor("#ffffff"))
    return p


def _modern_palette(name):
    """Under the stylesheet, for whatever draws off the palette directly -
    custom-painted widgets, native dialogs."""
    c = colours(name)
    p = QPalette()
    for role, key in (
        (QPalette.ColorRole.Window, "ground"),
        (QPalette.ColorRole.WindowText, "text"),
        (QPalette.ColorRole.Base, "panel"),
        (QPalette.ColorRole.AlternateBase, "card"),
        (QPalette.ColorRole.Text, "text"),
        (QPalette.ColorRole.Button, "raised"),
        (QPalette.ColorRole.ButtonText, "text"),
        (QPalette.ColorRole.ToolTipBase, "raised"),
        (QPalette.ColorRole.ToolTipText, "text"),
        (QPalette.ColorRole.Highlight, "accent"),
        (QPalette.ColorRole.HighlightedText, "accent_text"),
        (QPalette.ColorRole.PlaceholderText, "faint"),
        (QPalette.ColorRole.Link, "accent"),
        (QPalette.ColorRole.Mid, "line"),
        (QPalette.ColorRole.Dark, "ground"),
        (QPalette.ColorRole.Light, "line_strong"),
    ):
        p.setColor(role, QColor(c[key]))
    for role in (QPalette.ColorRole.Text, QPalette.ColorRole.WindowText, QPalette.ColorRole.ButtonText):
        p.setColor(QPalette.ColorGroup.Disabled, role, QColor(c["faint"]))
    return p


def current_theme():
    return _current_theme


def is_modern():
    return _current_theme in _GREYS


def is_bright():
    """Whether the theme in use puts dark text on a light ground."""
    return _current_theme == "bright" or _BRIGHT_MODERN.get(_current_theme, False)


def is_grey():
    return _current_theme == "grey"


def roll_colours():
    """{role: QColor-able string} for the piano roll. It is painted by hand, so it has its own
    colours, made from the theme's background and text. The base is chosen by brightness, because
    colours() gives modern greys under the classic themes.
    """
    bright = is_bright()
    # A modern theme paints the roll in its own colours; a classic one
    # borrows the modern theme of the same brightness.
    own = _current_theme in _GREYS or _current_theme in _OTHER_COLOURS
    c = colours(_current_theme if own else ("modern_bright" if bright else "modern"))
    ground = _mix(c["panel"], c["text"], 0.03)
    return {
        "ground": ground,
        "ruler": _mix(ground, c["text"], 0.10),
        # Black-key lanes: darker than a light background, lighter than a dark one.
        "lane": _mix(ground, c["text"], 0.07),
        "octave": _mix(ground, c["text"], 0.22),
        "bar": _mix(ground, c["text"], 0.24),
        "beat": _mix(ground, c["text"], 0.09),
        "mark": c["dim"],
        "text": c["dim"],
        # The playhead has its own colour and not the accent, because the accent can be close to a
        # channel's colour.
        "playhead": "#b8791a" if bright else "#e8b84b",
    }


# A 3D view's ground under the classic bright theme; the classic dark theme
# keeps each view's own dark grey. A room is always drawn on black - it is a
# room in the dark in the game too.
BRIGHT_VIEW = (0.9, 0.9, 0.92)
ROOM_VIEW = (0.0, 0.0, 0.0)


def view_background(dark=(0.1, 0.1, 0.1)):
    """(r, g, b) to clear a 3D view to: `dark` unless the background has another colour."""
    chosen = own_colours.get(background(), {}).get("ground")
    if chosen:
        return QColor(chosen).getRgbF()[:3]
    return usual_background(dark)


def usual_background(dark):
    """The same without the colours that the user has chosen."""
    if background() in PLAIN:
        return PLAIN[background()]
    if background() == "bright":
        return BRIGHT_VIEW
    return _VIEW_GROUND.get(background(), dark)


def background():
    """The theme whose background the 3D views have."""
    return _background or _OWN_BACKGROUND.get(_current_theme, _current_theme)


def set_background(app, name):
    """Give the 3D views one of BACKGROUNDS under every theme, or with "" that of the theme."""
    global _background
    _background = name if name in BACKGROUNDS else ""
    repaint_views(app)


def repaint_views(app):
    for widget in app.allWidgets():
        widget.update()


def apply_theme(app: QApplication, name: str):
    """Switches the app's palette and stylesheet. Call once at startup with
    the saved/default theme, and again whenever the user picks a
    different one from Settings > Theme."""
    global _native_palette, _native_style, _native_font, _current_theme
    global _style_in_use
    if _native_palette is None:
        _native_palette = QPalette(app.palette())
        _native_style = app.style().name() or "windows11"
        _style_in_use = _native_style
        _native_font = QFont(app.font())

    _current_theme = name if name in THEMES else DEFAULT_THEME
    # Style before palette: setStyle can reset the palette.
    # Compared by our own record: under a stylesheet app.style() is the
    # stylesheet wrapper, whose name() is empty.
    want_style = "windows" if is_grey() else _native_style
    if _style_in_use != want_style:
        _style_in_use = want_style
        app.setStyle(_classic_style() if is_grey() else QStyleFactory.create(want_style))
    app.setFont(QFont(*_GREY_FONT) if is_grey() else _native_font)
    if is_grey():
        app.setPalette(_grey_palette())
        app.setStyleSheet(_GREY_QSS + _RUN_QSS)
    elif is_modern():
        app.setPalette(_modern_palette(_current_theme))
        app.setStyleSheet(_modern_qss(_current_theme) + _RUN_QSS)
    elif _current_theme == "bright":
        app.setPalette(_bright_palette())
        app.setStyleSheet(_BRIGHT_MENU_QSS + _RUN_QSS)
    else:
        app.setPalette(_native_palette)
        app.setStyleSheet(_BASE_QSS + _RUN_QSS)
    _grey_toolbars(app, is_grey())
    if is_grey():
        # A style switch under a stylesheet stamps a palette onto existing
        # buttons with white disabled colours. Nothing here sets a widget
        # palette itself, so drop them and let the app palette through.
        for widget in app.allWidgets():
            if widget.testAttribute(Qt.WidgetAttribute.WA_SetPalette):
                widget.setPalette(QPalette())
    # Glyph buttons are painted in the theme's colours; custom-painted
    # widgets (the level list's dots, the 3D views' grounds) read the theme
    # when they paint - so repaint both.
    from formats.audio import transport_icons

    for widget in app.allWidgets():
        glyph = widget.property(GLYPH_PROPERTY)
        if glyph:
            transport_icons.refresh(widget)
        widget.update()
