"""Native US distance colour cueing, separate from precipitation/cloud sheets.

A04 8013F418/F6E4: IR0 = clamp(average camera Z - 512, 0, 4096),
far RGB = 128 (the neutral, bright PSX texture modulation colour).
A05 8013AC90/AF0C uses the same range starting at 64.
Stopped A05-A08: black, IR0 = 2 * ApproximateVectorLength3D(vertex-Tomba).
The free camera substitutes its eye for Tomba as the proximity reference.
"""
import struct
from dataclasses import dataclass

BASE = 0x80108F9C
DISABLED = 0x48804000  # mtc2 zero,IR0: keep RGB FIFO/packet construction intact
INTERIOR = 0x10000    # editor-only face flag; native flag 4 bypasses white cueing
WHITE = {
    4: (512, (0x8013F568, 0x8013F8A8)),
    5: (64, (0x8013ADE0, 0x8013B0D0)),
}
# (triangle IR0 loads, quad IR0 loads); register assignments are identical
# in these four verified retail drawers.
BLACK = {
    5: (0x80135828, 0x80135DD0),
    6: (0x8013C4D0, 0x8013CA98),
    7: (0x8012D1D0, 0x8012D778),
    8: (0x80129F88, 0x8012A530),
}


def sites(area, stopped=False):
    if stopped and area in BLACK:
        tri, quad = BLACK[area]
        return tuple((at + i * 0x24, 0x48804000 | reg << 16)
                     for at, regs in ((tri, (18, 16, 3)), (quad, (20, 19, 17, 3)))
                     for i, reg in enumerate(regs))
    if not stopped and area in WHITE:
        return tuple((at, 0x48824000) for at in WHITE[area][1])
    return ()


def enabled(data, area, stopped=False):
    instructions = sites(area, stopped)
    if not instructions:
        return False
    states = []
    for address, original in instructions:
        at = address - BASE
        if at < 0 or at + 32 > len(data):
            raise ValueError('Missing native distance haze code.')
        words = struct.unpack_from('<8I', data, at)
        # Both the editable IR0 load and the following DPCS/DPCT are required.
        if words[0] not in (original, DISABLED) or not any(
                w >> 26 == 18 and w & 0x3f in (0x10, 0x2a) and w & 0x02000000
                for w in words[1:]):
            raise ValueError('Unrecognized native distance haze code.')
        states.append(words[0] == original)
    return any(states)


def edit(data, area, on, stopped=False):
    enabled(data, area, stopped)
    instructions = sites(area, stopped)
    if not instructions:
        raise ValueError('This area has no verified distance haze controls.')
    result = bytearray(data)
    for address, original in instructions:
        struct.pack_into('<I', result, address - BASE, original if on else DISABLED)
    return bytes(result)


@dataclass(frozen=True)
class Profile:
    mode: int              # 1 camera depth; 2 native proximity approximation
    start: float           # game units, not editor GL units
    span: float
    color: tuple           # match MDAT/SMST's existing nibble / 9 colour scale


def profile(scene):
    if scene is None or getattr(scene, 'build_name', None) != 'us-retail':
        return None
    area = scene.area_index
    stopped = getattr(scene, 'progress', None) == 'stopped'
    if not stopped and getattr(scene, 'chunk_index', None) in (30, 31):
        return None  # purified Kujara uses the ordinary, uncued drawer
    try:
        if not enabled(scene.overlay_data, area, stopped):
            return None
    except ValueError:
        return None
    if stopped:
        return Profile(2, 0., 2048., (0., 0., 0.))
    return Profile(1, float(WHITE[area][0]), 4096., (8/9., 8/9., 8/9.))


# Shared by the model and billboard vertex shaders. Apply before sampling the
# texture, as the PSX DPCS/DPCT instructions do, preserving cutout alpha/STP.
GLSL = """
uniform int hazeMode;
uniform vec2 hazeRange;
uniform vec3 hazeColor;
uniform vec3 hazeEye;
float hazeAmount(vec3 point, float cameraDepth, int faceFlags) {
    if (hazeMode == 0 || (faceFlags & 65536) != 0) return 0.0;
    float distance;
    if (hazeMode == 1) {
        if ((faceFlags & 4) != 0) return 0.0;
        distance = cameraDepth * 1000.0;
    } else {
        vec3 delta = abs(point - hazeEye) * 1000.0;
        float largest = max(delta.x, max(delta.y, delta.z));
        distance = largest * (15.0/16.0)
                 + (delta.x + delta.y + delta.z - largest) * (3.0/8.0);
    }
    return clamp((distance - hazeRange.x) / hazeRange.y, 0.0, 1.0);
}
"""
