"""A label whose text changes while something plays."""

from PyQt6.QtWidgets import QLabel


class SteadyLabel(QLabel):
    """Keeps its size, and only grows for a longer text. Each new text of an ordinary label makes Qt lay
    out and paint the whole window again, which took 30 ms a frame; it does not with a fixed size."""

    def setText(self, text):
        super().setText(text)
        need = self.sizeHint().expandedTo(self.minimumSize())
        if need != self.size() or self.minimumSize() != self.maximumSize():
            self.setFixedSize(need)
