"""Recolouring outfits and trousers."""

import struct

import numpy as np

from formats.models import smst_edit
from game.characters.body_parts import _faces_only
from game.characters.costumes import PANTS_TABLES, SwapError, exe_at
from game.levels import texture_migrate
from gui.i18n import tr as _tr

# --- a dress that follows the pants -------------------------------------


def dress_palette(source, vram=None):
    """The palette used by most faces of the body's pelvis (a skirt or dress)."""
    from collections import Counter

    bodies = smst_edit.bodies_of(source.model)
    if len(bodies) <= 8:
        return None
    one = smst_edit.rebuild(None, [_faces_only(bodies[8])])
    found = Counter(
        texture_migrate._clut_address(struct.unpack_from("<H", one, i + 7)[0])
        for i, _u in texture_migrate._packets(one)
    )
    return found.most_common(1)[0][0] if found else None


def _hsv(rgb):
    import colorsys

    return colorsys.rgb_to_hsv(*(c / 255 for c in rgb))


def _words_rgb(words):
    return [((w & 31) * 8, (w >> 5 & 31) * 8, (w >> 10 & 31) * 8) for w in words]


def pants_ramps(exe):
    """Tomba's shorts colours per pants item: slot 0 entries 0-5, dark to light."""
    out = []
    for table in PANTS_TABLES:
        words = struct.unpack_from("<16H", exe, exe_at(table[0]))
        out.append(_words_rgb(words[:6]))
    return out


def dress_versions(exe, words, colours=None):
    """({pants: 16 palette words}, pants keeping its own or None): the
    coloured entries of `words` re-coloured onto each pants item's ramp by
    brightness (greys and whites kept); the pants nearest the dress's own hue
    keeps it as it is. `colours` {pants: rgb} picks an item's colour by hand:
    each coloured entry takes its hue, its saturation and brightness scaled
    so the dress's middle tone lands on it."""
    out, own = _dress_versions(exe, words)
    picked = {k: v for k, v in (colours or {}).items() if v is not None}
    if not picked:
        return out, own
    import colorsys

    colours_ = _words_rgb(words)
    coloured = [i for i, (c, w) in enumerate(zip(colours_, words)) if w and _hsv(c)[1] > 0.35]
    hsv = {i: _hsv(colours_[i]) for i in coloured}
    mid_s = float(np.median([hsv[i][1] for i in coloured]))
    mid_v = float(np.median([hsv[i][2] for i in coloured]))
    for k, rgb in picked.items():
        th, ts, tv = _hsv(rgb)
        version = list(words)
        for i in coloured:
            _h, s, v = hsv[i]
            r, g, b = colorsys.hsv_to_rgb(
                th, min(1.0, s * ts / max(mid_s, 1e-6)), min(1.0, v * tv / max(mid_v, 1e-6))
            )
            r, g, b = (min(31, int(round(c * 31))) for c in (r, g, b))
            version[i] = ((r | g << 5 | b << 10) or 0x8000) | (words[i] & 0x8000)
        out[k] = version
    return out, (None if own in picked else own)


def _dress_versions(exe, words):
    colours = _words_rgb(words)
    coloured = [i for i, (c, w) in enumerate(zip(colours, words)) if w and _hsv(c)[1] > 0.35]
    if not coloured:
        raise SwapError(_tr("That palette has no colours that could follow the pants."))
    hue = float(np.median([_hsv(colours[i])[0] for i in coloured]))
    ramps = pants_ramps(exe)
    ramp_hue = [float(np.median([_hsv(c)[0] for c in r if _hsv(c)[1] > 0.3])) for r in ramps]
    own = min(range(len(ramps)), key=lambda k: min(abs(ramp_hue[k] - hue), 1 - abs(ramp_hue[k] - hue)))
    lum = lambda c: 0.299 * c[0] + 0.587 * c[1] + 0.114 * c[2]  # noqa: E731
    lo = min(lum(colours[i]) for i in coloured)
    hi = max(lum(colours[i]) for i in coloured)
    out = {}
    for k, ramp in enumerate(ramps):
        if k == own:
            out[k] = list(words)
            continue
        ramp = sorted(ramp, key=lum)
        version = list(words)
        for i in coloured:
            t = (lum(colours[i]) - lo) / max(hi - lo, 1e-6) * (len(ramp) - 1)
            a, b = ramp[int(np.floor(t))], ramp[min(int(np.floor(t)) + 1, len(ramp) - 1)]
            f = t - np.floor(t)
            r, g, bb = (int(round((a[j] * (1 - f) + b[j] * f) / 8)) for j in range(3))
            version[i] = ((min(r, 31) | min(g, 31) << 5 | min(bb, 31) << 10) or 0x8000) | (words[i] & 0x8000)
        out[k] = version
    return out, own
