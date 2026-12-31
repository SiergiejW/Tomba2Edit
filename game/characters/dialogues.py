"""Character index over Event Blocks and the actual TXTD banks of the open game."""
from collections import defaultdict
from dataclasses import dataclass, replace
import re
import struct

from formats.text import txtd
from game.builds import game_build
from game.characters.stats import BOSSES
from game.events import event_script as script
from gui.i18n import N_


# The miners walking around the town all say the same lines. A02 8011D788 creates them, and the text
# group (18-24) depends on the progress of the story.
PASSERS_BY = 'Miner · Passers-by'
# A picture of a ghost on a wall, which Tomba can enter while he is invisible. The voice inside is all
# there is of its speaker.
STICKER = 'Ghost Sticker'

# Entry points from scene actors, placement handlers and their talk routines.
# The same character often uses different handlers and models across areas.
ACTORS = {
    0: {
        'Kainen': (0x8011D578,), 'Fisherman': (0x80121978,), 'Ark': (0x8011CBD0,),
        'Win': (0x8011A928,), 'Zippo': (0x80117658, 0x80138FC8),
    },
    1: {
        'Charles': (0x8011A27C,), 'Kainen': (0x8011A61C,), 'Hidden villager': (0x8011ADA0,),
        'Miner · Mine entrance': (0x8011E324,), 'Trolley operator': (0x8011E6D0, 0x8011EA60),
        'Miner · Chains': (0x8011EB00,), 'Gran': (0x8011EEC4, 0x8011F0AC, 0x8011F4B8),
        'Mole': (0x8011F2A4, 0x801233A8),
    },
    2: {
        'Gran': (0x801213AC,), 'Charles': (0x8011C52C, 0x8011CBD4), 'Mole': (0x80122728,),
        'Chef': (0x80122030,), 'Potter': (0x80123BB8,), 'Miner · Kiln': (0x8011E2D8, 0x801203F0),
        'Trolley operator': (0x8011E6EC,), 'Miner · Pot': (0x8011E7C8,),
        'Miner · Ring': (0x8011F504,), PASSERS_BY: (0x8011D4E8,), 'Miner · Tools': (0x8011F8E0,),
        'Mother': (0x80121AA4,),
    },
    4: {
        'Koma': (0x8012FA5C, 0x80130B74), 'Ima': (0x8012FDEC, 0x801314D4),
        'Rioma': (0x8013001C, 0x80131AA4), 'Leaf Traveller': (0x8012A180,),
        'Santa': (0x801368A0,), 'Pham': (0x80136CB8,), 'Ranch hand': (0x80139614,),
        'Brown Dwarf': (0x80139D8C,), 'Green Dwarf': (0x8013A294,), 'Tiny Mouse': (0x80123EC8,),
        'Zippo': (0x8012296C,),
    },
    5: {
        'Charles': (0x80113D24,), 'Kainen': (0x801145F0,), 'Rare lifeform collector': (0x80114CC8,),
        'Oily Traveller': (0x80115B48,), 'Pham': (0x8011A260,), 'Ranch hand': (0x8011FF44,),
        'Sculptor': (0x801204E8,), 'Kujara washer': (0x80121FF4,),
        'Koma': (0x80118574,), 'Ima': (0x80118DBC,), 'Rioma': (0x80119490,),
    },
    6: {
        'Baron': (0x80123018,), 'Charles': (0x80127C28,), 'Laughing Traveller': (0x80128A70,),
        'Mizuno the Witch': (0x8012B14C,), 'Painter': (0x80137C9C,), 'Tiny Mouse': (0x80128500,),
        STICKER: (0x80122038,), 'Forest guide': (0x801381A8,),
        'Donglin villager · House': (0x80139088, 0x801392D8),
        'Donglin villager · Ghosts': (0x80139C84,), 'Firefly researcher': (0x8013A81C,),
    },
    7: {
        'Basket Woman': (0x80127690,), 'Pig Suit Kid': (0x801283C0,),
        'Pig Elder': (0x80128BAC, 0x80129900), 'Clown': (0x801258E4,),
        'Mother’s son': (0x8011E13C,), 'Invisible Traveller': (0x8011D9B4,),
        'Ice Candy seller': (0x8012A018,), 'Tiny Mouse': (0x8011D724,),
        'Fountain statue': (0x8011EB04,), 'Circus villager · Well': (0x80121AB4,),
        'Circus villager · Woman': (0x801220F8,), 'Circus villager · Bridge': (0x80120344,),
        'Circus villager · Training': (0x80120F38,), 'Circus villager · Entrance': (0x80123294,),
        'Yan': (0x80129C20,),
    },
    8: {
        'Water Temple · Spiked hair': (0x80139710,), 'Raft owner': (0x8013A398,),
        'Temple artisan': (0x8013C6B4,), 'Mermaid · Harp': (0x80132228,),
        'Water Temple · Dark room': (0x8013A9F8,), '100-Year-Old Man': (0x8013C8A8,),
        'Tiny Mouse': (0x8012BC44, 0x8012C524, 0x80120BC8), 'Mermaid': (0x80130070,),
        'Water Temple · Blue beard': (0x8013BCAC,), 'Sculptor': (0x80121C2C,),
    },
    15: {'Tabby': (0x80117FA4,)},
    19: {'Pig Elder': (0x8010BE40,)},
    20: {'Tiny Mouse · Harvest': (0x80114994,)},
    21: {'Tabby': (0x8010DFEC,), 'Kainen': (0x8010E8B8,), 'Win': (0x8010F34C,)},
}
for area, handler, other in zip(range(10, 16),
        (0x8010F238, 0x8010FC1C, 0x80110FE8, 0x8010FEBC, 0x8010F9B4, 0x801123F0),
        (0x801179C0, 0x80116520, 0x80116A38, 0x801162F4, 0x80116D48, 0x80119CC0)):
    ACTORS.setdefault(area, {})[BOSSES[area-10]] = (handler,)
    if area == 15:
        ACTORS[area][BOSSES[-1]] += (other,)
    else:
        ACTORS[area]['Kainen'] = (other,)

