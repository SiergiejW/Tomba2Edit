"""The Edit and View menus. Every editor keeps its own undo history; Edit
drives whichever one is being worked in."""

from PyQt6.QtGui import QAction
from PyQt6.QtWidgets import QLineEdit, QPlainTextEdit, QTextEdit, QWidget
from gui.i18n import tr as _tr
from gui.widgets.open_menu import stay_open


def _text_history(widget):
    """(undo, redo, can undo, can redo) of an editable text box with something to take back."""
    if isinstance(widget, QLineEdit):
        can = widget.isUndoAvailable(), widget.isRedoAvailable()
    elif isinstance(widget, (QTextEdit, QPlainTextEdit)):
        can = widget.document().isUndoAvailable(), widget.document().isRedoAvailable()
    else:
        return None
    if widget.isReadOnly() or not any(can):
        return None
    return (widget.undo, widget.redo, *can)


def _editor_history(widget):
    from formats.sprites.sprt_edit_panel import SpriteEditPanel
    from formats.text.font.font_page_view import FontPageView
    from gui.level.level_panel import LevelEditorPanel

    if isinstance(widget, LevelEditorPanel):
        history = widget.undo
        return history.undo, history.redo, bool(history.undo_stack), bool(history.redo_stack)
    if isinstance(widget, SpriteEditPanel):
        return widget.undo, None, widget.undo_button.isEnabled(), False
    if isinstance(widget, FontPageView):
        return widget.undo, None, True, False
    return None


def history_for(window):
    """The history Edit acts on: the focused text box, else the editor holding
    the focus, else the editor on screen. None where there is none."""
    focus = window.focusWidget()
    found = _text_history(focus)
    widget = focus
    while found is None and widget is not None:
        found, widget = _editor_history(widget), widget.parentWidget()
    if found is None:
        for widget in window.findChildren(QWidget):
            if widget.window() is window and widget.isVisible():
                found = _editor_history(widget)
                if found is not None:
                    break
    return found


def _action(window, menu, text, slot):
    action = QAction(text, window)
    action.triggered.connect(slot)
    menu.addAction(action)
    return action


def add_edit_menu(window):
    menu = window.menuBar().addMenu(_tr("&Edit"))

    def step(which):
        found = history_for(window)
        if found and found[which] is not None:
            found[which]()

    def clipboard(name):
        method = getattr(window.focusWidget(), name, None)
        if callable(method):
            method()

    # The keys after the tab are only shown: each editor binds its own, and a
    # second binding here would make Qt run neither.
    undo = _action(window, menu, _tr("&Undo\tCtrl+Z"), lambda: step(0))
    redo = _action(window, menu, _tr("&Redo\tCtrl+Y"), lambda: step(1))
    menu.addSeparator()
    edits = [
        (name, _action(window, menu, f"{text}\t{keys}", lambda _=False, n=name: clipboard(n)))
        for name, text, keys in (
            ("cut", "Cu&t", "Ctrl+X"),
            ("copy", "&Copy", "Ctrl+C"),
            ("paste", "&Paste", "Ctrl+V"),
            ("selectAll", _tr("Select &All"), "Ctrl+A"),
        )
    ]
    menu.addSeparator()
    view = window.level_panel.viewer
    faces = QAction(_tr("Select &Triangles and Quads"), window, checkable=True)
    faces.setToolTip(_tr("Level editor: a click selects one triangle or quad and shows its number"))
    faces.setChecked(view.face_mode)
    faces.toggled.connect(view.set_face_mode)
    menu.addAction(faces)

    def refresh():
        found = history_for(window)
        undo.setEnabled(bool(found and found[2]))
        redo.setEnabled(bool(found and found[3]))
        focus = window.focusWidget()
        read_only = bool(getattr(focus, "isReadOnly", lambda: False)())
        for name, action in edits:
            action.setEnabled(
                callable(getattr(focus, name, None)) and not (read_only and name in ("cut", "paste"))
            )

    menu.aboutToShow.connect(refresh)
    return menu


def _add(menu, *actions):
    """The level view's own actions, so a tick in the menu is what the view does."""
    for action in actions:
        action.setIconVisibleInMenu(False)  # an icon would hide the tick
        menu.addAction(action)


def add_view_menu(window):
    menu = window.menuBar().addMenu(_tr("&View"))
    panel = window.level_panel
    view = panel.viewer
    show = menu.addMenu(_tr("&Show"))
    view.animate_action.setText(_tr("&Animations"))
    weather = QAction(_tr("&Weather Effects"), window, checkable=True)
    weather.setChecked(view.show_weather)
    weather.toggled.connect(panel.set_weather)
    _add(show, view.background_action, view.sprite_action, view.marker_action, view.animate_action, weather)
    _add(menu, view.collision_menu_action)
    drawing = menu.addMenu(_tr("&Rendering"))
    drawing.setToolTipsVisible(True)
    _add(
        drawing,
        view.texture_mode_action,
        view.colours_action,
        view.wireframe_action,
        view.culling_action,
        view.origin_action,
        view.drawmap_action,
    )
    menu.addSeparator()
    _add(menu, view.camera_action)
    layouts = menu.addMenu(_tr("View &Layout"))
    layouts.setToolTipsVisible(True)
    info = layouts.addAction(_tr("Press Num 0-9 on the numeric keypad to change the view"))
    info.setEnabled(False)
    layouts.addSeparator()
    for action in view.views.actions:
        layouts.addAction(action)
    _add(menu, view.frame_action)
    menu.addSeparator()
    _add(menu, panel.gallery_action, view.info_action)
    full = _action(
        window,
        menu,
        _tr("&Full Screen"),
        lambda: window.showNormal() if window.isFullScreen() else window.showFullScreen(),
    )
    full.setShortcut("F11")
    stay_open(menu)
    return menu
