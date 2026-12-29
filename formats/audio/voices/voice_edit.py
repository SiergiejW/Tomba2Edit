"""Keeps replaced voice audio until the disc is built.

A clip is only a run of sectors, so edits are stored as {absolute sector: rebuilt bytes} and written
into a copy of the disc image by bin_writer.patch_sectors.
"""

from formats.archive import bin_writer
from formats.audio import xa
from gui.i18n import tr as _tr


class VoiceEditStore:
    def __init__(self):
        self.image = None
        self.sectors = {}  # absolute lba -> raw 2352 bytes
        # What staged sectors need written elsewhere to mean anything:
        # replaced music's new track lengths, for MAIN.EXE's table
        # (formats/audio/music/music_edit.py). JSON-shaped; saved with them.
        self.meta = {}

    def set_image(self, path):
        """Opening a different disc clears the edits, because staged sector positions are not valid
        for another image.
        """
        if path != self.image:
            self.image = path
            self.sectors.clear()
            self.meta.clear()

    def stage_clip(self, image_path, indices, samples):
        """Encode `samples` into exactly len(indices) sectors and stage them at their absolute
        positions, as voice.clip_sectors and xa.channel_map give them.

        `samples` must already have the right length, because only the GUI can ask the user about
        padding or cutting. Returns how many sectors were staged.
        """
        self.set_image(image_path)
        needed = len(indices) * xa.SAMPLES_PER_SECTOR
        if len(samples) < needed:
            samples = list(samples) + [0] * (needed - len(samples))
        else:
            samples = samples[:needed]
        state = None
        with open(image_path, "rb") as f:
            for n, lba in enumerate(indices):
                original = self.sectors.get(lba)
                if original is None:
                    f.seek(lba * xa.SECTOR)
                    original = f.read(xa.SECTOR)
                    if len(original) != xa.SECTOR:
                        raise ValueError(_tr('Sector {0} is past the end of the disc image.').format(lba))
                chunk = samples[n * xa.SAMPLES_PER_SECTOR : (n + 1) * xa.SAMPLES_PER_SECTOR]
                sector, state = xa.encode_full_sector(original, chunk, state)
                self.sectors[lba] = sector
        return len(indices)

    def count(self):
        return len(self.sectors)

    def clear(self):
        self.sectors.clear()
        self.meta.clear()

    def export(self, destination, progress=None):
        if not self.sectors:
            raise ValueError(_tr("No voice edits staged."))
        return bin_writer.patch_sectors(self.image, destination, self.sectors, progress)

    # -- keeping them in a project -------------------------------------
    #
    # Other edits end up in TOMBA2.DAT or TOMBA2.IMG, but a staged voice clip is raw sectors for
    # places on the disc image, so it needs files of its own. The sectors go into one blob with an
    # index beside it. The disc's digest is stored too, because the positions only fit that disc
    # (see disc/source_disc.py).

    def to_files(self, index_path, blob_path, disc_digest=None):
        """Write the staged sectors out. Returns how many were written."""
        import json
        import os

        order = sorted(self.sectors)
        with open(blob_path, "wb") as f:
            for lba in order:
                f.write(self.sectors[lba])
        with open(index_path, "w", encoding="utf-8") as f:
            json.dump(
                {
                    "sector_size": xa.SECTOR,
                    "disc_digest": disc_digest,
                    "image": os.path.basename(self.image or ""),
                    "sectors": order,
                    "meta": self.meta,
                },
                f,
            )
        return len(order)

    def from_files(self, index_path, blob_path, image=None, disc_digest=None):
        """Read staged sectors back in.

        Returns (loaded, rejected_reason). With a different disc nothing is loaded and the reason is
        returned, because the sectors would overwrite unrelated data in that image.
        """
        import json

        try:
            with open(index_path, encoding="utf-8") as f:
                index = json.load(f)
            with open(blob_path, "rb") as f:
                blob = f.read()
        except (OSError, ValueError) as exc:
            return 0, _tr("the staged voice couldn't be read ({0})").format(exc)

        wanted = index.get("disc_digest")
        if wanted and disc_digest and wanted != disc_digest:
            return 0, (
                _tr('it was recorded against a different disc image ({0})').format(
                    index.get('image') or 'unknown'
                )
            )

        order = index.get("sectors") or []
        size = index.get("sector_size") or xa.SECTOR
        if len(blob) < len(order) * size:
            return 0, _tr("the staged voice is truncated")

        self.image = image or self.image
        for n, lba in enumerate(order):
            self.sectors[int(lba)] = blob[n * size : (n + 1) * size]
        if isinstance(index.get("meta"), dict):
            self.meta.update(index["meta"])
        return len(order), None