# Context for selector-based lines and scenes without a static loader.
# Master zero is the control bank. IDs 3 and 4 are shared by many speakers.
CONTEXT = {
    0: 'Fisherman|Zippo|Kainen|Ark|Win|Fisherman|Zippo|Ark|Fisherman',
    1: 'Miner · Mine entrance|Miner · Chains|Gran|Mole|Mole|Thirsty Traveller|Trolley operator|Trolley operator|Trolley operator|Hidden villager|Miner · Chains|Last Evil Pig',
    2: 'Ark|Gran|Mole|Miner · Tools|Gran|Chef|Trolley operator|Miner · Pot|Charles|Potter|Mother|Chef|Chef|Miner · Kiln|Miner · Kiln|Potter|Miner · Ring|' + '|'.join([PASSERS_BY] * 7),
    4: 'Ima|Koma|Pham|Leaf Traveller|Pham’s daughters|Zippo|Brown Dwarf|Tiny Mouse',
    5: 'Pham|Ranch hand|Charles|Kainen|Rare lifeform collector|Kujara washer|Mizuno the Witch|Pham’s daughters|Pham|Sculptor|Sculptor|Pham’s daughters|Oily Traveller|Kujara washer|Kujara washer|Kujara washer|Ranch hand',
    6: f'Mizuno the Witch|Firefly researcher|{STICKER}|Forest guide|Forest guide|Donglin villager · House|Painter|Donglin villager · Ghosts|Mizuno the Witch|Fruit seller|Donglin villager · Laughter|Laughing Traveller|Charles|Baron|Tiny Mouse',
    7: 'Brown Dwarf|Pig Elder|Circus villager · Bridge|Basket Woman|Clown|Circus villager · Well|Pig Elder|Fountain statue|Invisible Traveller|Mother’s son|Ice Candy seller|Ice Candy seller|Pig Suit Kid|Pig Elder|Circus villager · Training|Rare lifeform collector|Circus villager · Entrance|Ranch hand|Tiny Mouse',
    8: 'Sculptor|Mermaid · Harp|Water Temple · Spiked hair|Mermaid · Harp|Raft owner|Mermaid · Harp|Water Temple · Blue beard|Tiny Mouse|Ranch hand|Tiny Mouse|Mermaid|Starving Traveller|Traveller · Rucksack|Mermaid · Shy|Water Temple · Dark room|Pig Elder|Temple artisan|100-Year-Old Man',
    9: 'Last Evil Pig', 15: 'Pig Elder|Tabby|Last Evil Pig', 19: 'Pig Elder',
    20: 'Tiny Mouse · Harvest|Tiny Mouse · Harvest|Tiny Mouse · Harvest|Tiny Mouse · Village',
    21: 'Tabby|Kainen|Party guests|Win',
}
for area in range(10, 15):
    CONTEXT[area] = ('Pig Elder|' + BOSSES[4] if area == 14 else BOSSES[area-10] + '|Pig Elder') + '|Last Evil Pig'

