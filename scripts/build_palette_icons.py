"""Renders the preset icons of the Level Editor's palette from US retail game data.

    python scripts/build_palette_icons.py [tomba2 folder]

Every icon is the game's own art:

    chest    red chest model (resident file 1, groups 3+4, lid at its native offset),
             drawn isometrically
    crystal  100 AP crystal: resident sprite 6 with reward 4's palette
    apple    red apple: resident sprite 0 with reward 0's palette
    item     Red Key: frame 9 of Fishermen's own sprite file
    weapon   wooden Boomerang: the 3D model of reward 18. A model pickup reads the
             reward's palette field as the file (1) and its sequence as the group (16)
    sign     a Fishermen signpost, as the Level Editor shows it
    copy     the chest twice, the one behind faded
    warp     two house doors with a double arrow between them
    fruit    the laughing and the crying Tomba fruit's doors, side by side
    save     a save point of the first level
    prop     a hut, an egg and a spinning top of the first level
    ..._door, tunnel    the models game/objects/door_models.py offers
    swing, barrel, ... bundle    each of game/objects/machines.py, added to its level

Textures come from Fishermen's VRAM over AREA_01's, as in the Level Editor. Output:
icons/palette/<kind>.png, 176x144 (shown at half that size).
"""

import os
import struct
import sys
import tempfile
from dataclasses import replace

import numpy as np
from PIL import Image, ImageDraw, ImageEnhance

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "scripts"))

from formats.textures.img_viewer import chunk_bounds  # noqa: E402
from formats.models.smst_parser import parse_smst  # noqa: E402
from formats.sprites import pickup_art, sprt_render  # noqa: E402
from formats.sprites.sprt_parser import load_sprt  # noqa: E402
from gui.level.level_scene import LevelScene
from gui.level.scene.axes import view_offset
from psx.vram_viewer import decode_vram_bytes  # noqa: E402
from formats.models import retail_icon_render  # noqa: E402

SIZE = (176, 144)
RESIDENT, FISHERMEN = 1, 4
# file and group, how tall, where its middle and its foot are
PROPS = (((18, 0), 122, (78, 126)), ((12, 82), 78, (26, 140)), ((12, 80), 70, (142, 140)))
# somewhere on a path with nothing beside it, in the game's own axes
SPOTS = {
    0: (5500, -1300, 3968),
    1: (1080, -6700, 9024),
    4: (5568, -7296, 3300),
    5: (15744, -7300, 4600),
    6: (26538, -2100, 19600),
    8: (16000, -5418, 4160),
    13: (9440, -1536, 6848),
    14: (9856, -2752, 11840),
}
LONG = {
    "chain": 9,
    "rope": 3,
    "icicle": 4,
    "vine": 5,
    "pull_rope": 3,
    "scales": -4,
}  # times its height is the icon's; the lower end is shown, of a negative one the upper
# direction and height the camera looks from
VIEWS = {
    "swing": (-35, 12),
    "barrel": (-60, 12),
    "barrel_swing": (-50, 12),
    "seesaw": (-20, 14),
    "platform": (-35, 24),
    "board": (-35, 24),
    "chain": (-35, 8),
    "lift": (-75, 8),
    "stone": (-35, 24),
    "ice": (-35, 24),
    "plank": (-60, 14),
    "ap_chest": (-125, 14),
    "scales": (-125, 12),
    "ice_pig": (-50, 10),
    "bridge": (-50, 24),
    "drum": (-35, 24),
    "geyser": (-35, 24),
    "sea_pig": (-125, -30),
    "koma_town": (145, 12),
    "koma_mine": (-85, 12),
    "koma_ranch": (-85, 12),
    "toradako": (145, 12),
    "red_bird": (145, 12),
    "spiker": (145, 12),
    "banshee": (55, 12),
    "lava_blob": (145, 12),
}
# actors that lie down when the level starts: (its routine that starts a clip, the clip it stands
# in, the one that poses it)
STANDS = {"koma_town": (0x801402B8, 1, 0x800518FC)}
SPRITES = {"crystal": (6, 4), "apple": (0, 0), "item": (9, None)}
# The Red Key's ground sprite is only in Fishermen's own sprite file.
AREA_SPRITES = {"item": FISHERMEN}
WEAPON_REWARD = 18
# Its five bones: the table in A08.BIN that fits the model 0.026 (the next
# is 0.5). Groups 1-3 are the tail and spike, drawn near the origin until
# the bones move them below the body.
SIGN_HANDLER = 0x80073CD8
DOOR_YAW = 90.0
DOOR = 7  # the Fishermen scene's house door with the fish on it


