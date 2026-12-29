"""Every pitch the game keys each waveform on at: sound definitions, the pitch
arguments in code and event scripts, and the notes of the music."""

from gui.i18n import tr as _tr
import struct

from formats.audio.music import seq
from formats.audio.sounds import sfx
from game.builds import game_build

PLAY = 0x80074590  # f_PlaySoundEffect(id, pitch, volume)
PLAY_PITCHED = 0x80074810  # f_PlaySoundEffectWithPitchOffset(id, pitch)
SCRIPT_SOUND = 46  # event script command: id, pitch, volume
STACK_FRAME = 0x27BD  # addiu sp, sp, -n: a routine's first instruction


def code_calls(data, base, build=None):
    """{(sound, pitch)} of the calls in one executable image whose arguments
    are constants; pitch is None where the code works it out as it runs."""
    from game.events.event_script import _dest
    from psx.mips import Image

    image = Image(data, base)
    build = build or game_build.current()
    jumps = {
        0x0C000000 | (target >> 2) & 0x3FFFFFF for target in map(build.main, (PLAY, PLAY_PITCHED)) if target
    }
    words = struct.unpack_from(f"<{len(data) // 4}I", data)

    def constant(at, register):
        # The delay slot first, then back to the nearest branch or call.
        for step, index in enumerate((at + 1, *range(at - 1, max(-1, at - 24), -1))):
            ins = image.at(base + index * 4)
            if step and ins.name in ("jal", "jalr", "j", "jr", "beq", "bne", "blez", "bgtz", "bltz", "bgez"):
                return None
            if _dest(ins) != register:
                continue
            if ins.name in ("addiu", "ori") and ins.rs == 0:
                return ins.imm
            if ins.name in ("addu", "or") and ins.rs == 0 and ins.rt == 0:
                return 0
            return None
        return None

    out = set()
    for at, word in enumerate(words[:-1]):
        if word in jumps:
            sound, pitch = constant(at, 4), constant(at, 5)
            if sound is not None:
                out.add((sound & 0xFF, None if pitch is None else ((pitch + 128) & 0xFF) - 128))
    return out


def script_calls(exe, overlay):
    """{(sound, pitch)} of the sound commands in the area's event scripts."""
    from game.events import event_script

    read = event_script.reader(exe, overlay)
    scripts = set()
    for offset in range(0, len(overlay) - 3, 4):
        word = struct.unpack_from("<I", overlay, offset)[0]
        if word >> 16 == STACK_FRAME and word & 0x8000:
            try:
                scripts.update(
                    b.script for b in event_script.discover(exe, overlay, event_script.BASE + offset)
                )
            except (ValueError, IndexError, KeyError, struct.error):
                continue
    out = set()
    for script in scripts:
        try:
            commands = event_script.read_graph(read, script)
        except (ValueError, struct.error):
            continue
        out.update((c.operands[0] & 0xFF, c.operands[1]) for c in commands if c.opcode == SCRIPT_SOUND)
    return out


