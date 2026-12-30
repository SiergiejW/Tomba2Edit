"""A project as one file.

A .t2p is a zip of the project folder: the game's three data files, the character table, MAIN.EXE,
SOP.BIN and a manifest. Opening one unpacks it to a working folder, saving packs it again, and a
plain project folder works just as well.

The disc image is not included. The manifest identifies it so it can be found again
(disc/source_disc.py).
"""

import json
import os
import shutil
import zipfile
from gui.i18n import tr as _tr, N_

EXTENSION = ".t2p"
MANIFEST = "tomba2project.json"
FORMAT = "tomba2edit-translation-project"

FILTER = N_("Tomba 2 project (*.t2p)")

# Manifest keys for files that belong to the project, in addition to the game folder. Data that an
# editor has to keep and that is not part of TOMBA2.DAT or TOMBA2.IMG is added here, such as voice
# edits and tree names.
EXTRA_KEYS = ("main_exe", "sop_bin", "snd", "labels", "voice_index", "voice_blob", "boot_exe")

# Deflate, not store. The DAT and IMG are mostly tables and indexed artwork and compress to about
# half: a project is around 16 MB instead of 32 MB.
COMPRESSION = zipfile.ZIP_DEFLATED


class ProjectFileError(Exception):
    """Raised when a .t2p can't be read or written."""


def is_project_file(path):
    """Whether this is a Tomba2Edit project.

    Checks the contents and not the extension, so a renamed .zip also opens.
    """
    try:
        if not zipfile.is_zipfile(path):
            return False
        with zipfile.ZipFile(path) as archive:
            return MANIFEST in archive.namelist()
    except (OSError, zipfile.BadZipFile):
        return False


def read_manifest(path):
    """The manifest alone, without unpacking 32 MB to look at it."""
    try:
        with zipfile.ZipFile(path) as archive:
            with archive.open(MANIFEST) as f:
                return json.loads(f.read().decode("utf-8"))
    except KeyError:
        raise ProjectFileError(
            _tr("{0} is a zip without {1}, so it isn't a translation project.").format(
                os.path.basename(path), MANIFEST
            )
        )
    except (OSError, ValueError, zipfile.BadZipFile) as exc:
        raise ProjectFileError(_tr("{0} can't be read: {1}").format(os.path.basename(path), exc)) from exc


def members(folder, manifest):
    """[(file on disk, name inside the archive)] for one project.

    Only files the manifest names. The folder often has the disc image in it too, and that must not
    end up in a file meant for sending.
    """
    folder = os.path.abspath(folder)
    found = [(os.path.join(folder, MANIFEST), MANIFEST)]

    game = manifest.get("cd_folder") or ""
    game_dir = os.path.join(folder, game) if game else folder
    if os.path.isdir(game_dir):
        for name in sorted(os.listdir(game_dir)):
            full = os.path.join(game_dir, name)
            if os.path.isfile(full):
                inside = f"{game}/{name}" if game else name
                found.append((full, inside))

    for key in EXTRA_KEYS:
        relative = manifest.get(key)
        if not relative:
            continue
        full = os.path.join(folder, relative)
        if os.path.isfile(full):
            found.append((full, relative.replace(os.sep, "/")))
    for name in manifest.get("movies") or ():
        relative = "movies/" + os.path.basename(name)
        if os.path.isfile(os.path.join(folder, relative)):
            found.append((os.path.join(folder, relative), relative))
    for relative in manifest.get("overlays", []):
        if not isinstance(relative, str):
            raise ProjectFileError(_tr("Invalid overlay path in project manifest."))
        normalized = relative.replace("\\", "/")
        if not normalized.startswith("BIN/") or ".." in normalized.split("/") or normalized.count("/") != 1:
            raise ProjectFileError(_tr("Invalid overlay path in project manifest."))
        full = os.path.join(folder, normalized)
        if os.path.isfile(full) and all(name != normalized for _, name in found):
            found.append((full, normalized))
    return found


def pack(folder, path, manifest=None):
    """Write `folder` out as a project file, replacing what was there.

    Written beside the target and moved into place, so an interrupted
    save cannot leave a half-written project where a good one was - the
    file being overwritten is usually the only copy of the work."""
    folder = os.path.abspath(folder)
    manifest_path = os.path.join(folder, MANIFEST)
    if not os.path.isfile(manifest_path):
        raise ProjectFileError(
            _tr("{0} has no {1} in it, so it isn't a valid project.").format(folder, MANIFEST)
        )
    if manifest is None:
        try:
            with open(manifest_path, encoding="utf-8") as f:
                manifest = json.load(f)
        except (OSError, ValueError) as exc:
            raise ProjectFileError(_tr("{0} can't be read: {1}").format(MANIFEST, exc)) from exc

    temporary = path + ".writing"
    try:
        with zipfile.ZipFile(temporary, "w", COMPRESSION) as archive:
            for full, inside in members(folder, manifest):
                archive.write(full, inside)
        os.replace(temporary, path)
    except OSError as exc:
        try:
            os.remove(temporary)
        except OSError:
            pass
        raise ProjectFileError(str(exc)) from exc
    return path


def unpack(path, folder):
    """Unpack a project file into `folder`, which is emptied first.

    Returns its manifest. Entry names are checked, because a zip can contain paths outside the
    target folder.
    """
    manifest = read_manifest(path)
    folder = os.path.abspath(folder)
    if os.path.isdir(folder):
        shutil.rmtree(folder, ignore_errors=True)
    os.makedirs(folder, exist_ok=True)
    try:
        with zipfile.ZipFile(path) as archive:
            for member in archive.namelist():
                if member.endswith("/"):
                    continue
                target = os.path.abspath(os.path.join(folder, member))
                if os.path.commonpath((folder, target)) != folder:
                    raise ProjectFileError(
                        _tr(
                            "{0} contains a path outside the target folder ({1}), so it was not "
                            "unpacked."
                        ).format(os.path.basename(path), member)
                    )
                os.makedirs(os.path.dirname(target), exist_ok=True)
                with archive.open(member) as source, open(target, "wb") as out:
                    shutil.copyfileobj(source, out)
    except (OSError, zipfile.BadZipFile) as exc:
        raise ProjectFileError(
            _tr("{0} couldn't be unpacked: {1}").format(os.path.basename(path), exc)
        ) from exc
    return manifest


def game_folder(folder, manifest=None):
    """The folder with the game's files inside an unpacked project.

    The manifest contains its name, because version 1 projects used CD and later ones do not. The
    fallbacks are for a manifest without the name, and for a folder that is not a project.
    """
    if manifest is None:
        try:
            with open(os.path.join(folder, MANIFEST), encoding="utf-8") as f:
                manifest = json.load(f)
        except (OSError, ValueError):
            manifest = {}
    names = [manifest.get("cd_folder"), _tr("Tomba 2 Game Files"), "CD", ""]
    for name in names:
        if name is None:
            continue
        candidate = os.path.join(folder, name) if name else folder
        if os.path.isfile(os.path.join(candidate, "TOMBA2.DAT")):
            return candidate
    return None
