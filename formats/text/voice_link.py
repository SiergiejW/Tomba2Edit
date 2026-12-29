"""Playing the voice that belongs to a line of text.

Three things decide which audio a TXTD entry speaks, and all of them are
worked out rather than configured:

    which table   a master's lines run through one of the overlay's clip
                  tables, and the table has exactly as many entries as
                  the master has clips - which identifies it outright
    which clip    the entry's `extra` low byte is its FIRST clip, and
                  every {$END} segment after the first takes the next
                  index along, so an entry of three segments speaks
                  clips lo, lo+1 and lo+2
    which channel the table's own block boundaries fall in the gaps
                  between spoken lines only on the channel it describes

The segment rule is what makes an entry with several boxes play all of
them instead of just the first, and it is also why the indices in a
master skip: the gaps are the extra segments.
"""
import json
import os
import re
from html import escape

from formats.audio import voice
from formats.audio import xa
from gui.i18n import tr as _tr

NO_VOICE = 0xFFFF
GAP = 0.25          # seconds of silence inserted between an entry's boxes

# Working out an overlay's channels means decoding all 32 of them across
# the whole span its tables cover - the better part of a minute. It only
# depends on the overlay and the disc, so it is done once and kept.
CACHE_NAME = "voicechannels.json"
_TRANSCRIPTS = {}     # image -> (AREA, DAT address) -> timed rows
_TRANSCRIPT_OVERRIDES = {}  # the TXTD viewer's current, possibly edited text

# Match the TXTD editor's tag colors on the dark dialogue caption.
_TEXT_COLORS = {
    "WHITE": "#ffffff", "ORANGE": "orange", "BLUE": "#3d8bfd",
    "PINK": "#ff69b4", "GREEN": "#3ddc84",
}
_TEXT_TAG = re.compile(r"(\{\$[^{}]*\})")


def has_voice(entry):
    """The low byte is the clip; 0xFF disables it independently of speaker.

    PAL/JP use 0x00FF and 0x04FF for unvoiced lines as well as 0xFFFF.
    Treating only the whole-word sentinel as silent invents clip 255 and
    prevents the fallback from matching the master's real clip count.
    """
    extra = entry.get('extra')
    return extra is not None and extra & 0xFF != 0xFF


def _caption_box(raw, color):
    """A single TXTD box as safe, colored HTML and the following color."""
    raw = (raw or "").strip()
    visible = re.sub(r"\{\$[^{}]*\}", "", raw)
    if not visible.strip():
        return "", color
    parts = []
    for token in _TEXT_TAG.split(raw):
        if token.startswith("{$") and token.endswith("}"):
            next_color = _TEXT_COLORS.get(token[2:-1])
            if next_color:
                color = next_color
        elif token:
            parts.append(
                f'<span style="color:{color};">'
                + escape(token).replace("\n", "<br/>") + "</span>")
    return "".join(parts), color


def segments(text):
    """How many boxes a TXTD entry shows - one clip each."""
    return max((text or "").count("{$END}"), 1)


def clips_needed(master):
    """How many clips a master's lines use in total.

    This is what names its table: a master using N clips runs through
    the table with N entries."""
    most = 0
    for entry in master.get("entries", ()):
        extra = entry.get("extra")
        if not has_voice(entry):
            continue
        most = max(most, (extra & 0xFF) + segments(entry.get("text")))
    return most


def _align(needs, sizes):
    """Longest order-preserving match of [(master, clips)] to table
    sizes, matching only on equality. Either side may be skipped."""
    n, m = len(needs), len(sizes)
    if not n or not m:
        return {}
    best = [[0] * (m + 1) for _ in range(n + 1)]
    for i in range(n - 1, -1, -1):
        for j in range(m - 1, -1, -1):
            take = 1 + best[i + 1][j + 1] if needs[i][1] == sizes[j] else 0
            best[i][j] = max(best[i + 1][j], best[i][j + 1], take)
    out = {}
    i = j = 0
    while i < n and j < m:
        if needs[i][1] == sizes[j] and best[i][j] == 1 + best[i + 1][j + 1]:
            out[needs[i][0]] = j
            i += 1
            j += 1
        elif best[i + 1][j] >= best[i][j + 1]:
            i += 1
        else:
            j += 1
    return out


