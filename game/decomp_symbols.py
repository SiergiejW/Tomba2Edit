"""Addresses for the names in the annotated decomp, read back off the disc.

decomp/MAIN.EXE_US_DECOMP.c names most functions but drops their
addresses; only FUN_8xxxxxxx and FUN_Axx__8xxxxxxx keep theirs, and a
named overlay function still carries its LAB_Axx__ labels. Running the
game's code needs addresses (game/actor_sim.py hooks a handful), so
they are recovered the way a person would:

    a function whose start is known is disassembled, its `jal` targets
    are listed in address order, and when that list is as long as the
    decomp's list of calls in the body - and pairs every repeated name
    with the same target - each pair is a vote for "this name lives
    there".

Call order in the C is not always call order in the code, so a vote is
only believed when the code at the address agrees with the body: its
labels lie inside, it calls what is already known to be called, it touches
the same DAT_s. A name left without an address beats a wrong one.

A name settled that way makes its own body a source of votes, so it runs
to a fixed point. Starts come from `jal` targets, the FUN_ names and the
labels (a named function starts at the last known start before its
lowest label, with no return in between). Overlays all load at the same address, so
every address is qualified by its image: "MAIN" or "A00".."A0L".
"""
import bisect
import collections
import json
import os
import re
import struct

from psx.mips import Image

OVERLAY_BASE = 0x80108F9C
EXE_HEADER = 0x800
MAIN = "MAIN"

_HEADER = re.compile(r"\n\n((?:[^\n;{}]*\n)?[^\n;{}]*?\b([A-Za-z_]\w*)\s*\([^;{}]*\))\s*\n\{\n")
_CALL = re.compile(r"\b([A-Za-z_]\w*)\s*\(")
_LABEL = re.compile(r"\b(?:LAB|switchD|code_r0x|FUN|DAT|PTR_DAT)_(A[0-9A-L]{2})__([0-9a-f]{8})")
_FUN_MAIN = re.compile(r"^FUN_(8[0-9a-f]{7})$")
_FUN_OVL = re.compile(r"^FUN_(A[0-9A-L]{2})__([0-9a-f]{8})$")
_LOCAL_LABEL = re.compile(r"\b(?:LAB|switchD|code_r0x|DAT|PTR_DAT)_(A[0-9A-L]{2})__([0-9a-f]{8})")
# Only labels the body defines or jumps to: Ghidra also calls data LAB_.
_CODE_LABEL = re.compile(
    r"(?:\bgoto\s+|^[ \t]*(?=[\w:]+:[ \t]*$))(?:LAB|switchD|code_r0x|joined_r0x)_"
    r"(?:(A[0-9A-L]{2})__)?([0-9a-f]{8})", re.M)
_DATA = re.compile(r"DAT_(?:(A[0-9A-L]{2})__)?([0-9a-f]{8})")
_COMMENT = re.compile(r"^[ \t]*//.*\n", re.M)
# libgpu's packet macros read as calls and have no `jal`.
_MACRO = re.compile(r"^set(Poly|Sprt|Line|Tile|SemiTrans|ShadeTex|RGB|UV|XY|WH)")
_NOT_CALLS = frozenset((
    "if", "while", "for", "switch", "return", "sizeof", "trap", "halt_baddata",
    "code", "void", "int", "uint", "short", "ushort", "char", "uchar", "byte",
    "undefined", "undefined1", "undefined2", "undefined4", "long", "ulong",
    "longlong", "ulonglong", "bool", "float", "double"))
_NOT_CALL_PREFIX = ("gte_", "CONCAT", "SUB", "ZEXT", "SEXT", "CARRY", "SBORROW",
                    "POPCOUNT", "LZCOUNT", "setCopReg", "getCopReg", "SCARRY")


class Function:
    __slots__ = ("name", "image", "calls", "labels", "data", "recurses")

    def __init__(self, name, image, calls, labels, data=(), recurses=False):
        self.name, self.image, self.calls, self.labels = name, image, calls, labels
        self.data, self.recurses = data, recurses


