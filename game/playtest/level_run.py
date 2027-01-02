"""Temporary disc boot path for the level editor."""

import struct
from dataclasses import dataclass

from game.builds import game_build
from game.levels import area_settings, new_levels, town_clone
from game.objects import stopped_time, warps
from game.playtest import skip_intro, test_state
from game.builds.run_layouts import SERIALS
from gui.i18n import tr as _tr

INTRO = -1
OUTRO = 21
BOSSES = range(10, 16)
FIGHTS_STARTED = 0x1AA  # src_EvilPigFightsStarted from src_CurrentArea, one bit per boss
FIRST_BAG = 23  # Pig Bag item of the first boss; the intro uses the bag up
PURIFIABLE = (1, 2, 4, 5, 6, 7, 8)
# Overlay IDs, not DAT chunks. A01 and A05-A08 have their own stopped-time
# drawers (depth_cue.BLACK) and actor paths. A00/A02/A04 only respond to
# global effects when forced. A09 is the transition scene, not a variant.
NATIVE_STOPPED = (1, 5, 6, 7, 8)
# Verified forced boots with player input on a disposable US retail disc.
# The scene stays in colour. Only shared effects such as music apply.
EXPERIMENTAL_STOPPED = {0: 0, 2: 3, 4: 1}  # overlay -> tested entrance
# Time stops late: a real stopped-time save (DuckStation, A01) has every
# purifiable area's bit set, so each area loads its purified chunk.
STOPPED_PURIFIED = sum(1 << a for a in PURIFIABLE)  # 0x1F6


def purified_mask(area, version):
    """src_PurifiedAreas for a test boot of this version."""
    return 1 << area if version == 1 else STOPPED_PURIFIED if version == 2 else 0


def versions_for(area, build='us-retail'):
    """Boot patch capabilities, including forced states for low-level tests."""
    if build not in SERIALS:
        return ()
    if build.endswith('-demo'):
        return (0,) if area in (INTRO, 0) else ()
    if area in PURIFIABLE:
        return (0, 1, 2)
    if area == 0:
        return (0, 2)
    return (0,) if INTRO <= area <= OUTRO else ()


def _build_of(main):
    """The open build, which `main` has to be: every address here is its."""
    build = game_build.identify_bytes(main)
    if game_build.layout_name(main) is None or build is not game_build.current():
        raise ValueError(_tr('The test program does not match the selected disc.'))
    return build


def _table(main, area):
    """(start, end) of an area's arrival records, as offsets into `main`."""
    demo = _build_of(main).demo
    base = struct.unpack_from('<I', main, 24)[0] - 2048
    at = warps.POINTERS - base + 4 * area
    if not warps.POINTERS or not 2048 <= at <= len(main) - 8:
        raise ValueError(_tr("The area's arrival table has an unknown layout."))
    start, end = struct.unpack_from('<II', main, at)
    # The records lie in one run that ends where the pointers to them begin.
    first = warps.POINTERS - (8 if demo else 153) * warps.RECORD
    if demo:
        end = warps.POINTERS
    if not first <= start < end <= warps.POINTERS or (end - start) % warps.RECORD:
        raise ValueError(_tr("The area's arrival table has an unknown layout."))
    return start - base, end - base


def arrivals_for(main, area):
    build = _build_of(main)
    if area in (INTRO, 3, OUTRO) or not versions_for(area, build.name):
        return []
    if area in range(warps.AREAS) and not build.demo:
        return area_settings.arrivals(main, area)
    # The same pointer table continues with the special rooms, arenas and towers.
    # They do not have section names in the resident area directory.
    start, end = _table(main, area)
    rows = []
    for i, offset in enumerate(range(start, end, warps.RECORD)):
        x, y, z, flags = struct.unpack_from('<hhhH', main, offset)
        if build.demo:
            # Both demos use bit 15 for indoors, bits 12..14 for room,
            # a full byte for collision, and bits 8..11 for side/heading/section.
            flags = (
                (flags & 127) | ((flags & 0xF00) >> 1) | (0x800 | (flags & 0x7000) if flags & 0x8000 else 0)
            )
        rows.append((i, x, y, z, flags, _tr('Entrance')))
    return rows