def cached_areas(folder=None):
    """{channel: [overlay, ...]} of every link already worked out.

    Which area a voice channel speaks for is not written down
    anywhere: it is found by decoding the overlay's tables against all
    32 channels and seeing which one has its gaps in the right places
    (see resolve_channels). That takes the better part of a minute per
    overlay, so the answers are kept - and this is the same store read
    the other way round, so the Dialogues list can say where a channel
    is heard without working anything out itself.

    Only areas somebody has actually opened are in there. An empty
    answer means "not worked out yet", never "used nowhere"."""
    path = os.path.join(folder or os.getcwd(), CACHE_NAME)
    try:
        with open(path, "r", encoding="utf-8") as f:
            held = json.load(f)
    except Exception:
        return {}
    out = {}
    for key, channels in (held or {}).items():
        overlay = str(key).split(":")[0]
        for channel in channels or ():
            names = out.setdefault(int(channel), [])
            if overlay not in names:
                names.append(overlay)
    for names in out.values():
        names.sort()
    return out


def _timed_rows(masters, tables, label):
    """One TXTD's visible lines at the exact clip-table block ranges."""
    rows_out = []
    for master_index, master in enumerate(masters or ()):
        found = tables.get(master_index) or tables.get(-1)
        if found is None:
            continue
        rows, channel = found
        for entry_index, entry in enumerate(master.get("entries", ())):
            extra = entry.get("extra")
            if not has_voice(entry):
                continue
            first = extra & 0xFF
            count = segments(entry.get("text"))
            if not (0 <= first < len(rows)):
                continue
            boxes = (entry.get("text") or "").split("{$END}")
            color = _TEXT_COLORS["WHITE"]
            for n in range(min(count, len(rows) - first)):
                text, color = _caption_box(
                    boxes[n] if n < len(boxes) else "", color)
                if text:
                    start, length = rows[first + n]
                    rows_out.append((label, channel, start, start + length,
                                     text, master_index, entry_index))
    return rows_out


def _check_cancel(cancelled):
    if cancelled and cancelled():
        raise InterruptedError(_tr("Dialogue index cancelled for another disc"))


