"""Making a model's textures reachable from somewhere they are not.

THE PROBLEM

A packet does not carry a texture. It carries a texture PAGE number, a
palette address, and UVs - three ways of pointing into VRAM - and VRAM
is whatever the current area's IMG chunk last wrote there. So a model
only draws correctly in areas whose chunk happens to put the right
pixels at those addresses.

Most of Tomba's models are fine because their art is in AREA_01's chunk,
which is loaded once and stays resident. The ones that are not fine are
the ones whose art lives in a single level's chunk: swap such a model in
somewhere else and it samples whatever that level has at those addresses,
which is other art entirely.

WHAT THIS DOES

Given a model and the VRAM it was drawn against, it works out the
smallest rectangles of VRAM the model actually reads, finds somewhere
they can live that the destination will have loaded, copies the pixels
there, and rewrites the model's packets to point at the new place.

Nothing about it is specific to any one model. The same three steps -
measure, place, retarget - work for any SMST whose art is in the wrong
chunk.

WHAT CONSTRAINS THE PLACEMENT

    one page      A UV is a single byte within its texture page, so a
                  texture cannot straddle two pages. A destination has
                  to be a free rectangle inside one page.
    halfword      VRAM is addressed in 16-bit halfwords and 4bpp packs
                  four texels into each, so a move is only lossless if
                  it is a whole number of halfwords across - which makes
                  every horizontal shift a multiple of 4 texels. The
                  nibble a texel sits in never changes.
    16 halfwords  A palette's address packs x/16, so a relocated CLUT
                  has to start on a 16-halfword boundary.

See psx/vram_map.py for what counts as free, and why "free"
usually means "inside what AREA_01 owns".
"""
import struct

from psx import vram as psx_vram
from gui.i18n import tr as _tr

# The packet layout, the same numbers formats/models/smst_parser.py reads with.
# Offsets are from the draw code (packet + 3).
TRI_SIZE = 36
QUAD_SIZE = 44
GROUP_HEADER = 16
TRI_UVS = ((5, 6), (9, 10), (31, 32))
QUAD_UVS = ((13, 14), (5, 6), (9, 10), (15, 16))
PAGE_BYTE = 11
CLUT_WORD = 7

TEXELS_PER_HALFWORD = 4


class MigrationError(ValueError):
    """Raised when a migration cannot be planned or applied."""


# --- reading a packet -------------------------------------------------

def _packets(blob):
    """(offset of the draw code, uv offsets) for every packet, in order.

    Walks the group table rather than the parsed model, so what gets
    rewritten is the file's own bytes."""
    zero, count = struct.unpack_from("<HH", blob, 0)
    if zero:
        raise MigrationError(_tr("this is not an SMST - its first word is not 0"))
    offsets = struct.unpack_from(f"<{count}I", blob, 4)
    out = []
    # an aliased group (same offset twice) is one set of packets
    for offset in dict.fromkeys(offsets):
        tris, quads = struct.unpack_from("<HH", blob, offset)
        at = offset + GROUP_HEADER
        for _ in range(tris):
            out.append((at + 3, TRI_UVS))
            at += TRI_SIZE
        for _ in range(quads):
            out.append((at + 3, QUAD_UVS))
            at += QUAD_SIZE
    return out


def _clut_address(word):
    """Byte address in VRAM of a packet's palette."""
    value = word & 0x7FFF
    return ((value & 0x3F) * 16) * 2 + ((value >> 6) & 0x1FF) * psx_vram.VRAM_STRIDE