def _files(idx, chunk):
    _, _, start, end, count = struct.unpack_from("<5I", idx, chunk * 0x800)
    entries = [(v >> 24, v & 0xFFFFFF) for v in struct.unpack_from(f"<{count}I", idx, chunk * 0x800 + 20)]
    out = {}
    for i, (fid, off) in enumerate(entries):
        nxt = entries[i + 1][1] if i + 1 < len(entries) else end - start
        out[fid] = (start + off, nxt - off)
    return out


def _vram(cd, area=FISHERMEN):
    def chunk(area):
        lo, hi = chunk_bounds(os.path.join(cd, "TOMBA2.IDX"), area)
        with open(os.path.join(cd, "TOMBA2.IMG"), "rb") as f:
            f.seek(lo)
            return np.frombuffer(bytes(decode_vram_bytes(f.read(hi - lo))), np.uint8)

    own, common = chunk(area).copy(), chunk(RESIDENT)
    own[own == 0] = common[: own.size][own == 0]
    return bytearray(own.tobytes())


def _fishermen(retail):
    cd = os.path.join(retail, "CD")
    scene = LevelScene()
    scene.load(
        os.path.join(cd, "TOMBA2.DAT"),
        os.path.join(cd, "TOMBA2.IDX"),
        FISHERMEN,
        overlay_path=os.path.join(retail, "BIN", "A00.BIN"),
        exe_path=os.path.join(retail, "MAIN.EXE"),
        fast=True,
    )
    return scene, scene.build(), _vram(cd)


def _signpost(scene, built, vram):
    number = next(
        n
        for n, i in enumerate(scene.instances)
        if i.face_count and getattr(i.placement, "handler", None) == SIGN_HANDLER
    )
    # from the front: the post is behind the board
    icon = retail_icon_render.render_model(
        built, vram, groups=[number], size=SIZE, yaw=-135.0, elevation=15.0, margin=6
    )
    # that side is unlit in the game's vertex colours
    bright = ImageEnhance.Brightness(icon).enhance(1.7)
    bright.putalpha(icon.getchannel("A"))
    return bright


def _door(built, vram):
    return retail_icon_render.render_model(
        built, vram, groups=[DOOR], size=SIZE, yaw=45.0, elevation=15.0, margin=6
    )


