"""How distance changes colours in some levels of US retail. Weather and clouds are elsewhere.

A04 8013F418/F6E4: IR0 = clamp(average camera Z - 512, 0, 4096), far RGB = 128 (the neutral, bright
PSX texture colour). A05 8013AC90/AF0C does the same from 64. A01 and A05-A08 with time stopped:
black, IR0 = 2 * ApproximateVectorLength3D(vertex-Tomba). The free camera uses its own position in
place of Tomba's.
"""

import struct
from dataclasses import dataclass

from game.builds import game_build

BASE = 0x80108F9C
PREVIEW_SCALE = 9.0
DISABLED = 0x48804000  # mtc2 zero,IR0: keep RGB FIFO/packet construction intact
INTERIOR = 0x10000  # editor-only face flag; native flag 4 bypasses white cueing
PALETTE = 0x20000
# Call enqueueing the depth-sorted VRAM copies, its routine, tint lookup, first rows.
MOVES = {
    4: (0x801187FC, 0x80117F68, 0x80140BC4, 0xB5, 0x1B1),
    5: (0x801362A4, 0x801351DC, 0x8013F510, 0xB2, 0x1B4),
}


def uses_palette(area, address):
    if area not in MOVES or address < 0:
        return False
    y, x = divmod(address, 2048)
    _, _, _, first, second = MOVES[area]
    return x == 2 * 0x2F0 and first <= y < 256 or x == 2 * 0x230 and second <= y < 512


def palette_enabled(data, area):
    at, target, table, _, _ = MOVES[area]
    jal = 0x0C000000 | target >> 2 & 0x3FFFFFF
    code = data[at - BASE : at - BASE + 8] if at else b''
    if code not in (struct.pack('<II', jal, 0), bytes(8)) or data[table - BASE : table - BASE + 16] != bytes(
        range(0, 30, 2)
    ) + bytes([31]):
        raise ValueError('Unrecognized Kujara palette haze code.')
    return code != bytes(8)


WHITE = {4: (512, (0x8013F568, 0x8013F8A8)), 5: (64, (0x8013ADE0, 0x8013B0D0))}
# First triangle and quad IR0 loads in the stopped-time drawers.
BLACK = {
    1: (0x80131ACC, 0x801320BC),
    5: (0x80135828, 0x80135DD0),
    6: (0x8013C4D0, 0x8013CA98),
    7: (0x8012D1D0, 0x8012D778),
    8: (0x80129F88, 0x8012A530),
}

# Additional retail drawers, grouped by the source register of mtc2.
SPECIAL = {
    1: {
        2: (
            0x8012FD9C,
            0x8012FDF8,
            0x8012FE54,
            0x8012FE8C,
            0x8012FEBC,
            0x8012FEEC,
            0x801303A8,
            0x80130404,
            0x80130460,
            0x801304BC,
            0x80130544,
            0x80130598,
            0x801305EC,
            0x80130640,
            0x80130674,
            0x801306A0,
            0x801306CC,
            0x801306F8,
            0x801328EC,
            0x80132918,
            0x80132944,
            0x80132CB4,
            0x80132CE0,
            0x80132D0C,
            0x80132D38,
            0x80132F34,
        )
    },
    3: {
        2: (
            0x8010F9E8,
            0x8010FA18,
            0x8010FA48,
            0x8010FA78,
            0x80110748,
            0x80110778,
            0x801107A8,
            0x801107D8,
            0x801108AC,
            0x801108DC,
            0x8011090C,
            0x8011093C,
        )
    },
    20: {
        4: (
            0x801152C4,
            0x80115428,
            0x80115594,
            0x80115A48,
            0x80115BAC,
            0x80115D18,
            0x80115E84,
            0x8011622C,
            0x801163B8,
            0x80116AEC,
        ),
        2: (0x8011663C, 0x80116668, 0x80116694, 0x80116A04, 0x80116A30, 0x80116A5C, 0x80116A88),
    },
}
_BUILD = game_build.Addresses(globals(), main=('BASE',), per_area=('MOVES', 'WHITE', 'BLACK', 'SPECIAL'))


def sites(area, stopped=False):
    if not stopped and area in SPECIAL:
        return tuple(
            (at, DISABLED | reg << 16) for reg, addresses in SPECIAL[area].items() for at in addresses
        )
    if stopped and area in BLACK:
        tri, quad = BLACK[area]
        return tuple(
            (at + i * 0x24, 0x48804000 | reg << 16)
            for at, regs in ((tri, (17 if area == 1 else 18, 16, 3)), (quad, (20, 19, 17, 3)))
            for i, reg in enumerate(regs)
        )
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
            w >> 26 == 18 and w & 0x3F in (0x10, 0x2A) and w & 0x02000000 for w in words[1:]
        ):
            raise ValueError('Unrecognized native distance haze code.')
        states.append(words[0] == original)
    if not stopped and area in MOVES:
        states.append(palette_enabled(data, area))
    return any(states)


def edit(data, area, on, stopped=False):
    enabled(data, area, stopped)
    instructions = sites(area, stopped)
    if not instructions:
        raise ValueError('This area has no verified distance haze controls.')
    result = bytearray(data)
    if not stopped and area in MOVES:
        at, target, *_ = MOVES[area]
        struct.pack_into('<I', result, at - BASE, 0x0C000000 | target >> 2 & 0x3FFFFFF if on else 0)
    for address, original in instructions:
        struct.pack_into('<I', result, address - BASE, original if on else DISABLED)
    return bytes(result)


