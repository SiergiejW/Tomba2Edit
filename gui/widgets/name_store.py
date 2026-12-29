"""One section of a disc's names, for a panel.

Each audio panel has one. It saves the file as soon as something is renamed, so there is no Save
button for names.
"""

from formats.audio import audio_names


class NameStore:
    """The names for one panel: load, read, rename, write back."""

    def __init__(self, section):
        self.section = section
        self.disc = None
        self._all = audio_names.load(None)

    def load(self, image_path):
        """Pick up the names belonging to the disc being opened."""
        self.disc = audio_names.disc_id(image_path)
        self._all = audio_names.load(self.disc)
        return self.disc

    def names(self):
        return self._all.get(self.section, {})

    def get(self, key):
        return self.names().get(key, "")

    def rename(self, key, name):
        """Set or clear one name and write the file. Returns its path. The file is read again first,
        because all panels write to the same one and would otherwise undo each other's changes.
        """
        self._all = audio_names.load(self.disc)
        section = self._all.setdefault(self.section, {})
        if name:
            section[key] = name
        else:
            section.pop(key, None)
        return audio_names.save(self.disc, self._all)
