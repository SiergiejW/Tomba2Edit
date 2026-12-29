"""Names for the audio on the disc, one file per release.

A voice channel, a music track and a sound effect are not DAT entries, so game/labels.py cannot name
them. These names are stored under the disc's serial from SYSTEM.CNF (SCUS_944.54 for US retail), so
names for one release never show on another. Keys describe the thing itself:

    music       BGM.XA:1:2          file, channel, track
                TRACK2              the CD audio track
    dialogue    VOICE.XA:3          channel
    sfx         0:46                bank, waveform
"""

import json
import os
import re
import resources

FOLDER = "audio_names"
SECTIONS = ("music", "dialogue", "sfx")

# BOOT = cdrom:\SCUS_944.54;1
_BOOT = re.compile(rb"BOOT\s*=\s*cdrom:?\\?([A-Z0-9_.]+)\s*;", re.I)


def disc_id(image_path):
    """The serial the disc boots, or None.

    Read from SYSTEM.CNF rather than from the file name, so renamed files still get the right names.
    """
    from formats.audio.voices import voice

    try:
        cnf = voice.extract_file(image_path, "SYSTEM.CNF")
    except Exception:
        return None
    if not cnf:
        return None
    found = _BOOT.search(cnf)
    if not found:
        return None
    return found.group(1).decode("ascii", "replace").upper()


def folder():
    """Where names are written: in data/ from source, beside the exe in a build."""
    if resources.FROZEN:
        return resources.beside_app(FOLDER)
    return resources.bundled("data", FOLDER)


def bundled_folder():
    """The names shipped inside a build, or None from source, where folder() has them."""
    return resources.bundled("data", FOLDER) if resources.FROZEN else None


def path_for(disc):
    return os.path.join(folder(), f"{disc}.json")


def load(disc):
    """{section: {key: name}} for one disc, empty when there is no file."""
    empty = {name: {} for name in SECTIONS}
    if not disc:
        return empty
    # The user's own names win over the shipped ones.
    tries = [os.path.join(place, f"{disc}.json") for place in (bundled_folder(), folder()) if place]
    for path in tries:
        try:
            with open(path, encoding="utf-8") as f:
                stored = json.load(f)
        except (OSError, ValueError):
            continue
        for name in SECTIONS:
            value = stored.get(name)
            if isinstance(value, dict):
                empty[name].update({str(k): str(v) for k, v in value.items()})
    return empty


def save(disc, names):
    """Write the names back, dropping any that were cleared."""
    if not disc:
        return None
    os.makedirs(folder(), exist_ok=True)
    out = {"disc": disc}
    for name in SECTIONS:
        out[name] = {k: v for k, v in sorted(names.get(name, {}).items()) if v}
    path = path_for(disc)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(out, f, indent=2, ensure_ascii=False)
        f.write("\n")
    return path