def _doors(retail):
    """The Laughing and the Crying Door of Donglin Forest, side by side."""
    from game.objects import doors

    cd, chunk = os.path.join(retail, "CD"), doors.AREA + FISHERMEN
    scene = LevelScene()
    scene.load(
        os.path.join(cd, "TOMBA2.DAT"),
        os.path.join(cd, "TOMBA2.IDX"),
        chunk,
        overlay_path=os.path.join(retail, "BIN", "A06.BIN"),
        exe_path=os.path.join(retail, "MAIN.EXE"),
        fast=True,
    )
    built, vram = scene.build(), _vram(cd, chunk)
    canvas = Image.new("RGBA", SIZE, (0, 0, 0, 0))
    for face, left in ((1, 0), (2, SIZE[0] // 2)):
        number = next(
            n
            for n, i in enumerate(scene.instances)
            if i.face_count
            and i.placement is not None
            and i.placement.handler == doors.HANDLER
            and i.placement.slot >> 4 == face
        )
        icon = retail_icon_render.render_model(
            built, vram, groups=[number], size=(SIZE[0] // 2, SIZE[1]), yaw=DOOR_YAW, elevation=10.0, margin=4
        )
        canvas.alpha_composite(icon, (left, 0))
    return canvas


def _tall(image, height):
    image = image.crop(image.getbbox())
    return image.resize((max(1, image.width * height // image.height), height), Image.Resampling.LANCZOS)


def _prop(cd, idx, vram):
    """A few models standing together, for any model at all."""
    canvas = Image.new("RGBA", SIZE, (0, 0, 0, 0))
    for (file, group), height, (middle, foot) in PROPS:
        image = _tall(
            retail_icon_render.render_model(
                _model(cd, idx, FISHERMEN, file),
                vram,
                groups=[group],
                size=SIZE,
                yaw=-35.0,
                elevation=14.0,
                margin=2,
            ),
            height,
        )
        image = _bright(image)
        canvas.alpha_composite(
            image, (max(0, min(SIZE[0] - image.width, middle - image.width // 2)), foot - height)
        )
    return canvas


def _model(cd, idx, chunk, file):
    at, size = _files(idx, chunk)[file]
    with open(os.path.join(cd, "TOMBA2.DAT"), "rb") as f:
        f.seek(at)
        return parse_smst(f.read(size), at)


def _passages(cd, idx):
    """{palette item: picture} of the doors and the tunnel."""
    from game.objects import door_models

    out = {kind: models[0] for kind, (_condition, models) in door_models.KINDS.items()}
    out["tunnel"] = door_models.TUNNEL
    return {
        kind: retail_icon_render.render_model(
            _model(cd, idx, model.chunk, 12),
            _vram(cd, model.chunk),
            groups=[model.group],
            size=SIZE,
            yaw=-35.0,
            elevation=12.0,
            margin=22 if kind == "tiny_door" else 6,
        )
        for kind, model in out.items()
    }


def _bright(image):
    """The game lights some of these for a darker room than a palette is."""
    shown = np.asarray(image.convert("RGBA"), float)
    light = shown[shown[..., 3] > 128][:, :3].mean()
    bright = ImageEnhance.Brightness(image).enhance(max(1.0, min(1.8, 105.0 / light)))
    bright.putalpha(image.getchannel("A"))
    return bright


def _machines(retail, only=()):
    """{palette item: picture} of everything game/objects/machines.py can add, or of `only` those."""
    from game.levels import new_levels
    from game.objects import machines, placement

    cd, main, out = os.path.join(retail, "CD"), os.path.join(retail, "MAIN.EXE"), {}
    step = lambda area: (0, 700) if area == 4 else (900, 0)  # along the path there
    for area in sorted({m.area for m in machines.ALL}):
        wanted = [
            m
            for m in machines.of_area(area)
            if m.key in machines.KEYS and m.key not in out and (not only or m.key in only)
        ]
        if not wanted:
            continue
        name = f"A{area:02X}.BIN"
        with open(os.path.join(retail, "BIN", name), "rb") as a, open(main, "rb") as b:
            overlay, exe = a.read(), b.read()
        own, first, (x, y, z), (dx, dz) = overlay, exe, SPOTS[area], step(area)
        while wanted:  # as many at once as the level has memory for
            overlay, exe, number = own, first, 0
            while wanted:
                machine, table = wanted[0], new_levels.object_tables(exe, area)[0][0] - placement.OVERLAY_BASE
                try:
                    overlay, exe, _handler = machines.add(
                        overlay,
                        exe,
                        table,
                        (x + dx * number, y, z + dz * number),
                        1,
                        machine,
                        chosen=machines.Choice(top=False),
                        guest=(
                            (area, own, (machines.ware(machine, None), 0))
                            if machines.apart(machine)
                            else None
                        ),
                    )
                except ValueError:
                    if number:
                        break
                    print(f"no room for {machine.key} in its own level: its icon stays as it is")
                    wanted = wanted[1:]
                    continue
                wanted, number = wanted[1:], number + 1
            _render_machines(cd, area, name, overlay, exe, out)
    return out


def _render_machines(cd, area, name, overlay, exe, out):
    """Into `out`, the picture of each machine of that level."""
    with tempfile.TemporaryDirectory() as folder:
        paths = os.path.join(folder, name), os.path.join(folder, "MAIN.EXE")
        for path, data in zip(paths, (overlay, exe)):
            with open(path, "wb") as f:
                f.write(data)
        scene = LevelScene()
        scene.load(
            os.path.join(cd, "TOMBA2.DAT"),
            os.path.join(cd, "TOMBA2.IDX"),
            area + FISHERMEN,
            overlay_path=paths[0],
            exe_path=paths[1],
            fast=True,
        )
    built, vram = scene.build(), _vram(cd, area + FISHERMEN)
    for number, instance in enumerate(scene.instances):
        key = instance.machine and instance.machine[0].key
        if not key:
            continue
        yaw, elevation = VIEWS.get(key, (-35, 12))
        shown = [
            n
            for n, i in enumerate(scene.instances)
            if i.face_count and (n == number or key != "geyser" and i.rides and i.rides[0] == number)
        ]
        art = instance.art
        if art is not None and art.frames:
            bank = _area_sprites(cd, area + FISHERMEN)
            out[key] = _fit(
                sprt_render.render_sprite(
                    bank.sprites[art.frames[len(art.frames) // 2].frame],
                    sprt_render.VRAMTextures(vram, stp=True),
                )[0]
            )
        else:
            tall, cut = SIZE[1] * abs(LONG.get(key, 1)), (
                0 if LONG.get(key, 1) < 0 else SIZE[1] * (LONG.get(key, 1) - 1)
            )
            parts = (
                _risen(scene, instance, *STANDS[key])
                if key in STANDS
                else _standing(scene, [scene.instances[n] for n in shown])
                or [(built, n, None) for n in shown]
            )
            image = retail_icon_render.render_parts(
                parts, vram, size=(SIZE[0], tall), yaw=yaw, elevation=elevation, margin=6
            )
            out[key] = _bright(image.crop((0, cut, SIZE[0], cut + SIZE[1])))


def _risen(scene, instance, start, clip, pose):
    """_standing's parts of an actor in another of its clips."""
    from types import SimpleNamespace
    from game.simulation.actor_sim import BUDGET, STACK

    world = scene.world
    actor = next(a for a in world.actors if a.handler == instance.placement.handler)
    for routine, rest in ((start, (clip, 0)), (pose, ())):
        world.cpu.call(routine, (actor.address, *rest), budget=BUDGET, sp=STACK)
    pieces = world._parts(actor, world._maps()[0])
    return _standing(scene, [SimpleNamespace(assembly=SimpleNamespace(pieces=pieces))])


def _standing(scene, instances):
    """Every part of assembled `instances` where the game holds it, or None when one isn't assembled."""
    if any(i.assembly is None for i in instances):
        return None
    axes, out = np.array(((0, 0, 1), (0, -1, 0), (1, 0, 0)), float), []
    for instance in instances:
        for piece in instance.assembly.pieces:
            if piece is None:
                continue
            model, group = scene.group(piece.source)
            if group is None:
                continue
            matrix = np.eye(4)
            matrix[:3, :3] = axes @ np.asarray(piece.matrix, float) @ axes.T
            matrix[:3, 3] = axes @ np.asarray(piece.position, float)
            out.append((model, model["groups"].index(group), matrix))
    return out


def _area_sprites(cd, chunk):
    with open(os.path.join(cd, "TOMBA2.IDX"), "rb") as f:
        at, size = _files(f.read(), chunk)[pickup_art.AREA_BANK_FILE]
    return load_sprt(os.path.join(cd, "TOMBA2.DAT"), at, 0, size)


def _copy(chest):
    small = chest.resize((chest.width * 3 // 4, chest.height * 3 // 4), Image.Resampling.LANCZOS)
    faded = small.copy()
    faded.putalpha(faded.getchannel("A").point(lambda a: a * 55 // 100))
    canvas = Image.new("RGBA", SIZE, (0, 0, 0, 0))
    canvas.alpha_composite(faded, (4, 2))
    canvas.alpha_composite(small, (SIZE[0] - small.width - 4, SIZE[1] - small.height - 2))
    return canvas


def _warp(door):
    post = door.crop(door.getbbox())
    post = post.resize((post.width * 104 // post.height, 104), Image.Resampling.LANCZOS)
    canvas = Image.new("RGBA", SIZE, (0, 0, 0, 0))
    canvas.alpha_composite(post, (6, 34))
    canvas.alpha_composite(post, (SIZE[0] - post.width - 6, 34))
    draw = ImageDraw.Draw(canvas)
    gold, left, right, y = (255, 210, 60, 255), 38, SIZE[0] - 38, 20
    draw.line((left + 12, y, right - 12, y), fill=gold, width=10)
    draw.polygon(((left - 6, y), (left + 18, y - 17), (left + 18, y + 17)), fill=gold)
    draw.polygon(((right + 6, y), (right - 18, y - 17), (right - 18, y + 17)), fill=gold)
    return canvas


def _fit(image):
    """Integer-scale pixel art to fill the icon, centred, kept crisp."""
    box = image.getbbox()
    if box:
        image = image.crop(box)
    scale = max(1, min((SIZE[0] - 16) // image.width, (SIZE[1] - 16) // image.height))
    image = image.resize((image.width * scale, image.height * scale), Image.Resampling.NEAREST)
    canvas = Image.new("RGBA", SIZE, (0, 0, 0, 0))
    canvas.alpha_composite(image, ((SIZE[0] - image.width) // 2, (SIZE[1] - image.height) // 2))
    return canvas


def build(retail, out_dir):
    from game.objects import save_points

    cd = os.path.join(retail, "CD")
    exe = os.path.join(retail, "MAIN.EXE")
    idx = open(os.path.join(cd, "TOMBA2.IDX"), "rb").read()
    dat_path = os.path.join(cd, "TOMBA2.DAT")
    vram = _vram(cd)
    files = _files(idx, RESIDENT)
    os.makedirs(out_dir, exist_ok=True)
    made = {}

    # The chest: its real model, body and lid where the game puts them. The
    # keyhole face is view -X; back faces culled as the GPU does, or the
    # inner walls cover the outer ones.
    at, size = files[pickup_art.CHEST_FILE]
    with open(dat_path, "rb") as f:
        f.seek(at)
        model = parse_smst(f.read(size), at)
    body, lid = pickup_art.chest_models(exe)[0]
    offsets = [view_offset(o) for o in pickup_art.chest_offsets(exe)]
    poses = {
        body[1]: retail_icon_render.pose(offset=offsets[0]),
        lid[1]: retail_icon_render.pose(offset=offsets[1]),
    }
    made["chest"] = retail_icon_render.render_model(
        model, vram, groups=[body[1], lid[1]], poses=poses, size=SIZE, yaw=-125.0, margin=10, cull=1
    )

    # The weapon: the model its reward names, out of the same resident file.
    # It's a flat upright card, so it's turned in its own plane (90° clockwise).
    art = pickup_art.reward_art(exe)[WEAPON_REWARD]
    assert art.clut & 0x7FFF == pickup_art.CHEST_FILE, "weapon model is not in resident file 1"
    made["weapon"] = retail_icon_render.render_model(
        model, vram, groups=[art.sequence], size=SIZE[::-1], yaw=90.0, elevation=60.0, margin=14
    ).rotate(-90, expand=True)

    # Sprites, through the same renderer and CLUT override the editor uses.
    textures = sprt_render.VRAMTextures(vram, stp=True)
    rewards = pickup_art.reward_art(exe)
    banks = {}
    for kind, (frame, reward) in SPRITES.items():
        chunk = AREA_SPRITES.get(kind, RESIDENT)
        if chunk not in banks:
            at, size = _files(idx, chunk)[0 if chunk == RESIDENT else pickup_art.AREA_BANK_FILE]
            banks[chunk] = load_sprt(dat_path, at, 0, size)
        sprite = banks[chunk].sprites[frame]
        if reward is not None and rewards[reward].recolored:
            clut = rewards[reward].clut
            sprite = replace(sprite, pieces=[replace(p, clut=clut) for p in sprite.pieces])
        image, _x, _y = sprt_render.render_sprite(sprite, textures)
        made[kind] = _fit(image)

    scene, built, area_vram = _fishermen(retail)
    made["sign"] = _signpost(scene, built, area_vram)
    made["save"] = retail_icon_render.render_model(
        _model(cd, idx, FISHERMEN, 12),
        vram,
        groups=[save_points.LOOKS[0].group],
        size=SIZE,
        yaw=-125.0,
        elevation=12.0,
        margin=6,
    )
    made["copy"] = _copy(made["chest"])
    made["warp"] = _warp(_door(built, area_vram))
    made["fruit"] = made["door"] = _doors(retail)
    made["prop"] = _prop(cd, idx, vram)
    made.update(_passages(cd, idx))
    made.update({**_machines(retail), "fruit": made["fruit"]})

    for kind, image in made.items():
        path = os.path.join(out_dir, f"{kind}.png")
        image.save(path)
        print(f"wrote {path}")
    return made


if __name__ == "__main__":
    retail = sys.argv[1] if len(sys.argv) > 1 else os.path.join(ROOT, "tomba2")
    build(retail, os.path.join(ROOT, "icons", "palette"))
