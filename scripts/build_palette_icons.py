"""Render the Level Editor palette's preset icons from US retail game data.

    python scripts/build_palette_icons.py [tomba2 folder]

Every icon is the game's own art, not a drawing:

    chest    red chest model (resident file 1, groups 3+4, lid at its
             native offset), rendered isometrically on the CPU
    crystal  100 AP crystal - resident sprite 6 recoloured with reward 4's
             CLUT, exactly what the game draws
    apple    red apple - resident sprite 0 with reward 0's CLUT
    item     Red Key - its ground sprite, Fishermen's own sprite file frame 9
    weapon   wooden Boomerang - the 3D model the game spawns for reward 18:
             a model pickup reads the reward's palette field as the model
             file (1, resident) and its sequence as the group (16)
    enemy    the Flying Spiker's model, from its area's own file 21
    sign     a Fishermen signpost, as the Level Editor stands it up
    copy     the chest twice, the one behind faded
    warp     two house doors with a double arrow between them

Otherwise textures come from Fishermen's VRAM with AREA_01's (the resident chunk)
filled in underneath, the same merge the Level Editor draws with.
Output: icons/palette/<kind>.png, 176x144 (the palette shows them at half).
"""
import os
import struct
import sys
from dataclasses import replace

import numpy as np
from PIL import Image, ImageDraw, ImageEnhance

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "scripts"))

from formats.animation import game_rest, skeleton_tree      # noqa: E402
from formats.images.img_viewer import chunk_bounds          # noqa: E402
from formats.models.smst_parser import parse_smst            # noqa: E402
from formats.sprites import pickup_art, sprt_render          # noqa: E402
from formats.sprites.sprt_parser import load_sprt            # noqa: E402
from gui.level.level_scene import LevelScene, view_offset    # noqa: E402
from psx.vram_viewer import decode_vram_bytes                # noqa: E402
from formats.models import retail_icon_render                 # noqa: E402

SIZE = (176, 144)
RESIDENT, FISHERMEN = 1, 4
PROP = (18, 2)                      # file and group of a fishermen's hut
SPRITES = {"crystal": (6, 4), "apple": (0, 0), "item": (9, None)}
# The Red Key's ground sprite lives only in Fishermen's own sprite file.
AREA_SPRITES = {"item": FISHERMEN}
WEAPON_REWARD = 18
SPIKER_AREA, SPIKER_FILE = 12, 21
# Its five bones: the table in A08.BIN that fits the model 0.026 (the next
# is 0.5). Groups 1-3 are the tail and spike, drawn near the origin until
# the bones move them below the body.
SPIKER_BONES = ("A08.BIN", 0x38850, 5)
SIGN_HANDLER = 0x80073CD8
DOOR_YAW = 90.0
DOOR = 7     # the Fishermen scene's house door with the fish on it


def _files(idx, chunk):
    _, _, start, end, count = struct.unpack_from("<5I", idx, chunk * 0x800)
    entries = [(v >> 24, v & 0xFFFFFF) for v in
               struct.unpack_from(f"<{count}I", idx, chunk * 0x800 + 20)]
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
    own[own == 0] = common[:own.size][own == 0]
    return bytearray(own.tobytes())


def _spiker(cd, idx, retail):
    at, size = _files(idx, SPIKER_AREA)[SPIKER_FILE]
    with open(os.path.join(cd, "TOMBA2.DAT"), "rb") as f:
        f.seek(at)
        model = parse_smst(f.read(size), at)
    name, offset, count = SPIKER_BONES
    with open(os.path.join(retail, "BIN", name), "rb") as f:
        bones = skeleton_tree.read_table(f.read(), offset, count)
    vertices, _pivots = game_rest.rest_pose(model, bones)
    model = dict(model, vertices=vertices.tolist())
    return retail_icon_render.render_model(
        model, _vram(cd, SPIKER_AREA), size=SIZE, yaw=-35.0, elevation=15.0, margin=4)


