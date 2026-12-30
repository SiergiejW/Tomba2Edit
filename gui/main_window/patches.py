"""File > Export Patch and Apply Patch: sharing a mod without the game's files."""

import os
import shutil

from PyQt6.QtWidgets import QFileDialog, QMessageBox
from disc import patch_writer, source_disc, variant_import
from formats.archive import bin_writer
from gui.dialogs import mod_details
from gui.dialogs.task_progress import run_task
from gui.i18n import N_, tr as _tr

EXPORT_FILTER = N_("xdelta patch (*.xdelta);;PPF patch (*.ppf)")
APPLY_FILTER = N_("Patch (*.xdelta *.vcdiff *.ppf);;All files (*)")


def apply_patch(patch, base, target, check=True, progress=None):
    """Write `target`, the disc track `base` (a cue sheet or a track) with `patch` applied, with its
    cue sheet and audio. Returns the path of the disc to open."""
    track = source_disc.data_track(base)
    if source_disc.same_file(track, target):
        raise variant_import.VariantError(_tr("Save the patched disc under a different name."))
    with open(patch, "rb") as f:
        magic = f.read(5)
    temporary = target + ".writing"
    try:
        if magic in (b"PPF30", b"PPF20"):
            shutil.copyfile(track, temporary)
            variant_import.apply_ppf(patch, temporary, check)
        elif magic[:3] == b"\xd6\xc3\xc4":
            variant_import.apply_xdelta(patch, track, temporary, progress)
        else:
            raise variant_import.VariantError(_tr("This is not a PPF or xdelta patch."))
        os.replace(temporary, target)
    finally:
        if os.path.exists(temporary):
            os.remove(temporary)
    bin_writer.copy_audio_track(source_disc.cue_beside(track) or track, target)
    cue = os.path.splitext(target)[0] + ".cue"
    return cue if os.path.isfile(cue) else target


class PatchMixin:
    """Exporting and applying patches.

    Mixed into MainWindow and uses its attributes through self.
    """

    def edit_mod_details(self):
        """Mods > Mod Details."""
        if not getattr(self, "dat_file", None):
            QMessageBox.information(self, _tr("No disc open"), _tr("Open a Tomba! 2 disc first."))
            return
        dialog = mod_details.ModDetails(self, self.project_info.get("about") or {}, self._project_version() or "Tomba! 2")
        if dialog.exec():
            self.project_info["about"] = dialog.about()
            self._refresh_edit_status()

    def _write_readme(self, source, path):
        """A text file next to the patch at `path`: what it is and the disc it needs. Its name, or None."""
        about = self.project_info.get("about")
        if not about:
            return None
        target = os.path.splitext(path)[0] + ".txt"
        if os.path.exists(target):
            answer = QMessageBox.question(
                self, _tr("Export patch"), _tr("{0} already exists. Replace it?").format(os.path.basename(target))
            )
            if answer != QMessageBox.StandardButton.Yes:
                return None
        text = mod_details.readme(about, os.path.basename(path), self._project_version() or "Tomba! 2", mod_details.checksum(source))
        with open(target, "w", encoding="utf-8", newline="\r\n") as f:
            f.write(text)
        return target

    def export_patch(self):
        if not getattr(self, "dat_file", None):
            QMessageBox.information(self, _tr("No disc open"), _tr("Open a Tomba! 2 disc first."))
            return
        stem = mod_details.file_name(self.project_info.get("about") or {})
        stem = stem or os.path.splitext(os.path.basename(self._project_file_path or "mod"))[0]
        path, chosen = QFileDialog.getSaveFileName(self, _tr("Export patch"), stem, _tr(EXPORT_FILTER))
        if not path:
            return
        if os.path.splitext(path)[1].lower() not in (".xdelta", ".ppf"):
            path += ".ppf" if "*.ppf" in chosen else ".xdelta"
        self.export_bin(patch=path)

    def _write_patch(self, source, track, path):
        """Write the patch between two tracks and show the result."""
        title = (self.project_info.get("about") or {}).get("title") or os.path.splitext(os.path.basename(path))[0]
        try:
            run_task(
                self,
                _tr("Export patch"),
                _tr("Comparing the discs..."),
                lambda progress: patch_writer.write_patch(source, track, path, title, progress),
            )
            readme = self._write_readme(source, path)
        except (OSError, ValueError, patch_writer.PatchError, bin_writer.BinWriteError) as exc:
            QMessageBox.critical(self, _tr("Export failed"), str(exc))
            return
        text = _tr("Wrote {0} ({1:,} KB).\n\nThe patch works only with this disc: {2}.").format(
            path, max(1, os.path.getsize(path) // 1024), self._wanted_disc()
        )
        if readme:
            text += "\n\n" + _tr("The mod's details are in {0}.").format(os.path.basename(readme))
        if path.lower().endswith(".ppf") and os.path.getsize(track) > os.path.getsize(source):
            text += _tr(
                "\n\nThis mod makes the disc image longer. Some PPF tools cannot do that, and the patch "
                "contains whole game files. The xdelta format does not have these limits."
            )
        QMessageBox.information(self, _tr("Patch exported"), text)

    def apply_patch_dialog(self):
        """Ask for a patch, its original disc and a file name, and offer to open the result."""
        patch, _ = QFileDialog.getOpenFileName(self, _tr("Apply patch"), "", _tr(APPLY_FILTER))
        if not patch:
            return
        start = self.current_iso_path or self._theme_settings.value(self.DISC_SETTING, "", str)
        base, _ = QFileDialog.getOpenFileName(
            self, _tr("Select the original disc"), start or "", _tr(source_disc.FILTER)
        )
        if not base:
            return
        try:
            extension = os.path.splitext(source_disc.data_track(base))[1] or ".bin"
        except source_disc.SourceDiscError as exc:
            QMessageBox.critical(self, _tr("Couldn't open that disc"), str(exc))
            return
        stem = os.path.splitext(patch)[0] + extension
        target, _ = QFileDialog.getSaveFileName(
            self, _tr("Save patched disc image"), stem, _tr("Disc track (*{0})").format(extension)
        )
        if not target:
            return

        def run(check):
            return run_task(
                self,
                _tr("Apply patch"),
                _tr("Writing the patched disc..."),
                lambda progress: apply_patch(patch, base, target, check, progress),
            )

        try:
            try:
                disc = run(True)
            except variant_import.WrongBase as exc:
                with open(patch, "rb") as f:
                    if f.read(3) != b"PPF":
                        raise
                answer = QMessageBox.warning(
                    self,
                    _tr("That's a different disc"),
                    str(exc) + "\n\n" + _tr("The result will probably not work. Apply it anyway?"),
                    QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                    QMessageBox.StandardButton.No,
                )
                if answer != QMessageBox.StandardButton.Yes:
                    return
                disc = run(False)
        except (OSError, ValueError, IndexError, variant_import.VariantError, bin_writer.BinWriteError) as exc:
            QMessageBox.critical(self, _tr("Couldn't apply the patch"), str(exc))
            return
        answer = QMessageBox.question(
            self, _tr("Patch applied"), _tr("Wrote:\n{0}\n\nOpen this disc now?").format(disc)
        )
        if answer == QMessageBox.StandardButton.Yes:
            self.open_iso_dialog(path=disc)
