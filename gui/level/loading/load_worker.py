"""Progressive scene preparation in a separate, cancellable process.

Only plain arrays and scene snapshots cross the process boundary. Qt/OpenGL
widgets belong exclusively to the application's GUI thread.
"""

import contextlib
import hashlib
import json
import os
import pickle
import struct
import sys

import numpy as np
import resources
from formats.text import translation
from gui import i18n
from gui.i18n import N_
from gui.i18n import tr as _tr


class _StatusTee:
    """stderr for diagnostics; each stage line (LevelScene._log_actors) also
    goes down the protocol as `status <line>` for the viewport."""

    def __init__(self, log, protocol):
        self.log, self.protocol = log, protocol

    def write(self, text):
        self.log.write(text)
        for line in text.splitlines():
            if line.startswith("AREA_"):
                # Drop the class tally: "... - 9 actor(s): 2x f_..., ..."
                head, _sep, _classes = line.partition(" actor(s)")
                status(self.protocol, head + (" actor(s)" if _sep else ""))
        return len(text)

    def flush(self):
        self.log.flush()


def status(protocol, text):
    print("status " + " ".join(text.split()), file=protocol, flush=True)


def load_vram(dat, idx, chunk, resident=(1,)):
    """The textures of an area with those of the chunks that always stay. Chunk 0 has the font and the menus."""
    from formats.textures.img_viewer import chunk_bounds
    from psx.vram_viewer import decode_vram_bytes

    def read(area):
        try:
            start, end = chunk_bounds(idx, area)
            if end <= start:
                return None
            with open(os.path.join(os.path.dirname(dat), "TOMBA2.IMG"), "rb") as f:
                f.seek(start)
                return decode_vram_bytes(f.read(end - start))
        except OSError:
            return None

    own = read(chunk)
    for common in filter(None, map(read, resident)):
        if own is None:
            own = common
            continue
        a = np.frombuffer(bytes(own), np.uint8).copy()
        b = np.frombuffer(bytes(common), np.uint8)
        count = min(len(a), len(b))
        a[:count] = np.where(a[:count] == 0, b[:count], a[:count])
        own = a.tobytes()
    return own


def buffers(scene, vram):
    from game.visuals import texture_window
    from psx import draw_order
    from formats.models.smst_viewer import SMSTViewer
    from gui.level.level_viewer import UNIT_SCALE

    model = scene.build()
    indices, ranges, palettes, transparency = [], [], {}, {}
    for group in scene.instances:
        grouped = {}
        for face in range(group.first_face, group.first_face + group.face_count):
            _page, clut, semi, blend = model["texture_info"][face]
            grouped.setdefault((clut, semi, blend), []).extend(model["faces"][face])
        for (clut, semi, blend), faces in grouped.items():
            ranges.append((group.index, clut, len(indices) * 4, len(faces), semi, blend))
            indices.extend(faces)
            if clut not in palettes:
                # A palette is shared by all faces that use it, semi-transparent or not, so it
                # always includes the STP bit (alpha 128). The shader only uses it on
                # semi-transparent draws.
                transparency[clut] = semi if clut < 0 else True
                palettes[clut] = (
                    np.full((16, 4), (255, 255, 255, 128 if semi else 255), np.uint8)
                    if clut < 0
                    else SMSTViewer._clut_from_bytes(bytes((vram or b"")[clut : clut + 32]), True)
                )
    arrays = (
        (scene.positions(model) / UNIT_SCALE).astype(np.float32).flatten(),
        np.asarray(model["vertex_colors"], np.float32).flatten(),
        np.asarray(model["texture_coords"], np.float32).flatten(),
        np.asarray(indices, np.uint32),
        texture_window.vertex_flags(model),
        draw_order.vertex_levels(model),
    )
    return arrays, ranges, palettes, transparency


