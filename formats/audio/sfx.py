"""The sound effects, out of TOMBA2.SND.

The file is a container holding 24 VABs - the PlayStation's standard
sound bank - and 10 SEQs, the sequenced music that plays them. A VAB is
a header describing programs and tones, followed by the waveforms
themselves as SPU ADPCM. 385 waveforms across the 24 banks: footsteps,
menu blips, Tomba's voice grunts, and the instruments the SEQs play.

The VAB header is the documented one, with one thing worth writing down
because getting it wrong is silent rather than loud: the table of
waveform sizes is 256 entries, not the 512 some references give. With
512 every bank in this file comes out exactly 512 bytes too long; with
256 all 24 close on their own recorded size to the byte. Sizes are
stored in units of 8 bytes and entry 0 is unused.

Where the waveforms sit took measuring rather than reading:

  - Each retail waveform starts with a silent 16-byte block. This block
    belongs to the sample and counts toward its size-table entry.
  - Banks are not always header-then-body. The first two in this file
    have their headers back to back, and only then do both bodies
    follow, in bank order. So headers are grouped: a run of banks whose
    headers butt against each other shares one waveform area. A single
    bank is just a group of one, which is the ordinary layout.
  - A waveform ends at the first block whose flags have bit 0 set, that
    block included. The size table's last block or two are padding.

The decoder is the SPU's, which is close to but not the same as the
CD-XA one in formats/audio/xa.py: five filters rather than four, and no
rounding constant before the shift. Using XA's `+ 32` here drifts
audibly within a few dozen samples - which is how the difference was
found, by decoding a sample that had already been extracted with a
known-good tool and watching where the two stopped agreeing.
"""
import struct

MAGIC = b"pBAV"
HEADER = 32                 # VabHdr
PROGRAM_TABLE = 128 * 16    # ProgAtr[128]
TONE_TABLE = 16 * 32        # VagAtr[16], per program
SIZE_TABLE = 256 * 2        # waveform sizes, in units of 8 bytes
BLANK = 16                  # the empty block each waveform area opens with
BLOCK = 16                  # one ADPCM block: 2 header bytes, 28 samples
BLOCK_SAMPLES = 28
END = 0x01                  # last block of a waveform
REPEAT = 0x02               # on the last block: go back rather than stop
LOOP = 0x04                 # the block a repeat returns to

# The SPU's five predictors, as sixty-fourths.
FILTERS = ((0, 0), (60, 0), (115, -52), (98, -55), (122, -60))

# The samples carry no rate of their own - the SEQ picks one per note.
# This is the rate the reference extraction used, so pitches match what
# has already been catalogued.
RATE = 22050

# What each sound id plays: MAIN.EXE's g_ResidentSoundEffectDefinitions,
# read by f_PlaySoundEffect - 8 bytes a sound: voice partition, priority,
# program, tone (bit 7: the area's bank), note, fine pitch, volume, 0 -
# keyed on by f_QueueSoundEffectVoice. Ghidra names the program and tone
# parameters the other way round; the resident bank's four programs of
# 16, 16, 16 and 12 tones, walked in order by sounds 0x00-0x3B, settle it.
DEFINITIONS = 0x800A4D18
DEFINITION_SIZE = 8
RESIDENT_SOUNDS = 0x70
AREA_TONE = 0x80
EFFECTS_BANK = 0
SPU_RATE = 44100            # a tone keyed on at its centre note
PITCH_ONE = 0x1000          # pitch register value that plays at SPU_RATE
PITCH_MAX = 0x3FFF
# libsnd's two tables (MAIN.EXE 0x800AC464, 0x800AC47C): 12 semitones, and
# 128 steps of 1/128 semitone, all Q15 rounded down.
SEMITONES = tuple(int(0x8000 * 2 ** (n / 12)) for n in range(12))
FINE_STEPS = tuple(int(0x8000 * 2 ** (n / 1536)) for n in range(128))
EXE_HEADER = 0x800
# g_AreaSoundEffectDefinitionTables (f_PlaySoundEffect's path for ids 0x80
# to 0xE0): a pointer per area into that area's own overlay, where its
# sounds are defined in the same 8 bytes. Area 9 has none. A tone with bit 7
# set plays from the area's VAB - bank 2 + area, after the effects and music.
AREA_TABLES = 0x800A4EF8
AREA_SOUNDS = 0x61
AREA_BANK_BASE = 2
OVERLAY_BASE = 0x80108F9C
OVERLAYS = tuple(f"A0{c}.BIN" for c in "0123456789ABCDEFGHIJKL")


