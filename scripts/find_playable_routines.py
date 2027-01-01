"""Finds what Play Routine can show, and writes it to data/labels/playable_routines.tsv, for the Preview
column of the code list and for the actor that a preview starts with.

    python scripts/find_playable_routines.py DISC_FOLDER [IMAGE ...] [--jobs 6] [--all]

DISC_FOLDER holds the files of the US disc. Every actor of a level runs from many states, and the routines
that run are noted. A routine is shown with the first actor that looks or sounds different without it. One
that no actor needs is then tried as in the program, which also calls it directly. Routines that already
have an actor in the table are skipped, except with --all. The menus, the messages and the level itself, which
the game draws without an actor, are tried in between, each routine first on the screen that the table had for it:
the screens with arguments (see screens.find) were written into the table by hand. The rest is tried with the
preview of a routine that uses it, or with an actor whose code leads to it, while the conditions on the way are
taken as met (see steering).

What is left gets no preview. The reasons go to routines_without_preview.tsv next to the table, and to
--report FILE."""

import argparse
from collections import Counter
import ctypes
from dataclasses import replace
from multiprocessing import Pool
import os
from pathlib import Path
import re
import sys
from time import monotonic, process_time
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from game.builds import game_build
from game.characters import (audio, call_graph, portrait, routine_census, routine_run, screens, steering,
                             tomba_moves)
from game.native_code import code_index, game_names, routine_users
from gui.level.scene.constants import PURIFIED_CHUNKS, PURIFIED_OFFSET
from gui.main_window.routine_player import RoutineReader
from psx.cpu import EmuError

TABLE = ROOT / 'data' / 'labels' / 'playable_routines.tsv'
NONE = 'routines_without_preview.tsv'  # next to the table
AREAS = 22
PART = 24  # routines in one job
STEPS = ACTORS, SCREENS, STEERED, DIRECT = 'actors', 'screens', 'steered', 'direct'
TURNS = 5  # screens tried for a routine
LEADS = 24  # users of a routine whose previews are tried
REPEATS = 3  # sounds repeated so often are not a reason to look further
STEER_TIME = 60  # seconds for a routine
OWN_CODE = (routine_run.IDLE_WAY, routine_run.STATE_WAY, routine_run.MOVE_WAY)
NOTHING, UNUSED, UNSEEN = 'nothing', 'unused', 'unseen'
SITUATION = 'situation'  # it should show something, but no situation that was tried makes it


def files_of(disc, area):
    dat = next(disc.rglob('TOMBA2.DAT'))
    exe = next(path for path in disc.iterdir() if path.name in ('MAIN.EXE', 'SCUS_944.54'))
    return exe, disc / 'BIN' / f'{game_build.area_image(area)}.BIN', dat, dat.with_name('TOMBA2.IDX')


def stage_of(disc, area, purified):
    game_build.use(str(files_of(disc, area)[0]))
    routine_run.monotonic = process_time  # so that other programs do not shorten the search
    return portrait.Stage(*files_of(disc, area), area, purified)


def look(job):
    """The actors that run each of the routines `names` in one level: {(image, routine): [Found]}."""
    disc, area, purified, names = job
    stage, began = stage_of(disc, area, purified), monotonic()
    ran = routine_census.census(stage)
    # What sets an actor up is a function, which another process cannot get.
    bare = lambda one: replace(one, role=replace(one.role, made=None))
    out = {node: [bare(one) for one in ran[routine_run.address_of(node)][: routine_census.KEPT]]
           for node in names if routine_run.address_of(node) in ran}
    return area, purified, out, monotonic() - began


def check(job):
    """[(image, routine, way, actor, seconds)] of routines with the actors that `look` found."""
    disc, area, purified, wanted = job
    stage, out = stage_of(disc, area, purified), []
    for node, found in wanted:
        began, result = monotonic(), ('', '')
        for one in found:
            role = one.role
            if role.effect is None:
                one = replace(one, role=replace(role, made=routine_run.cast(stage).get((role.handler, role.slot))))
            role, plan = routine_census.with_target(one, node)
            try:
                if routine_run.changes(stage, role, plan):
                    result = plan.way, routine_run.written(stage, role, plan)
                    break
            except (EmuError, portrait.NoModel):
                pass
        out.append((*node, *result, monotonic() - began))
    return out