UNKNOWN = N_('Unassigned')
DYNAMIC = N_('Runtime selector')
GESTURE = N_('Gesture')
ANIMATION = N_('Animation')
EVENT = N_('Event page')
TAG = N_('Speaker ID')
ESTIMATE = N_('Scene estimate')
TAGS = {0: 'Zippo', 1: 'Charles', 2: 'Kainen'}
SISTERS = ('Koma', 'Ima', 'Rioma')
SHARED = N_('Shared response')
SAME = N_('Same line elsewhere')


@dataclass(frozen=True)
class Acting:
    """What the speaker does while a line is up. An animation is None for the one it rests in."""

    area: int
    handler: int = None  # US routine whose table the numbers are from; None: the speaker's usual one
    table: int = None  # the animations the script was started with, if they are known
    clip: int = None
    before: int = None  # the animation it eases out of
    ease: int = 4
    rests: bool = True  # goes back to rest when the line closes
    once: bool = False  # goes back as soon as the animation has ended


@dataclass(frozen=True)
class Line:
    actor: str
    chunk: int
    address: int
    master: int
    entry: int
    text: str
    evidence: str
    command: int = 0
    acting: Acting = None


def merged(lines):
    """[[line, its copies...]]: every text once, in the order of `lines`. The copies are the same text in
    other areas or text groups. The first of each list is the one whose speaker is the most certain."""
    order = GESTURE, ANIMATION, EVENT, TAG, SHARED, SAME, DYNAMIC, ESTIMATE
    found = {}
    for line in lines:
        found.setdefault(line.text, []).append(line)
    return [sorted(copies, key=lambda line: order.index(line.evidence)) for copies in found.values()]


def settled(lines):
    """The same lines. Where the speaker is only a guess, but a script names one speaker of the same text
    in another place, that speaker is used."""
    known = defaultdict(set)
    for line in lines:
        if line.evidence in (GESTURE, ANIMATION, EVENT, TAG):
            known[line.text].add(line.actor)
    return [
        replace(line, actor=next(iter(known[line.text])), evidence=SAME)
        if line.evidence in (DYNAMIC, ESTIMATE) and line.actor != PASSERS_BY and len(known.get(line.text, ())) == 1
        else line
        for line in lines
    ]


def presentations(nodes, actor):
    """Use Event Blocks' animation runs. Do not carry gestures across branches."""
    runs = script.presentation_runs(nodes)
    speaking = None
    for i, c in enumerate(nodes):
        mode = runs.get(i)
        if mode == 'first':
            speaking = 'Zippo' if c.opcode == 30 and c.operands[0] & 1 else actor
        elif mode is None:
            speaking = None
        if c.opcode not in (0, 1):
            continue
        flags, entry = c.operands[:2]
        if flags & 0x8000 or c.opcode == 1:
            who, source = ('Zippo' if flags & 0x8000 else actor), GESTURE
        elif speaking:
            who, source = speaking, ANIMATION
        else:
            who, source = actor, EVENT
        yield (flags & 0xfff, entry), (who, source, c.address)


def _after(c, state):
    """(animation of the script's actor, of Zippo) after a command, None for the rest pose."""
    o, who, clip = c.operands, 0, None
    if c.opcode == 30:
        who, clip = o[0] & 1, o[1]
    elif c.opcode in (57, 58) and not (c.opcode == 58 and o[0] & 0x7FFF == 2):
        who, clip = bool(o[0] & 0x8000), o[1]
    elif c.opcode == 1:
        who, clip = bool(o[0] & 0x8000), o[2] if o[0] & 0x4000 else -1
    else:
        return state
    return tuple((clip if clip >= 0 else None) if n == who else old for n, old in enumerate(state))