def collect(exe, snd, overlays, setups=None):
    """({"bank:vag": {rate or None: [where]}}) for one disc. A None
    rate is a call whose pitch is only known while the game runs.

    `setups` is filled with {"bank:vag": {rate: how the game plays it there}}:
    ("sound", id, area, pitch) or ("note", bank, note)."""
    load = struct.unpack_from("<I", exe, 0x18)[0]
    build = game_build.identify_bytes(exe)
    definitions, area_tables = build.main(sfx.DEFINITIONS), build.main(sfx.AREA_TABLES)
    if not definitions or not area_tables:
        return {}
    banks = sfx.find_banks(snd)
    tones = {n: seq.instruments(snd, n) for n in range(len(banks))}
    uses = {}
    setups = {} if setups is None else setups

    def add(bank, vag, rate, where, how):
        if rate is not None:
            setups.setdefault(f"{bank}:{vag}", {}).setdefault(rate, how)
        found = uses.setdefault(f"{bank}:{vag}", {}).setdefault(rate, [])
        if where not in found:
            found.append(where)

    def definition(sound, area, overlay):
        """(bank, tone, note, fine) behind a sound ID, or None."""
        if sound & 0x80:
            if area is None:
                return None
            pointer = struct.unpack_from("<I", exe, area_tables - load + sfx.EXE_HEADER + area * 4)[0]
            if not pointer:
                return None
            blob, at = overlay, pointer - build.overlay_base + (sound & 0x7F) * sfx.DEFINITION_SIZE
        else:
            if sound * sfx.DEFINITION_SIZE >= area_tables - definitions:
                return None
            blob, at = exe, definitions - load + sfx.EXE_HEADER + sound * sfx.DEFINITION_SIZE
        entry = blob[at : at + sfx.DEFINITION_SIZE] if at >= 0 else b""
        if len(entry) < sfx.DEFINITION_SIZE or entry[7]:
            return None
        _part, _priority, program, tone, note, fine, _volume, _spare = entry
        bank = sfx.EFFECTS_BANK
        if sound & 0x80 or tone & sfx.AREA_TONE:
            if area is None:
                return None
            bank, tone = sfx.AREA_BANK_BASE + area, tone & 0x0F
        found = tones.get(bank, {}).get(program, (0, 0, ()))[2]
        return (bank, found[tone], note, fine) if tone < len(found) else None

    def play(sound, pitch, area, overlay, where):
        found = definition(sound, area, overlay)
        if found:
            bank, tone, note, fine = found
            rate = None if pitch is None else sfx.effect_rate(note, fine, tone.center, tone.shift, pitch)
            add(
                bank,
                tone.vag,
                rate,
                _tr('sound 0x{0:02X}{1}').format(sound, where),
                ("sound", sound, area, pitch),
            )

    resident_calls = code_calls(exe[sfx.EXE_HEADER :], load, build)
    areas = [(None, None)] + [(area, blob) for area, blob in sorted(overlays.items())]
    for area, overlay in areas:
        label = "" if area is None else f" ({sfx.OVERLAYS[area][:3]})"
        # Every definition at its own pitch.
        for sound in range(0x80) if area is None else range(0x80, 0x80 + sfx.AREA_SOUNDS):
            if definition(sound, area, overlay) is None:
                if sound & 0x80:
                    break
                continue
            play(sound, 0, area, overlay, label)
        if area is None:
            calls = {(sound, pitch, " from code") for sound, pitch in resident_calls}
        else:
            calls = {
                (sound, pitch, _tr(' from {0} code').format(sfx.OVERLAYS[area][:3]))
                for sound, pitch in code_calls(overlay, build.overlay_base, build)
            }
            calls |= {
                (sound, pitch, _tr(' from a {0} script').format(sfx.OVERLAYS[area][:3]))
                for sound, pitch in script_calls(exe, overlay)
            }
        for sound, pitch, where in sorted(calls, key=str):
            if pitch != 0:
                play(sound, pitch, area, overlay, where)

    music = [(seq.MUSIC_BANK, snd, at, "music") for _slot, at in seq.resident(snd)]
    for area, overlay in sorted(overlays.items()):
        name = sfx.OVERLAYS[area]
        music += [
            (seq.bank_for(name), overlay, at, _tr('{0} music').format(name[:3]))
            for _slot, at in seq.overlay(name, overlay, build)
        ]
    for bank, data, at, label in music:
        notes, _length = seq.perform(data, at)
        for start, end, key, velocity, state, _bends in notes:
            for tone in tones.get(bank, {}).get(state["program"], (0, 0, ()))[2]:
                if tone.low <= key <= tone.high:
                    rate = sfx.pitch_rate(seq.note_pitch(key, tone))
                    note = [0.0, end - start, key, velocity, dict(state, changes=[]), []]
                    add(bank, tone.vag, rate, _tr('{0}, note {1}').format(label, key), ("note", bank, note))
    return uses


def main_rate(found):
    """The rate to list and preview a waveform at: a sound definition's own,
    else the one most notes use."""
    known = {rate: where for rate, where in found.items() if rate is not None}
    if not known:
        return None
    plain = [
        rate for rate, where in known.items() if any(w.startswith("sound") and "from" not in w for w in where)
    ]
    return plain[0] if plain else max(known, key=lambda rate: len(known[rate]))
