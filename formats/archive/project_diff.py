"""Splits a game or project into parts, compares it with the original disc and merges two projects.

A part is one file of a level, a level's textures, a file that levels share, a program or the sound
file. Parts are compared by their place in the index, because a longer file moves the addresses of
all files after it.
"""

import json
import os
import struct
import tempfile

import numpy as np
from formats.archive import repacker
from formats.archive.project_file import MANIFEST

DATA = ("TOMBA2.DAT", "TOMBA2.IDX", "TOMBA2.IMG")
SECTOR = repacker.CD_SECTOR_SIZE
TXTD, TXT1, TXT2 = 13, 2, 3  # ids of the text files in a level

# Keys of the parts:
#   ("file", chunk, index)    (id, bytes) of a file in a level
#   ("img", chunk)            the level's textures, still compressed
#   ("shared", chunk, slot)   a file after the levels, named by the first level that uses it
#   ("links", chunk)          which shared files a level uses
#   ("level", chunk)          all of a level that the original disc does not have
#   ("program", name)         MAIN.EXE, an overlay or the boot program
#   ("sound",)                TOMBA2.SND
#   ("letters",)              tombadict.json
#   ("voice", sector)         a replaced sector of the voice track
#   ("movie", name)           a replaced movie


class DiffError(ValueError):
    """Raised when the files cannot be split or put together."""


class Game:
    """The parts of one game, and the order in which its files are stored."""

    def __init__(self, files, letters=None, voice=None, movies=None):
        """files: {name: bytes}. letters: tombadict.json as a dict. voice: {sector: bytes}. movies:
        {name: bytes}."""
        self.files = files
        self.parts = {}
        self.levels = 0
        dat, idx, img = (files[name] for name in DATA)
        try:
            chunks = repacker.parse_idx_bytes(idx)
        except (ValueError, struct.error) as exc:
            raise DiffError(str(exc)) from exc
        self.levels = len(chunks)
        first_shared = max((c["dat_end"] for c in chunks), default=0)
        owners = {}
        for number, chunk in enumerate(chunks):
            start, size = chunk["dat_start"], chunk["dat_end"] - chunk["dat_start"]
            offsets = [offset for _id, offset in chunk["sdat_pointers"]] + [size]
            for index, (identity, offset) in enumerate(chunk["sdat_pointers"]):
                data = dat[start + offset : start + offsets[index + 1]]
                self.parts["file", number, index] = (identity, data)
            if chunk["img_end"] > chunk["img_start"]:
                self.parts["img", number] = img[chunk["img_start"] : chunk["img_end"]]
            links = []
            for slot, (a, b) in enumerate(chunk["trail_ranges"]):
                if a < first_shared:
                    raise DiffError("shared file %#x is inside a level" % a)
                key = owners.setdefault((a, b), ("shared", number, slot))
                self.parts[key] = dat[a:b]
                links.append(key)
            self.parts["links", number] = tuple(links)
        self.level_order = sorted(range(len(chunks)), key=lambda n: _place(chunks[n], "dat", n))
        self.image_order = sorted(range(len(chunks)), key=lambda n: _place(chunks[n], "img", n))
        self.shared_order = [owners[place] for place in sorted(owners)]
        for name, data in files.items():
            if name == "TOMBA2.SND":
                self.parts["sound",] = data
            elif name not in DATA:
                self.parts["program", name] = data
        if letters:
            self.parts["letters",] = letters
        for sector, data in (voice or {}).items():
            self.parts["voice", sector] = data
        for name, data in (movies or {}).items():
            self.parts["movie", name] = data


def _place(chunk, kind, number):
    return chunk[kind + "_start"], chunk[kind + "_end"], number


def read_disc(image, names=None):
    """The Game on a disc image. `names` are the programs to read."""
    from disc.source_disc import data_track
    from formats.audio.voices import voice
    from game.builds.game_build import OVERLAYS

    track = data_track(image)
    if names is None:
        names = ["MAIN.EXE"] + [name + ".BIN" for name in OVERLAYS]
    files = {}
    for name in (*DATA, "TOMBA2.SND", *names):
        data = voice.extract_file(track, name)
        if data is not None:
            files[name] = data
    if any(name not in files for name in DATA):
        raise DiffError("the disc has no TOMBA2.DAT, TOMBA2.IDX or TOMBA2.IMG")
    return Game(files)


