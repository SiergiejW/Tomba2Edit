"""Small, subtle caption label placed above a tree or editor panel, so
each pane in a multi-column layout (disc tree / master-entry tree /
text editor) is visibly labeled without competing with the actual
content below it - and the status line along the bottom of a viewer,
which needs holding back from the layout."""

from PyQt6.QtWidgets import QLabel, QSizePolicy
from gui.i18n import tr as _tr


def make_panel_title(text):
    # Styled by gui/theme.py under PANEL_TITLE, so a theme switch reaches it.
    label = QLabel(_tr(text))
    label.setObjectName("panelTitle")
    return label


def make_info_label(text=""):
    """The status line at the bottom of a viewer.

    A QLabel is at least as wide as its text, so a long line would push the file tree aside. Its
    width is ignored here, and a line that is too long is cut; set_info() puts all of it in the
    tooltip.
    """
    label = QLabel(_tr(text) if text else "")
    label.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
    label.setToolTip(label.text())
    return label


def set_info(label, text):
    """Set a make_info_label()'s text, full version in the tooltip."""
    label.setText(text)
    label.setToolTip(text)
