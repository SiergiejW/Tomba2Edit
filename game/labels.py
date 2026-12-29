"""Names for the files on the disc.

The game's files have no names, only addresses. format_detect finds a file's type; a labels file
contains its name. There is one per build in data/labels/, and they can be edited or added without
touching code.

    {
      "name":  "Tomba! 2: The Evil Swine Return (USA)",
      "build": "us-retail",
      "dat_size": 9537536,
      "entries": [
        {"content": "3f7a9c1e5b0d2468", "start": "053724", "end": "075FDB",
         "type": "MDAT", "name": "Town of the Fishermen"},
        ...
      ]
    }

`content` is a hash of the file's bytes and is used to look up the name. The same character is
copied into every area that uses it, so one name applies to all copies. `start` and `end` are the
position of the first copy and `type` is its author's note; both are only for information.

The right labels file is the one whose hashes are found on the open disc. The matching one scores
close to 1.0 and a wrong one about 0.02. A checksum of the disc is not used, because edited discs
would not match.

To turn a TOMBAMAP text file into a labels file:

    python -m game.labels convert docs/reference/TOMBAMAP_us.txt \\
        data/labels/us-retail.json --name "Tomba! 2 (USA)" --build us-retail \\
        --dat path/to/TOMBA2.DAT

--dat stores the hashes. Without it the entries are only known by address; see load(). Use --idx if
TOMBA2.IDX is not in the same folder as the DAT.
"""

import hashlib
import json
import os
import sys
from dataclasses import dataclass, field
import resources
from gui.i18n import tr as _tr

# The minimum share of a labels file's entries that must be found on a disc. Retail labels score
# 1.00 on a retail disc and 0.02 on the demo.
MATCH_THRESHOLD = 0.5

# Entries the TOMBAMAP files leave unnamed are written as a bare "_".
UNNAMED = "_"

# How much of a sha256 an entry is keyed by - 64 bits, which is not
# remotely tight for the ~1,300 entries a disc has (the odds of two
# unrelated ones colliding are a rounding error), and short enough that
# the json stays readable by a person.
HASH_LENGTH = 16


def content_key(data):
    """A file's identity: a short hash of all its bytes.

    Copies of one model in different areas have the same hash and share one label.
    """
    return hashlib.sha256(data).hexdigest()[:HASH_LENGTH]


class LabelError(ValueError):
    """Raised when a file doesn't read as a labels file."""


@dataclass
class Label:
    content: str = ""  # what this entry is keyed and looked up by
    start: int = 0  # where the first copy of it was found
    end: int = 0  # inclusive, as the source maps write it
    kind: str = ""  # the type whoever mapped it recorded
    name: str = ""


@dataclass
class LabelSet:
    name: str = ""
    build: str = ""
    serial: str = ""  # disc serial, e.g. SCUS-94454
    source: str = ""
    dat_size: int = 0
    path: str = ""  # where it was loaded from
    entries: dict = field(default_factory=dict)  # content hash -> Label
    areas: dict = field(default_factory=dict)  # chunk index -> area name
    bins: dict = field(default_factory=dict)  # BIN filename -> what it is
    # (chunk index, file index) -> content hash, for the build this set
    # was written against. See by_slot().
    slots: dict = field(default_factory=dict)
    # ANMP content hash -> {pose index: name}. Keyed like entries, so a
    # name reaches every copy of the file.
    poses: dict = field(default_factory=dict)

    def pose_name(self, content, index):
        return self.poses.get(content, {}).get(index, "")

    def rename_pose(self, content, index, name):
        """Name a pose of one ANMP; empty clears it."""
        name = name.strip()
        if name:
            self.poses.setdefault(content, {})[index] = name
        elif content in self.poses:
            self.poses[content].pop(index, None)
            if not self.poses[content]:
                del self.poses[content]

    def __len__(self):
        return len(self.entries)

    def by_slot(self, chunk_index, file_index):
        """The Label for the file in this slot, or None.

        A disc in another language has the same files in the same order, but its texts are
        translated and PAL changes the timing of some animations, so their content does not match.
        Then the position still names them. This is only used when looking up by content finds
        nothing.
        """
        content = self.slots.get((chunk_index, file_index))
        return self.entries.get(content) if content else None

    def area_name(self, chunk_index):
        return self.areas.get(chunk_index, "")

    def bin_name(self, filename):
        return self.bins.get(filename.upper(), "")

    def rename(self, content, name, kind="", end=0, start=0):
        """Give the file with this content hash a name, adding an entry if there is none. `start` is
        only stored for a new entry, as where it was first seen. An empty name makes the file
        unnamed again.
        """
        label = self.entries.get(content)
        if label is None:
            label = Label(content=content, start=start, end=end, kind=kind)
            self.entries[content] = label
        label.name = name.strip()
        if kind and not label.kind:
            label.kind = kind
        if end and not label.end:
            label.end = end
        if start and not label.start:
            label.start = start
        return label

    def rename_area(self, chunk_index, name):
        """Name an AREA folder, or clear it back to whatever the level
        inside it is called (see idx_parser._area_name_from_mdat)."""
        name = name.strip()
        if name:
            self.areas[chunk_index] = name
        else:
            self.areas.pop(chunk_index, None)

    @property
    def named(self):
        """The number of entries with a name. The TOMBAMAP files list many addresses without one."""
        return sum(1 for label in self.entries.values() if label.name)

    def get(self, content):
        return self.entries.get(content)

    def label_for(self, content):
        """The name for this content hash, or None."""
        label = self.entries.get(content)
        return label.name if label and label.name else None

    def score(self, hashes):
        """The share of this file's entries that are on the disc."""
        if not self.entries:
            return 0.0
        found = sum(1 for content in self.entries if content in hashes)
        return found / len(self.entries)