def read_project(folder):
    """The Game in a project folder."""
    with open(os.path.join(folder, MANIFEST), encoding="utf-8") as f:
        manifest = json.load(f)
    places = {name: os.path.join(manifest.get("cd_folder") or "", name) for name in DATA}
    for key in ("main_exe", "sop_bin", "boot_exe", "snd"):
        if manifest.get(key):
            places[os.path.basename(manifest[key])] = manifest[key]
    for relative in manifest.get("overlays") or ():
        places[os.path.basename(relative)] = relative
    files = {}
    for name, relative in places.items():
        path = os.path.join(folder, relative)
        if name in DATA or os.path.isfile(path):
            with open(path, "rb") as f:
                files[name.upper()] = f.read()
    letters = voice = None
    path = os.path.join(folder, manifest.get("cd_folder") or "", "tombadict.json")
    if os.path.isfile(path):
        with open(path, encoding="utf-8") as f:
            letters = json.load(f)
        if not letters.get("chars"):
            letters = None
    index, blob = (manifest.get(key) and os.path.join(folder, manifest[key]) for key in ("voice_index", "voice_blob"))
    if index and blob and os.path.isfile(index) and os.path.isfile(blob):
        voice = read_voice(index, blob)
    movies = {}
    for name in manifest.get("movies") or ():
        with open(os.path.join(folder, "movies", os.path.basename(name)), "rb") as f:
            movies[name] = f.read()
    return Game(files, letters, voice, movies)


def read_voice(index, blob):
    """{sector: bytes} of a project's replaced voice sectors."""
    with open(index, encoding="utf-8") as f:
        info = json.load(f)
    size, out = info["sector_size"], {}
    with open(blob, "rb") as f:
        for sector in info["sectors"]:
            out[sector] = f.read(size)
    return out


def same(a, b):
    """Whether two values of a part are equal. Zeros at the end of a level's file are padding."""
    if a == b:
        return True
    if isinstance(a, tuple) and isinstance(b, tuple) and len(a) == len(b) == 2 and isinstance(a[1], bytes):
        return a[0] == b[0] and a[1].rstrip(b"\0") == b[1].rstrip(b"\0")
    return False


def _optional(key):
    """Parts that a project leaves out when they were not changed."""
    return key[0] in ("program", "sound")


def differences(base, other):
    """{key: (value in base, value in other)} of the parts that differ. None: not there. A level that
    is not in `base` is one part."""
    out = {}
    for key in dict.fromkeys([*base.parts, *other.parts]):
        if key[0] in ("file", "img", "links", "shared") and key[1] >= base.levels:
            continue
        a, b = base.parts.get(key), other.parts.get(key)
        if b is None and _optional(key):
            continue
        if not same(a, b):
            out[key] = (a, b)
    for number in range(base.levels, other.levels):
        out["level", number] = (None, level(other, number))
    return out


def level(game, number):
    """Every part that belongs to one level."""
    return {
        key: value
        for key, value in game.parts.items()
        if key[0] in ("file", "img", "links", "shared") and key[1] == number
    }


def merge_bytes(base, mine, theirs):
    """The three merged, or None if both changed the same word or both changed the length."""
    if len(mine) != len(base) and len(theirs) != len(base):
        return None
    size = min(len(base), len(mine), len(theirs)) & ~3
    if len(base) != size and (mine[size:] != base[size:]) and (theirs[size:] != base[size:]):
        return None
    b, m, t = (np.frombuffer(data[:size], "<u4") for data in (base, mine, theirs))
    by_me, by_them = m != b, t != b
    if (by_me & by_them & (m != t)).any():
        return None
    tail = mine[size:] if mine[size:] != base[size:] else theirs[size:]
    return np.where(by_them, t, m).astype("<u4").tobytes() + tail


def merge_dicts(base, mine, theirs):
    """The same for plain dicts, key by key."""
    out = dict(mine)
    for key in {*base, *theirs}:
        a, b, c = base.get(key), mine.get(key), theirs.get(key)
        if c == a or b == c:
            continue
        if b != a:
            return None
        if c is None:
            out.pop(key, None)
        else:
            out[key] = c
    return out


