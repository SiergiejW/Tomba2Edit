"""How much of the memory for added content one level uses.

Each kind of content has its own place: a level program's free end, the lists, the NPC blocks and the
event scripts behind it (game/objects/pickup_edit.py), the texture chunk and the level's files.
"""

from dataclasses import dataclass

from formats.textures import img_writer
from game.builds import build_layouts, game_build
from game.characters import new_npc
from game.events import event_script
from game.objects import guests, object_copy, pickup_edit, placement
from gui.i18n import N_

FILES_END = 0x801FD000


@dataclass(frozen=True)
class Room:
    label: str
    about: str
    used: int
    size: int
    count: bool = False  # places instead of bytes

    @property
    def share(self):
        return self.used / self.size if self.size > 0 else 1.0


def program_rooms(exe, overlay, area):
    """[Room] behind a level's program. Empty in a build whose free memory is not known."""
    build = game_build.current().name
    windows = build_layouts.WINDOWS.get(build)
    size = build_layouts.OVERLAY_SIZES.get(build, {}).get(guests.name_of(area))
    if not windows or not size:
        return []
    out = []
    window = windows[0] - placement.OVERLAY_BASE
    host = guests.find_host(overlay)
    taken = [(p.start, p.end) for p in guests.packages(overlay)]
    if host is not None:
        taken.append((host, host + guests._host_size(overlay, host)))
    behind = size + guests.GUARD + 15 & ~15
    if window - behind >= 0x100:
        out.append(
            Room(
                N_("Objects from other levels"),
                N_("The space after the level's program. Each kind of object added from another level takes some."),
                sum(end - start for start, end in taken if start < window),
                window - behind,
            )
        )
    start, limit = pickup_edit.TABLES_OFFSET, pickup_edit.tables_limit(exe)
    out.append(
        Room(
            N_("Lists of objects and pickups"),
            N_(
                "A list that got longer is moved here. The space is shared: a list of one level also takes "
                "it from the others. Town collision and objects from other levels can be here too."
            ),
            min(object_copy.free_from(exe, overlay), limit)
            - start
            + sum(end - at for at, end in taken if at >= window),
            limit - start,
        )
    )
    out.append(
        Room(
            N_("New characters, warps and doors"),
            N_("Each new character, warp post, door or tunnel takes one or more places."),
            len(new_npc.used_blocks(overlay)),
            new_npc.MAX_NPCS,
            True,
        )
    )
    at, end = (a - event_script.BASE for a in (event_script.EVENT_START, event_script.EVENT_END))
    used = len(overlay[at:end].rstrip(b"\0"))
    out.append(
        Room(
            N_("Edited event scripts"),
            N_("Event scripts that got longer are moved here."),
            used,
            end - at,
        )
    )
    return out


def file_rooms(free, texture_size):
    """[Room] of the level's files; `free` bytes of the data are left."""
    base = game_build.current().area_base
    out = []
    if free is not None and base:
        size = FILES_END - base
        out.append(
            Room(
                N_("Level data"),
                N_("Geometry, collision, models and texts of the level. New geometry adds to it."),
                size - free,
                size,
            )
        )
    if texture_size:
        out.append(
            Room(
                N_("Textures on the disc"),
                N_("The level's compressed textures. The game reads only this many bytes of them."),
                texture_size,
                img_writer.MAX_CHUNK,
            )
        )
    return out