def _fishermen(retail):
    cd = os.path.join(retail, "CD")
    scene = LevelScene()
    scene.load(os.path.join(cd, "TOMBA2.DAT"), os.path.join(cd, "TOMBA2.IDX"), FISHERMEN,
               overlay_path=os.path.join(retail, "BIN", "A00.BIN"),
               exe_path=os.path.join(retail, "MAIN.EXE"), fast=True)
    return scene, scene.build(), _vram(cd)


def _signpost(scene, built, vram):
    number = next(n for n, i in enumerate(scene.instances) if i.face_count
                  and getattr(i.placement, "handler", None) == SIGN_HANDLER)
    # from the front: the post is behind the board
    icon = retail_icon_render.render_model(
        built, vram, groups=[number], size=SIZE, yaw=-135.0, elevation=15.0, margin=6)
    # that side is unlit in the game's vertex colours
    bright = ImageEnhance.Brightness(icon).enhance(1.7)
    bright.putalpha(icon.getchannel("A"))
    return bright


def _door(built, vram):
    return retail_icon_render.render_model(
        built, vram, groups=[DOOR], size=SIZE, yaw=45.0, elevation=15.0, margin=6)


def _doors(retail):
    """The Laughing and the Crying Door of Donglin Forest, side by side."""
    from game import doors
    cd, chunk = os.path.join(retail, "CD"), doors.AREA + FISHERMEN
    scene = LevelScene()
    scene.load(os.path.join(cd, "TOMBA2.DAT"), os.path.join(cd, "TOMBA2.IDX"), chunk,
               overlay_path=os.path.join(retail, "BIN", "A06.BIN"),
               exe_path=os.path.join(retail, "MAIN.EXE"), fast=True)
    built, vram = scene.build(), _vram(cd, chunk)
    canvas = Image.new("RGBA", SIZE, (0, 0, 0, 0))
    for face, left in ((1, 0), (2, SIZE[0] // 2)):
        number = next(n for n, i in enumerate(scene.instances) if i.face_count and i.placement is not None
                      and i.placement.handler == doors.HANDLER and i.placement.slot >> 4 == face)
        icon = retail_icon_render.render_model(built, vram, groups=[number], size=(SIZE[0] // 2, SIZE[1]),
                                               yaw=DOOR_YAW, elevation=10.0, margin=4)
        canvas.alpha_composite(icon, (left, 0))
    return canvas


def _prop(scene, built, vram):
    """The hut with the windmill, for any model at all."""
    model, _group = scene.group(PROP)
    return retail_icon_render.render_model(model, vram, groups=[PROP[1]], size=SIZE, yaw=30.0, elevation=20.0, margin=6)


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
    poses = {body[1]: retail_icon_render.pose(offset=offsets[0]),
             lid[1]: retail_icon_render.pose(offset=offsets[1])}
    made["chest"] = retail_icon_render.render_model(
        model, vram, groups=[body[1], lid[1]], poses=poses,
        size=SIZE, yaw=-125.0, margin=10, cull=1)

    # The weapon: the model its reward names, out of the same resident file.
    # It's a flat upright card, so it's turned in its own plane (90° clockwise).
    art = pickup_art.reward_art(exe)[WEAPON_REWARD]
    assert art.clut & 0x7FFF == pickup_art.CHEST_FILE, "weapon model is not in resident file 1"
    made["weapon"] = retail_icon_render.render_model(
        model, vram, groups=[art.sequence], size=SIZE[::-1], yaw=90.0, elevation=60.0,
        margin=14).rotate(-90, expand=True)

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

    made["enemy"] = _spiker(cd, idx, retail)
    scene, built, area_vram = _fishermen(retail)
    made["sign"] = _signpost(scene, built, area_vram)
    made["copy"] = _copy(made["chest"])
    made["warp"] = _warp(_door(built, area_vram))
    made["door"] = _doors(retail)
    made["prop"] = _prop(scene, built, area_vram)

    for kind, image in made.items():
        path = os.path.join(out_dir, f"{kind}.png")
        image.save(path)
        print(f"wrote {path}")
    return made


if __name__ == "__main__":
    retail = sys.argv[1] if len(sys.argv) > 1 else os.path.join(ROOT, "tomba2")
    build(retail, os.path.join(ROOT, "icons", "palette"))
