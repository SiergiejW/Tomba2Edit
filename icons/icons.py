import os
import sys


def resource_path(relative_path):
    """Get the absolute path to the resource (icon files, etc.) inside a bundled app."""
    try:
        # PyInstaller creates a temporary folder at runtime and places the app's resources there.
        base_path = sys._MEIPASS
    except Exception:
        base_path = os.path.abspath(".")

    return os.path.join(base_path, relative_path)
icon_window = resource_path("icons/tomba/tomba1.ico")
icon_disc = resource_path("icons/graphics/disc.png")
icon_TXTD = resource_path("icons/graphics/quill.png")
icon_TXTD_master = resource_path("icons/graphics/book-brown.png")
icon_TXTD_entry = resource_path("icons/graphics/report.png")
icon_TXT2 = resource_path("icons/graphics/quill.png")
icon_TXT2_entry = resource_path("icons/graphics/report.png")
icon_SPRT = resource_path("icons/graphics/fruit.png")
icon_TANP = resource_path("icons/tomba/tomba1.png")
icon_SMST = resource_path("icons/graphics/block.png")
icon_MDAT = resource_path("icons/tomba/79.png")
icon_SCLD = resource_path("icons/graphics/molecule.png")
icon_BGMP = resource_path("icons/graphics/map.png")
icon_BETP = resource_path("icons/graphics/cassette.png")
icon_ALFD = resource_path("icons/graphics/clapperboard.png")
icon_DRWB = resource_path("icons/graphics/border-all.png")
icon_VRAM = resource_path("icons/tomba/123.png")
icon_CVRAM = resource_path("icons/tomba/44.png")
# Shared palette previews.
icon_palette_chest = resource_path("icons/palette/chest.png")
icon_palette_crystal = resource_path("icons/palette/crystal.png")
icon_palette_item = resource_path("icons/palette/item.png")
icon_palette_npc = resource_path("icons/palette/npc.png")
icon_palette_apple = resource_path("icons/palette/apple.png")
icon_palette_weapon = resource_path("icons/palette/weapon.png")

icon_palette_warp = resource_path("icons/palette/warp.svg")      # viewport marker
icon_palette_enemy = resource_path("icons/palette/enemy.png")
icon_palette_sign = resource_path("icons/palette/sign.png")
icon_palette_prop = resource_path("icons/palette/prop.png")
icon_palette_door = resource_path("icons/palette/door.png")
icon_palette_fruit = resource_path("icons/palette/fruit.png")
icon_palette_warp_door = resource_path("icons/palette/warp_door.png")
icon_palette_laugh_door = resource_path("icons/palette/laugh_door.png")
icon_palette_cry_door = resource_path("icons/palette/cry_door.png")
icon_palette_tiny_door = resource_path("icons/palette/tiny_door.png")
icon_palette_tunnel = resource_path("icons/palette/tunnel.png")
icon_palette_swing = resource_path("icons/palette/swing.png")
icon_palette_barrel = resource_path("icons/palette/barrel.png")
icon_palette_barrel_swing = resource_path("icons/palette/barrel_swing.png")
icon_palette_seesaw = resource_path("icons/palette/seesaw.png")
icon_palette_rope = resource_path("icons/palette/rope.png")
icon_palette_board = resource_path("icons/palette/board.png")
icon_palette_platform = resource_path("icons/palette/platform.png")
icon_palette_chain = resource_path("icons/palette/chain.png")
icon_palette_lift = resource_path("icons/palette/lift.png")
icon_palette_plant = resource_path("icons/palette/plant.png")
icon_palette_stone = resource_path("icons/palette/stone.png")
icon_palette_ice = resource_path("icons/palette/ice.png")
icon_palette_bundle = resource_path("icons/palette/bundle.png")
icon_palette_copy = resource_path("icons/palette/copy.png")
icon_palette_warp_pair = resource_path("icons/palette/warp.png")

model_collision_arrows = resource_path("icons/palette/arrows.smst")

texture_collision_arrows = resource_path("icons/palette/arrows.png")