def _s16(value):
    return ((value + 0x8000) & 0xFFFF) - 0x8000


def pitch_register(note, fine, center, shift):
    """libsnd's SsPitchFromNote (0x80094474): the SPU pitch for `note` + `fine`
    on a tone. `fine` and the tone's `shift` are both 1/128 semitone, added."""
    fine = _s16((shift & 0xFF) + fine)
    carry = int(fine / 128)
    semitones = _s16(note + carry - (center & 0xFF))
    fine -= carry * 128
    if fine < 0:
        fine += 128
        semitones -= 1
    octave, step = divmod(semitones, 12)
    octave -= 2
    if octave >= 0:
        return PITCH_MAX
    pitch = SEMITONES[step] * FINE_STEPS[fine] >> 16
    return (pitch + (1 << (-octave - 1))) >> -octave


def pitch_rate(pitch):
    """Waveform samples per second at a pitch register value."""
    return round(pitch * SPU_RATE / PITCH_ONE)


def effect_rate(note, fine, center, shift, offset=0):
    """Hz of a sound definition. `note` and `fine` are its bytes, `offset` the
    caller's pitch argument, in whole semitones."""
    # f_PlaySoundEffect adds to the signed note; the key-on reads it unsigned.
    return pitch_rate(pitch_register((note + offset) & 0xFF, fine, center, shift))


def find_banks(data):
    """Every VAB header in the container, in file order."""
    out = []
    at = data.find(MAGIC)
    while at != -1:
        programs, _tones, vags = struct.unpack_from("<HHH", data, at + 18)
        head = header_length(programs)
        if at + head <= len(data):
            out.append({"offset": at, "programs": programs, "vags": vags,
                        "head": head, "end": at + head})
        at = data.find(MAGIC, at + 1)
    return out


def header_length(programs):
    return HEADER + PROGRAM_TABLE + programs * TONE_TABLE + SIZE_TABLE


def sizes(data, bank):
    """The waveform sizes of one bank, already in bytes."""
    at = bank["offset"] + HEADER + PROGRAM_TABLE + bank["programs"] * TONE_TABLE
    table = struct.unpack_from("<256H", data, at)
    return [table[i] * 8 for i in range(1, bank["vags"] + 1)]


def samples(data):
    """[(bank, index, offset, length)] for every waveform in the file.

    Banks whose headers run straight into one another share a waveform
    area and are handled as a group, which is what the first two in this
    file do; on its own, a bank is a group of one."""
    banks = find_banks(data)
    out = []
    group = []
    for n, bank in enumerate(banks):
        group.append((n, bank))
        packed = (n + 1 < len(banks)
                  and banks[n + 1]["offset"] == bank["end"])
        if packed:
            continue
        position = group[-1][1]["end"]
        for number, member in group:
            for index, length in enumerate(sizes(data, member), start=1):
                out.append((number, index, position, length))
                position += length
        group = []
    return out