def sprites(scene, vram):
    from gui.level.drawing import pickup_sprites as p
    from formats.sprites import sprite_rip
    from gui.level.scene.axes import view_point

    if not vram:
        return None, ()
    sources = {"resident": scene.resident.get(p.RESIDENT_SPRT_ID)}
    own = scene.by_id.get(p.AREA_SPRT_ID)
    if own is not None:
        sources["area"] = (scene.dat_start, own)
    banks = {
        name: p.SpriteBank(scene.dat_path, where[0], *where[1], vram)
        for name, where in sources.items()
        if where is not None
    }
    # Every captured effect as cards: each polygon turned to the camera about
    # its own centre, where it stands. One picture for a whole clip turned
    # every particle - A0K's berries, eight vents' steam - about one pivot.
    extra, cards, pictures = [], {}, {}
    for index, polygons in scene.captured_billboards.items():
        cut = sprite_rip.rip_cards(polygons, vram)
        if not cut:
            continue
        cards[index] = []
        for frame in cut:
            keys = []
            for pixels, centre, offsets, fractions in frame:
                # The same picture (a berry, a puff) is packed only once.
                digest = (pixels.shape, hashlib.sha1(pixels.tobytes()).digest())
                key = pictures.get(digest)
                if key is None:
                    key = pictures[digest] = ("card", len(pictures))
                    extra.append((key, pixels, 0.0, 0.0))
                keys.append((key, view_point(centre), offsets, fractions))
            cards[index].append(keys)
    atlas, placed = p.build_atlas(banks, p.wanted_frames(scene.instances), extra=extra)
    quads = p.billboards(scene.instances, placed)
    for index, frames in cards.items():
        instance = scene.instances[index]
        # Each card where it stands, as a step from the row, so a dragged
        # row takes its cards with it.
        made = [
            tuple(
                (
                    placed[key],
                    tuple(np.subtract(at, (instance.x, instance.y, instance.z))),
                    offsets,
                    fractions,
                )
                for key, at, offsets, fractions in keys
                if key in placed
            )
            for keys in frames
        ]
        if not any(made):
            continue
        # A step's picture is the box around its cards, used for clicks, with one world unit per
        # texel.
        every = [
            (o[0] + shift[0], o[1] + shift[1])
            for frame in made
            for _p, shift, offsets, _f in frame
            for o in offsets
        ]
        xs, ys = [o[0] for o in every], [o[1] for o in every]
        box = p.Placed(
            u0=0.0,
            v0=0.0,
            u1=0.0,
            v1=0.0,
            width=max(xs) - min(xs),
            height=max(ys) - min(ys),
            origin_x=-min(xs),
            origin_y=max(ys),
        )
        quads.append(
            p.Billboard(
                index=index,
                x=instance.x,
                y=instance.y,
                z=instance.z,
                steps=tuple((box, 1) for _frame in made),
                loops=True,
                units=1.0,
                blend=scene.captured_billboard_blends.get(index),
                cards=tuple(made),
            )
        )
    return atlas, quads


def background(scene, vram, overlay, fast=False):
    from formats.level_background import bgmp_render
    from formats.level_background.bgmp_parser import load_bgmp
    from gui.level.level_panel import LevelEditorPanel
    from gui.level.scene import addresses
    from game.visuals import sky_gradient

    sky = sky_gradient.image(overlay) if overlay else None
    entry = scene.by_id.get(addresses.BACKGROUND_ID)
    if not entry or not entry[1]:
        return [(sky, 0)] if sky is not None else []
    bg = load_bgmp(scene.dat_path, scene.dat_start, *entry)
    textures = bgmp_render.BackgroundTextures(vram) if vram else None
    offset = bgmp_render.detect_page_y_offset(bg, textures)
    # Native texture animation is cheap and independent of actor recording.
    phases = LevelEditorPanel._background_frames(None, bg, vram, offset, overlay, scene.native_chunk)
    if sky is not None:
        phases = [(sky_gradient.under(image, sky), ms) for image, ms in phases]
    return phases


def _prepared_name(args, fast):
    """The key the finished last stage is kept under: the scene's own inputs, the
    pictures, and the modules that prepare one for the view."""
    from game.simulation import scene_cache

    code = [
        os.path.join(resources.ROOT, "gui", *name.split("/"))
        for name in (
            "level/loading/load_worker.py",
            "level/drawing/pickup_sprites.py",
            "level/level_viewer.py",
            "level/level_panel.py",
            "level/level_scene.py",
            "level/loading/panel_loading.py",
            "level/browser/object_list.py",
            "level/browser/list_rows.py",
            "level/drawing/view_constants.py",
            "widgets/collision_overlay.py",
        )
    ]
    return scene_cache.key(
        "prepared",
        *(a or "" for a in args),
        fast,
        i18n.language,
        os.path.join(os.path.dirname(args[0]), "TOMBA2.IMG"),
        translation.path_for(os.path.dirname(args[0])),
        *code,
    )


