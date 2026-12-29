"""Fit motion to existing sequence steps without relocating DAT or editing actor code."""

from dataclasses import replace
import math
import struct

from formats.animation import sequences
from formats.animation.anmp_parser import Frame, blend, frame_size, parse_anmp
from gui.i18n import tr as _tr


def raw_clip(frames, ticks=3):
    return sequences.Clip(-1, [sequences.Step(0, f.index, 0, 0, 0x2000 | ticks) for f in frames], 0)


def sample(clip, frames, tick):
    row, nxt, amount = clip.sample(tick)
    a = frames[clip.steps[row].pose]
    b = frames[clip.steps[nxt].pose] if nxt is not None else None
    return blend(a, b, amount)[:2]


def fit(target, original, source, frames, mapping, keep_root=False, locked=()):
    """Resample to target pose times. A reused slot is a single editable key."""
    result = {}
    exact = target.starts == source.starts and target.duration == source.duration
    for row, step in enumerate(target.steps):
        dst = original[step.pose]
        if step.pose in locked or (not exact and step.pose in result):
            continue
        tick = target.starts[row]
        if not exact:
            end = source.duration if source.loop_start is not None else source.starts[-1]
            span = target.duration if source.loop_start is not None else target.starts[-1]
            tick = min(source.duration - 1, round(tick * end / max(1, span)))
        rotations, move = sample(source, frames, tick)
        src = frames[source.steps[source.sample(tick)[0]].pose]
        limbs, scales = list(dst.limbs), list(dst.scales)
        for i, j in enumerate(mapping[: dst.limb_count]):
            if j is None or j >= len(rotations):
                continue
            limbs[i] = tuple(round(v * 4096 / math.tau) & 4095 for v in rotations[j])
            if scales and j < len(src.scales):
                scales[i] = src.scales[j]
        root = dst.root
        if root and not keep_root and src.root:
            root = tuple(round(x) & 4095 for x in move)
        new = replace(dst, limbs=limbs, root=root, scales=scales)
        if step.pose in result and result[step.pose] != new:
            raise ValueError(_tr("A repeated pose has conflicting edits."))
        result[step.pose] = new
    return {i: f for i, f in result.items() if f != original[i]}


def shared(bank, clip, poses):
    if not bank:
        return {}
    return {
        other.id: overlap
        for other in bank.clips
        if other.id != clip.id
        if (overlap := poses.intersection(s.pose for s in other.steps))
    }


def encode(data, changes):
    """Preserve padding, unused root-scale fields, pointer tags and other poses."""
    parsed = parse_anmp(data)
    original = {f.index: f for f in parsed.frames}
    output = bytearray(data)
    table_end = struct.unpack_from('<I', data)[0] & 0xFFFFFF
    if len(original) * 4 != table_end:
        raise ValueError(_tr("Pose layout changed. Reopen the animation."))
    end = table_end
    for f in sorted(original.values(), key=lambda f: f.offset):
        if f.offset < end:
            raise ValueError(_tr("Pose layout changed. Reopen the animation."))
        end = f.offset + frame_size(f.tag)[0]
    for key, f in changes.items():
        old = original.get(key)
        if (
            not old
            or old.tag != f.tag
            or old.offset != f.offset
            or f.index != key
            or len(f.root) != len(old.root)
            or f.limb_count != old.limb_count
            or len(f.scales) != len(old.scales)
        ):
            raise ValueError(_tr("Pose layout changed. Reopen the animation."))
        values = list(f.root)
        for i, angles in enumerate(f.limbs):
            values.extend(angles)
            if f.flagged:
                values.extend(v >> 3 for v in f.scales[i])
        bit = f.offset * 8
        for n, value in enumerate(values):
            if n == 3 and f.root and f.flagged:
                bit = (f.offset + 9) * 8
            if not 0 <= value <= 4095:
                raise ValueError(_tr("Invalid animation data."))
            at = bit // 8
            old_pair = (output[at] << 8) | output[at + 1]
            shift = 0 if bit % 8 else 4
            pair = (old_pair & ~(4095 << shift)) | (value << shift)
            output[at : at + 2] = pair.to_bytes(2, 'big')
            bit += 12
    if any(f != changes.get(f.index, original[f.index]) for f in parse_anmp(output).frames):
        raise ValueError(_tr("Invalid animation data."))
    return bytes(output)


def motion(clip, frames):
    keys = []
    for step in clip.steps:
        f = frames[step.pose]
        keys.append(
            dict(
                limbs=f.limbs,
                root=list(map(int, f.translation())) if f.root else [],
                scales=f.scales,
                ticks=max(1, step.ticks),
                blend=step.blend,
            )
        )
    return dict(format='TombaClip1', loop=clip.loop_start, keys=keys)


def read_motion(obj):
    def require(ok):
        if not ok:
            raise ValueError(_tr("Invalid animation data."))

    def triple(values, low, high):
        require(
            isinstance(values, list)
            and len(values) == 3
            and all(type(v) is int and low <= v <= high for v in values)
        )
        return tuple(values)

    require(isinstance(obj, dict) and obj.get('format') == 'TombaClip1')
    keys, loop = obj.get('keys'), obj.get('loop')
    require(isinstance(keys, list) and 1 <= len(keys) <= 4096)
    require(loop is None or type(loop) is int and 0 <= loop < len(keys))
    frames, steps = {}, []
    for i, key in enumerate(keys):
        require(isinstance(key, dict) and isinstance(key.get('limbs'), list))
        require(1 <= len(key['limbs']) <= 63)
        limbs = [triple(v, 0, 4095) for v in key['limbs']]
        scales = [triple(v, 0, 32760) for v in key.get('scales', [])]
        require(not scales or len(scales) == len(limbs) and all(v % 8 == 0 for xyz in scales for v in xyz))
        move = key.get('root', [])
        root = tuple(v & 4095 for v in triple(move, -2048, 2047)) if move else ()
        ticks = key.get('ticks', 3)
        require(type(ticks) is int and 1 <= ticks <= 4095)
        tag = len(limbs) | (128 if root else 0) | (64 if scales else 0)
        frames[i] = Frame(i, 0, tag, limbs, root, scales)
        steps.append(sequences.Step(0, i, 0, 0, ticks | (8192 if key.get('blend') else 0)))
    return sequences.Clip(-1, steps, loop), frames
