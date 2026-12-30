"""Mods > Mod Details: the name, author, version and description of a mod, saved with the project.

An exported patch gets a text file with them and with the disc it needs.
"""

import hashlib

from PyQt6.QtWidgets import (
    QDialog,
    QDialogButtonBox,
    QFormLayout,
    QLabel,
    QLineEdit,
    QPlainTextEdit,
    QVBoxLayout,
)
from gui.i18n import tr as _tr

FIELDS = ("title", "author", "version")


class ModDetails(QDialog):
    def __init__(self, parent, about, disc):
        super().__init__(parent)
        self.setWindowTitle(_tr("Mod Details"))
        self.resize(480, 380)
        form = QFormLayout()
        self.boxes = {}
        for key, label in zip(FIELDS, (_tr("Title:"), _tr("Author:"), _tr("Version:"))):
            self.boxes[key] = QLineEdit(about.get(key, ""))
            form.addRow(label, self.boxes[key])
        self.description = QPlainTextEdit(about.get("description", ""))
        form.addRow(_tr("Description:"), self.description)
        form.addRow(_tr("Needs the disc:"), QLabel(disc))
        note = QLabel(_tr("Export Patch writes these details to a text file next to the patch."))
        note.setWordWrap(True)
        box = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        box.accepted.connect(self.accept)
        box.rejected.connect(self.reject)
        layout = QVBoxLayout(self)
        layout.addLayout(form)
        layout.addWidget(note)
        layout.addWidget(box)

    def about(self):
        out = {key: box.text().strip() for key, box in self.boxes.items()}
        out["description"] = self.description.toPlainText().strip()
        return {key: value for key, value in out.items() if value}


def file_name(about):
    """The mod's title and version as a file name without an extension, or ""."""
    name = " ".join(filter(None, (about.get("title"), about.get("version"))))
    return "".join(c for c in name if c.isprintable() and c not in '<>:"/\\|?*').strip(" .")


def checksum(path):
    found = hashlib.md5()
    with open(path, "rb") as f:
        while block := f.read(1 << 22):
            found.update(block)
    return found.hexdigest()


def readme(about, patch, disc, md5):
    """The text file for a patch: English, because it goes to players and mod sites."""
    lines = [about.get("title") or patch]
    if about.get("version"):
        lines.append(f"Version {about['version']}")
    if about.get("author"):
        lines.append(f"By {about['author']}")
    if about.get("description"):
        lines += ["", about["description"]]
    tool = "xdelta UI, Delta Patcher" if patch.lower().endswith(".xdelta") else "PPF-O-Matic"
    lines += [
        "",
        "HOW TO INSTALL",
        f"1. You need your own copy of the game: {disc}.",
        f"   MD5 of the data track (.bin): {md5}",
        f"2. Apply {patch} to that file with a patch program ({tool}), or with",
        "   File > Apply Patch in Tomba2Edit: https://github.com/SiergiejW/Tomba2Edit",
        "3. Start the patched disc in an emulator.",
        "",
        "The patch contains only the changes, not the game.",
        "",
    ]
    return "\n".join(lines)
