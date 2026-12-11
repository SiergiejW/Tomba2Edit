"""Boot mods (game/skip_intro.py) from the Mods menu: Boot Straight to the
Title, and Skip the Story Intro."""
import json
from pathlib import Path

from PyQt6.QtWidgets import QMessageBox

from formats.audio import voice
from formats.archive import project_file
from game import game_build, skip_intro
from gui.i18n import tr as _tr

BOOT_EXE_KEY = "boot_exe"


class SkipIntroMixin:
    def _mod_target(self, patch):
        """The project's own copy of a patched file (it may not exist yet)."""
        return Path(self._npc_project_root()) / patch.relative

    def _mod_source(self, patch, ask=True):
        """The file as the project has it, else the opened game's, else the
        source disc's (None without asking, when ask is False)."""
        target = self._mod_target(patch)
        if target.is_file():
            return target.read_bytes()
        if patch.relative.startswith("BIN/"):
            found = self.bin_file_path(patch.file)
            candidates = [Path(found)] if found else []
        else:
            cd = Path(self.dat_file).parent
            candidates = [cd.parent / patch.file, cd / patch.file]
        for path in candidates:
            if path.is_file():
                return path.read_bytes()
        if not ask:
            return None
        image = self.require_source_disc(f"read {patch.file}")
        data = voice.extract_file(image, patch.file) if image else None
        if not data:
            raise ValueError(_tr('{0} was not found in this project or on the source disc.').format(patch.file))
        return data

    def _mod_applied(self, patches):
        if not self.dat_file:
            return False
        try:
            return all(self._mod_target(p).is_file()
                       and p.is_applied(self._mod_target(p).read_bytes()) for p in patches)
        except (OSError, ValueError):
            return False

    def _applied_patches(self):
        return [p for p in skip_intro.LOGOS + skip_intro.STORY if self._mod_applied((p,))]

    def _mod_files_present(self):
        if not self.dat_file:
            return []
        return [p for p in skip_intro.LOGOS + skip_intro.STORY if self._mod_target(p).is_file()]

    def mod_overlay_files(self):
        """BIN files the boot mods keep in the project, for project save to carry."""
        return [str(self._mod_target(p)) for p in self._mod_files_present()
                if p.relative.startswith("BIN/")]

    def mod_boot_exe(self):
        """The project's copy of the boot executable, or None."""
        present = skip_intro.SCUS in self._mod_files_present()
        return str(self._mod_target(skip_intro.SCUS)) if present else None

    def mod_disc_files(self):
        """{disc file name: bytes} every applied mod needs on a built disc."""
        files = {}
        for patch in self._mod_files_present():
            data = self._mod_target(patch).read_bytes()
            # Upgrade older title patches and carry explicit retail reversions.
            files[patch.file] = patch.apply(data, patch.is_applied(data))
        return files

    def refresh_boot_mod_actions(self):
        for action, patches in ((self.skip_logos_action, skip_intro.LOGOS),
                                (self.skip_intro_action, skip_intro.STORY)):
            action.setEnabled(bool(self.dat_file))
            action.setChecked(self._mod_applied(patches))

    def toggle_skip_logos(self, on):
        self._toggle_boot_mod(skip_intro.LOGOS, on, _tr("Boot straight to the title"),
                              _tr("The game now boots straight to the title")
                              if on else _tr("The logo and opening movie are back"))

    def toggle_skip_intro(self, on):
        self._toggle_boot_mod(skip_intro.STORY, on, _tr("Skip the story intro"),
                              _tr("New Game now skips the story intro") if on else _tr("The story intro is back"))

    def _toggle_boot_mod(self, patches, on, title, done):
        try:
            if not self.dat_file:
                raise ValueError(_tr("Open a game or project first."))
            exe = getattr(self.mainexe_viewer, "exe_path", None)
            if exe and game_build.use(exe).name != "us-retail":
                raise ValueError(_tr("This mod currently requires the US retail game."))
            # Read first: an opened game folder is out of reach once the
            # working project replaces it.
            data = {p: p.apply(self._mod_source(p), on) for p in patches}
            # The other mod's files too, unchanged, so it needs no disc later.
            for p in skip_intro.LOGOS + skip_intro.STORY:
                if p not in data:
                    found = self._mod_source(p, ask=False)
                    if found is not None:
                        p.is_applied(found)
                        data[p] = found
            # Work on the project's own files, never the source disc.
            if self._npc_materialize_session() is None:
                return
            for p, payload in data.items():
                target = self._mod_target(p)
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_bytes(payload)
            self._list_mod_files(data)
        except (OSError, ValueError) as error:
            QMessageBox.warning(self, title, str(error))
            return
        finally:
            self.refresh_boot_mod_actions()
        self.statusBar().showMessage(
            done + _tr(" (in the working project; Build Disc ships it)."), 15000)

    def _list_mod_files(self, patches):
        """Name the files in the manifest, so a packed .t2p keeps them."""
        path = Path(self._npc_project_root()) / project_file.MANIFEST
        if not path.is_file():
            return
        manifest = json.loads(path.read_text(encoding="utf8"))
        for p in patches:
            if p.relative.startswith("BIN/"):
                overlays = manifest.setdefault("overlays", [])
                if p.relative not in overlays:
                    overlays.append(p.relative)
            else:
                manifest[BOOT_EXE_KEY] = p.relative
        path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf8")
