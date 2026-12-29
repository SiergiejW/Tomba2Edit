"""The questions asked when importing a voice clip.

A clip's length is fixed by the overlay's table, or by the sectors a whole channel has. A
replacement of another length has to be padded with silence or cut, and the user chooses which.
"""

from PyQt6.QtWidgets import QMessageBox
from gui.i18n import tr as _tr

_BUTTONS = QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No | QMessageBox.StandardButton.Cancel


def confirm_length(parent, have_samples, need_samples, rate=18900):
    """Ask whether to go on when the length differs. True means yes; staging then pads or cuts the
    clip (see voice_edit.VoiceEditStore.stage_clip).

    No and Cancel do the same. Cancel is there so that Escape and the window's X work.
    """
    if have_samples == need_samples:
        return True
    have_s, need_s = have_samples / rate, need_samples / rate
    if have_samples < need_samples:
        return (
            QMessageBox.question(
                parent,
                _tr("Shorter than the original"),
                _tr(
                    'The replacement is {0:.2f}s; the space on disc is {1:.2f}s. Fill the rest with silence?'
                ).format(have_s, need_s),
                _BUTTONS,
                QMessageBox.StandardButton.Cancel,
            )
            == QMessageBox.StandardButton.Yes
        )
    return (
        QMessageBox.question(
            parent,
            _tr("Longer than the original"),
            _tr(
                "The replacement is {0:.2f}s; the space on the disc is {1:.2f}s. Shorten it to "
                "fit?"
            ).format(have_s, need_s),
            _BUTTONS,
            QMessageBox.StandardButton.Cancel,
        )
        == QMessageBox.StandardButton.Yes
    )