def places_in(job):
    """(area, the places in its level where Tomba can start)."""
    disc, area = job
    stage = stage_of(disc, area, False)
    screens.set_up(stage, screens.BY_KEY['near'])
    return area, screens.places(stage)


def stand_still(job):
    """The routines of `written`, [(node, way, actor)], in whose previews nothing moves."""
    disc, area, purified, written = job
    stage, out = stage_of(disc, area, purified), []
    for node, way, actor in written:
        try:
            _actor, frames, take, _ran, _way = routine_run.play(stage, *routine_run.read_written(stage, actor, way))
            if routine_run.still(frames, take):
                out.append(node)
        except (EmuError, portrait.NoModel, TypeError):
            pass
    return out


def look_at_screens(job):
    """[(area, key of a screen, the routines of `names` that run in it, how many run)]."""
    disc, area, keys, names = job
    stage, out = stage_of(disc, area, False), []
    wanted = {routine_run.address_of(node): node for node in names}
    for key in keys:
        screen, tracer = screens.find(key), SimpleNamespace(ran=())
        try:
            screens.set_up(stage, screen)
            with routine_run.Tracer(stage) as tracer:
                stage.world.cpu.hooks.update(tracer.watches)
                screens.record(stage, screen)
        except EmuError as error:
            print(f'{game_build.area_image(area)} {key}: {error}', flush=True)
        out.append((area, key, [wanted[at] for at in tracer.ran if at in wanted], len(tracer.ran)))
    return out


def check_screens(job):
    """[(image, routine, way, screen, seconds)] of routines without which the screen changes."""
    disc, area, key, names = job
    stage, out = stage_of(disc, area, False), []
    for node in names:
        began = monotonic()
        role, plan = routine_run.on_screen((node,), screens.find(key))
        try:
            shown = routine_run.changes(stage, role, plan)
        except (EmuError, portrait.NoModel):
            shown = False
        out.append((*node, *((plan.way, routine_run.written(stage, role, plan)) if shown else ('', '')), monotonic() - began))
    return out


def check_written(job):
    """[(image, routine, way, actor, seconds)] of routines that still change what the table has for them."""
    disc, area, purified, written = job
    stage, out = stage_of(disc, area, purified), []
    for node, way, text in written:
        began = monotonic()
        try:
            shown = routine_run.changes(stage, *routine_run.read_written(stage, text, way))
        except (EmuError, portrait.NoModel, TypeError):
            shown = False
        out.append((*node, *((way, text) if shown else ('', '')), monotonic() - began))
    return out


def lead(job):
    """[(image, routine, way, actor, seconds)] of routines that are shown when the code is led on to them."""
    disc, area, names, rows = job
    stage, out = stage_of(disc, area, False), []
    graph = call_graph.Graph(stage)
    for node in names:
        began, best = monotonic(), None
        for role, plan in _leads(stage, graph, node, rows):
            if monotonic() - began > STEER_TIME:
                break
            try:
                if not routine_run.changes(stage, role, plan):
                    continue
                _actor, frames, take, _ran, _way = routine_run.play(stage, role, plan)
            except (EmuError, portrait.NoModel):
                continue
            if not role.screen and sum(bool(f) or bool(take.polys.get(n)) for n, f in enumerate(frames)) < len(frames) / 2:
                continue  # hardly ever in the picture
            repeated = len({tick for tick, *_rest in audio.repeated([e for e in take.events if isinstance(e[1], int)])})
            if best is None or repeated < best[0]:
                best = repeated, plan.way, routine_run.written(stage, role, plan)
            if repeated <= REPEATS:
                break
        out.append((*node, *(best[1:] if best else ('', '')), monotonic() - began))
    return out