# These arrival numbers start a scripted walk, ride, or redirect even when
# their XYZ is replaced. Keep them available for ordinary entrance tests.
SCRIPTED = {4: (0, 7, 8), 5: (0, 3, 4), 6: (0, 2), 8: (3, 17)}


def outdoor_arrival(entries, area, point, plane=None, table=None):
    """Choose a free-control entry, preferring the object's collision lane. `table`: the placement
    table of that place. It decides where no entry is on the lane, and always in the Water
    Temple, where the game loads another map with it."""
    candidates = [r for r in entries if not r[4] & 0x800 and r[0] not in SCRIPTED.get(area, ())]
    on_lane = plane and any((r[4] & 0x7F) == plane for r in candidates)
    if table is not None and (area == warps.TEMPLE or not on_lane):
        candidates = [r for r in candidates if warps.placement_table(area, r[0]) == table] or candidates
    if not candidates:
        raise ValueError(_tr('No outdoor entrance is available here.'))

    def rank(row):
        distance = sum((x - y) ** 2 for x, y in zip(point, row[1:4]))
        return (bool(plane and (row[4] & 0x7F) != plane), distance)

    return min(candidates, key=rank)[0]


def room_arrival(entries, area, room, point):
    try:
        return view_arrival(entries, room, point=point)
    except ValueError:
        return outdoor_arrival(entries, area, point)


def view_arrival(entries, view, preferred=0, point=None):
    """An editor room's scene is native interior ID + 1."""
    if not isinstance(view, int):
        return preferred if 0 <= preferred < len(entries) else 0
    candidates = [r for r in entries if r[4] & 0x800 and (r[4] >> 12) == view - 1]
    if not candidates:
        raise ValueError(_tr('This interior has no verified arrival point in the game table.'))
    if point is None:
        return next((r[0] for r in candidates if r[0] == preferred), candidates[0][0])
    return min(candidates, key=lambda r: sum((a - b) ** 2 for a, b in zip(point, r[1:4])))[0]


# What a test run hooks, as US addresses: the intro controller it borrows, the
# player block, the routine that draws the status display, the camera's.
INTRO_CONTROLLER = 0x80109450
PLAYER, UPDATE, CAMERA = 0x800E7E80, 0x8007B04C, 0x80078610


class _Loaders:
    """Where a disc's title and game overlays are entered, found by their code
    (game/playtest/skip_intro.py): translations change numbers and text around it."""

    def __init__(self, title, game):
        self.title_words, self.words = skip_intro.words_of(title), skip_intro.words_of(game)
        self.title, handler = skip_intro.title_call(self.title_words), skip_intro.story_handler(self.words)
        if self.title is None or handler is None:
            raise ValueError(_tr('The title or game loader does not match this disc version.'))
        self.title *= 4
        site = (handler + skip_intro.STORY_AT) * 4
        self.story = site - 0x68
        # The handler leaves through a jump to 32 bytes past its last call.
        self.base = skip_intro.target(self.words[handler + 8]) - site - 0x20

    def new_game(self):
        """Code for the title's movie call: straight to New Game."""

        def only(*pattern):
            found = skip_intro.find(self.title_words, pattern)
            if len(found) != 1:
                raise ValueError(_tr('The title or game loader does not match this disc version.'))
            return self.base + found[0] * 4

        build = game_build.current()
        if build.demo:
            at = only(0x24030005, 0x8E020138, 0, 0xA4430048, 0xA0400068)
            return [f'j {at+4}', 'addiu v1,zero,5']
        if build.name in PAL:
            # PAL state 8 opens another menu. Go directly to new game (5).
            at = only(
                0x3C031F80, 0x94620198, 0x24040001, 0x00441021, skip_intro.JAL, 0xA4620198, skip_intro.J
            )
            return [
                'lw v1,312(s0)',
                'addiu v0,zero,5',
                'sh v0,72(v1)',
                'sb zero,104(v1)',
                'lui v0,0x1f80',
                f'j {at}',
                'sb zero,308(v0)',
            ]
        at = only(0x24020005, 0xA4A20048, 0x3C021F80, 0xA0A00068, skip_intro.J, 0xA0400134)
        return [f'j {at}', 'lw a1,312(s0)']

    def calls(self, routine):
        word = skip_intro.jal(game_build.here(routine))
        return [i * 4 for i, w in enumerate(self.words) if w == word]


