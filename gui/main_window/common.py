"""Odds and ends the window and its mixins share."""

# Colours of a file's row in the tree: orange with unsaved text edits, green once they are saved.
# The text viewers use the same.
EDITED_TXTD_ITEM_COLOR = "orange"
EXPORTED_TXTD_ITEM_COLOR = "green"


# The area whose VRAM chunk has the art shared by all areas. The character models' texture pages are
# only here. See _load_area_vram_bytes(merge_common=True).
COMMON_VRAM_AREA = 1


def _panel_player(panel):
    """The QMediaPlayer of a tab.

    Dialogues, Music and SFX use the one in formats/audio/audio_transport. Movies has a separate
    one, because its sound is synchronised with the picture.
    """
    transport = getattr(panel, "transport", None)
    return transport.player if transport is not None else panel.player


def _export_name(item):
    """A tree row's name, made safe to hand a Save dialog as a filename.

    The row already reads well - "23-45964 Giant Ice Pig Model.SMST" -
    so it is the name to offer, minus the extension it came with and
    anything Windows will not take in a filename."""
    text = (item.text() if item is not None else "") or "model"
    for kind in (
        ".SMST",
        ".ANMP",
        ".TANP",
        ".MDAP",
        ".ALFP",
        ".MDAT",
        ".SCLD",
        ".SPRT",
        ".BGMP",
        ".TXTD",
        ".IDX",
        ".BIN",
    ):
        if text.upper().endswith(kind):
            text = text[: -len(kind)]
            break
    for bad in '<>:"/\\|?*':
        text = text.replace(bad, "-")
    return text.strip().strip(".") or "model"