def _leads(stage, graph, node, rows):
    """(role, plan) of the previews of routines that use this one, then of actors whose code leads to it."""
    target = routine_run.address_of(node)
    if target not in graph.names:
        return
    users = [(user,) for user in sorted(graph.users.get(target, ()))]
    users += [(first, *rest) for rest in users for first in sorted(graph.users.get(rest[0], ())) if first != target]
    for user, *between in users[:LEADS]:
        way, text = rows.get(graph.names[user], ('', ''))
        if not text or routine_run.written_area(text) != (stage.area, False):
            continue
        found = routine_run.read_written(stage, text, way)
        if found:
            role, plan = found
            role = replace(role, path=(*role.path, *(graph.names[at] for at in between), node))
            for steer in (steering.EACH, steering.ONCE):
                yield role, replace(plan, steer=steer, toward=None)
    screens.set_up(stage, screens.BY_KEY['near'])
    kinds = {}
    for n, address in enumerate(screens.kinds_of(stage.world)):
        kinds.setdefault(stage.world.by_address[address].handler, n)
    for path in graph.paths(target, set(kinds)):
        screen = screens.find('call:runs:K{0}@{0}'.format(kinds[path[0]]))
        for steer in (steering.EACH, steering.ONCE):
            yield routine_run.on_screen([graph.names[at] for at in path], screen, steer=steer)


def ask(job):
    """[(image, routine, way or why there is nothing, actor, seconds)], tried as the program does."""
    disc, area, _purified, names = job
    files, out = {area: files_of(disc, area)}, []
    game_build.use(str(files[area][0]))
    routine_run.monotonic = process_time
    exe, overlay = (path.read_bytes() for path in files[area][:2])
    reader = RoutineReader()
    for node in names:
        began, actor = monotonic(), ''
        try:
            result = reader.read(files, node, None, -1)
            way = result['way'].way
            actor = routine_run.written(reader.shown, result['chosen'], result['way'])
        except ValueError:
            address = routine_run.address_of(node)
            unused = node[0] != 'MAIN' and address and routine_users.is_unused((exe, overlay), overlay, address)
            way = UNUSED if unused else NOTHING
        except Exception as error:
            print(f'{node}: {type(error).__name__}: {error}', flush=True)
            way = NOTHING
        out.append((*node, way, actor, monotonic() - began))
    return out


# What a routine calls, or is named after, when it should show or play something.
_SHOWS = re.compile(r'Play\w*(Sound|Music|Voice|Effect)|QueueActorForRender|SetActorAnimation|SetTombaAnimation|SetActorModel|'
                    r'^f_(Draw|Render|Spawn|Create|Queue\w*(Sound|Message|Dialogue|Text))|AdvanceActorAnimation|'
                    r'UpdateActor\w*Transform|StartEvent|Fade')
_SHOWN = re.compile(r'^f_(Draw|Render|Spawn|Play(?!back))|Projectile|Popup|Effect|Shard|Particle|Sprite|State\d')


def should_show(node):
    """Whether the code says that the routine shows or plays something, although no preview did."""
    image, name = node
    calls = (game_names.shown(other, image) for other in code_index.callees(name, image))
    return bool(code_index.assets(name, image) or _SHOWN.search(game_names.shown(name, image)) or any(map(_SHOWS.search, calls)))


def save_reasons(path, reasons):
    reasons = {node: SITUATION if why == NOTHING and should_show(node) else why for node, why in reasons.items()}
    lines = ['# image, routine, why Play Routine has nothing to show (scripts/find_playable_routines.py)']
    lines += ['\t'.join((*node, why)) for node, why in sorted(reasons.items())]
    path.write_text('\n'.join(lines) + '\n', encoding='utf-8', newline='\n')


def low_priority():
    if os.name == 'nt':
        ctypes.windll.kernel32.SetPriorityClass(ctypes.windll.kernel32.GetCurrentProcess(), 0x4000)


def read(table):
    """{(image, routine): (way, actor)}"""
    lines = (line.split('\t') for line in table.read_text(encoding='utf-8').splitlines() if line[:1] != '#') if table.exists() else ()
    return {(image, name): (way, *actor, '')[:2] for image, name, way, *actor in lines}


def save(table, rows):
    lines = ['# image, routine, how Play Routine runs it, the actor (scripts/find_playable_routines.py)']
    lines += ['\t'.join((*key, *filter(None, row))) for key, row in sorted(rows.items())]
    table.write_text('\n'.join(lines) + '\n', encoding='utf-8', newline='\n')


def of_library(node):
    """Whether it is one of Sony's: the names of the game's own routines start with f_."""
    return node[0] == 'MAIN' and not game_names.shown(node[1], 'MAIN').startswith('f_')