def build_transcripts(dat_file, image, catalog, on_partial=None,
                      cancelled=None, resolve_fallback=True, channel_resolver=None):
    """Read IDX-listed TXTD files and their area BIN dispatches off-thread.

    catalog contains (area, absolute DAT address, BIN name, IDX row label).
    A repeated DAT address can belong to multiple areas, so the area is
    part of the key and its overlay decides the channel and clip times.
    """
    from formats.text import txtd

    result = {}
    parsed = {}
    overlays = {}
    fallback_tables = {}
    unresolved_sources = []
    for area, address, bin_name, file_label in catalog:
        if cancelled and cancelled():
            return {}
        if not bin_name:
            continue
        if bin_name not in overlays:
            data = None
            folder = os.path.dirname(dat_file)
            for _ in range(4):
                candidate = os.path.join(folder, "BIN", bin_name)
                if os.path.isfile(candidate):
                    with open(candidate, "rb") as source:
                        data = source.read()
                    break
                folder = os.path.dirname(folder)
            if data is None and image:
                data = voice.extract_file(image, bin_name)
            dispatch = voice.read_dispatch(data) if data else {}
            tables = {}
            for master, (table_at, channel, block_offset) in dispatch.items():
                rows = voice.read_clip_table(data, table_at)
                if rows:
                    tables[master] = ([(start + block_offset, length)
                                       for start, length in rows], channel)
            overlays[bin_name] = (tables, voice.find_tables(data) if data else [])
        tables, raw_tables = overlays[bin_name]
        if not tables and not raw_tables:
            continue
        if address not in parsed:
            try:
                parsed[address] = txtd.preview(dat_file, address,
                                               verbose=False).get("entries", ())
            except Exception:
                parsed[address] = ()
        label = f"AREA_{area:02X} · {file_label} · {bin_name}"
        result[(area, address)] = _timed_rows(parsed[address], tables, label)
        if raw_tables:
            missing = [(i, clips_needed(master))
                       for i, master in enumerate(parsed[address])
                       if i not in tables and -1 not in tables]
            matched = _align([(i, n) for i, n in missing if n],
                             [len(rows) for _off, rows in raw_tables])
            indirect = voice.indirect_dispatch_channels(bin_name)
            if len(matched) == len(indirect) == 1:
                master, table_index = next(iter(matched.items()))
                tables[master] = (raw_tables[table_index][1], indirect[0])
                result[(area, address)] = _timed_rows(
                    parsed[address], tables, label)
                matched = {}
            if matched:
                unresolved_sources.append((area, address, bin_name,
                                           label, matched))
                for table_index in matched.values():
                    fallback_tables[(bin_name, table_index)] = raw_tables[table_index]
    if cancelled and cancelled():
        return {}
    if on_partial:
        on_partial(result)
    if not image or not fallback_tables or not resolve_fallback:
        return result

    # Unknown channels are inferred once for ALL unmatched tables.  The
    # decoder's expensive pass across 32 channels is shared by every BIN.
    lba, sectors = voice.find_track(image)
    keys = list(fallback_tables)
    resolve = channel_resolver or voice.resolve_channels
    found_channels = resolve(
        image, lba, [fallback_tables[key] for key in keys],
        progress=(lambda _channel, _total: _check_cancel(cancelled)),
        sectors=sectors)
    channels = dict(zip(keys, found_channels))
    for area, address, bin_name, label, matched in unresolved_sources:
        tables = dict(overlays[bin_name][0])
        raw_tables = overlays[bin_name][1]
        for master, table_index in matched.items():
            channel = channels.get((bin_name, table_index))
            if channel is not None:
                tables[master] = (raw_tables[table_index][1], channel)
        result[(area, address)] = _timed_rows(parsed[address], tables, label)
    return result


def set_transcripts(image, rows_by_source):
    _TRANSCRIPTS[os.path.abspath(image)] = rows_by_source


def remember_transcript(link, masters, area=None, address=None,
                        file_label="TXTD"):
    """Show current editor text immediately, including unsaved edits."""
    if not link or not link.image or not link.overlay or area is None or address is None:
        return
    tables = dict(link.tables)
    if link.default_table:
        tables[-1] = link.default_table
    # A fallback mapping is available only after its channel has been
    # resolved. Reading this cache does not start an audio decode.
    for master, table_index in link._fallback_by_master.items():
        channel = link._fallback_channels.get(table_index)
        if channel is not None:
            tables[master] = (link._raw_tables[table_index][1], channel)
    if not tables:
        return
    label = f"AREA_{area:02X} · {file_label} · {os.path.basename(link.overlay)}"
    rows = _timed_rows(masters, tables, label)
    touched = [(channel, start, start + length)
               for entries, channel in tables.values()
               for start, length in entries]
    _TRANSCRIPT_OVERRIDES.setdefault(os.path.abspath(link.image), {})[
        (area, address)] = (rows, touched)