@dataclass(frozen=True)
class Profile:
    mode: int  # 1 Kujara, 2 stopped, 3 mine, 4 trolley, 5 harvest
    start: float  # game units, not editor GL units
    span: float
    color: tuple  # match MDAT/SMST's existing nibble / 9 colour scale
    palette: int = 0


def profile(scene):
    if scene is None:
        return None
    area = scene.area_index
    stopped = getattr(scene, 'progress', None) == 'stopped'
    if not stopped and getattr(scene, 'chunk_index', None) in (27, 30, 31):
        return None
    try:
        if not enabled(scene.overlay_data, area, stopped):
            return None
    except ValueError:
        return None
    if stopped:
        return Profile(2, 0.0, 2048.0, (0.0, 0.0, 0.0))
    if area == 1:
        return Profile(3, 0.0, 16384.0, (5 / 9.0, 0.0, 0.0))
    if area == 3:
        return Profile(4, 7500.0, 4096.0, (0.0, 0.0, 0.0))
    if area == 20:
        return Profile(5, 0.0, 4096.0, (0.0, 0.0, 0.0))
    return Profile(
        1,
        float(WHITE[area][0]),
        4096.0,
        (8 / 9.0, 8 / 9.0, 8 / 9.0),
        area if palette_enabled(scene.overlay_data, area) else 0,
    )


PALETTE_GLSL = """
uniform int hazePalette;
uniform float hazeScale;
vec3 tintedPalette(vec4 texel, int flags) {
    if (hazePalette == 0 || (flags & 196608) != 131072) return texel.rgb;
    // Ordering tables run back to front. The next higher move supplies
    // this polygon's CLUT. The farthest slot is preloaded with bank 15.
    float z = 1000.0 / (gl_FragCoord.w * hazeScale);
    float ot = floor(z * 0.25);
    float page = floor(ot / 1024.0);
    ot = floor(ot / exp2(page)) + page * 512.0;
    float bank;
    if (hazePalette == 4)
        bank = ceil((ot - 256.0) * 4.0 / 221.0);
    else {
        float slot = ceil((ot - 256.0) / 48.0);
        bank = slot > 15.0 ? 15.0 : floor(slot * 0.75);
    }
    if (bank <= 0.0) return texel.rgb;
    float tint = bank >= 15.0 ? 31.0 : bank * 2.0;
    vec3 target = hazePalette == 4 ? vec3(18,17,23) : vec3(25);
    if (texel.a < 0.999) {
        if (hazePalette == 5) return texel.rgb;
        target = vec3(0);
    }
    vec3 rgb5 = round(texel.rgb * (255.0/8.0));
    return floor(mix(rgb5, target, tint/32.0)) * (8.0/255.0);
}
"""


# Shared by the model and billboard vertex shaders. Apply before sampling the
# texture, as the PSX DPCS/DPCT instructions do, preserving cutout alpha/STP.
GLSL = """
uniform int hazeMode;
uniform float weatherOpacity;
uniform float hazeScale;
uniform vec2 hazeRange;
uniform vec3 hazeColor;
uniform vec3 hazeEye;
uniform vec2 hazeForward;
float hazeAmount(vec3 point, float cameraDepth, int faceFlags) {
    if (hazeMode == 0 || (faceFlags & 65536) != 0) return 0.0;
    float distance;
    if (hazeMode == 5) {
        vec3 delta = (point - hazeEye) * 1000.0;
        if ((faceFlags & 1024) != 0) {
            distance = cameraDepth * 500.0;
        } else {
            float rear = min(dot(delta.xz, hazeForward), 0.0);
            vec2 d = abs(2.0 * (delta.xz + rear * hazeForward));
            distance = 0.75 * (max(d.x,d.y)*0.9609375 + min(d.x,d.y)*0.3984375)
                     + abs(delta.y + 256.0 * hazeScale);
        }
    } else if (hazeMode != 2) {
        if (hazeMode == 1 && (faceFlags & 4) != 0) return 0.0;
        if (hazeMode == 3 && (faceFlags & 1024) == 0 && (faceFlags & 72) != 0) return 0.0;
        distance = cameraDepth * 1000.0;
        if (hazeMode == 4) {
            if ((faceFlags & 1536) != 512) return 0.0;
            // f_SubdivideProjectedTrolleyQuad uses the opposite gradient
            // on near, single-sided track quads. The native threshold
            // uses the furthest corner, approximated here per vertex.
            if ((faceFlags & 1) == 0 && distance < 3500.0)
                return (3500.0 - distance) / 4096.0;
        }
    } else {
        vec3 delta = abs(point - hazeEye) * 1000.0;
        float largest = max(delta.x, max(delta.y, delta.z));
        distance = largest * (15.0/16.0)
                 + (delta.x + delta.y + delta.z - largest) * (3.0/8.0);
    }
    float amount = clamp((distance / hazeScale - hazeRange.x) / hazeRange.y, 0.0, 1.0);
    // The caller multiplies by weatherOpacity. With time stopped that is undone with distance, so
    // that the far end is completely black and only the near part is thinned for the preview.
    if (hazeMode == 2) amount *= mix(1.0, 1.0 / max(weatherOpacity, 0.01), amount);
    return amount;
}
"""
