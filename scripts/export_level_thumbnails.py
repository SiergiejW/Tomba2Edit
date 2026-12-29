"""One-off: write the Level Editor's gallery pictures to icons/level_thumbnails.

The app only reads those files; replace any of them with your own picture
(JPG, 240x240, like the rest). A picture that is already there is kept: delete it to have it made
again. Many of them are views from the game's own camera where Tomba arrives, not made here.
Run: python scripts/export_level_thumbnails.py [disc folder]"""

import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from game.builds import game_build
from game.levels import new_levels  # noqa: E402
from gui.level import level_scene  # noqa: E402
from gui.level.scene.files import area_files
from gui.level.browser.level_browser import Thumbnails, level_choices  # noqa: E402
from gui.level.browser.level_gallery import thumbnail_name  # noqa: E402
from gui.level.scene import addresses
from gui.level.scene.files import room_entries


def main():
    disc = Path(sys.argv[1] if len(sys.argv) > 1 else ROOT / 'tomba2' / 'CD')
    idx, dat = disc / 'TOMBA2.IDX', disc / 'TOMBA2.DAT'
    exe = next(p for p in (disc.parent / 'MAIN.EXE', disc / 'MAIN.EXE') if p.is_file())
    out = ROOT / 'icons' / 'level_thumbnails'
    out.mkdir(parents=True, exist_ok=True)
    areas = {}
    for chunk in range(
        min(os.path.getsize(idx) // 0x800, new_levels.FIRST)
    ):  # an added level shows its template's
        try:
            _start, files = area_files(str(idx), chunk)
        except (OSError, ValueError):
            continue
        pack = any(i == addresses.ASSET_PACK_ID and size > 0 for _n, i, _o, size in files)
        if pack or room_entries(str(idx), str(dat), chunk):
            areas[chunk] = f'AREA_{chunk:02X}'
    source = Thumbnails(str(idx), str(dat))
    for chunk, version in level_choices(areas, game_build.use(str(exe)).name):
        if (out / thumbnail_name(chunk, version)).exists():
            continue
        shot = source.shot(chunk, version == 2)
        if shot.isNull():
            print('no picture for', chunk, version)
            continue
        shot.save(str(out / thumbnail_name(chunk, version)), quality=93)
        print('wrote', thumbnail_name(chunk, version))


main()
