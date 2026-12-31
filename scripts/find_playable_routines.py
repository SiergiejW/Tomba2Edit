"""Tries Play Routine on every routine of the levels and MAIN.EXE, and writes the ones that show
something to data/labels/playable_routines.tsv, for the Preview column of the code list.

    python scripts/find_playable_routines.py DISC_FOLDER [IMAGE ...] [--jobs 6]

DISC_FOLDER holds the files of the US disc. All the images take about an hour; with IMAGE (A04, MAIN)
only the rows of those images are replaced."""

import argparse
import ctypes
from multiprocessing import Pool
import os
from pathlib import Path
import sys
from time import monotonic

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from game.builds import game_build
from game.characters import portrait, routine_run, tomba_moves
from game.native_code import code_index
from gui.main_window.routine_player import RoutineReader
from psx.cpu import PASS

TABLE = ROOT / 'data' / 'labels' / 'playable_routines.tsv'
AREAS = 22
PART = 40  # routines in one job
TRIED = 6  # actors tried for one routine


def files_of(disc, area):
    dat = next(disc.rglob('TOMBA2.DAT'))
    exe = next(path for path in disc.iterdir() if path.name in ('MAIN.EXE', 'SCUS_944.54'))
    return exe, disc / 'BIN' / f'{game_build.area_image(area)}.BIN', dat, dat.with_name('TOMBA2.IDX')


def moved(disc, area, image):
    """The routines of an image that run in one of Tomba's moves, but not while he stands."""
    files = files_of(disc, area)
    stage = portrait.Stage(*files, area)
    actor, world = tomba_moves.stand(stage, files[0].read_bytes()), stage.world
    if actor is None:
        return set()
    ran, before = set(), world.snapshot()
    places = {at: name for name, _ in code_index.routines(image) if (at := routine_run.address_of((image, name)))}

    def watch(name, first):
        def run(cpu):
            ran.add(name)
            return PASS if first is None else first(cpu)

        return run

    with tomba_moves.attacks(world):
        for at, name in places.items():
            world.cpu.hooks[at] = watch(name, world.cpu.hooks.get(at))
        for move in tomba_moves.MOVES:
            world.restore(before)
            for _tick in tomba_moves.run(world, move, routine_run.BUDGET):
                pass
    return ran


def work(job):
    """[(image, routine, way or '')] and how long it took."""
    disc, area, image, names = job
    began, out = monotonic(), []
    files = {area: files_of(disc, area)}
    game_build.use(str(files[area][0]))
    if names is None:
        return image, [(name, routine_run.MOVE_WAY) for name in sorted(moved(disc, area, image))], monotonic() - began
    routine_run.moves = lambda *_: []  # found by the job above
    reader = RoutineReader()
    reader._changed(files)
    for name in names:
        way = ''
        try:
            for stage, role, plan in reader._roles(files, (image, name), area)[:TRIED]:
                try:
                    way = routine_run.play(stage, role, plan)[4].way
                    break
                except portrait.NoModel:
                    pass
        except Exception as error:
            print(f'{image} {name}: {type(error).__name__}: {error}', flush=True)
        out.append((name, way))
    return image, out, monotonic() - began


def low_priority():
    if os.name == 'nt':
        ctypes.windll.kernel32.SetPriorityClass(ctypes.windll.kernel32.GetCurrentProcess(), 0x4000)


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('disc', type=Path)
    parser.add_argument('images', nargs='*')
    parser.add_argument('--jobs', type=int, default=6)
    parser.add_argument('--limit', type=int, help='only this many routines of each image, spread out')
    given = parser.parse_args()
    areas = {game_build.area_image(area): area for area in range(AREAS)} | {'MAIN': tomba_moves.AREA}
    images = given.images or list(areas)
    jobs = []
    for image in images:
        names = [name for name, at in code_index.routines(image) if at]
        if given.limit:
            names = names[:: max(1, len(names) // given.limit)]
        jobs.append((given.disc, areas[image], image, None))
        jobs += [(given.disc, areas[image], image, names[n : n + PART]) for n in range(0, len(names), PART)]
    found, tried = {}, 0
    with Pool(given.jobs, low_priority, maxtasksperchild=4) as pool:
        for done, (image, rows, took) in enumerate(pool.imap_unordered(work, jobs), 1):
            tried += len(rows)
            for name, way in rows:
                if way and found.get((image, name)) != routine_run.MOVE_WAY:
                    found[image, name] = way
            print(f'{done}/{len(jobs)} {image} {len(rows)} routines, {took:.0f} s, {len(found)} play', flush=True)
    if given.limit:
        return
    kept = {}
    if TABLE.exists():
        rows = (line.split('\t') for line in TABLE.read_text(encoding='utf-8').splitlines() if line[:1] != '#')
        kept = {(image, name): way for image, name, way in rows if image not in images}
    lines = ['# image, routine, how Play Routine runs it (scripts/find_playable_routines.py)']
    lines += ['\t'.join((*key, way)) for key, way in sorted((kept | found).items())]
    TABLE.write_text('\n'.join(lines) + '\n', encoding='utf-8', newline='\n')


if __name__ == '__main__':
    main()