def parse(decomp_text):
    """[Function, ...] out of the decomp, in file order."""
    # A comment with a "(" in it would otherwise pass for a header.
    decomp_text = _COMMENT.sub("", decomp_text)
    out = []
    for m in _HEADER.finditer(decomp_text):
        name = m.group(2)
        start = m.end()
        stop = decomp_text.find("\n}\n", start)
        if stop < 0:
            continue
        body = decomp_text[start:stop]
        found = [c for c in _CALL.findall(body)
                 if c not in _NOT_CALLS and not c.startswith(_NOT_CALL_PREFIX)
                 and not _MACRO.match(c)]
        calls = [c for c in found if c != name]
        labels = collections.defaultdict(list)
        for tag, address in _CODE_LABEL.findall(body):
            # Ghidra may keep an overlay at 0x00xxxxxx (the JP demo's does).
            labels[tag or MAIN].append(int(address, 16) | 0x80000000)
        data = {int(address, 16) for _tag, address in _DATA.findall(body)}
        # The overlay a body belongs to shows in anything it names there.
        tags = collections.Counter(
            tag for tag, _address in _LOCAL_LABEL.findall(body))
        image = None
        fm, fo = _FUN_MAIN.match(name), _FUN_OVL.match(name)
        if fo:
            image = fo.group(1)
        elif fm:
            image = MAIN
        elif tags:
            image = tags.most_common(1)[0][0]
        elif labels:
            image = MAIN
        out.append(Function(name, image, calls, dict(labels), data,
                            len(found) > len(calls)))
    return out


def load_images(exe_path, bin_folder, overlay_base=OVERLAY_BASE):
    images = {}
    with open(exe_path, "rb") as f:
        data = f.read()
    images[MAIN] = Image(data[EXE_HEADER:], struct.unpack_from("<I", data, 0x18)[0])
    for tag in (f"A0{c}" for c in "0123456789ABCDEFGHIJKL"):
        path = os.path.join(bin_folder, f"{tag}.BIN")
        if os.path.exists(path):
            with open(path, "rb") as f:
                images[tag] = Image(f.read(), overlay_base)
    return images


def _owner(images, tag, address):
    """Which image an address in `tag`'s code refers to."""
    if tag != MAIN and address in images[tag]:
        return tag
    if address in images[MAIN]:
        return MAIN
    return None


JR_RA = 0x03E00008


def _data_refs(image, start, end):
    """Addresses the code in start..end builds out of lui + offset."""
    high, out = {}, set()
    for at in range(start, min(end, image.base + len(image.data) - 3), 4):
        word = image.word(at)
        op, rs, rt = word >> 26, (word >> 21) & 31, (word >> 16) & 31
        low = word & 0xFFFF
        low -= (low & 0x8000) << 1
        if op == 0x0F:
            high[rt] = (word & 0xFFFF) << 16
        elif (op == 0x09 or 0x20 <= op <= 0x2E) and rs in high:
            out.add((high[rs] + low) & 0xFFFFFFFF)
        elif op == 0 and (word & 0x3F) == 0x21:     # addu: an indexed table
            rd = (word >> 11) & 31
            if rs in high or rt in high:
                high[rd] = high.get(rs, high.get(rt))
    return out


def _starts(images):
    """{tag: function starts} from every jal target, and from every
    stack frame opened right after a return - which is how a routine
    only ever called through a pointer, a placement handler, shows."""
    found = collections.defaultdict(set)
    for tag, image in images.items():
        data, base = image.data, image.base
        words = struct.unpack_from(f"<{len(data) // 4}I", data)
        for n, word in enumerate(words):
            if word >> 26 == 3:
                target = ((base + n * 4) & 0xF0000000) | ((word & 0x3FFFFFF) << 2)
                owner = _owner(images, tag, target)
                if owner is not None:
                    found[owner].add(target)
            elif (word >> 16 == 0x27BD and word & 0x8000 and n >= 2
                  and JR_RA in (words[n - 2], words[n - 3] if n >= 3 else 0)):
                found[tag].add(base + n * 4)
    return found


