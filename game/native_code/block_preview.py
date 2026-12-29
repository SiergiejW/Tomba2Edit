"""Runs the routine of a "Run native code" command in the emulator and records what it does each
tick.

The routine is called with the actor in a0 once a tick until it returns non-zero. The command's
operands are at +0x72 of the actor, the extended ones at +0x64. Known calls are watched, and the
event, progress and inventory bytes are compared after each tick.
"""

from game.events import event_preview, event_script as script
from game.simulation import actor_sim
from psx import cpu as psx_cpu
from gui.i18n import tr as _tr

MAX_TICKS = 900
IDLE_TICKS = 240  # this long with nothing changing: it waits for something not run here
STEP_FIELDS = (0x06, 0x78, 0x79)
WATCHED = ('EVENT_STATES', 'AREA_PROGRESS', 'INVENTORY')  # 0x100 bytes each
# Routines that wait on the interface, which the preview has none of.
ANSWERS = {'f_IsEventPresentationComplete': 1}
ANIMATE = {'f_SetActorAnimation': 1, 'f_SetActorAnimationIfChanged': 1, 'f_StartActorSkeletalAnimation': 2}


def _addresses(names):
    script._symbol(0)
    wanted = set(names)
    return {name: address for address, name in script._symbols.items() if name in wanted}


def _short(value):
    value &= 0xFFFF
    return value - 0x10000 if value & 0x8000 else value


def _state(mem, actor):
    return (
        tuple(_short(mem.read(actor + off, 2)) for off in (0x2E, 0x32, 0x36)),
        mem.read(actor + 0x56, 2) & 0xFFF,
    )


def run(world, actor, command, ticks=MAX_TICKS):
    """{'path': [(position, yaw)], 'log': [(tick, kind, text)], 'animations': [(tick, id)], 'ticks',
    'ended'}. The world is restored afterwards.
    """
    saved = world.snapshot()
    cpu, mem = world.cpu, world.mem
    watched = [(getattr(script, name), 0x100) for name in WATCHED]
    held = {}
    log, animations, tick, last = [], [], [0], {}
    try:
        address = script.code_pointer(command)
        operands = command.operands
        for n, value in enumerate(operands[:3]):
            mem.write(actor.address + 0x72 + 2 * n, 2, value & 0xFFFF)
        for n, value in enumerate(operands[3:6]):
            mem.write(actor.address + 0x64 + 2 * n, 2, value & 0xFFFF)
        for off in STEP_FIELDS:
            mem.write(actor.address + off, 1, 0)
        position, _yaw = _state(mem, actor.address)
        for n, value in enumerate(position):  # Tomba beside it
            mem.write(
                actor_sim.PLAYER + 0x2C + 4 * n, 4, ((value - (150 if n == 2 else 0)) << 16) & 0xFFFFFFFF
            )

        def watch(name, address_):
            before = held[address_] = cpu.hooks.get(address_)

            def hook(emulator):
                args = [emulator.r[4 + n] for n in range(4)]
                if name in ANIMATE and args[0] == actor.address:
                    animations.append((tick[0], args[ANIMATE[name]] & 0xFF))
                # It is not known whether a register was set as a constant, so only small values are
                # shown as numbers.
                consts = [a if a < 0x10000 or a >= 0xFFFF0000 else None for a in args]
                said = event_preview._plain_call(name, consts)
                if said and said != name and tick[0] >= 0:
                    entry = (tick[0], 'call', said[:1].upper() + said[1:])
                    # A call made again every tick is one line.
                    if tick[0] - last.get(entry[2], -2) > 1:
                        log.append(entry)
                    last[entry[2]] = tick[0]
                if name in ANSWERS:
                    return ANSWERS[name]
                return before(emulator) if before is not None else psx_cpu.PASS

            cpu.hooks[address_] = hook

        for name, at in _addresses(
            set(event_preview.PLAIN)
            | set(ANSWERS)
            | {'f_SpawnAreaLinkedItemPickupActor', 'f_SpawnLinkedItemPickupActor'}
        ).items():
            watch(name, at)

        def bytes_now():
            return [bytes(mem.read(base + n, 1) for n in range(size)) for base, size in watched]

        path = [_state(mem, actor.address)]
        before_bytes = bytes_now()
        idle, ended = 0, _tr('still running after {0:.0f} s').format(ticks / 30)
        for tick[0] in range(ticks):
            seen = len(log)
            try:
                result = cpu.call(address, (actor.address,), budget=400000, sp=actor_sim.STACK)
                if actor.parts:
                    cpu.call(actor_sim.ADVANCE_SKELETAL, (actor.address,), budget=200000, sp=actor_sim.STACK)
            except psx_cpu.EmuError as exc:
                ended = _tr("stopped: it needs data that is not available in the preview ({0})").format(exc)
                break
            path.append(_state(mem, actor.address))
            now = bytes_now()
            for (base, size), old, new in zip(watched, before_bytes, now):
                for n in range(size):
                    if old[n] == new[n]:
                        continue
                    name = script._global(base + n)
                    shown = script.event_value(new[n]) if base == script.EVENT_STATES else new[n]
                    log.append(
                        (tick[0], 'set', _tr('{0} is now {1}').format(name[:1].upper() + name[1:], shown))
                    )
            before_bytes = now
            if result:
                ended = 'finished' if result == 1 else _tr('finished, and the script branches')
                break
            idle = 0 if len(log) != seen or path[-1] != path[-2] else idle + 1
            if idle >= IDLE_TICKS:
                ended = _tr(
                    'waiting for something the preview does not run (Tomba, a message, another actor)'
                )
                break
        return dict(path=path, log=log, animations=animations, ticks=len(path) - 1, ended=ended)
    finally:
        for at, hook in held.items():
            if hook is None:
                cpu.hooks.pop(at, None)
            else:
                cpu.hooks[at] = hook
        world.restore(saved)


def simulate(scene, instance, command, animations=None, conversation=False):
    """run() on the entity (or Zippo, whom conversation pages run on)."""
    if conversation:
        with event_preview._ZIPPO_LOCK:
            world, actor = event_preview._zippo_actor(scene)
            return run(world, actor, command)
    world, actor, _table = event_preview._entity_actor(scene, instance, animations, need_table=False)
    return run(world, actor, command)
