"""Finding and cutting up the voice track.

VOICE.XA holds the spoken dialogue as 32 interleaved channels (see
formats/audio/xa.py). What it does not hold is any marking of where one line
ends and the next begins: the game is told which channel to play, from
which sector, and for how long, so a clip is only a clip because
something outside the file said so.

There are two ways to cut it up. The exact one is the clip table in the
area's overlay, which says where each clip starts and how long it runs -
see find_tables() below. The other, used for browsing a channel when no
overlay is in hand, is to decode it and cut where it falls quiet; that
lands close but should not be mistaken for the real boundaries, since a
line with a pause in it splits and two lines run together when the gap
between them is short.

Two sources work: a raw 2352-byte disc track, and a VOICE.XA extracted
properly - 2324 bytes a sector, which extract_voice() writes. What does
not work is a VOICE.XA copied as if it were an ordinary file, as a CD
folder or a 2048-byte ISO carries: that discards 276 bytes of every
sector, 12% of the audio, and nothing can put it back.
"""
import mmap
import struct
import os

from formats.audio import xa
from disc.iso9660 import ISO9660Reader
from game import game_build
from gui.i18n import tr as _tr

# What counts as silence when cutting a channel into clips.
QUIET_LEVEL = 200          # amplitude, out of 32767
QUIET_WINDOW = 1024        # samples judged at a time
MIN_GAP = 0.30             # seconds of quiet before it separates two clips
MIN_CLIP = 0.20            # seconds; anything shorter is not a line



class VoiceError(Exception):
    """Raised when a disc image can't give us the voice track."""


# A05's operations-room script reaches its voice table through an indirect
# dispatcher rather than the two case forms read_dispatch() recognizes.
# It is the sole channel absent from that reader's otherwise complete US
# retail result; retaining it here makes the list reflect the game's use.
_INDIRECT_DISPATCH_CHANNELS = {"A05.BIN": (0,)}


def indirect_dispatch_channels(name):
    """Channels known through an overlay's indirect dispatch path."""
    return _INDIRECT_DISPATCH_CHANNELS.get(name.upper(), ())


def find_track(path):
    """(lba, sectors) of VOICE.XA in a raw disc image.

    Only the data track will do. The other two things that look like they
    ought to work are both refused here rather than left to fail later as
    noise: a bin/cue's second track is CD audio with no filesystem at
    all, and an extracted VOICE.XA - or one out of a 2048-byte ISO - has
    had 276 bytes cut out of every sector and is not decodable."""
    name = os.path.basename(path)
    if name.upper().endswith(".XA"):
        # A clean Form 2 extraction is usable on its own: 2324 bytes a
        # sector, channels still in their fixed interleave. One that
        # divides by 2048 was copied as an ordinary file, which threw
        # away 276 bytes of every sector - 12% of the audio - and that
        # cannot be put back.
        frame = xa.framing(path)
        size = os.path.getsize(path)
        if frame == xa.FLAT:
            return 0, size // xa.FORM2_LEN
        if frame == xa.RAW:
            return 0, size // xa.SECTOR
        raise VoiceError(
            _tr('{0} is {1:,} bytes, which divides by 2048 - it was copied as an ordinary file, and that discards 276 bytes of every sector (12% of the audio, unrecoverably). Open the bin/cue data track, or use Voice > Extract VOICE.XA to write a good copy into the folder.').format(name, size))
    # Mapped rather than read. A data track is hundreds of megabytes and
    # this runs on every disc open; pulling it into memory twice over is
    # enough to take the process down. Reading only the head instead is
    # not an option - the reader checks the image against the size its
    # own directory declares, and a partial read fails that.
    with open(path, "rb") as f:
        try:
            data = mmap.mmap(f.fileno(), 0, access=mmap.ACCESS_READ)
        except (ValueError, OSError):
            data = f.read()
        try:
            try:
                reader = ISO9660Reader(data)
            except Exception:
                raise VoiceError(
                    _tr("{0} has no filesystem in it. A bin/cue's Track 2 is plain CD audio, not the data track - open Track 1.").format(name))
            if reader.sector_size != xa.SECTOR:
                raise VoiceError(
                    _tr('{0} has {1}-byte sectors. The voice track is Mode 2 Form 2 and only survives in a raw 2352-byte image - the data track of a bin/cue rip.').format(name, reader.sector_size))

            found = []

            def walk(lba, size, depth=0):
                for entry in reader.list_directory(lba, size):
                    entry_name = reader.clean_name(entry.name)
                    if not entry_name:
                        continue
                    if entry.is_dir:
                        if depth < 2:
                            walk(entry.lba, entry.size, depth + 1)
                    elif entry_name.upper() == "VOICE.XA":
                        found.append((entry.lba, entry.size))

            walk(reader.root_lba, reader.root_size)
            if not found:
                raise VoiceError(_tr("No VOICE.XA in this image."))
            lba, size = found[0]
            return lba, size // 2048
        finally:
            if isinstance(data, mmap.mmap):
                data.close()