def _calls_in(image, tag, images, start, end):
    out = []
    for at in range(start, min(end, image.base + len(image.data) - 3), 4):
        word = image.word(at)
        op = word >> 26
        if op in (2, 3):
            target = (at & 0xF0000000) | ((word & 0x3FFFFFF) << 2)
            if op == 2 and start <= target < end:
                continue                    # a jump inside the routine
            owner = _owner(images, tag, target)
            if owner is not None:
                out.append((owner, target))
    return out


def resolve(decomp_path, exe_path, bin_folder, rounds=40, overlay_base=OVERLAY_BASE):
    """{name: (image tag, address)}. `overlay_base` is where the build's
    overlays load - see game/game_build.overlay_base."""
    with open(decomp_path, encoding="utf-8", errors="replace") as f:
        functions = parse(f.read())
    images = load_images(exe_path, bin_folder, overlay_base)
    starts = _starts(images)
    defs = collections.defaultdict(list)
    for fn in functions:
        defs[fn.name].append(fn)
    known = {}
    for name in defs:
        fm, fo = _FUN_MAIN.match(name), _FUN_OVL.match(name)
        if fm:
            known[name] = (MAIN, int(fm.group(1), 16))
        elif fo and fo.group(1) in images:
            known[name] = (fo.group(1), int(fo.group(2), 16) | 0x80000000)
    # A FUN_ name that is only ever called says its address all the same.
    for fn in functions:
        for callee in fn.calls:
            fm, fo = _FUN_MAIN.match(callee), _FUN_OVL.match(callee)
            if fm:
                known[callee] = (MAIN, int(fm.group(1), 16))
            elif fo and fo.group(1) in images:
                known[callee] = (fo.group(1), int(fo.group(2), 16) | 0x80000000)
    pinned = set(known)
    for tag, addresses in list(starts.items()):
        addresses.update(a for t, a in known.values() if t == tag)
    ordered = {tag: sorted(a) for tag, a in starts.items()}
    # Where a return is followed by more code, a routine ends - including
    # before the frameless ones nothing calls by `jal`.
    returns = {}
    for tag, image in images.items():
        words = struct.unpack_from(f"<{len(image.data) // 4}I", image.data)
        returns[tag] = [image.base + n * 4 for n, w in enumerate(words) if w == JR_RA]

    def after(seq, address):
        n = bisect.bisect_right(seq, address)
        return seq[n] if n < len(seq) else None

    def returns_within(tag, start, end):
        at = after(returns[tag], start - 1)
        return at is not None and at < end

    def extent(tag, start):
        end = after(ordered.get(tag, []), start) or start + 0x4000
        back = after(returns[tag], start - 1)
        return min(end, back + 8) if back is not None else end

    def holds(fn, tag, start):
        """Whether the code at `start` can be this body."""
        labels = fn.labels.get(tag)
        if fn.labels and not labels:
            return False
        if fn.image not in (None, tag) and tag != MAIN:
            return False
        image = images[tag]
        end = extent(tag, start)
        if labels:
            first, last = min(labels), max(labels)
            limit = after(ordered.get(tag, []), start) or start + 0x4000
            if first < start or last >= limit:
                return False
            end = max(end, min(limit, last + 4))
        # Up to the next known start, which can take in a neighbour, and up
        # to the first return, which can stop short: each question is asked
        # of the reading that cannot wrongly say no.
        limit = after(ordered.get(tag, []), start) or start + 0x4000
        jals = _calls_in(image, tag, images, start, limit)
        near = _calls_in(image, tag, images, start, end)
        if fn.recurses and (tag, start) not in jals:
            return False
        if not fn.recurses and (tag, start) in near:
            return False
        others = {t for t in jals if t != (tag, start)}
        if (fn.calls and not others) or (not fn.calls and any(
                t != (tag, start) for t in near)):
            return False
        expected = {known[c] for c in fn.calls if c in known}
        if expected and len(expected & others) * 2 < len(expected):
            return False
        # A DAT_ is often a field the code reaches from its struct's base,
        # so only code that works somewhere else altogether is refused.
        if fn.data:
            refs = _data_refs(image, start, limit)
            if refs and not any(abs(d - r) < 0x400 for d in fn.data for r in refs):
                return False
        return True

    def fits(name, target):
        return target[0] in images and target[1] in images[target[0]] and (
            name not in defs or any(holds(fn, *target) for fn in defs[name]))

    def by_labels():
        claims = {}
        for fn in functions:
            if fn.name in known or fn.image not in images or fn.image not in fn.labels:
                continue
            tag = fn.image
            first = min(fn.labels[tag])
            seq = ordered.get(tag, [])
            n = bisect.bisect_right(seq, first)
            # A return on the way there means the start is a routine short.
            if n and not returns_within(tag, seq[n - 1], first - 4) \
                    and holds(fn, tag, seq[n - 1]):
                claims.setdefault(fn.name, (tag, seq[n - 1]))
        held = collections.Counter(claims.values())
        taken = set(known.values())
        return {name: t for name, t in claims.items() if held[t] == 1 and t not in taken}

    def by_votes():
        votes = collections.defaultdict(collections.Counter)
        for name, (tag, start) in known.items():
            image = images[tag]
            end = after(ordered.get(tag, []), start) or start + 0x4000
            jals = None
            for fn in defs.get(name, ()):
                if not fn.calls or fn.image not in (None, tag):
                    continue
                if jals is None:
                    jals = [t for t in _calls_in(image, tag, images, start, end)
                            if t != (tag, start)]
                if len(jals) != len(fn.calls):
                    continue
                # One call known to be out of place and the order is not
                # the code's: none of this body's pairs can be trusted.
                if any(known.get(c, t) != t for c, t in zip(fn.calls, jals)):
                    continue
                pairs = {}
                consistent = True
                for callee, target in zip(fn.calls, jals):
                    if pairs.setdefault(callee, target) != target:
                        consistent = False
                        break
                if not consistent or len(set(pairs.values())) != len(pairs):
                    continue
                for callee, target in pairs.items():
                    votes[callee][target] += 1
        return votes

    # Names with two witnesses go in before names with one, so that what
    # they settle can catch a lone vote that is wrong.
    least = 2
    for _round in range(rounds):
        added = 0
        taken = collections.Counter(known.values())
        for callee, counter in by_votes().items():
            if callee in known:
                continue
            good = collections.Counter(
                {t: n for t, n in counter.items() if not taken[t] and fits(callee, t)})
            (target, best), *rest = good.most_common(2) + [(None, 0)]
            second = rest[0][1] if rest else 0
            # And most of what was said about it, so a scatter of
            # misordered calls cannot pick an address by plurality.
            if best >= least and best > second and best * 2 > sum(counter.values()):
                known[callee] = target
                taken[target] += 1
                added += 1
        for name, target in by_labels().items():
            if name not in known:
                known[name] = target
                added += 1
        for tag, address in list(known.values()):
            if address not in starts[tag]:
                starts[tag].add(address)
                ordered[tag] = sorted(starts[tag])
        if added:
            continue
        if least == 1:
            break
        least = 1
    # What was believed early is checked again against all that is known now.
    while True:
        wrong = {name for name, target in known.items()
                 if name not in pinned and not fits(name, target)}
        held = collections.Counter(known.values())
        wrong.update(name for name, target in known.items()
                     if name not in pinned and held[target] > 1)
        if not wrong:
            return known
        for name in wrong:
            del known[name]


def load(cache_path, decomp_path, exe_path, bin_folder):
    """The symbols, from a cache next to the decomp when it is newer."""
    if (os.path.exists(cache_path) and os.path.getmtime(cache_path)
            >= os.path.getmtime(decomp_path)):
        with open(cache_path) as f:
            return {k: tuple(v) for k, v in json.load(f).items()}
    known = resolve(decomp_path, exe_path, bin_folder)
    with open(cache_path, "w") as f:
        json.dump(known, f, indent=0, sort_keys=True)
    return known


if __name__ == "__main__":
    import sys
    known = resolve(*sys.argv[1:4])
    named = {k: v for k, v in known.items() if not k.startswith("FUN_")}
    print(f"{len(known)} addressed, {len(named)} of them named")
    for probe in sys.argv[4:]:
        v = known.get(probe)
        print(probe, "->", (v[0], hex(v[1])) if v else None)