PAL = ('eu-retail', 'fr-retail', 'de-retail', 'it-retail', 'es-retail')


def _room_boot(files, source, loaders, game, setup, point, flags, area, room):
    """Request the native room handoff after transient state is cleared.

    Run setup from the skipped prologue in SOP. Its old 120 bytes in GAME
    then hold two one-shot callbacks. The second runs after the room's
    actor controller, which can move the player back to the doorway.
    """
    build = game_build.current()
    base, offset = loaders.base, loaders.story
    start = base + offset
    current, player = game_build.here(test_state.BASE_US), game_build.here(PLAYER)
    controller = game_build.here(INTRO_CONTROLLER, 'SOP')
    sop = bytearray(files.get('SOP.BIN') or source(skip_intro.SOP))
    # Keep clear of the optional inventory routine and data at intro..+0x380.
    at = controller - build.overlay_base + 0x400
    signature = bytes.fromhex('1000bf8f000000000800e003')
    if build.demo:
        signature = bytes.fromhex('0000000001000224')
    if sop[at : at + len(signature)] != signature or at + len(setup) > len(sop):
        raise ValueError(_tr('Unrecognized intro overlay for this disc.'))
    target = controller + 0x400
    sop[at : at + len(setup)] = setup
    files['SOP.BIN'] = bytes(sop)
    # The side-scrolling controller calls the camera first, the towns' second.
    cameras = loaders.calls(CAMERA)
    if len(cameras) != (2 if build.demo else 5):
        raise ValueError(_tr('Unrecognized room controller.'))
    camera = cameras[1 if area in (2, 7) and not build.demo else 0]

    def destination(index):
        call, delay = struct.unpack_from('<II', game, index)
        if call >> 26 != 3 or delay:
            raise ValueError(_tr('Unrecognized room controller.'))
        return 0x80000000 | ((call & 0x3FFFFFF) << 2)

    def hi(addr):
        return (addr + 32768) >> 16

    def lo(addr):
        return ((addr + 32768) & 65535) - 32768

    flag = start + 116
    transition = current - 88
    # Load the flag page in the original call's empty delay slot. Both
    # helpers tail-call the game and leave the caller's return address intact.
    page = f'lui t0,{hi(flag)}'
    rows = [
        f'j {target}',
        'nop',
        f'lbu t1,{lo(flag)}(t0)',
        f'lui t2,{hi(transition)}',
        f'beq t1,zero,{start+28}',
        f'sb zero,{lo(flag)}(t0)',
        f'sb t1,{lo(transition)}(t2)',
        f'j {destination(camera)}',
        'nop',
    ]
    game[camera : camera + 8] = town_clone._code(base + camera, [f'jal {start+8}', page])
    hook = start + len(rows) * 4
    calls = [i + 8 for i in loaders.calls(UPDATE)]
    if not calls or len({destination(i) for i in calls}) != 1:
        raise ValueError(_tr('Unrecognized room controller.'))
    hud = destination(calls[0])
    for i in calls:
        game[i : i + 8] = town_clone._code(base + i, [f'jal {hook}', page])
    # Let the scripted walk through the door finish. Consume the counter
    # once, and only restore XYZ if the requested room is still active.
    rows += [
        f'lbu t1,{lo(flag+1)}(t0)',
        f'lui t2,{hi(transition)}',
        f'beq t1,zero,{hook+72}',
        'addiu t1,t1,-1',
        f'bne t1,zero,{hook+72}',
        f'sb t1,{lo(flag+1)}(t0)',
        f'lhu t3,{lo(transition-2)}(t2)',
        f'addiu t1,zero,{1 + (room << 8)}',
        f'bne t1,t3,{hook+72}',
        f'lui t2,{hi(player)}',
    ]
    for axis, value in enumerate(point):
        rows += [f'lui t1,{value & 65535}', f'sw t1,{lo(player+44+4*axis)}(t2)']
    rows += [f'addiu t1,zero,{flags & 127}', f'sb t1,{lo(player+42)}(t2)', f'j {hud}', 'nop']
    code = town_clone._code(start, rows)
    if len(code) != flag - start:
        raise ValueError(_tr('Unrecognized room controller.'))
    game[offset : offset + len(code)] = code
    # The demo Windmill remains in the outdoor update loop even inside.
    # Never leave a pending reposition for the next door the player uses.
    delay = 18 if area in (2, 7) else 32
    if build.demo and room == 2:
        delay = 0
    elif (area, room) in ((4, 1), (5, 2)):
        delay = 64
    game[offset + 116 : offset + 120] = bytes((1, delay, 0, 0))