def main(argv):
    from gui.level.level_scene import LevelScene

    manifest, directory = argv
    sys.stdout.reconfigure(encoding="utf-8")  # status lines depend on the language
    i18n.use(os.environ.get("TOMBA2EDIT_LANGUAGE") or i18n.saved_language())
    with open(manifest, encoding="utf-8") as f:
        args = json.load(f)
    # (dat, idx, chunk, overlay, exe, progress[, fast[, the name of the scene it grew from]])
    fast = bool(args[6]) if len(args) > 6 else False
    after = args[7] if len(args) > 7 else None
    args = args[:6]
    from game.simulation import scene_cache

    kept = _prepared_name(args, fast)
    if scene_cache.copy_out(kept, os.path.join(directory, "stage-0.pickle")):
        print("stage-0.pickle", flush=True)
        return 0
    try:
        translation.open_disc(os.path.dirname(args[0]), args[4])  # signs and names are read here
    except (OSError, ValueError, IndexError, struct.error) as exc:
        print(f"character table: {exc}", file=sys.stderr)
    vram = load_vram(args[0], args[1], args[2])
    phases = None
    sequence = 0
    protocol = sys.stdout

    def publish(scene, title, complete=False):
        nonlocal sequence, phases
        status(protocol, _tr('Preparing the view: {0}').format(_tr(title)))
        prepared = buffers(scene, vram)
        from formats.animation.clut_animation import prepare_animation_data

        # UV animations are searched only in the rooms. Other faces with the same palette are
        # captured drawings, which already have their recorded frames.
        prepared = (
            *prepared,
            prepare_animation_data(
                vram,
                scene.build(),
                args[3],
                uv_models=[room for _where, room in scene.rooms],
                chunk_index=scene.native_chunk,
            ),
        )
        positions = scene.positions(scene.build())
        bounds = {}
        for instance in scene.instances:
            if instance.scene is None:
                continue
            points = (
                positions[instance.first_vertex : instance.first_vertex + instance.vertex_count]
                if instance.vertex_count
                else np.array([[instance.x, instance.y, instance.z]])
            )
            low, high = points.min(axis=0), points.max(axis=0)
            if instance.scene in bounds:
                low = np.minimum(low, bounds[instance.scene][0])
                high = np.maximum(high, bounds[instance.scene][1])
            bounds[instance.scene] = (low, high)
        from gui.widgets.collision_overlay import IDS

        scene._prepared_collision = {
            view: scene.collision(view, bounds, IDS) for view in (None, "all", *bounds)
        }
        for part in range(len(scene.area_parts)):
            scene._prepared_collision['part', part] = scene.collision(None, bounds, IDS, part)
        if phases is None:
            phases = background(scene, vram, args[3], fast)
        atlas = sprites(scene, vram)
        state = {k: v for k, v in scene.__dict__.items() if k != "world"}
        path = os.path.join(directory, f"stage-{sequence}.pickle")
        sequence += 1
        with open(path + ".part", "wb") as f:
            pickle.dump(
                (state, vram, phases, atlas, prepared, title, complete), f, protocol=pickle.HIGHEST_PROTOCOL
            )
        if complete and not scene.grows:
            scene_cache.copy_in(kept, path + ".part")
        os.replace(path + ".part", path)
        print(os.path.basename(path), file=protocol, flush=True)

    # stdout is the snapshot protocol; normal diagnostics stay on stderr.
    with contextlib.redirect_stdout(_StatusTee(sys.stderr, protocol)):
        scene = None
        if fast and after:
            try:
                from gui.level.loading import scene_growth

                scene = scene_growth.grown(args, after)
            except Exception as error:  # a whole load is always right
                print(f"growing the scene: {error!r}", file=sys.stderr)
        if scene is not None:
            scene.grows = True
        else:
            scene = LevelScene().load(*args, publish=publish, fast=fast)
        publish(scene, N_("Ready"), complete=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
