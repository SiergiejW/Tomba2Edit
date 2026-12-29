"""Where one animation stops and the next begins, as marked by hand.

An ANMP holds every move of a character end to end, with no separators, counts or loop markers. This
module stores boundaries set by the user; guess() suggests some automatically.

Segments are keyed by the animation's content hash, as in game/labels.py, so an animation packed
into several areas is only marked once.
"""

import json
import os
import resources

FOLDER = "segments"


def folder():
    """Where segments are written - beside the program, not inside it,
    since a frozen build unpacks somewhere temporary that is wiped."""
    return resources.beside_app(FOLDER)


def bundled_folder():
    """Segments shipped inside a frozen build, read only."""
    return resources.bundled(FOLDER) if resources.FROZEN else None


def path_for(disc):
    return os.path.join(folder(), f"{disc}.json")


def load(disc):
    """{content key: [{name, start, end}, ...]}, empty when none."""
    if not disc:
        return {}
    tries = [path_for(disc)]
    inside = bundled_folder()
    if inside:
        tries.append(os.path.join(inside, f"{disc}.json"))
    for path in tries:
        try:
            with open(path, encoding="utf-8") as f:
                stored = json.load(f)
        except (OSError, ValueError):
            continue
        out = {}
        for key, spans in stored.items():
            if key == "disc" or not isinstance(spans, list):
                continue
            out[key] = [s for s in spans if _sane(s)]
        return out
    return {}


def save(disc, segments):
    """Write them back, dropping any animation left with none."""
    if not disc:
        return None
    os.makedirs(folder(), exist_ok=True)
    out = {"disc": disc}
    for key, spans in sorted(segments.items()):
        kept = sorted((s for s in spans if _sane(s)), key=lambda s: (s["start"], s["end"]))
        if kept:
            out[key] = kept
    path = path_for(disc)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(out, f, indent=2, ensure_ascii=False)
        f.write("\n")
    return path


def _sane(span):
    try:
        return isinstance(span, dict) and int(span["start"]) >= 0 and int(span["end"]) >= int(span["start"])
    except (KeyError, TypeError, ValueError):
        return False


def parse(text, frames=None):
    """Ranges typed as "1-14, 15-19, 20-32" into [{name, start, end}].

    One-based and inclusive on the way in, because that is how the frame list is numbered on screen;
    stored zero-based. A bare number is a segment of one frame. Entries that cannot be parsed are
    skipped.
    """
    out = []
    for piece in text.replace("\n", ",").split(","):
        piece = piece.strip()
        if not piece:
            continue
        name = ""
        if "=" in piece:  # "run = 20-32"
            name, piece = piece.split("=", 1)
            name, piece = name.strip(), piece.strip()
        try:
            if "-" in piece:
                first, last = piece.split("-", 1)
                start, end = int(first) - 1, int(last) - 1
            else:
                start = end = int(piece) - 1
        except ValueError:
            continue
        if start < 0 or end < start:
            continue
        if frames is not None:
            if start >= frames:
                continue
            end = min(end, frames - 1)
        out.append({"name": name, "start": start, "end": end})
    return out


def as_text(spans):
    """The inverse of parse, for showing what is stored."""
    out = []
    for span in sorted(spans, key=lambda s: s["start"]):
        first, last = span["start"] + 1, span["end"] + 1
        where = f"{first}" if first == last else f"{first}-{last}"
        out.append(f"{span['name']} = {where}" if span.get("name") else where)
    return ", ".join(out)


def guess(frames, sensitivity=2.0):
    """Likely boundaries between animations, as zero-based first-frame indices.

    This is an estimate. It looks for sudden changes of pose, so it misses short moves that flow
    into each other. Against 28 boundaries marked by eye it found 18, with 6 false ones.

    Turning limbs are the main signal, and the root's movement counts for a quarter. Only peaks are
    taken, because a transition lasts several frames.
    """
    import numpy as np

    from formats.animation.anmp_parser import _shortest_step

    if len(frames) < 4:
        return []

    def angles(frame):
        out = []
        for limb in frame.limbs:
            out.extend(limb)
        return out

    turn = []
    for a, b in zip(frames, frames[1:]):
        first, second = angles(a), angles(b)
        count = min(len(first), len(second))
        turn.append(
            0.0 if not count else sum(abs(_shortest_step(first[i], second[i])) for i in range(count)) / count
        )
    turn = np.array(turn)
    moves = np.array([f.translation() for f in frames])
    walk = np.linalg.norm(np.diff(moves, axis=0), axis=1)

    score = turn / max(float(np.median(turn)), 1e-6) + 0.25 * walk / max(float(np.median(walk)), 1e-6)
    cut = float(np.median(score)) * sensitivity

    found = []
    for i in range(len(score)):
        if score[i] <= cut:
            continue
        window = score[max(0, i - 2) : i + 3]
        if score[i] == window.max() and (not found or i - found[-1] >= 2):
            found.append(i)
    return [i + 1 for i in found if i + 1 < len(frames)]


def between(boundaries, frames):
    """Boundaries turned into whole segments covering every frame."""
    marks = sorted({0} | {b for b in boundaries if 0 < b < frames})
    edges = marks + [frames]
    return [{"name": "", "start": a, "end": b - 1} for a, b in zip(edges, edges[1:]) if b > a]