def find_file(image_path, wanted):
    """(lba, sectors) of a named file in a raw disc track, or None.

    The same walk find_track does, for any file - the music tracks as
    well as the voice one. Sectors, not bytes: a Form 2 file's directory
    size counts 2048 a sector where it really holds 2324, so the byte
    figure is not the length of anything."""
    wanted = wanted.upper()
    with open(image_path, "rb") as f:
        try:
            data = mmap.mmap(f.fileno(), 0, access=mmap.ACCESS_READ)
        except (ValueError, OSError):
            data = f.read()
        try:
            reader = ISO9660Reader(data)
            if reader.sector_size != xa.SECTOR:
                return None
            found = []

            def walk(lba, size, depth=0):
                for entry in reader.list_directory(lba, size):
                    name = reader.clean_name(entry.name)
                    if not name:
                        continue
                    if entry.is_dir:
                        if depth < 2:
                            walk(entry.lba, entry.size, depth + 1)
                    elif name.upper() == wanted:
                        found.append((entry.lba, entry.size // 2048))

            walk(reader.root_lba, reader.root_size)
            return found[0] if found else None
        except Exception:
            return None
        finally:
            if isinstance(data, mmap.mmap):
                data.close()


def extract_file(image_path, wanted):
    """One file's bytes out of a disc image, by name, or None.

    The overlays are not unpacked when a disc is opened as an image, so
    the one an area needs is pulled straight out of the image instead of
    making the user find a BIN folder that may not exist. A demo disc has
    several programs: the folder the game is in comes first."""
    from disc.iso_handler import _game_folder
    wanted = wanted.upper()
    with open(image_path, "rb") as f:
        try:
            data = mmap.mmap(f.fileno(), 0, access=mmap.ACCESS_READ)
        except (ValueError, OSError):
            data = f.read()
        try:
            reader = ISO9660Reader(data)
            found = []

            def walk(lba, size, depth=0):
                for entry in reader.list_directory(lba, size):
                    name = reader.clean_name(entry.name)
                    if not name:
                        continue
                    if entry.is_dir:
                        if depth < 2:
                            walk(entry.lba, entry.size, depth + 1)
                    elif name.upper() == wanted:
                        found.append((entry.lba, entry.size))

            folder = _game_folder(reader)
            if folder:
                walk(*folder)
            walk(reader.root_lba, reader.root_size)
            if not found:
                return None
            lba, size = found[0]
            return reader.read_file(lba, size)
        except Exception:
            return None
        finally:
            if isinstance(data, mmap.mmap):
                data.close()


def dispatch_channels(image_path):
    """{channel: [BIN name, ...]} used by every overlay on a disc.

    The overlay dispatch is the game's own channel selection, so this is
    both quicker and more complete than waiting for a TXTD panel to be
    opened and then inferring channels from audio boundaries.
    """
    out = {}
    with open(image_path, "rb") as f:
        try:
            data = mmap.mmap(f.fileno(), 0, access=mmap.ACCESS_READ)
        except (ValueError, OSError):
            data = f.read()
        try:
            reader = ISO9660Reader(data)
            if reader.sector_size != xa.SECTOR:
                return out

            def walk(lba, size, depth=0):
                for entry in reader.list_directory(lba, size):
                    name = reader.clean_name(entry.name)
                    if not name:
                        continue
                    if entry.is_dir:
                        if depth < 2:
                            walk(entry.lba, entry.size, depth + 1)
                    elif name.upper().endswith(".BIN"):
                        try:
                            dispatch = read_dispatch(
                                reader.read_file(entry.lba, entry.size))
                        except Exception:
                            continue
                        for _master, (_table, channel, _block) in dispatch.items():
                            names = out.setdefault(channel, [])
                            if name not in names:
                                names.append(name)
                        for channel in indirect_dispatch_channels(name):
                            names = out.setdefault(channel, [])
                            if name not in names:
                                names.append(name)

            walk(reader.root_lba, reader.root_size)
        except Exception:
            return {}
        finally:
            if isinstance(data, mmap.mmap):
                data.close()
    for names in out.values():
        names.sort()
    return out


def extract_voice(image_path, out_path):
    """Write a usable VOICE.XA out of a raw disc track.

    Copies the 2324-byte Form 2 payloads back to back, which is what an
    ordinary file copy gets wrong. The result opens on its own, so a CD
    folder can carry working audio."""
    lba, sectors = find_track(image_path)
    with open(image_path, "rb") as src, open(out_path, "wb") as dst:
        for i in range(sectors):
            src.seek((lba + i) * xa.SECTOR)
            raw = src.read(xa.SECTOR)
            if len(raw) < xa.SECTOR:
                break
            dst.write(raw[xa.PAYLOAD:xa.PAYLOAD + xa.FORM2_LEN])
    return out_path


def clips(samples, rate):
    """Where a decoded channel falls quiet -> [(start, end)] in samples.

    Runs of quiet longer than MIN_GAP separate clips; the quiet itself is
    left out, so a clip starts and ends on sound."""
    if not samples:
        return []
    quiet = []
    for i in range(0, len(samples) - QUIET_WINDOW, QUIET_WINDOW):
        loud = False
        for s in samples[i:i + QUIET_WINDOW]:
            if s > QUIET_LEVEL or s < -QUIET_LEVEL:
                loud = True
                break
        quiet.append(not loud)

    gap = max(1, int(MIN_GAP * rate) // QUIET_WINDOW)
    out = []
    start = None
    run = 0
    for i, is_quiet in enumerate(quiet + [True]):
        if is_quiet:
            run += 1
            continue
        if run >= gap and start is not None:
            end = (i - run) * QUIET_WINDOW
            if (end - start) / rate >= MIN_CLIP:
                out.append((start, end))
            start = None
        if start is None:
            start = i * QUIET_WINDOW
        run = 0
    if start is not None:
        end = len(samples)
        if (end - start) / rate >= MIN_CLIP:
            out.append((start, end))
    return out


def channel_clips(image, lba, sectors, channel, limit=None):
    """Decode one channel and cut it up: (samples, rate, [(start, end)])."""
    frame = xa.framing(image) or xa.RAW
    with open(image, "rb") as f:
        chans = xa.channel_map(f, lba, sectors, frame)
        key = next((k for k in chans if k[1] == channel), None)
        if key is None:
            return [], 37800, []
        samples, rate, _ch = xa.decode_channel(f, lba, chans[key], limit,
                                               frame)
    return samples, rate, clips(samples, rate)


# --- linking a line of text to its clip ------------------------------
#
# A TXTD entry carries `extra`; 0xFFFF means the line has no voice, and
# otherwise the low byte indexes a table in the area's overlay:
#
#     (u16 start_block, u16 length_blocks)[]
#
# VOICE.XA interleaves 32 channels, so a "block" is 32 sectors and one
# channel contributes one sector to each. A clip is therefore
#
#     sector = (start_block + b) * 32 + channel,   b = 0 .. length-1
#
# The tables give themselves away by being a chain: each entry starts
# where the previous one ended, so start[n+1] == start[n] + len[n] holds
# from the first entry (which starts at 0) to the last. An overlay holds
# several of them, one per channel it draws voice from.
#
# Verified against four savestates taken on known lines: DuckStation's
# CDROM state had the head at exactly the block each table entry names.

MIN_TABLE = 8              # entries before a chain is believable
BLOCK = 32                 # sectors per interleave block

# Where an overlay is loaded. Found by locating A00.BIN inside a
# DuckStation savestate's RAM, which matched the file for 284,652 of its
# 285,096 bytes; the overlays share the slot, so one address serves all.
OVERLAY_BASE = 0x80108F9C


def _sx(imm):
    """A 16-bit immediate as MIPS sign-extends it."""
    return imm - 0x10000 if imm > 0x7FFF else imm


def _case_anchor(word, a3_at):
    """(channel, hi, lo) at a case's channel-setting instruction, or
    None - the base-INDEPENDENT half of the pattern _parse_case looks
    for:

        lui   v0, hi            (often in a branch delay slot above,
        addiu v0, v0, lo         and shared with the case beside it)
        addiu a3, zero, n       <- the channel: the anchor

    Split out from _parse_case so find_overlay_base can reuse the exact
    same structural match to locate candidate table addresses without
    already knowing the base those addresses are relative to."""
    w = word(a3_at)
    channel = w & 0xFFFF
    if (w >> 26 != 0x09 or (w >> 16) & 31 != 7 or (w >> 21) & 31 != 0
            or channel >= BLOCK):
        return None
    for back in range(1, 4):
        u = word(a3_at - back * 4)
        if u >> 26 == 0x09 and (u >> 16) & 31 == 2:      # addiu v0, v0, lo
            lo = u & 0xFFFF
            for further in range(back + 1, back + 14):
                v = word(a3_at - further * 4)
                if v >> 26 == 0x0F and (v >> 16) & 31 == 2:   # lui v0, hi
                    return channel, v & 0xFFFF, lo
            break
    return None


def _parse_case(word, top, a3_at, base, overlay_path):
    """One dispatch case, anchored on its channel instruction - see
    _case_anchor for the address half of the pattern.

    A case sets three things and jumps to a shared tail; the last one
    is the only part that needs a base at all:

        lui   v0, hi
        addiu v0, v0, lo         -> clip_table = (hi,lo) - base
        addiu a3, zero, n       <- the channel: the anchor
        addiu a2, zero, b       <- block offset, right after, sometimes
                                   past the jump in its delay slot

    The search has to be asymmetric. The clip table is always behind the
    channel and the offset always ahead of it; looking backwards for the
    offset picks up the previous case's, which is how A0J's second
    master came out with offset 0 instead of 796."""
    found = _case_anchor(word, a3_at)
    if found is None:
        return None
    channel, hi, lo = found
    clip_table = (hi << 16) + _sx(lo) - base
    if not (0 <= clip_table < top):
        return None
    if not read_clip_table(overlay_path, clip_table):
        return None

    offset = 0
    for ahead in range(1, 4):
        v = word(a3_at + ahead * 4)
        op, rt, rs = v >> 26, (v >> 16) & 31, (v >> 21) & 31
        if op == 0x09 and rt == 6 and rs == 0:
            offset = v & 0xFFFF
            break
        if v == 0x00003021:                              # addu a2, zero, zero
            break
    return clip_table, channel, offset


def _case_near(word, top, at, base, overlay_path):
    """The case reached at `at` - its channel is within a few words."""
    for k in range(6):
        found = _parse_case(word, top, at + k * 4, base, overlay_path)
        if found:
            return found
    return None


def _overlay_data(overlay):
    if isinstance(overlay, (bytes, bytearray, memoryview)):
        return overlay
    with open(overlay, 'rb') as stream:
        return stream.read()


def find_overlay_base(overlay_path):
    """Where this overlay is actually loaded in RAM, worked out from
    its own bytes rather than assumed.

    OVERLAY_BASE was read off one savestate, and only that build's
    overlays land exactly there - every other region's retail disc
    (checked: DE, JP, SP) links its own overlays several kilobytes to
    tens of kilobytes away from it, almost certainly because a
    differently-sized MAIN.EXE (different embedded strings, different
    language data) shifts where the free RAM the overlay loads into
    actually starts. The CASE-DISPATCH CODE ITSELF is not what moves -
    _case_anchor's instruction shape (lui/addiu building an address,
    addiu a3 setting the channel) is exactly as present in every one of
    those builds as it is in the one OVERLAY_BASE came from.

    So rather than guess a base, this finds every place in the overlay
    that looks like a case (_case_anchor, deliberately base-independent)
    and asks what base would put its (hi, lo) address on top of one of
    find_tables()'s own base-independent table positions. A handful of
    real cases (this build uses the pattern at all) landing on the same
    value settles it - a coincidental hit is easy once, converging
    across several different case sites on one real disc essentially
    never happens by chance.

    None if nothing lines up - a build with no clip tables at all, or
    one whose compiler didn't build addresses this way."""
    from collections import Counter

    data = _overlay_data(overlay_path)
    top = len(data) - 4

    # Clip-count voting can shift the base by one short table: localized
    # discs have six-entry tables that find_tables intentionally skips.
    # Independently corroborate the load address with native call targets.
    from game.game_build import overlay_base as code_overlay_base
    native_base = code_overlay_base(data)
    if native_base is not None:
        words = struct.unpack_from(f'<{len(data)//4}I', data)
        prologues = {i*4 for i, w in enumerate(words)
                     if w >> 16 == 0x27BD and w & 0x8000}
        calls = {0x80000000 | ((w & 0x3FFFFFF) << 2) for w in words if w >> 26 == 3}
        if sum(target-native_base in prologues for target in calls) >= 3:
            return native_base

    def word(at):
        return struct.unpack_from("<I", data, at)[0] if 0 <= at < top else 0

    tables = {offset for offset, _entries in find_tables(overlay_path)}
    if not tables:
        return None
    votes = Counter()
    for a3_at in range(0, top, 4):
        found = _case_anchor(word, a3_at)
        if found is None:
            continue
        _channel, hi, lo = found
        addr = (hi << 16) + _sx(lo)
        for t in tables:
            base = addr - t
            if 0x80000000 <= base < 0x80200000:
                votes[base] += 1
    if not votes:
        return None
    base, count = votes.most_common(1)[0]
    return base if count >= 2 else None


def read_dispatch(overlay_path, base=None):
    """{master: (clip table offset, channel, block offset)} from the code.

    The overlay picks a master's voice in a short run of instructions -
    see _parse_case. Two shapes reach those cases:

      - the bigger areas use a jump table, `lw v0, 0(v1)` then `jr v0`,
        indexed by the master. That order IS the master order, so it is
        used wherever it is found.
      - the small ones branch to the cases instead, and there the cases
        appear in master order in the code.

    This is the game's own mapping rather than a guess at it, so it
    needs no audio, no probing and no cache.

    `base` defaults to whatever find_overlay_base works out for this
    exact file, falling back to the address one build's savestate
    confirmed only when nothing lines up - so a different region or
    proto build isn't stuck assuming it links its overlays where the US
    retail disc does."""
    if base is None:
        base = find_overlay_base(overlay_path) or game_build.current().overlay_base
    data = _overlay_data(overlay_path)
    top = len(data) - 4

    def word(at):
        return struct.unpack_from("<I", data, at)[0] if 0 <= at < top else 0

    # --- a jump table, if this overlay has one -----------------------
    best = {}
    for site in range(0, top, 4):
        if word(site) != 0x8C620000 or word(site + 8) != 0x00400008:
            continue
        count = 0
        table_at = None
        for back in range(4, 40, 4):
            w = word(site - back)
            op, rt, imm = w >> 26, (w >> 16) & 31, w & 0xFFFF
            if op == 0x0B and not count:
                count = imm
            if op == 0x09 and rt == 2 and table_at is None:
                hi = word(site - back - 4)
                if hi >> 26 == 0x0F:
                    table_at = ((hi & 0xFFFF) << 16) + _sx(imm) - base
        if not count or table_at is None or not (0 <= table_at < top):
            continue
        found = {}
        for i in range(count):
            case = word(table_at + i * 4) - base
            if not (0 <= case < top):
                continue
            parsed = _case_near(word, top, case, base, overlay_path)
            if parsed:
                found[i] = parsed
        if len(found) > len(best):
            best = found
    if best:
        return best

    # --- otherwise a chain of compares against the master number ----
    #
    # The small overlays branch instead of indexing:
    #
    #     beq a0, zero, case      -> master 0
    #     addiu v0, zero, 3
    #     beq a0, v0,  case       -> master 3
    #     j   case                -> everything else
    #
    # Reading the branches is what tells master from master; numbering
    # the cases in code order gets it wrong wherever a default exists,
    # which is most of them.
    out = {}
    default = None
    for at in range(0, top, 4):
        w = word(at)
        op, rs, rt = w >> 26, (w >> 21) & 31, (w >> 16) & 31
        if op != 0x04 or rs != 4:                    # beq a0, ?, target
            continue
        imm = w & 0xFFFF
        target = at + 4 + _sx(imm) * 4
        if rt == 0:
            master = 0
        else:
            master = None
            for back in range(1, 5):                 # addiu rt, zero, n
                u = word(at - back * 4)
                if (u >> 26 == 0x09 and (u >> 16) & 31 == rt
                        and (u >> 21) & 31 == 0):
                    master = u & 0xFFFF
                    break
            if master is None or master > 64:
                continue
        found = _case_near(word, top, target, base, overlay_path)
        if found and master not in out:
            out[master] = found
            # the jump right after a compare goes to the case every
            # other master falls through to
            for ahead in range(1, 4):
                v = word(at + ahead * 4)
                if v >> 26 == 0x02:
                    # a MIPS j carries 26 bits; the top nibble comes
                    # from the program counter, so it has to be put back
                    # before the address means anything
                    dest = 0x80000000 | ((v & 0x3FFFFFF) << 2)
                    other = _case_near(word, top, dest - base,
                                       base, overlay_path)
                    if other and other != found:
                        default = other
                    break
    if out:
        if default is not None:
            out[-1] = default        # -1 marks "every other master"
        return out

    # nothing recognisable
    return {}


def read_clip_table(overlay_path, offset, limit=400):
    """The (start, length) rows of one clip table, until the chain ends.

    The Special Edition mutes a clip by zeroing its length, so such a row
    belongs to the chain when the one after it starts where the clip ended."""
    data = _overlay_data(overlay_path)
    out = []
    at = offset
    expect = 0
    while at + 4 <= len(data) and len(out) < limit:
        start, length = struct.unpack_from("<HH", data, at)
        if start != expect or length >= 400:
            break
        expect = start + length
        if not length:
            if not out or at + 8 > len(data):
                break
            after, following = struct.unpack_from("<HH", data, at + 4)
            if not (start < after < start + 400 and 0 < following < 400):
                break
            expect = after
        out.append((start, length))
        at += 4
    return out


def find_tables(overlay_path, min_entries=MIN_TABLE):
    """[(offset, [(start, length), ...])] for every clip table found."""
    import struct

    data = _overlay_data(overlay_path)
    out = []
    i = 0
    while i < len(data) - 8:
        start, length = struct.unpack_from("<HH", data, i)
        if start != 0 or not (0 < length < 400):
            i += 4
            continue
        entries = read_clip_table(data, i, len(data) // 4)
        j = i + 4 * len(entries)
        if len(entries) >= min_entries:
            out.append((i, entries))
            i = j
        else:
            i += 4
    return out


def clip_sectors(entry, channel, sectors=None):
    """The VOICE.XA sector numbers one clip occupies, never past the
    end of the track."""
    start, length = entry
    out = [(start + b) * BLOCK + channel for b in range(length)]
    if sectors:
        out = [s for s in out if s < sectors]
    return out


BOUNDARY_QUIET = 1500      # amplitude below which a block counts as a gap


def resolve_channels(image, lba, tables, progress=None, sectors=None):
    """Which channel each of an overlay's tables describes.

    Every entry begins where the one before ended, so on the right
    channel those block boundaries fall in the gaps between spoken
    lines; on any other they cut through its own speech. Scoring
    channels by how often the block before a boundary is quiet picks
    each table's out, usually by a wide margin.

    All 32 channels are decoded once, contiguously, and every table is
    scored against that. Contiguously matters: the ADPCM predictor
    carries state from sector to sector, so a block decoded on its own
    starts from silence and its loudness means nothing.

    Returns [channel or None] parallel to `tables`. Costs a decode of
    the whole span - tens of seconds - so callers should cache it and
    keep it off the GUI thread."""
    if not tables:
        return []
    span = max(max(s for s, _l in entries) for _off, entries in tables) + 2
    if sectors:
        # Never probe past the track. A table can reach the very last
        # block, and reading beyond it lands in whatever file follows -
        # not XA audio, and it decodes to nonsense.
        span = min(span, sectors // BLOCK)
    frame = xa.framing(image) or xa.RAW
    peaks = {}
    stride, payload_at, has_sub = frame
    with open(image, "rb") as f:
        for channel in range(BLOCK):
            if progress:
                progress(channel, BLOCK)
            # Decode one sector at a time and discard its samples after
            # measuring the peak. decode_channel() retains an entire
            # channel's millions of Python ints; on regional discs the
            # 32-channel sweep exhausted memory and froze disc opening.
            state = None
            measured = []
            for block in range(span):
                if progress and block % 32 == 0:
                    progress(channel, BLOCK)
                f.seek((lba + block * BLOCK + channel) * stride)
                raw = f.read(stride)
                if len(raw) < stride:
                    break
                if has_sub:
                    speakers, _rate, bits = xa.coding(raw[xa.SUBHEADER + 3])
                    if bits != 4:
                        measured.append(0)
                        continue
                else:
                    speakers = 1
                samples, state = xa.decode_sector(
                    raw[payload_at:payload_at + xa.FORM2_LEN], state,
                    speakers == 2)
                measured.append(max((abs(v) for v in samples), default=0))
            peaks[channel] = measured

    out = []
    for _off, entries in tables:
        bounds = [s for s, _l in entries[1:]]
        if not bounds:
            out.append(None)
            continue
        best, best_score = None, -1.0
        for channel, peak in peaks.items():
            quiet = sum(1 for b in bounds
                        if b < len(peak) and peak[b - 1] < BOUNDARY_QUIET)
            score = quiet / len(bounds)
            if score > best_score:
                best, best_score = channel, score
        out.append(best)
    return out


def channels(image, lba, sectors):
    """Which channels the track carries, and how many sectors each has."""
    frame = xa.framing(image) or xa.RAW
    with open(image, "rb") as f:
        chans = xa.channel_map(f, lba, sectors, frame)
    return sorted((k[1], len(v)) for k, v in chans.items())