def decode(data, offset, limit):
    """One waveform as 16-bit samples.

    `limit` is what the size table recorded; decoding stops earlier if a
    block says it is the last, which is normal - the recorded size is
    rounded up and the final block or two are padding."""
    old = older = 0
    out = []
    for at in range(offset, offset + limit, BLOCK):
        block = data[at:at + BLOCK]
        if len(block) < BLOCK:
            break
        shift = block[0] & 0x0F
        if shift > 12:
            shift = 9               # what the hardware does with a bad shift
        k0, k1 = FILTERS[min(block[0] >> 4, 4)]
        for byte in block[2:]:
            for nibble in (byte & 0x0F, byte >> 4):
                if nibble > 7:
                    nibble -= 16
                value = (nibble << (12 - shift)) + ((old * k0 + older * k1) >> 6)
                value = -32768 if value < -32768 else (
                    32767 if value > 32767 else value)
                older, old = old, value
                out.append(value)
        if block[1] & END:
            break
    return out


def loops(data, offset, limit):
    """True if the waveform sustains rather than playing once through.

    What decides it is the repeat bit on the *last* block, not the loop
    marker: almost every waveform here marks its first block as a loop
    point, so reading that instead calls everything a loop."""
    for at in range(offset, offset + limit, BLOCK):
        block = data[at:at + BLOCK]
        if len(block) < BLOCK:
            break
        if block[1] & END:
            return bool(block[1] & REPEAT)
    return False


def default_rates(exe, data, overlays=None):
    """{"bank:index": Hz} - the rate each effect waveform plays at, from the
    first sound id that names its tone. `overlays`, {area: overlay
    bytes}, adds the area sounds, whose definitions live there."""
    load = struct.unpack_from("<I", exe, 0x18)[0]
    from game import game_build
    build = game_build.identify_bytes(exe)
    definitions = build.main(DEFINITIONS)
    area_tables = build.main(AREA_TABLES)
    overlay_base = build.overlay_base
    if not definitions or not area_tables:
        return {}
    banks = find_banks(data)
    out = {}

    def entries(blob, at, count):
        for sound in range(count):
            entry = blob[at + sound * DEFINITION_SIZE:at + (sound + 1) * DEFINITION_SIZE]
            if len(entry) < DEFINITION_SIZE:
                return
            yield entry

    def take(entry, area):
        """Rate the tone a definition plays; False if it is no definition."""
        _part, _priority, program, tone, note, fine, _volume, spare = entry
        bank = EFFECTS_BANK
        # An area's own table always plays its area bank; in the resident
        # table bit 7 means whichever area is loaded, so no one rate.
        if area is not None:
            bank, tone = AREA_BANK_BASE + area, tone & 0x0F
        elif tone & AREA_TONE:
            return True
        if spare or bank >= len(banks):
            return False
        programs = banks[bank]["offset"] + HEADER
        used = [p for p in range(128) if data[programs + p * 16]]
        if program not in used or tone >= data[programs + program * 16]:
            return False
        at = programs + PROGRAM_TABLE + used.index(program) * TONE_TABLE + tone * 32
        center, shift = data[at + 4], data[at + 5]
        vag = struct.unpack_from("<h", data, at + 22)[0]
        key = f"{bank}:{vag}"
        if vag > 0 and key not in out:
            out[key] = effect_rate(note, fine, center, shift)
        return True

    for entry in entries(exe, definitions - load + EXE_HEADER, RESIDENT_SOUNDS):
        take(entry, None)
    for area, overlay in sorted((overlays or {}).items()):
        at = area_tables - load + EXE_HEADER + area * 4
        if not 0 <= at <= len(exe) - 4:
            continue
        pointer = struct.unpack_from("<I", exe, at)[0]
        if overlay_base <= pointer < overlay_base + len(overlay):
            # An area's table has no count: it ends where its bank stops
            # making sense of it - in the retail overlays, at the SEQ after it.
            for entry in entries(overlay, pointer - overlay_base, AREA_SOUNDS):
                if not take(entry, area):
                    break
    return out


def length(limit):
    """How many samples a waveform of `limit` bytes holds at most."""
    return limit // BLOCK * BLOCK_SAMPLES