def labels_dir():
    """The built-in data/labels/ folder, next to the code or in the bundle of a built exe."""
    return resources.bundled("data", "labels")


def load(path):
    """Read one labels file. Raises LabelError if it isn't one."""
    try:
        with open(path, "r", encoding="utf-8") as f:
            raw = json.load(f)
    except (OSError, json.JSONDecodeError) as e:
        raise LabelError(_tr("couldn't read {0}: {1}").format(os.path.basename(path), e)) from e
    if not isinstance(raw, dict) or not isinstance(raw.get("entries"), list):
        raise LabelError(_tr('{0} has no "entries" list').format(os.path.basename(path)))

    entries = {}
    for i, item in enumerate(raw["entries"]):
        try:
            start = int(str(item["start"]), 16)
            end = int(str(item.get("end", "0")), 16)
        except (KeyError, TypeError, ValueError) as e:
            raise LabelError(_tr('entry {0} has no readable start address: {1}').format(i, e)) from e
        name = str(item.get("name", "") or "")
        content = str(item.get("content", "") or "")
        if not content:
            # An entry without a content hash, from an old or hand-edited file. It is stored under
            # its address with a prefix that no hash can have, so it does not match any file. The
            # hash is added when the file is saved with a disc open.
            content = f"addr:{start:06X}"
        entries[content] = Label(
            content=content,
            start=start,
            end=end,
            kind=str(item.get("type", "") or ""),
            name="" if name == UNNAMED else name,
        )

    return LabelSet(
        name=str(raw.get("name", "") or os.path.basename(path)),
        build=str(raw.get("build", "") or ""),
        serial=str(raw.get("serial", "") or ""),
        source=str(raw.get("source", "") or ""),
        dat_size=int(raw.get("dat_size", 0) or 0),
        path=path,
        entries=entries,
        areas=_expand_areas(raw.get("areas") or {}, path),
        bins={str(k).upper(): str(v) for k, v in (raw.get("bins") or {}).items()},
        slots=_expand_slots(raw.get("slots") or {}),
        poses=_expand_poses(raw.get("poses") or {}),
    )


def _expand_poses(raw):
    """The "poses" table - ANMP content hash to {pose index: name}."""
    out = {}
    for content, names in raw.items():
        for key, name in (names or {}).items():
            try:
                index = int(key)
            except (TypeError, ValueError):
                continue
            if str(name).strip():
                out.setdefault(str(content), {})[index] = str(name).strip()
    return out


def _expand_slots(raw):
    """The "slots" table - "AREA:INDEX" (hex:decimal) to content hash."""
    out = {}
    for key, value in raw.items():
        try:
            chunk, index = str(key).split(":")
            out[(int(chunk, 16), int(index))] = str(value)
        except (ValueError, AttributeError):
            continue
    return out


def _expand_areas(raw, path):
    """The "areas" table - hex chunk numbers to names."""
    areas = {}
    for key, value in raw.items():
        try:
            areas[int(str(key), 16)] = str(value)
        except ValueError:
            print(f"Ignoring area key {key!r} in {os.path.basename(path)}")
    return areas