def gestures(nodes):
    """{address of a text command: (Acting of the script's actor, of Zippo)}, without their area. An
    animation goes on over the commands that follow it. Where the ways to a line differ in it, the actor
    is taken to rest."""
    at = {c.address: c for c in nodes}
    states = {nodes[0].address: {(None, None)}} if nodes else {}
    pending = list(states)
    while pending:
        here = pending.pop()
        after = {_after(at[here], state) for state in states[here]}
        for target, _place in at[here].edges:
            if target in at and not after <= states.setdefault(target, set()):
                states[target] |= after
                pending.append(target)
    out = {}
    for c in nodes:
        if c.opcode not in (0, 1):
            continue
        both = []
        for who in (0, 1):
            clips = {state[who] for state in states.get(c.address, ())}
            clip = clips.pop() if len(clips) == 1 else None
            flags = c.operands[0]
            if c.opcode == 1 and bool(flags & 0x8000) == bool(who):
                gesture = c.operands[2] if c.operands[2] >= 0 else None
                both.append(Acting(0, clip=gesture, before=clip, rests=not flags & 0x4000, once=bool(flags & 0x2000)))
            else:
                both.append(Acting(0, clip=clip))
        out[c.address] = tuple(both)
    return out


def evidence(exe, overlay, area, build, acting=None):
    """{(text group, entry): {(speaker, reason, address of the command)}}. `acting` receives
    {(speaker, address of the command): Acting}."""
    acting = {} if acting is None else acting
    result = defaultdict(set)
    read = script.reader(exe, overlay)
    seen = set()

    def keep(actor, nodes, handler, table):
        for address, (own, zippo) in gestures(nodes).items():
            acting.setdefault((actor, address), replace(own, area=area, handler=handler, table=table))
            acting.setdefault(('Zippo', address), replace(zippo, area=area))

    def add(actor, bindings, handler=None):
        for binding in bindings:
            if (actor, binding.script) in seen:
                continue
            seen.add((actor, binding.script))
            try:
                nodes = script.read_graph(read, binding.script)
            except ValueError:
                continue
            keep(actor, nodes, handler, binding.animations)
            for key, row in presentations(nodes, actor):
                result[key].add(row)

    for actor, handlers in ACTORS.get(area, {}).items():
        for us in handlers:
            address = build.overlay(game_build.area_image(area), us)
            if address and script.BASE <= address < script.BASE + len(overlay):
                add(actor, script.discover(exe, overlay, address), us)
    if area == 6:
        # A single scene handler dispatches six villagers by actor +03.
        address = build.overlay('A06', 0x8013AA14)
        if address:
            for slot, name in enumerate(('Forest guide', 'Donglin villager · House', 'Fruit seller',
                                         'Donglin villager · Laughter', 'Donglin villager · Ghosts',
                                         'Firefly researcher')):
                add(name, script.pages_for_variant(exe, overlay, address, slot) or (), 0x8013AA14)
    if area == 5:
        # f_UpdateThreeSistersCutsceneActorA/B/C load separate, adjacent
        # scripts. Their common setup function is not a speaking actor.
        for actor, us in zip(SISTERS, (0x8013D174, 0x8013D254, 0x8013D2D4)):
            address = build.overlay('A05', us)
            if address:
                try:
                    nodes = script.read_graph(read, address)
                except ValueError:
                    continue
                keep(actor, nodes, None, None)
                for key, row in presentations(nodes, actor):
                    if key[0] == 12:
                        result[key].add(row)
    if area == 2:
        for master in range(18, 25):
            result[master, -1].add((PASSERS_BY, GESTURE, 0))
    if area == 0:
        add('Zippo', script.conversations(exe, overlay, area, [], range(128)))
    return result