def _clut_word(address, original):
    """A CLUT attribute pointing at `address`, keeping the stray bit 15
    the original had - it is set on plenty of real entries and is not
    part of the address."""
    x, y = psx_vram.clut_address_xy(address)
    if x % 16:
        raise MigrationError(
            _tr('a palette must start on a 16-halfword boundary, and 0x{0:X} is at x={1}').format(address, x))
    value = (x // 16) | ((y & 0x1FF) << 6)
    return value | (original & 0x8000)


def survey(blob):
    """What a model samples: {page: (u0, v0, u1, v1)} and the set of
    palette addresses.

    The box is the tight one the model actually reads, not the whole
    page - moving 256x256 when the model uses 111x24 of it is the
    difference between fitting in the gaps and not fitting anywhere."""
    boxes = {}
    cluts = set()
    for ind, uvs in _packets(blob):
        page = blob[ind + PAGE_BYTE] & 0x1F
        word = struct.unpack_from("<H", blob, ind + CLUT_WORD)[0]
        cluts.add(_clut_address(word))
        for ou, ov in uvs:
            u, v = blob[ind + ou], blob[ind + ov]
            if page in boxes:
                u0, v0, u1, v1 = boxes[page]
                boxes[page] = (min(u0, u), min(v0, v), max(u1, u), max(v1, v))
            else:
                boxes[page] = (u, v, u, v)
    return boxes, sorted(cluts)


# --- planning ---------------------------------------------------------

def source_rect(page, box):
    """The halfword rectangle in VRAM a page's UV box covers.

    Rounded out to whole halfwords, since that is the unit a shard and a
    lossless move both work in."""
    u0, v0, u1, v1 = box
    column = (page % psx_vram.ATLAS_COLUMNS) * psx_vram.PAGE_HALFWORDS
    row = (page // psx_vram.ATLAS_COLUMNS) * psx_vram.PAGE_ROWS
    hx0 = u0 // TEXELS_PER_HALFWORD
    hx1 = u1 // TEXELS_PER_HALFWORD + 1
    # The game decompresses into (0x1FD000 - width*height*2), then passes
    # that address to LoadImage's word reader. An odd halfword count makes
    # it misaligned and raises an R3000 Address Error. Reserve an even width
    # including source padding; keep the expanded rectangle within its page.
    if (hx1 - hx0) % 2:
        if hx1 < psx_vram.PAGE_HALFWORDS:
            hx1 += 1
        else:
            hx0 -= 1
    return (column + hx0, row + v0, hx1 - hx0, v1 - v0 + 1)


class Move:
    """One patch of one page, and where it is going.

    A patch rather than a whole page - see clusters(). `packets` is
    which packets sample it, so each face is retargeted by its own
    patch's offset rather than one offset for the whole page."""

    def __init__(self, page, box, packets, dest_page, dest_x, dest_y):
        self.page = page
        self.box = box                  # (u0, v0, u1, v1) in the source page
        self.packets = set(packets)
        self.dest_page = dest_page
        self.dest_x = dest_x            # halfwords, absolute in VRAM
        self.dest_y = dest_y
        self.reuse = False              # the same pixels are already there
        column = (dest_page % psx_vram.ATLAS_COLUMNS) * psx_vram.PAGE_HALFWORDS
        row = (dest_page // psx_vram.ATLAS_COLUMNS) * psx_vram.PAGE_ROWS
        # From where the copied rectangle really starts: source_rect() can
        # begin a halfword left of the box to keep the width even.
        source_column = (page % psx_vram.ATLAS_COLUMNS) * psx_vram.PAGE_HALFWORDS
        first = source_rect(page, box)[0] - source_column
        self.du = ((dest_x - column) - first) * TEXELS_PER_HALFWORD
        self.dv = (dest_y - row) - box[1]

    @property
    def src_rect(self):
        return source_rect(self.page, self.box)

    @property
    def dest_rect(self):
        _x, _y, w, h = self.src_rect
        return (self.dest_x, self.dest_y, w, h)

    def label(self):
        w, h = self.src_rect[2], self.src_rect[3]
        return _tr('page {0} patch {1}x{2}').format(self.page, w, h)

    def check(self):
        u0, v0, u1, v1 = self.box
        for value, shift, what in ((u0, self.du, "U"), (u1, self.du, "U"),
                                   (v0, self.dv, "V"), (v1, self.dv, "V")):
            if not 0 <= value + shift <= 255:
                raise MigrationError(
                    _tr("page {0}: {1} would become {2}, outside the 0-255 a UV byte holds. Move it nearer the page's top-left corner.").format(self.page, what, value + shift))


class Plan:
    """Where everything is going, and what it costs."""

    def __init__(self):
        self.moves = []      # Move, one per patch
        self.cluts = {}      # source address -> dest address
        self.reused = set()  # source palettes whose colours are already there
        self.notes = []

    def describe(self):
        lines = []
        for n, move in enumerate(self.moves):
            _sx, _sy, w, h = move.src_rect
            lines.append(
                _tr('[{0}] {1} ({2}x{3} texels) -> page {4} at ({5}, {6}), UVs shift by ({7:+}, {8:+})').format(n, move.label(), w * TEXELS_PER_HALFWORD, h, move.dest_page, move.dest_x, move.dest_y, move.du, move.dv))
        for old, new in sorted(self.cluts.items()):
            lines.append(_tr('palette 0x{0:X} -> 0x{1:X}').format(old, new))
        return "\n".join(lines + self.notes)


def clusters(blob, page):
    """The patches of one page a model actually samples.

    A bounding box round every UV on a page is usually far bigger than
    the art inside it - the Squirrel Suit's box covers a whole 64x256
    page and its faces touch 9% of it - so asking for the box is asking
    for ten times the VRAM the model needs, and is why a migration can
    fail to place something that would fit easily.

    So the used cells are found and split into connected patches, each
    of which is placed on its own. Connectivity is 4-way over halfword
    cells; a face's own cells are contiguous by construction, so every
    face lands wholly inside exactly one patch and can be retargeted
    with one offset.

    Returns [(box, [packet offsets]), ...] where box is
    (u0, v0, u1, v1) in texels/rows."""
    cells = {}
    for ind, uvs in _packets(blob):
        if (blob[ind + PAGE_BYTE] & 0x1F) != page:
            continue
        us = [blob[ind + ou] for ou, _ov in uvs]
        vs = [blob[ind + ov] for _ou, ov in uvs]
        own = [(u, v)
               for u in range(min(us) // TEXELS_PER_HALFWORD,
                              max(us) // TEXELS_PER_HALFWORD + 1)
               for v in range(min(vs), max(vs) + 1)]
        for cell in own:
            cells.setdefault(cell, []).append(ind)
    if not cells:
        return []

    # Faces that read a cell in common move together; faces that only sit
    # side by side can move apart (none reads the other's texels), which is
    # what lets strips of one tall card go into separate holes.
    parent = {}

    def root(i):
        while parent.setdefault(i, i) != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i
    for owners in cells.values():
        for ind in owners[1:]:
            parent[root(ind)] = root(owners[0])
    groups = {}
    for cell, owners in cells.items():
        groups.setdefault(root(owners[0]), []).append(cell)
    out = []
    for group in groups.values():
        xs = [c[0] for c in group]
        ys = [c[1] for c in group]
        packets = sorted({ind for cell in group for ind in cells[cell]})
        out.append(((min(xs) * TEXELS_PER_HALFWORD,
                     min(ys),
                     max(xs) * TEXELS_PER_HALFWORD + TEXELS_PER_HALFWORD - 1,
                     max(ys)), packets))
    # Biggest first: the hard one to place should be placed first.
    out.sort(key=lambda item: -((item[0][2] - item[0][0] + 1)
                                * (item[0][3] - item[0][1] + 1)))
    return out


def packet_boxes(blob, page):
    """{packet offset: its own UV box} for one page."""
    out = {}
    for ind, uvs in _packets(blob):
        if (blob[ind + PAGE_BYTE] & 0x1F) != page:
            continue
        us = [blob[ind + ou] for ou, _ov in uvs]
        vs = [blob[ind + ov] for _ou, ov in uvs]
        out[ind] = (min(us), min(vs), max(us), max(vs))
    return out


def _bbox(boxes):
    return (min(b[0] for b in boxes), min(b[1] for b in boxes),
            max(b[2] for b in boxes), max(b[3] for b in boxes))


def split_to_fit(blob, page, packets, boxes, fits, depth=0):
    """Cut a patch up until every piece fits somewhere.

    Connected patches are still sometimes the wrong SHAPE rather than
    the wrong size - free VRAM on this disc comes in blocks 64 wide and
    32 tall, so a 12x48 patch has nowhere to go even though it is only
    576 halfwords. Cutting it in half across its longer axis gives two
    12x24s, and those fit.

    The cut is made between FACES, not through the art: each face keeps
    its own UVs whole and lands in exactly one piece. Faces either side
    of the line can have boxes that overlap, which only means a few
    texels get copied twice - harmless, and much better than not
    placing at all."""
    box = _bbox([boxes[i] for i in packets])
    _x, _y, w, h = source_rect(page, box)
    if fits(w, h) or len(packets) < 2 or depth > 10:
        return [(box, packets)]
    # Halve whichever side is longer, by where each face's middle sits.
    across = (box[2] - box[0]) >= (box[3] - box[1])
    middle = ((box[0] + box[2]) / 2 if across else (box[1] + box[3]) / 2)
    low, high = [], []
    for ind in packets:
        b = boxes[ind]
        centre = ((b[0] + b[2]) / 2 if across else (b[1] + b[3]) / 2)
        (low if centre <= middle else high).append(ind)
    if not low or not high:
        return [(box, packets)]
    return (split_to_fit(blob, page, low, boxes, fits, depth + 1)
            + split_to_fit(blob, page, high, boxes, fits, depth + 1))


def already_there(blob, old_vram, dest_vram):
    """What the destination already has, byte for byte.

    Most of a model usually does not need moving. Tomba's own art is in
    AREA_01's chunk, which every area has loaded, so only the pages a
    single level owns are actually missing - and moving the rest would
    be work for nothing and space spent for nothing. Returns
    (pages already right, palettes already right)."""
    boxes, cluts = survey(blob)
    pages = {p for p, box in boxes.items()
             if cut(old_vram, source_rect(p, box))
             == cut(dest_vram, source_rect(p, box))}
    kept = {c for c in cluts
            if bytes(old_vram[c:c + 32]) == bytes(dest_vram[c:c + 32])}
    return pages, kept


def needed_for(blob, source_vram, area_vrams):
    """What is missing from AT LEAST ONE of the areas a model must work
    in, and so has to be relocated.

    Asking one area is what makes a migration look unnecessary when it
    is not: Tuxedo Tomba's page 24 is present in the outro's VRAM and in
    nothing else, so checking only there says "nothing to do" and the
    model still breaks everywhere. A page is left alone only when EVERY
    listed area already has it, byte for byte."""
    boxes, cluts = survey(blob)
    keep_pages = set(boxes)
    keep_cluts = set(cluts)
    for vram in area_vrams:
        pages, palettes = already_there(blob, source_vram, vram)
        keep_pages &= pages
        keep_cluts &= palettes
    return keep_pages, keep_cluts


def place(blob, moves, clut_dest, keep_cluts=()):
    """A Plan from destinations somebody has chosen.

    `moves` is [(page, box, packets, dest_page, dest_x, dest_y), ...] -
    normally a plan()'s own moves with some of their destinations
    changed - and `clut_dest` {source address: dest address}. This is
    what a hand-placed migration goes through; plan() is the same thing
    with the destinations searched for instead."""
    out = Plan()
    for page, box, packets, dest_page, dx, dy in moves:
        move = Move(page, box, packets, dest_page, dx, dy)
        move.check()
        out.moves.append(move)
    for old, new in sorted(clut_dest.items()):
        if old in keep_cluts:
            continue
        x, _y = psx_vram.clut_address_xy(new)
        if x % 16:
            raise MigrationError(
                _tr('a palette must start on a 16-halfword boundary, and 0x{0:X} is at x={1}').format(new, x))
        out.cluts[old] = new
    return out


def plan(blob, free, pages=None, clut_pages=None,
         keep_pages=(), keep_cluts=(), split=True):
    """Work out where a model's textures could go.

    `free` is the boolean halfword map from psx/vram_map. `pages`
    limits which texture pages may be used as destinations; the caller
    chooses, since which pages are really spare is a judgement about the
    disc rather than something the shard tables settle (see vram_map's
    header on the display buffers).

    `keep_pages` and `keep_cluts` are what the destination already has -
    normally already_there()'s answer. Anything in them is left pointing
    where it points, which is what keeps a migration down to the part
    that is actually missing.

    `split` places each connected patch of a page separately rather than
    one rectangle round the lot. It is on because the difference is not
    marginal: the Squirrel Suit's page-23 box is a whole 64x256 page and
    its patches come to 2092 halfwords, so the box asks for eight times
    the space and fails to place where the patches fit easily."""
    from psx import vram_map

    boxes, cluts = survey(blob)
    wanted = [p for p in sorted(boxes) if p not in keep_pages]
    cluts = [c for c in cluts if c not in keep_cluts]
    taken = free.copy()
    out = Plan()
    if keep_pages:
        out.notes.append(
            _tr('left alone (the destination already has them): page(s) {0}').format(', '.join(str(p) for p in sorted(keep_pages))))
    if keep_cluts:
        out.notes.append(
            _tr('palettes left alone: {0} of {1}').format(len(keep_cluts), len(keep_cluts) + len(cluts)))

    # A work queue rather than a fixed list: placing a patch eats the
    # space the next one was measured against, so a patch that no longer
    # fits is split and its halves pushed back instead of failing. That
    # is the difference between "nowhere free it fits" and a model that
    # places into whatever gaps are actually left.
    queue = []
    for page in wanted:
        if split:
            own = packet_boxes(blob, page)
            for box, packets in clusters(blob, page):
                queue.append((page, box, packets, own))
        else:
            packets = [ind for ind, _uvs in _packets(blob)
                       if (blob[ind + PAGE_BYTE] & 0x1F) == page]
            queue.append((page, boxes[page], packets, None))

    def area(item):
        rect = source_rect(item[0], item[1])
        return rect[2] * rect[3]

    while queue:
        # Biggest first: the awkward one gets its pick of the space.
        queue.sort(key=lambda item: -area(item))
        page, box, packets, own = queue.pop(0)
        _sx, _sy, w, h = source_rect(page, box)
        spots = vram_map.free_rects(taken, w, h, pages=pages, limit=1)
        if not spots:
            if own is not None and len(packets) > 1:
                halves = split_to_fit(blob, page, packets, own,
                                      lambda _w, _h: False, depth=10)
                if len(halves) > 1:
                    queue.extend((page, b, p, own) for b, p in halves)
                    continue
            raise MigrationError(
                _tr('page {0} has a {1}x{2} halfword patch and there is nowhere free it fits').format(page, w, h)
                + ("" if split else
                   _tr(" (placed as one rectangle - splitting would ask for "
                   "less)")))
        dx, dy, dest_page = spots[0]
        taken[dy:dy + h, dx:dx + w] = False
        move = Move(page, box, packets, dest_page, dx, dy)
        move.check()
        out.moves.append(move)

    for address in cluts:
        spots = vram_map.free_rects(taken, 16, 1,
                                    pages=clut_pages if clut_pages is not None
                                    else pages, limit=1, align=16)
        spot = next(((x, y) for x, y, _p in spots), None)
        if spot is None:
            raise MigrationError(
                _tr('palette 0x{0:X} needs 16 free halfwords starting on a 16-halfword boundary and there is nowhere it fits').format(address))
        dx, dy = spot
        taken[dy, dx:dx + 16] = False
        out.cluts[address] = dx * 2 + dy * psx_vram.VRAM_STRIDE
    return out


class _Known:
    """Where in a VRAM a patch's pixels or a palette already are. `stays`
    marks the cells whose content can be relied on."""

    def __init__(self, vram, stays):
        import numpy as np
        self.hw = np.frombuffer(bytes(vram), "<u2").reshape(512, 1024).copy()
        self.stays = stays.copy()

    def find(self, xs, ys, values):
        """(dx, dy) that takes these cells to equal ones inside one page, or None."""
        import numpy as np
        inside = self.hw[self.stays]
        if not len(inside):
            return None
        counts = np.bincount(inside, minlength=65536)[values]
        k = int(np.argmin(counts))              # the rarest cell gives the fewest places to try
        if not counts[k]:
            return None
        cy, cx = np.nonzero((self.hw == values[k]) & self.stays)
        left, top, wide, tall = xs.min() - xs[k], ys.min() - ys[k], np.ptp(xs), np.ptp(ys)
        x0, y0 = cx + left, cy + top
        fits = ((x0 >= 0) & (y0 >= 0) & (x0 + wide < 1024) & (y0 + tall < 512)
                & (x0 // 64 == (x0 + wide) // 64) & (y0 // 256 == (y0 + tall) // 256))
        for x, y in zip(cx[fits], cy[fits]):
            px, py = xs - xs[k] + x, ys - ys[k] + y
            if (self.hw[py, px] == values).all() and self.stays[py, px].all():
                return int(x - xs[k]), int(y - ys[k])
        return None

    def palette(self, words):
        import numpy as np
        rows = self.hw.reshape(512, 64, 16)
        same = (rows == words).all(axis=2) & self.stays.reshape(512, 64, 16).all(axis=2)
        at = np.argwhere(same)
        return (int(at[0][1]) * 16, int(at[0][0])) if len(at) else None


def _snug_spot(free, w, h, pages=None, align=1):
    """[(x, y, page)] of the place a `w` x `h` block fits tightest - the most
    of its rim against what is taken or a page's edge - or []. Leftover VRAM is
    strips and corners, and taking the first place that fits shreds it."""
    import numpy as np
    from psx import vram_map
    best = None
    for page in (pages if pages is not None else range(32)):
        x0, y0 = page % 16 * psx_vram.PAGE_HALFWORDS, page // 16 * psx_vram.PAGE_ROWS
        busy = np.ones((psx_vram.PAGE_ROWS + 2, psx_vram.PAGE_HALFWORDS + 2), np.int32)
        busy[1:-1, 1:-1] = ~free[y0:y0 + psx_vram.PAGE_ROWS, x0:x0 + psx_vram.PAGE_HALFWORDS]
        total = np.zeros((busy.shape[0] + 1, busy.shape[1] + 1), np.int32)
        total[1:, 1:] = busy.cumsum(0).cumsum(1)

        def inside(top, left, tall, wide, n, m):
            """Taken cells in the tall x wide block at each of n x m corners from (top, left)."""
            a = total[top:top + n, left:left + m]
            b = total[top + tall:top + tall + n, left:left + m]
            c = total[top:top + n, left + wide:left + wide + m]
            d = total[top + tall:top + tall + n, left + wide:left + wide + m]
            return d - b - c + a
        n, m = psx_vram.PAGE_ROWS - h + 1, psx_vram.PAGE_HALFWORDS - w + 1
        if n <= 0 or m <= 0:
            continue
        fits = inside(1, 1, h, w, n, m) == 0
        if align > 1:
            fits[:, [x for x in range(m) if (x0 + x) % align]] = False
        if not fits.any():
            continue
        rim = inside(0, 0, h + 2, w + 2, n, m)
        rim = np.where(fits, rim, -1)
        k = int(rim.argmax())
        if best is None or rim.flat[k] > best[0]:
            best = int(rim.flat[k]), (x0 + k % m, y0 + k // m, page)
    return [best[1]] if best else []


def _cells(blob, page, packets, boxes):
    """(xs, ys): the VRAM cells these packets of one page read."""
    import numpy as np
    from psx import vram_map
    column = (page % psx_vram.ATLAS_COLUMNS) * psx_vram.PAGE_HALFWORDS
    row = (page // psx_vram.ATLAS_COLUMNS) * psx_vram.PAGE_ROWS
    cells = vram_map.empty_map()
    for ind in packets:
        u0, v0, u1, v1 = boxes[ind]
        cells[row + v0:row + v1 + 1, column + u0 // 4:column + u1 // 4 + 1] = True
    ys, xs = np.nonzero(cells)
    return xs, ys


def plan_many(blobs, free, pages=None, clut_pages=None, split=True, prefer=None,
              vrams=None, area=None, stays=None, replaced=None):
    """plan() for several blobs at once - [Plan] in the same order.

    Every patch of every blob goes in one queue, biggest first, so a large
    patch of one model cannot carve the space up before a smaller but
    awkward patch of another gets its turn. With `prefer` (a part of `free`,
    e.g. art being replaced, inside shards that already exist) each patch
    and palette goes there when it fits and into the rest of `free` only
    when it does not.

    With `vrams` (what each blob was drawn against) and `area` (what the
    destination has loaded) identical art is stored once: a patch or palette
    already in the `stays` cells of `area`, in art being `replaced`, or
    placed for another blob a moment ago, is pointed at instead of copied."""
    import numpy as np
    from psx import vram_map
    taken = free.copy()
    known = None
    if vrams is not None:
        kept = stays if stays is not None else vram_map.empty_map()
        known = _Known(area, kept | replaced if replaced is not None else kept)
        sources = [np.frombuffer(bytes(v), "<u2").reshape(512, 1024) for v in vrams]

    def spot_in(where, w, h, page_set, align):
        if known is not None:
            return _snug_spot(where, w, h, page_set, align)
        return vram_map.free_rects(where, w, h, pages=page_set, limit=1, align=align)

    def find(w, h, page_set, align=1):
        if prefer is not None:
            spots = spot_in(taken & prefer, w, h, page_set, align)
            if spots:
                return spots
        return spot_in(taken, w, h, page_set, align)

    def reused(n, page, box, packets):
        """A Move onto the same pixels, or None."""
        xs, ys = _cells(blobs[n], page, packets, packet_boxes(blobs[n], page))
        shift = known.find(xs, ys, sources[n][ys, xs])
        if shift is None:
            return None
        dx, dy = shift
        sx, sy, _w, _h = source_rect(page, box)
        move = Move(page, box, packets, int((xs[0] + dx) // 64 + (ys[0] + dy) // 256 * 16), sx + dx, sy + dy)
        move.check()
        move.reuse = True
        return move, xs + dx, ys + dy
    out = [Plan() for _ in blobs]
    queue = []
    for n, blob in enumerate(blobs):
        boxes, _cluts = survey(blob)
        for page in sorted(boxes):
            if split:
                own = packet_boxes(blob, page)
                for box, packets in clusters(blob, page):
                    queue.append((n, page, box, packets, own))
            else:
                packets = [ind for ind, _uvs in _packets(blob)
                           if (blob[ind + PAGE_BYTE] & 0x1F) == page]
                queue.append((n, page, boxes[page], packets, None))
    cluts = [(n, address) for n, blob in enumerate(blobs) for address in survey(blob)[1]]
    if known is not None:
        # what is there already is claimed before anything new is written
        left, claimed = [], vram_map.empty_map()
        for item in queue:
            hit = reused(*item[:4])
            if hit is None:
                left.append(item)
                continue
            out[item[0]].moves.append(hit[0])
            claimed[hit[2], hit[1]] = True
        queue = left
        left = []
        for n, address in cluts:
            x, y = psx_vram.clut_address_xy(address)
            spot = known.palette(sources[n][y, x:x + 16])
            if spot is None:
                left.append((n, address))
                continue
            out[n].cluts[address] = spot[0] * 2 + spot[1] * psx_vram.VRAM_STRIDE
            out[n].reused.add(address)
            claimed[spot[1], spot[0]:spot[0] + 16] = True
        cluts = left
        taken &= ~claimed
        known.stays = kept | claimed        # the rest of the replaced art may be written over

    def area_of(item):
        rect = source_rect(item[1], item[2])
        return rect[2] * rect[3]

    while queue:
        queue.sort(key=lambda item: -area_of(item))
        n, page, box, packets, own = queue.pop(0)
        if known is not None:
            hit = reused(n, page, box, packets)
            if hit is not None:
                out[n].moves.append(hit[0])
                continue
        sx, sy, w, h = source_rect(page, box)
        spots = find(w, h, pages)
        if not spots:
            if own is not None and len(packets) > 1:
                halves = split_to_fit(blobs[n], page, packets, own, lambda _w, _h: False, depth=10)
                if len(halves) > 1:
                    queue.extend((n, page, b, p, own) for b, p in halves)
                    continue
            raise MigrationError(_tr('page {0} has a {1}x{2} halfword patch and there is nowhere free it fits').format(page, w, h))
        dx, dy, dest_page = spots[0]
        taken[dy:dy + h, dx:dx + w] = False
        move = Move(page, box, packets, dest_page, dx, dy)
        move.check()
        out[n].moves.append(move)
        if known is not None:
            known.hw[dy:dy + h, dx:dx + w] = sources[n][sy:sy + h, sx:sx + w]
            known.stays[dy:dy + h, dx:dx + w] = True
    for n, address in cluts:
        x, y = psx_vram.clut_address_xy(address)
        spot = known.palette(sources[n][y, x:x + 16]) if known is not None else None
        if spot is not None:
            out[n].reused.add(address)
        else:
            spots = find(16, 1, clut_pages if clut_pages is not None else pages, align=16)
            if not spots:
                raise MigrationError(_tr('palette 0x{0:X} needs 16 free halfwords on a 16-halfword boundary and there is nowhere it fits').format(address))
            spot = spots[0][:2]
            taken[spot[1], spot[0]:spot[0] + 16] = False
            if known is not None:
                known.hw[spot[1], spot[0]:spot[0] + 16] = sources[n][y, x:x + 16]
                known.stays[spot[1], spot[0]:spot[0] + 16] = True
        out[n].cluts[address] = spot[0] * 2 + spot[1] * psx_vram.VRAM_STRIDE
    return out


def shrunk(blob, vram, sixteenths, keep_pages=()):
    """(blob, vram) drawing the same with its patches at sixteenths/16 of their
    size, except on `keep_pages`. Each patch gets a place of its own on an empty
    VRAM: patches of one page may lie inside each other's boxes."""
    import numpy as np
    from psx import vram_map
    old = np.frombuffer(bytes(vram), "<u2").reshape(512, 1024)
    out, stage, free = bytearray(blob), np.zeros_like(old), ~vram_map.empty_map()
    boxes, cluts = survey(blob)
    for x, y in map(psx_vram.clut_address_xy, cluts):
        stage[y, x:x + 16], free[y, x:x + 16] = old[y, x:x + 16], False
    uvs = dict(_packets(blob))
    patches = [(page, box, packets) for page in boxes for box, packets in clusters(blob, page)]
    for page, box, packets in sorted(patches, key=lambda p: -(p[1][3] - p[1][1])):
        x, y, w, h = source_rect(page, box)
        block = old[y:y + h, x:x + w]
        texels = (block[..., None] >> np.arange(0, 16, 4) & 15).reshape(h, w * 4)
        scale = 16 if page in keep_pages else sixteenths
        wide, tall = max(1, w * 4 * scale // 16), max(1, h * scale // 16)
        nw = -(-wide // 8) * 2
        cols = np.minimum((np.arange(nw * 4) * 2 + 1) * w * 4 // (2 * wide), w * 4 - 1)
        rows = (np.arange(tall) * 2 + 1) * h // (2 * tall)
        small = texels[rows][:, cols].reshape(tall, nw, 4).astype("<u2")
        spots = _snug_spot(free, nw, tall)
        if not spots:
            raise MigrationError(_tr('page {0} has a {1}x{2} halfword patch and there is nowhere free it fits').format(page, nw, tall))
        dx, dy, dest = spots[0]
        free[dy:dy + tall, dx:dx + nw] = False
        stage[dy:dy + tall, dx:dx + nw] = (small << np.arange(0, 16, 4)).sum(axis=2)
        left, top = (x - page % 16 * 64) * 4, y % 256
        for ind in packets:
            out[ind + PAGE_BYTE] = out[ind + PAGE_BYTE] & 0xE0 | dest
            for ou, ov in uvs[ind]:
                out[ind + ou] = (dx % 64) * 4 + min((blob[ind + ou] - left) * wide // (w * 4), wide - 1)
                out[ind + ov] = dy % 256 + min((blob[ind + ov] - top) * tall // h, tall - 1)
    return bytes(out), stage.astype("<u2").tobytes()


def retarget(blob, plan_):
    """`blob` with every packet pointing at the plan's destinations.

    Per packet rather than per page: a page is moved as several patches
    (see clusters()) and each has its own offset, so which patch a face
    belongs to decides how far its UVs shift."""
    by_packet = {}
    for move in plan_.moves:
        for ind in move.packets:
            by_packet[ind] = move
    out = bytearray(blob)
    for ind, uvs in _packets(out):
        move = by_packet.get(ind)
        if move is not None:
            dest, du, dv = move.dest_page, move.du, move.dv
            # Bits 5-6 are the blend mode and stay put; only the page
            # number in the low five bits changes.
            out[ind + PAGE_BYTE] = (out[ind + PAGE_BYTE] & 0xE0) | dest
            for ou, ov in uvs:
                out[ind + ou] = (out[ind + ou] + du) & 0xFF
                out[ind + ov] = (out[ind + ov] + dv) & 0xFF
        word = struct.unpack_from("<H", out, ind + CLUT_WORD)[0]
        new = plan_.cluts.get(_clut_address(word))
        if new is not None:
            struct.pack_into("<H", out, ind + CLUT_WORD,
                             _clut_word(new, word))
    return bytes(out)


def cut(vram, rect):
    """The bytes of a halfword rectangle of VRAM, row by row."""
    x, y, w, h = rect
    out = bytearray()
    for row in range(h):
        at = (y + row) * psx_vram.VRAM_STRIDE + x * 2
        out += bytes(vram[at:at + w * 2])
    return bytes(out)


def patch(vram, shards):
    """`vram` with every shard's own pixels written in - what it would
    look like once shards_for()'s work has actually landed there.

    Used both to prove a plan is safe (verify() samples this) and to
    show it, in the migration dialog's own preview - one patch, so
    neither can show something the other would disagree with."""
    out = bytearray(vram)
    for x, y, w, h, pixels in shards:
        for row in range(h):
            at = (y + row) * psx_vram.VRAM_STRIDE + x * 2
            out[at:at + w * 2] = pixels[row * w * 2:(row + 1) * w * 2]
    return out


def shards_for(plan_, vram):
    """[(x, y, w, h, pixels), ...] to add to a destination chunk.

    Pixels come out of the VRAM the model was drawn against, so what
    lands is exactly what it was sampling before."""
    out = []
    for move in plan_.moves:
        if move.reuse:
            continue
        dest = move.dest_rect
        out.append((dest[0], dest[1], dest[2], dest[3],
                    cut(vram, move.src_rect)))
    for old, new in sorted(plan_.cluts.items()):
        if old in plan_.reused:
            continue
        x, y = psx_vram.clut_address_xy(new)
        out.append((x, y, 16, 1, bytes(vram[old:old + 32])))
    return out


def split_shards(shards, dest_vram):
    """(shards that must be written, shards already there) .

    Two models can share art. Tuxedo Tomba's black and red suits have
    byte-identical pixels on both the pages they sample and differ only
    in three palettes, so migrating the second one after the first
    should point at the first one's copy rather than write a second.

    A destination holding exactly the bytes we were going to put there
    is not a collision - it is the same texture, and the only work left
    is retargeting the UVs at it."""
    write, reuse = [], []
    for shard in shards:
        x, y, w, h, pixels = shard
        (reuse if cut(dest_vram, (x, y, w, h)) == pixels else write).append(shard)
    return write, reuse


def verify(before, after, old_vram, new_vram):
    """Check every packet still reads the same texels.

    The only test that means anything: a migration is correct when the
    picture is unchanged, and the way to know is to sample both models
    against their own VRAM and compare. Returns (checked, [mismatches])."""
    from formats.animation import uv_anim

    pages_before = {}
    pages_after = {}
    checked = 0
    bad = []
    for (ind_b, uvs_b), (ind_a, uvs_a) in zip(_packets(before),
                                              _packets(after)):
        page_b = before[ind_b + PAGE_BYTE] & 0x1F
        page_a = after[ind_a + PAGE_BYTE] & 0x1F
        if page_b not in pages_before:
            pages_before[page_b] = uv_anim.page_texels(old_vram, page_b)
        if page_a not in pages_after:
            pages_after[page_a] = uv_anim.page_texels(new_vram, page_a)
        for (ou, ov), (nu, nv) in zip(uvs_b, uvs_a):
            u0, v0 = before[ind_b + ou], before[ind_b + ov]
            u1, v1 = after[ind_a + nu], after[ind_a + nv]
            checked += 1
            if pages_before[page_b][v0, u0] != pages_after[page_a][v1, u1]:
                bad.append((page_b, u0, v0, page_a, u1, v1))
    return checked, bad


def same_picture(before, after, old_vram, new_vram):
    """Packets that would not draw the same picture: every texel of each
    face's UV box and all sixteen colours, where verify() samples corners."""
    import numpy as np
    from formats.animation import uv_anim
    pages = {}

    def picture(blob, ind, uvs, vram, side):
        page = blob[ind + PAGE_BYTE] & 0x1F
        if (side, page) not in pages:
            pages[side, page] = uv_anim.page_texels(vram, page)
        us, vs = [blob[ind + ou] for ou, _ov in uvs], [blob[ind + ov] for _ou, ov in uvs]
        clut = _clut_address(struct.unpack_from("<H", blob, ind + CLUT_WORD)[0])
        words = np.frombuffer(bytes(vram[clut:clut + 32]), "<u2")
        return (words[pages[side, page][min(vs):max(vs) + 1, min(us):max(us) + 1] & 15],
                [(u - min(us), v - min(vs)) for u, v in zip(us, vs)])
    bad = []
    for (a, ua), (b, ub) in zip(_packets(before), _packets(after)):
        p, q = picture(before, a, ua, old_vram, 0), picture(after, b, ub, new_vram, 1)
        if p[1] != q[1] or not np.array_equal(p[0], q[0]):
            bad.append((a, b))
    return bad