def transcript_at(image, channel, block):
    """(area, TXTD prose) known at a channel-block position."""
    if not image:
        return "", ""
    matches = []
    path = os.path.abspath(image)
    sources = _TRANSCRIPTS.get(path, {})
    overrides = _TRANSCRIPT_OVERRIDES.get(path, {})
    for source in sources.keys() | overrides.keys():
        replacement = overrides.get(source)
        rows = sources.get(source, ())
        if replacement and any(c == channel and first <= block < last
                               for c, first, last in replacement[1]):
            rows = replacement[0]
        for area, row_channel, first, last, text, *_ in rows:
            if row_channel == channel and first <= block < last:
                matches.append((area, text))
    if not matches:
        return "", ""
    areas = ", ".join(dict.fromkeys(area for area, _text in matches))
    text = "<br/>".join(dict.fromkeys(text for _area, text in matches))
    return areas, text


def transcript_target_at(image, channel, block):
    """(area, DAT address, master, entry) of the line spoken at a
    channel-block position, or None. The first match, as the caption's
    first line."""
    if not image:
        return None
    path = os.path.abspath(image)
    sources = _TRANSCRIPTS.get(path, {})
    overrides = _TRANSCRIPT_OVERRIDES.get(path, {})
    for source in sorted(sources.keys() | overrides.keys(), key=repr):
        replacement = overrides.get(source)
        rows = sources.get(source, ())
        if replacement and any(c == channel and first <= block < last
                               for c, first, last in replacement[1]):
            rows = replacement[0]
        for row in rows:
            if (len(row) >= 7 and row[1] == channel
                    and row[2] <= block < row[3]):
                return source[0], source[1], row[5], row[6]
    return None