def estimate(area, master, index):
    names = CONTEXT.get(area, '').split('|')
    if not 1 <= master <= len(names):
        return UNKNOWN
    if (area, master) == (0, 1) and index >= 10:
        return 'Kainen' if index < 16 else 'Fisherman'
    if (area, master) == (0, 4):
        return 'Fisherman' if index <= 5 else 'Ark'
    if (area, master) == (0, 5) and 27 <= index <= 35:
        return 'Kainen'
    if (area, master) == (0, 8) and index == 0:
        return 'Ark'
    if (area, master) == (1, 5) and index >= 21:
        return 'Gran'
    if (area, master) == (2, 11) and index in (5, 6, 11):
        return 'Mother’s son'
    if (area, master) == (4, 1) and 13 <= index <= 30:
        return 'Santa'
    if (area, master) == (4, 1) and index in (31, 32):
        return SISTERS[2]
    if (area, master) in ((4, 5), (5, 12)):
        # Hide-and-seek. A04 80130AFC / 8013145C / 80131A5C write
        # entries 11 / 10 / 9 to actor +7A before running the shared page.
        if index in (0, 4, 7, 11):
            return SISTERS[0]
        if index in (1, 10, 12):
            return SISTERS[1]
        if index in (2, 5, 9, 13):
            return SISTERS[2]
    if (area, master) == (5, 8):
        # f_SelectWhosTheLiarScenario1Response uses one column per
        # actor at 8013CF34. Scenario 0 and 2 can use any of the three.
        if 33 <= index <= 47:
            return SISTERS[(1, 0, 2)[(index - 33) % 3]]
        if 64 <= index <= 66:
            return SISTERS[index-64]
    if (area, master) == (21, 4) and index > 0:
        return 'Tabby'
    if (area, master) == (20, 4):
        # A0K 80113488, 801136F0, 80113A7C and 801147D0 set +7A
        # according to quest progress. Slot 3 uses a literal entry.
        for slot, entries in ((1, (0, 5, 11)), (2, (1, 6, 8, 12)), (3, (2,)),
                              (4, (3, 7, 9, 13)), (6, (4, 10, 14))):
            if index in entries:
                return f'Tiny Mouse · Village {slot}'
    return names[master-1]


def speaker(area, master, index, extra, events):
    rows = events.get((master, index), ())
    tag = extra >> 8
    known = TAGS.get(tag)
    if tag == 5 and 10 <= area <= 15:
        known = BOSSES[area-10]
    # The generic actor on a shared scene page can be a director for
    # several speakers. An explicit Zippo gesture is unambiguous.
    guess = estimate(area, master, index)
    for reason in (GESTURE, ANIMATION, EVENT):
        choices = {who: at for who, kind, at in sorted(rows) if kind == reason}
        if 'Zippo' in choices and reason == GESTURE:
            return 'Zippo', reason, choices['Zippo']
        if known in choices:
            return known, reason, choices[known]
        if known or (area, master) == (15, 2):
            continue
        if guess in choices:
            return guess, reason, choices[guess]
        if len(choices) == 1 and (area, master) not in ((2, 11), (20, 4)):
            actor, at = next(iter(choices.items()))
            return actor, reason, at
    if known:
        return known, TAG, 0
    if (area, master) == (5, 8) and (7 <= index <= 32 or 50 <= index <= 54):
        return guess, SHARED, 0
    return guess, DYNAMIC if (master, -1) in events else ESTIMATE, 0


def collect(exe, overlays, dat, idx, pending, progress=lambda *_: None):
    from gui.level.scene.files import area_files
    from gui.level.scene.constants import PURIFIED_CHUNKS, PURIFIED_OFFSET
    build = game_build.identify_bytes(exe)
    if not game_build.layout_name(exe) or build.demo or build != game_build.current():
        raise ValueError('Dialogue indexing needs a recognized full game.')
    lines, errors, caches, acting = [], [], {}, {}
    for chunk in range(4, 35):
        progress(chunk-4, 31)
        area = chunk-4-(PURIFIED_OFFSET if chunk in PURIFIED_CHUNKS else 0)
        if area not in CONTEXT:
            continue
        try:
            start, files = area_files(idx, chunk)
            offset = next((o for _, slot, o, _ in files if slot == 13), None)
            if offset is None:
                continue
            address = start + offset
            bank = pending.get(address) or txtd.preview(dat, address, verbose=False)
            if area not in ACTORS:
                caches[area] = {}
            if area not in caches:
                caches[area] = {}
                try:
                    caches[area] = evidence(exe, overlays[area], area, build, acting.setdefault(area, {}))
                except (KeyError, ValueError, IndexError, struct.error):
                    errors.append(f'AREA_{chunk:02X} · Event Blocks')
            for master, group in enumerate(bank['entries'][1:], 1):
                for index, value in enumerate(group['entries']):
                    text = ' '.join(re.sub(r'\{\$[^}]*\}', ' ', value['text']).split())
                    if not text or text == 'END!':
                        continue
                    actor, reason, at = speaker(area, master, index, value.get('extra', 0xffff), caches[area])
                    lines.append(Line(actor, chunk, address, master, index, text, reason, at,
                                      acting.get(area, {}).get((actor, at)) or Acting(area)))
        except (OSError, KeyError, ValueError, IndexError, struct.error):
            errors.append(f'AREA_{chunk:02X} · TXTD')
    progress(31, 31)
    return settled(lines), errors