def check_known(given, pool, names, known, rows, tell):
    """Tries the routines on the screens that the table had for them. Returns the others."""
    jobs = {}
    for node in names:
        way, actor = known.get(node, ('', ''))
        if way == routine_run.SCREEN_WAY and actor:
            jobs.setdefault((given.disc, *routine_run.written_area(actor)), []).append((node, way, actor))
    done = set()
    parts = [(*job, some[n : n + PART]) for job, some in jobs.items() for n in range(0, len(some), PART)]
    for out in pool.imap_unordered(check_written, parts):
        shown = {(image, name): (way, screen) for image, name, way, screen, _took in out if way}
        rows.update(shown)
        done.update(shown)
    save(given.table, rows)
    tell(f'known screens: {len(done)} of {sum(map(len, jobs.values()))} change something')
    return [node for node in names if node not in done]


def find_screens(given, areas, pool, names, rows, tell):
    """The screens for the routines that no actor shows. Each is shown on the one that runs the fewest others."""
    looks, done = [], set()
    levels = dict(pool.imap_unordered(places_in, [(given.disc, area) for area in areas.values() if area >= 0]))
    for image, area in areas.items():
        keys = [key for key, screen in screens.BY_KEY.items() if screen.fits(area)]
        keys += [f'near@{place}' for place in levels.get(area, ())]
        nodes = [node for node in names if node[0] in ('MAIN', image)]
        looks += [(given.disc, area, keys[n : n + 6], nodes) for n in range(0, len(keys), 6)]
    places = {}
    for out in pool.imap_unordered(look_at_screens, looks):
        for area, key, ran, count in out:
            for node in ran:
                places.setdefault(node, []).append((count, area, key))
    tell(f'screens: {len(places)} of {len(names)} routines run')
    for turn in range(TURNS):
        groups = {}
        for node, where in places.items():
            if node not in done and turn < len(where):
                groups.setdefault(sorted(where)[turn][1:], []).append(node)
        jobs = [(given.disc, *place, nodes[n : n + PART]) for place, nodes in groups.items() for n in range(0, len(nodes), PART)]
        for out in pool.imap_unordered(check_screens, jobs):
            shown = {(image, name): (way, screen) for image, name, way, screen, _took in out if way}
            rows.update(shown)
            done.update(shown)
        save(given.table, rows)
        tell(f'screens, turn {turn + 1}: {len(done)} of {len(places)} change something')


