"""What kind of thing an object is, for its colour and its group in an export."""

from game.builds import game_build
from gui.i18n import N_

# What export groups each kind under.
EXPORT_GROUPS = {
    "object": N_("Objects"),
    "character": N_("Characters"),
    "chest": N_("Chests"),
    "item": N_("Items"),
    "prop": N_("Spawned props"),
    "scenery": N_("Scenery"),
    "area": N_("Area"),
}

# A whole character is one file's many groups; the asset pack is props.
CHARACTER_PARTS = 8
ASSET_PACK = 12

# Slot 12 on every build but the demos (game/builds/game_build.py).
_BUILD = game_build.Addresses(globals(), slots=("ASSET_PACK",))


def selection_kind(instance):
    """What an instance is, for its colour and its export group."""
    if instance.role == "room":
        return "area"
    if instance.role == "pickup":
        pickup = instance.pickup
        return "chest" if pickup is not None and pickup.chest else "item"
    if instance.drawn_as_sprite:
        return "item"
    files = {f for f, _g in instance.sources}
    if len(instance.sources) >= CHARACTER_PARTS and len(files) == 1 and ASSET_PACK not in files:
        return "character"
    if getattr(instance, "scene", None) is not None:
        return "room"
    if instance.role == "scenery":
        return "scenery"
    return "object" if instance.role == "object" else "prop"