def read_texts(identity, data):
    """A text file parsed as its editor does it."""
    from formats.text import txt2, txtd

    handle, path = tempfile.mkstemp(prefix="tomba2text_")
    try:
        with os.fdopen(handle, "wb") as f:
            f.write(data)
        if identity == TXTD:
            return txtd.preview(path, 0, verbose=False)
        return txt2.preview(path, 0, size=len(data), id_val=identity)
    finally:
        os.remove(path)


def text_entries(identity, parsed):
    """The entries of read_texts() in one list."""
    if identity == TXTD:
        return [entry for group in parsed["entries"] for entry in group["entries"]]
    return parsed["entries"]


def merge_texts(identity, base, mine, theirs):
    """A text file with the entries both sides changed, or None if both changed the same entry."""
    from formats.text import txt2_packer, txtd_packer

    try:
        parsed = [read_texts(identity, data) for data in (base, mine, theirs)]
        entries = [text_entries(identity, p) for p in parsed]
        if len({len(e) for e in entries}) != 1:
            return None
        for a, b, c in zip(*entries):
            if c["text"] == a["text"] or c["text"] == b["text"]:
                continue
            if b["text"] != a["text"]:
                return None
            b["text"] = c["text"]
        if identity == TXTD:
            return txtd_packer.pack_txtd(parsed[1])
        return (txt2_packer.pack_txt2_simple if identity == TXT2 else txt2_packer.pack_txt2)(parsed[1])
    except (ValueError, KeyError, IndexError, struct.error):
        return None


def _merged(key, base, mine, theirs, texts):
    if base is None or mine is None or theirs is None:
        return None
    if key[0] == "file":
        identity = base[0]
        if mine[0] != identity or theirs[0] != identity:
            return None
        if key in texts:
            data = merge_texts(identity, base[1], mine[1], theirs[1])
        else:
            data = merge_bytes(base[1], mine[1], theirs[1])
        return None if data is None else (identity, data)
    if key[0] in ("program", "shared"):
        return merge_bytes(base, mine, theirs)
    if key[0] == "sound":
        return merge_bytes(base, mine, theirs) if len(base) == len(mine) == len(theirs) else None
    return None


def merge(base, mine, theirs, texts=()):
    """(changes, conflicts) for bringing `theirs` into `mine`.

    changes: {key: new value} where only the other project changed the part, or where both did in
    different places. conflicts: {key: (mine, theirs)}. `texts`: keys of the text files.
    """
    by_me, by_them = differences(base, mine), differences(base, theirs)
    changes, conflicts = {}, {}
    for key, (original, value) in by_them.items():
        if key not in by_me:
            changes[key] = value
            continue
        own = by_me[key][1]
        if same(own, value):
            continue
        if key[0] == "letters":
            original = original or {}
            chars = merge_dicts(original.get("chars", {}), (own or {}).get("chars", {}), (value or {}).get("chars", {}))
            merged = None if chars is None else dict(own or value, chars=chars)
        else:
            merged = _merged(key, original, own, value, texts)
        if merged is None:
            conflicts[key] = (own, value)
        else:
            changes[key] = merged
    return changes, conflicts