def find_leads(given, areas, pool, names, rows, tell):
    """The routines that are shown once the conditions on the way to them are taken as met."""
    jobs = []
    for image in sorted({node[0] for node in names}):
        nodes, area = [node for node in names if node[0] == image], areas.get(image, tomba_moves.AREA)
        if area >= 0:
            jobs += [(given.disc, area, nodes[n : n + 4], rows) for n in range(0, len(nodes), 4)]
    done = 0
    for out in pool.imap_unordered(lead, jobs):
        shown = {(image, name): (way, actor) for image, name, way, actor, _took in out if way}
        rows.update(shown)
        done += len(shown)
        save(given.table, rows)
    tell(f'led on: {done} of {len(names)} change something')


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('disc', type=Path)
    parser.add_argument('images', nargs='*')
    parser.add_argument('--jobs', type=int, default=6)
    parser.add_argument('--table', type=Path, default=TABLE)
    parser.add_argument('--all', action='store_true', help='also those that already have an actor')
    parser.add_argument('--steps', nargs='+', default=STEPS, choices=STEPS, help='only these steps')
    parser.add_argument('--report', type=Path)
    given = parser.parse_args()
    areas = {game_build.area_image(area): area for area in range(game_build.INTRO, AREAS)}
    images = given.images or [*areas, 'MAIN']
    rows = read(given.table)
    known = dict(rows)
    wanted = {(image, name) for image in images for name, at in code_index.routines(image) if at}
    if not given.all:
        done = lambda way='', actor='': way == routine_run.MOVE_WAY or way in (*OWN_CODE, routine_run.SCREEN_WAY) and actor
        wanted = {node for node in wanted if not done(*rows.get(node, ()))}
    # MAIN.EXE runs in every level.
    levels = list(areas.values()) if 'MAIN' in images else [areas[image] for image in images]
    looks = [] if ACTORS not in given.steps else [(given.disc, area, purified, [n for n in wanted if n[0] in ('MAIN', game_build.area_image(area))])
             for area in levels for purified in (False, True)
             if not purified or area + 4 + PURIFIED_OFFSET in PURIFIED_CHUNKS]
    began, seen, reached = monotonic(), {}, set()

    def tell(text):
        print(f'{monotonic() - began:.0f} s: {text}', flush=True)

    with Pool(given.jobs, low_priority, maxtasksperchild=1) as pool:
        for area, purified, found, took in pool.imap_unordered(look, looks):
            for node, actors in found.items():
                seen.setdefault(node, []).append(((area, purified), actors))
            tell(f"looked at {game_build.area_image(area)}{' purified' if purified else ''} in {took:.0f} s, {len(seen)} routines run")
    # The level where the routine has the best actor, then the others.
    rank = lambda place: (place[1][0].way != routine_run.IDLE_WAY, place[1][0].others, place[0])
    places = {node: sorted(where, key=rank)[:3] for node, where in seen.items()}
    with Pool(given.jobs, low_priority, maxtasksperchild=6) as pool:
        for turn in range(3):
            groups = {}
            for node, where in sorted(places.items()):
                if node not in reached and turn < len(where):
                    groups.setdefault(where[turn][0], []).append((node, where[turn][1]))
            jobs = [(given.disc, *place, nodes[n : n + PART]) for place, nodes in groups.items() for n in range(0, len(nodes), PART)]
            for done, out in enumerate(pool.imap_unordered(check, jobs), 1):
                for image, name, way, actor, _took in out:
                    if way:
                        rows[image, name] = way, actor
                        reached.add((image, name))
                save(given.table, rows)
                tell(f'turn {turn + 1}, {done}/{len(jobs)}: {len(reached)} of {len(places)} change something')
        missing = lambda: sorted(node for node in wanted if not any(rows.get(node, ())))
        if SCREENS in given.steps:
            groups = {}
            for node, (way, actor) in rows.items():
                if actor and way in OWN_CODE and node[0] in images:
                    groups.setdefault(routine_run.written_area(actor), []).append((node, way, actor))
            jobs = [(given.disc, *place, some[n : n + PART]) for place, some in groups.items() for n in range(0, len(some), PART)]
            still = sorted(node for out in pool.imap_unordered(stand_still, jobs) for node in out)
            tell(f'nothing moves in the previews of {len(still)} routines')
            names = check_known(given, pool, sorted({*missing(), *still}), known, rows, tell)
            find_screens(given, areas, pool, names, rows, tell)
        if STEERED in given.steps:
            find_leads(given, areas, pool, [node for node in missing() if not of_library(node)], rows, tell)
        left = [node for node in missing() if not of_library(node)]
        reasons = {node: UNSEEN for node in left if node in places}  # it runs, and nothing depends on it
        if DIRECT in given.steps:
            byimage = {image: [node for node in left if node[0] == image] for image in images}
            jobs = [(given.disc, areas.get(image, tomba_moves.AREA), False, nodes[n : n + PART])
                    for image, nodes in byimage.items() for n in range(0, len(nodes), PART)]
            for done, out in enumerate(pool.imap_unordered(ask, jobs), 1):
                for image, name, way, actor, _took in out:
                    if way in (NOTHING, UNUSED):
                        rows.pop((image, name), None)
                        reasons.setdefault((image, name), way)
                    else:
                        rows[image, name] = way, actor
                        reasons.pop((image, name), None)
                save(given.table, rows)
                tell(f'called directly, {done}/{len(jobs)}')
    if DIRECT in given.steps:
        path = given.table.with_name(NONE)
        kept = {node: way for node, (way, _actor) in read(path).items() if node not in rows and node not in wanted}
        save_reasons(path, {**kept, **reasons})
    if given.report:
        lines = [f'{image}\t{name}\t{game_names.shown(name, image)}\t{why}' for (image, name), why in sorted(reasons.items())]
        given.report.write_text('\n'.join(lines) + '\n', encoding='utf-8', newline='\n')
    tell(f'{len(rows)} routines in the table; {dict(Counter(reasons.values()))}')


if __name__ == '__main__':
    main()