@dataclass(frozen=True)
class LevelRun:
    area: int
    arrival: int
    version: int
    clone: bool
    position: tuple = None
    state: test_state.State = None
    plane: int = None
    interior: int = None
    interior_flags: int = None
    chunk: int = None  # a level the project adds
    skip_boss_intro: bool = False  # as when Tomba comes back after losing the fight

    def patch(self, files, source):
        main = files['MAIN.EXE']
        build = _build_of(main)
        if self.version not in versions_for(self.area, build.name):
            raise ValueError(_tr('This level does not support that version.'))
        arrivals = arrivals_for(main, self.area)
        if self.arrival not in range(max(1, len(arrivals))):
            raise ValueError(_tr('Select an arrival point in the destination area.'))
        arrival = self.arrival
        if self.interior is not None and not 0 <= self.interior <= (7 if build.demo else 15):
            raise ValueError(_tr('Choose a valid interior.'))
        if self.interior is None and self.position is None and arrivals and arrivals[arrival][4] & 0x800:
            # An indoor arrival chosen from the exterior list needs the same
            # room handoff as a test launched while viewing that interior.
            from dataclasses import replace

            row = arrivals[arrival]
            return replace(
                self, position=row[1:4], interior=row[4] >> 12, interior_flags=row[4] & 0x7FF
            ).patch(files, source)
        if self.position is not None or self.interior is not None:
            if not arrivals or (
                self.position is not None
                and (len(self.position) != 3 or any(not -32768 <= value <= 32767 for value in self.position))
            ):
                raise ValueError(_tr('Choose a valid starting position.'))
            if self.interior is not None and self.position is not None:
                arrival = room_arrival(arrivals, self.area, self.interior + 1, self.position)
            elif self.position is not None and arrival in SCRIPTED.get(self.area, ()):
                arrival = outdoor_arrival(
                    arrivals, self.area, self.position, self.plane, warps.placement_table(self.area, arrival)
                )
            start, _ = _table(main, self.area)
            offset = start + arrival * warps.RECORD
            main = bytearray(main)
            if self.position is not None:
                struct.pack_into('<hhh', main, offset, *self.position)
            if self.interior is not None:
                flags = arrivals[arrival][4] if self.interior_flags is None else self.interior_flags
                if not 0 <= flags <= 0xFFFF:
                    raise ValueError(_tr('Choose valid interior arrival flags.'))
                if build.demo:
                    flags = (flags & 127) | ((flags & 0x780) << 1) | 0x8000
                else:
                    flags = (flags & 0x7FF) | 0x800
                struct.pack_into('<H', main, offset + 6, flags | (self.interior << 12))
            if self.plane is not None:
                if not 1 <= self.plane <= 127 or self.interior is not None or arrivals[arrival][4] & 0x800:
                    raise ValueError(_tr('Choose a valid outdoor collision plane.'))
                main[offset + 6] = (main[offset + 6] & 0x80) | self.plane
            files['MAIN.EXE'] = bytes(main)
        if self.chunk is not None:
            if self.chunk not in new_levels.levels(main):
                raise ValueError(_tr("This level is no longer in the project."))
            # A generated level may restore private arrival words after MAIN
            # has loaded. Honour an object/manual start in the test copy too.
            if self.position is not None and 'TOMBA2.IDX' in files and 'TOMBA2.DAT' in files:
                start, end = new_levels.overlay_range(files['TOMBA2.IDX'], self.chunk)
                data = files['TOMBA2.DAT']
                overlay = data[start:end]
                own = new_levels.words(overlay)
                for at in (offset, offset + 4):
                    address = at + new_levels.EXE_BASE
                    if address in own:
                        (own[address],) = struct.unpack_from('<I', main, at)
                files['TOMBA2.DAT'] = data[:start] + new_levels.with_words(overlay, own) + data[end:]
            files['MAIN.EXE'] = main = new_levels.for_test(bytes(main), self.chunk, arrival)
        if self.clone and (
            self.area not in town_clone.TEMPLATES
            or not new_levels.installed(main)
            and not town_clone.linked(main)
        ):
            raise ValueError(_tr('Select a linked level clone.'))
        skip_boss = self.skip_boss_intro and self.area in BOSSES
        state = self.state
        if skip_boss and state is not None:
            bag = FIRST_BAG + self.area - BOSSES[0]
            items = {item: count for item, count in state.items.items() if item != bag}
            state = test_state.State(items, state.events, state.status, state.life, state.equipment)
        custom = self.area != INTRO and state is not None and not state.is_fresh()
        if custom:
            files['SOP.BIN'] = test_state.patch(
                files.get('SOP.BIN') or source(skip_intro.SOP), state, main
            )
        title = bytearray(files.get('DEMO.BIN') or source(skip_intro.TITLE))
        game = bytearray(files.get('GAME.BIN') or source(skip_intro.GAME))
        loaders = _Loaders(title, game)
        code = town_clone._code(loaders.base + loaders.title, loaders.new_game())
        title[loaders.title : loaders.title + len(code)] = code
        files['DEMO.BIN'] = bytes(title)
        if self.area == INTRO:
            files['GAME.BIN'] = skip_intro.GAME.apply(game, False)
            return
        rows = [f'jal {test_state.HELPER}', 'nop'] if custom else []
        # Address all fields relative to this build's current-area byte.
        high, low = game_build.halves(game_build.here(test_state.BASE_US))
        rows += [
            f'lui t0,{high}',
            f'addiu t0,t0,{low}',
            f'ori t1,zero,{self.area | arrival << 8}',
            'sh t1,0(t0)',
            'addiu t1,zero,4',
            'sb t1,44(t0)',
        ]
        if not build.demo:
            rows += [
                f'ori t1,zero,{purified_mask(self.area, self.version)}',
                'sh t1,1510(t0)',
                f'addiu t1,zero,{int(self.version == 2)}',
                'sb t1,3(t0)',
            ]
            if self.version == 2:
                rows += [
                    'addiu t1,zero,255',
                    'sb t1,388(t0)',  # Cappers removed (0x800BF9F4)
                    f'addiu t1,zero,{stopped_time.HUB_DOORS}',
                    f'sb t1,{stopped_time.UNLOCKED_DOORS}(t0)',
                ]
        if skip_boss:
            rows += [f'addiu t1,zero,{1 << self.area - BOSSES[0]}', f'sb t1,{FIGHTS_STARTED}(t0)']
        room = self.interior
        if room is None and arrivals and arrivals[arrival][4] & 0x800:
            room = arrivals[arrival][4] >> 12
        if room is not None:
            # The area controller chooses its initial scene before the player
            # entry routine reads the arrival record. Set both identities now.
            rows += [
                'addiu t1,zero,1',
                'sb t1,-90(t0)',
                f'addiu t1,zero,{room}',
                'sb t1,-89(t0)',
                'sb zero,-88(t0)',
            ]
        if self.clone:
            high, low = game_build.halves(town_clone.REQUEST)
            rows += [f'lui t0,{high}', 'addiu t1,zero,1', f'sw t1,{low}(t0)']
        start = loaders.base + loaders.story
        rows += ['sh zero,78(v1)', 'sh zero,82(v1)', f'j {start+120}', 'sh zero,80(v1)']
        code = town_clone._code(start, rows)
        if len(code) > 120:
            raise ValueError(_tr('The title or game loader does not match this disc version.'))
        if self.interior is not None and self.position is not None:
            _room_boot(
                files,
                source,
                loaders,
                game,
                code,
                self.position,
                arrivals[arrival][4] if self.interior_flags is None else self.interior_flags,
                self.area,
                self.interior,
            )
        else:
            game[loaders.story : loaders.story + len(code)] = code
        files['GAME.BIN'] = bytes(game)
