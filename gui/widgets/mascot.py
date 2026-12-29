"""Zippo, standing next to whatever the panel is telling you.

He is a 34x42 sprite from the disc, scaled only by whole numbers and never smoothed. He appears
beside the status line on Music, SFX, Movies, MAIN.EXE and TXTD, and at the bottom of the sequence
editor.
"""

import os

from PyQt6.QtCore import Qt
from PyQt6.QtGui import QPixmap
from PyQt6.QtWidgets import QHBoxLayout, QLabel, QWidget

from icons.icons import resource_path

SPRITE = (34, 42)
SCALE = 2  # values chosen in the sequence editor

# Through resource_path, so the built exe finds him in its bundle (main.spec adds the file).
_PATH = resource_path("icons/tomba/zippo.png")
# Loaded once and shared: the same few kilobytes in six panels.
_cache = {}


def pixmap(scale=SCALE):
    """Zippo at a whole-number scale, or a null pixmap if he is missing."""
    if scale in _cache:
        return _cache[scale]
    picture = QPixmap()
    if os.path.isfile(_PATH):
        loaded = QPixmap(_PATH)
        if not loaded.isNull():
            picture = loaded.scaled(
                SPRITE[0] * scale,
                SPRITE[1] * scale,
                Qt.AspectRatioMode.KeepAspectRatio,
                Qt.TransformationMode.FastTransformation,
            )
    _cache[scale] = picture
    return picture


def label(scale=SCALE, align=None):
    """Zippo as a QLabel with a fixed size.

    If the artwork is missing, the label is empty, so that the layout does not change.
    """
    holder = QLabel()
    picture = pixmap(scale)
    if not picture.isNull():
        holder.setPixmap(picture)
        holder.setFixedSize(picture.size())
    holder.setAlignment(align or (Qt.AlignmentFlag.AlignBottom | Qt.AlignmentFlag.AlignLeft))
    return holder


def beside(widget, scale=SCALE, spacing=8, stretch=True):
    """`widget` with Zippo on its left, as one widget.

    Used for a panel's status line, so that the caller only changes one addWidget call.
    """
    holder = QWidget()
    row = QHBoxLayout(holder)
    row.setContentsMargins(0, 0, 0, 0)
    row.setSpacing(spacing)
    row.addWidget(label(scale))
    row.addWidget(widget, 1 if stretch else 0)
    if not stretch:
        row.addStretch(1)
    return holder