class VoiceLink:
    """Resolves a TXTD entry to its clips, and decodes them."""

    def __init__(self):
        self.image = None
        self.lba = 0
        self.sectors = 0
        self.tables = []
        self.overlay = None
        self.default_table = None
        self._channels = {}
        self._by_master = {}
        # The fallback for a build whose code layout has drifted too far
        # from the one read_dispatch's instruction pattern was proven
        # against - see set_masters()/_align_fallback().
        self._raw_tables = []
        self._masters = []
        self._fallback_by_master = {}
        self._fallback_channels = {}
        self._fallback_tried = False
        # Set via set_edit_store() - a voice import stages its
        # replacement sectors here rather than writing them to disk
        # right away, and a clip played back afterward has to prefer
        # them over the image on disk or the old audio would keep
        # answering until the next export.
        self._edits = None

    def set_edit_store(self, store):
        """Share the VoiceEditStore edits are staged into (see
        formats/audio/voice_edit.py), so clip_for()/sectors_for() can play
        a line's just-imported replacement immediately - including
        after navigating to a different entry and back - rather than
        the stale audio still sitting in the disc image on disk."""
        self._edits = store

    def _overrides(self):
        """{absolute lba: raw sector} staged for this exact image, or
        None - a store staged against a different disc entirely (or
        nothing staged at all) has nothing relevant to offer."""
        if self._edits and self._edits.image == self.image:
            return self._edits.sectors
        return None

    def ready(self):
        return bool(self.image and (self.tables or getattr(
            self, "default_table", None) or self._fallback_by_master))

    def set_image(self, path):
        """Point at the disc's data track. Returns an error string, or
        None when it worked."""
        try:
            self.lba, self.sectors = voice.find_track(path)
        except Exception as exc:
            self.image = None
            return str(exc)
        self.image = path
        self._channels.clear()
        return None

    def set_overlay(self, path):
        """Point at the area's Axx.BIN and read its voice dispatch.

        The overlay chooses a master's clip table and channel with a jump
        table in its own code, so both come straight out of it - no
        probing, no cache, and it covers masters whose table size matches
        nothing."""
        self.overlay = path
        self.dispatch = {}
        try:
            if path:
                self.dispatch = voice.read_dispatch(path)
        except Exception:
            self.dispatch = {}
        self.tables = {}
        self.default_table = None
        for master, (table_at, channel, block_offset) in self.dispatch.items():
            rows = voice.read_clip_table(path, table_at)
            if rows:
                # Every start in the table is relative to the master's
                # own base block; A00 happens to use 0 throughout, which
                # is why it worked before this was read.
                rows = [(start + block_offset, length) for start, length in rows]
                if master == -1:
                    # the case every master without one of its own uses
                    self.default_table = (rows, channel)
                else:
                    self.tables[master] = (rows, channel)
        # A build whose code doesn't line up with read_dispatch's
        # instruction pattern (a different region, a proto with its own
        # compile) can come out of the above with nothing at all, even
        # though its clip tables are still sitting right there in the
        # bytes - find_tables() finds them by shape alone, no code
        # reading involved, ready for _align_fallback() to use once the
        # masters that need them are known (see set_masters()).
        try:
            self._raw_tables = voice.find_tables(path) if path else []
        except Exception:
            self._raw_tables = []
        self._fallback_by_master = {}
        self._fallback_channels = {}
        self._fallback_tried = False
        self._align_fallback()
        return len(self.tables)

    def set_masters(self, masters):
        """This area's masters (self.current_data["entries"] in the
        TXTD viewer), so _align_fallback() has something to match its
        raw tables against. Returns every master now covered, dispatch
        and fallback together."""
        self._masters = masters or []
        self._align_fallback()
        return len(self.tables) + len(self._fallback_by_master)

    def _align_fallback(self):
        """Match a master read_dispatch left unplaced to a raw table by
        size alone.

        The overlay's tables are in the same order as the masters that
        use them, and a table has exactly as many entries as its master
        has clips. Matching the two sequences in order - allowing either
        side to skip, since some masters have no voice and some tables
        go unused - pins nearly all of them: 112 of the 120 tables
        across the disc's areas, and it reproduces the assignment proved
        against savestates for AREA_04. Only tried for masters
        read_dispatch didn't already place, so a build where the code
        reading works keeps using that - this is strictly a fallback.

        A master that comes out unmatched is left with no voice rather
        than given the nearest table, which would only play some other
        conversation."""
        self._fallback_by_master = {}
        if not self._masters or not self._raw_tables:
            return
        unresolved = [i for i in range(len(self._masters))
                     if i not in self.tables]
        if not unresolved:
            return
        sizes = [len(entries) for _off, entries in self._raw_tables]
        needs = [(i, clips_needed(self._masters[i])) for i in unresolved]
        needs = [(i, n) for i, n in needs if n]
        self._fallback_by_master = _align(needs, sizes)

    def mark_fallback_resolving(self):
        """Claim the one-time fallback resolve before it actually starts,
        so a caller running it on a worker thread (see
        formats/text/txtd_viewer.py's _ResolveFallbackChannels) can't be
        asked to start a second one for a line picked while the first
        is still decoding."""
        self._fallback_tried = True

    def fallback_pending(self, master_index):
        """True if resolving this master's clip is about to pay the
        one-time cost of decoding every channel to find the fallback's
        own (tens of seconds, see _resolve_fallback_channels) - so a
        caller can warn before the freeze instead of after it."""
        return (master_index in self._fallback_by_master
                and not self._fallback_channels and not self._fallback_tried)

    def _fallback_found(self, master_index):
        """(rows, channel) for a master _align_fallback placed, or None.

        Channel isn't something table-size matching can know - it comes
        from resolve_channels() instead, decoding audio rather than
        code, tried once per overlay (see _resolve_fallback_channels)
        and kept for the rest of the session. Block offset is assumed
        0, which is what every table read_dispatch has confirmed uses
        throughout the one build this was checked against."""
        table_index = self._fallback_by_master.get(master_index)
        if table_index is None:
            return None
        if not self._fallback_channels and not self._fallback_tried:
            self._fallback_tried = True
            self._resolve_fallback_channels()
        channel = self._fallback_channels.get(table_index)
        if channel is None:
            return None
        return self._raw_tables[table_index][1], channel

    def _resolve_fallback_channels(self):
        """Channel per raw table, from the audio - see _fallback_found.
        Costs a decode of all 32 channels across the whole span (tens of
        seconds), so it is worth trying at most once per overlay."""
        if not self.ready():
            return
        try:
            found = voice.resolve_channels(
                self.image, self.lba, self._raw_tables, None, self.sectors)
        except Exception:
            return
        self._fallback_channels = {i: c for i, c in enumerate(found)
                                   if c is not None}

    def table_for_index(self, master_index):
        if master_index in self.tables or self.default_table:
            return master_index
        return None

    # --- channels -----------------------------------------------------

    def _cache_key(self):
        return f"{os.path.basename(self.overlay or '')}:{len(self.tables)}"

    def _cache_path(self):
        return os.path.join(os.path.dirname(self.image or ""), CACHE_NAME)

    def load_cached_channels(self):
        """Take a previous run's answer if there is one for this overlay."""
        try:
            with open(self._cache_path(), "r", encoding="utf-8") as f:
                found = json.load(f).get(self._cache_key())
        except Exception:
            return False
        if not found or len(found) != len(self.tables):
            return False
        self._channels = {i: c for i, c in enumerate(found)}
        return True

    def resolve_channels(self, progress=None):
        """Work out every table's channel. Slow - run it off the GUI
        thread - and cached afterwards, so it happens once per disc."""
        if not self.ready():
            return False
        found = voice.resolve_channels(self.image, self.lba, self.tables,
                                       progress, self.sectors)
        self._channels = {i: c for i, c in enumerate(found)}
        try:
            path = self._cache_path()
            store = {}
            if os.path.exists(path):
                with open(path, "r", encoding="utf-8") as f:
                    store = json.load(f)
            store[self._cache_key()] = found
            with open(path, "w", encoding="utf-8") as f:
                json.dump(store, f, indent=2)
        except OSError:
            pass
        return True

    def channels_known(self):
        return bool(self.tables) or bool(self._fallback_by_master)

    def resolves(self, master_index):
        """Whether this master's clip table is known at all - by
        dispatch, the default table, or the fallback - without decoding
        anything. What the TXTD tree's play-ready marker checks, so it
        only lights up for a line a Play click would actually work on
        right now, not just one that structurally carries a clip index."""
        return bool(self.ready() and (
            master_index in self.tables or self.default_table
            or master_index in self._fallback_by_master))

    def not_ready_note(self):
        """Why ready() is False, precisely.

        Conflating "no image opened at all" with "an image is open but
        this area's masters were never matched to it" into one "No disc
        yet" message is what made a disc that opened perfectly fine
        still say that - reading as if the file itself hadn't opened,
        when what was actually missing was a TXTD file from this area
        having been selected (which is what calls set_masters)."""
        if not self.image:
            return (_tr("No disc yet - open the data track (Track 1), the "
                    "only place the voice survives."))
        if not (self.tables or self.default_table or self._fallback_by_master):
            return (_tr("This disc is open, but this area's overlay has no "
                    "voice matched to it yet - select a TXTD file from "
                    "this area first."))
        return _tr("Not ready.")

    def channel(self, table_index):
        return self._channels.get(table_index)

    def sectors_for(self, entry, master_index):
        """The absolute VOICE.XA sector numbers this entry's own boxes
        occupy - the same resolution clip_for does, short of decoding,
        so an import can patch exactly the sectors a Play would read.

        Returns (indices, note) - note explains an empty result the same
        way clip_for's does, so a caller can show it without repeating
        the reasons here."""
        extra = entry.get("extra")
        if not has_voice(entry):
            return [], _tr("This line has no voice.")
        if not self.ready():
            return [], self.not_ready_note()
        found = (self.tables.get(master_index) or self.default_table
                 or self._fallback_found(master_index))
        if found is None:
            return [], (_tr("This overlay's dispatch has no voice for this "
                        "master."))
        entries, channel = found
        first = extra & 0xFF
        count = segments(entry.get("text"))
        out = []
        for n in range(count):
            index = first + n
            if index >= len(entries):
                break
            out.extend(voice.clip_sectors(entries[index], channel,
                                          self.sectors))
        if not out:
            return [], (_tr("Clip {0} is past the end of this master's table ({1} entries).").format(first, len(entries)))
        return [self.lba + s for s in out], None

    def clip_for(self, entry, master_index):
        """(samples, rate, note) for one TXTD entry, all its boxes.

        Every {$END} segment gets its own clip; they are joined with a
        short gap so an entry plays the way it reads."""
        extra = entry.get("extra")
        if not has_voice(entry):
            return None, 0, _tr("This line has no voice.")
        if not self.ready():
            return None, 0, self.not_ready_note()
        found = (self.tables.get(master_index) or self.default_table
                 or self._fallback_found(master_index))
        if found is None:
            return None, 0, (_tr("This overlay's dispatch has no voice for this "
                             "master."))
        entries, channel = found
        first = extra & 0xFF
        count = segments(entry.get("text"))
        rate = 18900
        samples = []
        played = []
        frame = xa.framing(self.image) or xa.RAW
        overrides = self._overrides()
        with open(self.image, "rb") as f:
            for n in range(count):
                index = first + n
                if index >= len(entries):
                    break
                if not entries[index][1]:
                    played.append(index)        # muted on this disc
                    continue
                block = xa.decode_channel(
                    f, self.lba,
                    voice.clip_sectors(entries[index], channel, self.sectors),
                    frame=frame, overrides=overrides)
                if samples:
                    samples.extend([0] * int(GAP * block[1]))
                samples.extend(block[0])
                rate = block[1]
                played.append(index)
        if not played:
            return None, 0, (_tr("Clip {0} is past the end of this master's table ({1} entries).").format(first, len(entries)))
        if not samples:
            return None, 0, _tr("This line has no voice.")
        which = (_tr('clip {0}').format(played[0]) if len(played) == 1
                 else _tr('clips {0}-{1}').format(played[0], played[-1]))
        return samples, rate, (
            _tr('master {0}, channel {1}, {2} ({3} box{4}) - {5:.2f}s').format(master_index, channel, which, count, 'es' if count > 1 else '', len(samples) / rate))

    def clip_timeline(self, entry, master_index, rate):
        """Map this entry's playback milliseconds to its full channel.

        Multiple TXTD boxes are separate table clips with a short silence
        inserted between them. That silence has no position on the full
        Dialogues timeline, so return one span per actual clip.
        """
        if not rate or not self.ready():
            return None
        extra = entry.get("extra")
        if not has_voice(entry):
            return None
        found = (self.tables.get(master_index) or self.default_table
                 or self._fallback_found(master_index))
        if found is None:
            return None
        entries, channel = found
        first = extra & 0xFF
        local_ms = 0
        spans = []
        for index in range(first, min(first + segments(entry.get("text")),
                                      len(entries))):
            sectors = voice.clip_sectors(entries[index], channel,
                                         self.sectors)
            if not sectors:
                continue
            if spans:
                local_ms += int(GAP * 1000)
            start, _length = entries[index]
            clip_ms = len(sectors) * xa.SAMPLES_PER_SECTOR * 1000 // rate
            # VoicePanel's Dialogues timeline uses 18,900 Hz per XA
            # sector; use the same scale for the cross-reference clock.
            channel_ms = start * xa.SAMPLES_PER_SECTOR * 1000 // 18900
            spans.append((local_ms, local_ms + clip_ms, channel_ms))
            local_ms += clip_ms
        if not spans:
            return None
        channel_sectors = max(0, (self.sectors + voice.BLOCK - 1 - channel)
                              // voice.BLOCK)
        channel_total = (channel_sectors * xa.SAMPLES_PER_SECTOR
                         * 1000 // 18900)
        return channel, spans, channel_total