# Files in the data/labels/ folder that are not labels files. They use other keys, so load() would
# reject them.
NOT_LABELS = {"placements.json"}


def builtin():
    """Every labels file in the data/labels/ folder. Unreadable files are skipped and the reason is
    printed.
    """
    folder = labels_dir()
    sets = []
    try:
        names = sorted(os.listdir(folder))
    except OSError:
        return sets
    for filename in names:
        if not filename.lower().endswith(".json") or filename.lower() in NOT_LABELS:
            continue
        try:
            sets.append(load(os.path.join(folder, filename)))
        except LabelError as e:
            print(f"Skipping labels file {filename}: {e}")
    return sets


def choose(hashes, candidates=None):
    """The labels file that fits this disc, as (LabelSet, score), or
    (None, best score seen) if none of them reach MATCH_THRESHOLD.

    `hashes` are the content hashes of all entries on the disc, from idx_parser.content_hashes().
    """
    sets = builtin() if candidates is None else candidates
    if not sets:
        return None, 0.0
    scored = sorted(((s.score(hashes), s) for s in sets), key=lambda pair: pair[0], reverse=True)
    best_score, best = scored[0]
    return (best, best_score) if best_score >= MATCH_THRESHOLD else (None, best_score)


# --------------------------------------------------------------------
# Turning a hand-written TOMBAMAP txt into one of these
# --------------------------------------------------------------------


def from_tombamap(txt_path, name="", build="", dat_size=0):
    """Read a TOMBAMAP txt - fixed-width "000000-00288F : SPRT : name"
    lines - into a LabelSet."""
    entries = {}
    with open(txt_path, "r", encoding="utf-8-sig") as f:
        for line in f:
            line = line.rstrip("\n")
            if len(line) < 20:
                continue
            try:
                start, end = int(line[:6], 16), int(line[7:13], 16)
            except ValueError:
                continue
            label_name = line[23:].strip()
            entries[start] = Label(
                start=start,
                end=end,
                kind=line[16:20].strip(),
                name="" if label_name == UNNAMED else label_name,
            )
    entries = {f"addr:{start:06X}": label for start, label in entries.items()}
    return LabelSet(
        name=name or os.path.basename(txt_path),
        build=build,
        source=os.path.basename(txt_path),
        dat_size=dat_size,
        entries=entries,
    )