def with_changes(game, changes):
    """The game's files with some parts replaced: {name: bytes}. A value of None removes the part."""
    parts = dict(game.parts)
    levels, shared = game.levels, list(game.shared_order)
    level_order, image_order = list(game.level_order), list(game.image_order)
    for key, value in sorted(changes.items(), key=lambda item: item[0][0] == "level"):
        if key[0] != "level":
            if value is None:
                parts.pop(key, None)
            else:
                parts[key] = value
                if key[0] == "shared" and key not in shared:
                    shared.append(key)
            continue
        for old in level(game, key[1]):
            parts.pop(old)
        if value is not None:
            parts.update(value)
            shared += [k for k in value if k[0] == "shared" and k not in shared]
            while levels <= key[1]:
                level_order.append(levels)
                image_order.append(levels)
                levels += 1
    while levels and not any(k in parts for k in (("file", levels - 1, 0), ("links", levels - 1))):
        levels -= 1
    files = {key[1]: value for key, value in parts.items() if key[0] == "program"}
    if ("sound",) in parts:
        files["TOMBA2.SND"] = parts["sound",]

    chunks = [dict(img_start=0, img_end=0, dat_start=0, dat_end=0) for _ in range(levels)]
    img = bytearray()
    for number in (n for n in image_order if n < levels):
        chunks[number]["img_start"] = len(img)
        img += parts.get(("img", number), b"")
        chunks[number]["img_end"] = len(img)
    dat = bytearray()
    for number in (n for n in level_order if n < levels):
        chunk = chunks[number]
        chunk["dat_start"], chunk["sdat_pointers"] = len(dat), []
        index = 0
        while ("file", number, index) in parts:
            identity, data = parts["file", number, index]
            chunk["sdat_pointers"].append((identity, len(dat) - chunk["dat_start"]))
            dat += data + bytes(-len(data) % 4)
            index += 1
        if any(k[0] == "file" and k[1] == number and k[2] >= index for k in parts):
            raise DiffError("level %d would have a gap in its files" % number)
        dat += bytes(-len(dat) % SECTOR)
        chunk["dat_end"] = len(dat)
    places = {}
    used = {link for number in range(levels) for link in parts.get(("links", number), ())}
    for key in shared:
        if key in used and key in parts:
            places[key] = (len(dat), len(dat) + len(parts[key]))
            dat += parts[key] + bytes(-len(parts[key]) % SECTOR)
    try:
        for number, chunk in enumerate(chunks):
            chunk["trail_ranges"] = [places[link] for link in parts.get(("links", number), ())]
        idx = repacker.build_idx_bytes(chunks)
    except (KeyError, ValueError) as exc:
        raise DiffError(str(exc)) from exc
    files.update(zip(DATA, (bytes(dat), idx, bytes(img))))
    return files


def write_files(folder, files):
    """Put with_changes() into a project folder written by the editor."""
    path = os.path.join(folder, MANIFEST)
    with open(path, encoding="utf-8") as f:
        manifest = json.load(f)
    overlays = list(manifest.get("overlays") or ())
    listed = {os.path.basename(r).upper(): r for r in overlays}
    for key in ("main_exe", "sop_bin", "boot_exe", "snd"):
        if manifest.get(key):
            listed[os.path.basename(manifest[key]).upper()] = manifest[key]
    for name, data in files.items():
        if name in DATA:
            relative = os.path.join(manifest.get("cd_folder") or "", name)
        elif name.upper() in listed:
            relative = listed[name.upper()]
        elif name == "TOMBA2.SND":
            relative = manifest["snd"] = name
        elif name.upper().endswith(".BIN"):
            relative = "BIN/" + name
            overlays.append(relative)
        else:
            relative = manifest["boot_exe"] = name
        target = os.path.join(folder, relative)
        os.makedirs(os.path.dirname(target), exist_ok=True)
        with open(target, "wb") as f:
            f.write(data)
    manifest["overlays"] = overlays
    with open(path, "w", encoding="utf-8") as f:
        json.dump(manifest, f, ensure_ascii=False, indent=2)


def write_voice(folder, manifest, sectors, digest):
    """Store replaced voice sectors in a project folder, or remove them if there are none."""
    from formats.audio import xa

    if not sectors:
        manifest["voice_index"] = manifest["voice_blob"] = None
        return
    os.makedirs(os.path.join(folder, "voice"), exist_ok=True)
    index = os.path.join(folder, "voice", "edits.json")
    info = {"sector_size": xa.SECTOR, "disc_digest": digest, "image": "", "meta": {}}
    if os.path.isfile(index):
        with open(index, encoding="utf-8") as f:
            info = json.load(f)
    info["sectors"] = sorted(sectors)
    with open(index, "w", encoding="utf-8") as f:
        json.dump(info, f)
    with open(os.path.join(folder, "voice", "edits.bin"), "wb") as f:
        for sector in info["sectors"]:
            f.write(sectors[sector])
    manifest["voice_index"], manifest["voice_blob"] = "voice/edits.json", "voice/edits.bin"


def add_names(own, other):
    """Take over names of files and areas that `own` has no name for (game.labels.LabelSet)."""
    for content, label in other.entries.items():
        if label.name and not own.label_for(content):
            own.rename(content, label.name, label.kind, label.end, label.start)
    for table in ("areas", "bins"):
        for key, name in getattr(other, table).items():
            getattr(own, table).setdefault(key, name)
    for content, poses in other.poses.items():
        for index, name in poses.items():
            if not own.pose_name(content, index):
                own.rename_pose(content, index, name)