def idx_entry_sizes(idx_path):
    """{address: size} for every SDAT and trail file in the IDX. The `end` in a TOMBAMAP file is not
    used, because some include the last byte and some do not.
    """
    import struct

    chunk_size = 0x800
    trailer = 0x700
    sizes = {}
    size = os.path.getsize(idx_path)
    with open(idx_path, "rb") as idx:
        for chunk in range(size // chunk_size):
            idx.seek(chunk * chunk_size)
            _, _, dat_start, dat_end, count = struct.unpack("<5I", idx.read(20))
            if count:
                offsets = [v & 0xFFFFFF for v in struct.unpack(f"<{count}I", idx.read(count * 4))]
                for i, offset in enumerate(offsets):
                    following = offsets[i + 1] if i + 1 < count else dat_end - dat_start
                    sizes[dat_start + offset] = following - offset
            idx.seek(chunk * chunk_size + (chunk_size - trailer))
            trail = struct.unpack(f"<{trailer >> 2}I", idx.read(trailer))
            for i in range(0, len(trail), 2):
                if trail[i + 1] - trail[i]:
                    sizes[trail[i]] = trail[i + 1] - trail[i]
    return sizes


def rekey_by_content(label_set, idx_path, dat_path):
    """A LabelSet with its entries stored by the content of the files instead of their addresses.

    A new TOMBAMAP conversion and very old labels files only have addresses. `dat_path` must be the
    SAME build the addresses are from, or every name goes to the wrong file. Sizes come from the IDX
    (see idx_entry_sizes).

    An entry whose `start` is not a file in the IDX is returned as orphaned. When two addresses hold
    the same file, the first name wins and the other is returned as (old_address, dropped_name,
    kept_name).

    Returns (rekeyed_set, conflicts, orphaned_addresses).
    """
    sizes = idx_entry_sizes(idx_path)
    merged = {}
    conflicts = []
    orphaned = []
    with open(dat_path, "rb") as dat:
        for label in sorted(label_set.entries.values(), key=lambda l: l.start):
            entry_size = sizes.get(label.start)
            if not entry_size:
                orphaned.append(label.start)
                continue
            dat.seek(label.start)
            content = content_key(dat.read(entry_size))
            existing = merged.get(content)
            if existing is None:
                merged[content] = Label(
                    content=content,
                    start=label.start,
                    end=label.start + entry_size - 1,
                    kind=label.kind,
                    name=label.name,
                )
            elif not existing.name:
                # The first copy of this content has no name and a later one does, so the name is
                # used. This is not a conflict.
                existing.name = label.name
                if not existing.kind:
                    existing.kind = label.kind
            elif label.name and label.name != existing.name:
                conflicts.append((label.start, label.name, existing.name))

    rekeyed = LabelSet(
        name=label_set.name,
        build=label_set.build,
        serial=label_set.serial,
        source=label_set.source,
        dat_size=label_set.dat_size,
        path=label_set.path,
        entries=merged,
        areas=dict(label_set.areas),
        bins=dict(label_set.bins),
        poses={c: dict(n) for c, n in label_set.poses.items()},
    )
    return rekeyed, conflicts, orphaned


def save(label_set, path, keep_existing=True):
    """Write a LabelSet as a labels file, in the order of the first address.

    `keep_existing` updates the file at `path` and only replaces the entry list. The ids, areas and
    bins sections are written by hand and are not in a TOMBAMAP txt.
    """
    document = {}
    if keep_existing and os.path.exists(path):
        try:
            with open(path, "r", encoding="utf-8") as f:
                document = json.load(f)
        except (OSError, json.JSONDecodeError) as e:
            print(f"Couldn't merge into {path}, writing it fresh: {e}")
            document = {}

    document.update(
        {
            "name": label_set.name or document.get("name", ""),
            "build": label_set.build or document.get("build", ""),
            "serial": label_set.serial or document.get("serial", ""),
            "source": label_set.source or document.get("source", ""),
            "dat_size": label_set.dat_size or document.get("dat_size", 0),
            "slots": {f"{c:02X}:{i}": h for (c, i), h in sorted(label_set.slots.items())},
            "areas": {f"{index:02X}": name for index, name in sorted(label_set.areas.items())},
            "bins": dict(sorted(label_set.bins.items())),
            "poses": {
                c: {str(i): n for i, n in sorted(names.items())}
                for c, names in sorted(label_set.poses.items())
            },
            "entries": [
                {
                    "content": label.content,
                    "start": f"{label.start:06X}",
                    "end": f"{label.end:06X}",
                    "type": label.kind,
                    "name": label.name,
                }
                for label in sorted(label_set.entries.values(), key=lambda l: l.start)
            ],
        }
    )
    # "entries" is long; keep it last so the sections a person edits are
    # at the top of the file.
    document = {k: document[k] for k in sorted(document, key=lambda k: k == "entries")}
    with open(path, "w", encoding="utf-8") as f:
        json.dump(document, f, indent=1, ensure_ascii=False)
        f.write("\n")


def _main(argv):
    if len(argv) < 4 or argv[1] != "convert":
        print(__doc__.strip().splitlines()[-2].strip())
        return 1
    txt_path, out_path = argv[2], argv[3]
    options = dict(zip(argv[4::2], argv[5::2]))
    label_set = from_tombamap(
        txt_path,
        name=options.get("--name", ""),
        build=options.get("--build", ""),
        dat_size=int(options.get("--dat-size", 0)),
    )
    dat_path = options.get("--dat")
    if dat_path:
        # A TOMBAMAP txt has no content hashes. Without this a new conversion only has addresses as
        # keys (see load()) and does not match duplicates in other areas.
        idx_path = options.get("--idx") or os.path.join(os.path.dirname(dat_path), "TOMBA2.IDX")
        label_set, conflicts, orphaned = rekey_by_content(label_set, idx_path, dat_path)
        for start, dropped, kept in conflicts:
            print(f"  same content as an earlier entry: 0x{start:X} " f"named {dropped!r}, kept {kept!r}")
        if orphaned:
            print(f"  {len(orphaned)} entries weren't at a real IDX " "address any more and were dropped")
    save(label_set, out_path)
    print(f"{len(label_set)} entries ({label_set.named} named) -> {out_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(_main(sys.argv))
