"""Tomba's state for a Test run: items, finished events and his status.

The run starts a New Game and then runs this once from the skipped intro
controller in the temporary SOP.BIN: the game's own add/remove-item routines (so the
pause menu's slot lists stay right), event bytes set to 0xFF with the
counters and AP the game itself would give, and the status byte."""

import struct

from formats.sprites import pickup_art
from game.builds import game_build
from gui.i18n import tr as _tr, N_
from psx import mips

# US addresses; _rebind() keeps the open build's.
BASE_US = BASE = 0x800BF870  # src_CurrentArea, the save block
INVENTORY = 0x800BFAB4  # one quantity byte per item id
EVENTS = BASE + 0x44  # one state byte per event (0 none, 1 started, 255 done)
STATUS = BASE + 0x11  # src_Travelling byte 1: Tomba's status flags
EVENT_COUNT = 138
DONE = 0xFF
DEFAULT_LIFE = 4  # MaxHpSlots byte 1; New Game gives 4
MAX_LIFE = 16
WORMY_CHARLES = 106  # done = the HUD's 16-slot health wheel (else 8)
MAX_QUANTITY = 99
# New Game gives these (f_NewGameSetDefaultValues); the rest start at zero.
FRESH_ITEMS = {0: 1, 10: 1}
FRESH_EVENTS = {1: 1}  # Find Tabby! is started, not done
# What Tomba wears: the four bytes at 0x800BF88C (weapon id, pants index, back, clothes id).
# Item slots, from the item table's category-0 rows: 0 weapon (0-9), 1 pants (10-12), 2 suit (14-22).
EQUIPPED = BASE + 0x1C
SLOT_NAMES = (N_('Weapons'), N_('Pants'), N_('Suits'))
DEFAULT_EQUIPMENT = (0, 10, 0)  # Blackjack, Green Pants, no suit
# The area loader reads the model of src_StoredAppearanceAndPhysics (BASE + 0x2E),
# which the game only works out once Tomba is there: suit item -> costume slot.
SUIT_MODEL = {0: 0, 14: 2, 15: 1, 16: 3, 17: 10, 18: 4, 19: 5, 20: 6, 21: 7, 22: 8}

# GAME loads SOP before calling the intro controller. The first area overlay
# then replaces SOP, so no extra RAM has to stay reserved during gameplay.
BASE_SOP = 0x80108F9C
HELPER = 0x80109450
ADD_ITEM = 0x8004D338  # f_AddInventoryQuantity (a0 id, a1 amount)
REMOVE_ITEM = 0x8004D650  # f_RemoveItemWithoutMessage
EVENT_AP = 0x80040A58  # f_GetEventAPReward (a0 event, a1 0 start / 1 done)
# Their first instructions, and the intro controller's.
CODE = {
    'ADD_ITEM': 'e9ff82240600422c0a0040100c80023c',
    'REMOVE_ITEM': 'e8ffbd270c80033c70f8632421188300',
    'EVENT_AP': '0a80033cc83363244010040021104400',
}
CONTROLLER = '801f023c3801428ce0ffbd271c00bfaf'
_BUILD = game_build.Addresses(
    globals(),
    main=('BASE', 'INVENTORY', 'ADD_ITEM', 'REMOVE_ITEM', 'EVENT_AP', 'BASE_SOP'),
    overlay={'HELPER': 'SOP'},
)


def _rebind(build):
    global DATA, INVENTORY, EVENTS, STATUS, EQUIPPED
    DATA = HELPER + 0x200
    EVENTS, STATUS, EQUIPPED = BASE + 0x44, BASE + 0x11, BASE + 0x1C
    INVENTORY = INVENTORY or BASE + 0x244


game_build.on_change(_rebind)


def supported():
    """Whether the open build has the item and event routines this calls (the demos do not)."""
    return not game_build.current().demo and all((BASE, INVENTORY, ADD_ITEM, REMOVE_ITEM, EVENT_AP, HELPER))


# Status flag bits of src_Travelling byte 1 (f_ApplyTombaStatusCommand).
INVISIBLE = 0x100  # not a flag: the game puts the Clear Fruit on him as a suit
CLEAR_FRUIT, CLEAR_MODEL = 108, 9
STATUSES = (
    (0, N_('Normal')),
    (0x01, N_('Laughing')),
    (0x02, N_('Crying')),
    (0x08, N_('Oily Smear')),
    (0x10, N_('Taboo state')),
    (0x04, N_('Mini')),
    (INVISIBLE, N_('Invisible')),
)


def catalogue(exe_path, unused=True):
    """[(item id, name, stackable)] from MAIN.EXE's item table. Stackable:
    a consumable or story item with the table's quantity flag clear.
    `unused`: with the items the game never gives."""
    names = pickup_art.item_choices(exe_path)
    left_out = () if unused else pickup_art.unused_items(exe_path)
    data, base = pickup_art._image(exe_path)
    out = []
    for item in range(pickup_art.ITEM_COUNT):
        name = names.get(item, '')
        if not name or item in left_out:
            continue
        at = pickup_art._at(
            data, base, pickup_art.ITEM_TABLE + item * pickup_art.ITEM.size, pickup_art.ITEM.size
        )
        category, _slot, _icon, single = pickup_art.ITEM.unpack_from(data, at)[:4]
        out.append((item, name, category in (1, 2) and not single))
    return out


def event_titles(exe):
    """{event id: title} read the way the event editor does."""
    from game.events import event_script

    return event_script.event_titles(exe)


def equipment_slots(exe_path):
    """{item id: slot} for every wearable item: 0 weapon, 1 pants, 2 suit. The unused item 13 is
    down as pants, but there are colours for three pairs only."""
    data, base = pickup_art._image(exe_path)
    unused = pickup_art.unused_items(exe_path)
    out = {}
    for item in range(pickup_art.ITEM_COUNT):
        at = pickup_art._at(
            data, base, pickup_art.ITEM_TABLE + item * pickup_art.ITEM.size, pickup_art.ITEM.size
        )
        category, slot = pickup_art.ITEM.unpack_from(data, at)[:2]
        if category == 0 and slot in (0, 1, 2) and item not in unused:
            out[item] = slot
    return out


class State:
    """What the user chose: item quantities, finished events, status, what is worn."""

    def __init__(self, items=None, events=None, status=0, life=DEFAULT_LIFE, equipment=None):
        self.equipment = tuple(equipment or DEFAULT_EQUIPMENT)  # (weapon, pants, suit) item ids
        self.life = life
        self.items = dict(FRESH_ITEMS if items is None else items)
        self.events = set(events or ())
        self.status = status

    def fresh(self, items=True, events=True):
        if items:
            self.items = dict(FRESH_ITEMS)
        if events:
            self.events = set()

    def complete(self, catalogue_rows, items=True, events=True):
        if items:
            self.items = {item: 1 for item, _name, _stack in catalogue_rows}
        if events:
            self.events = set(range(1, EVENT_COUNT + 1))

    def changes(self):
        """(item pairs differing from New Game, events to finish, status)."""
        pairs = tuple(sorted((i, q) for i, q in self.items.items() if q != FRESH_ITEMS.get(i, 0)))
        pairs += tuple((i, 0) for i in sorted(FRESH_ITEMS) if i not in self.items)
        events = self.events | {WORMY_CHARLES} if self.life > 8 else self.events
        return pairs, tuple(sorted(events)), self.status

    def is_fresh(self):
        return (
            self.changes() == ((), (), 0)
            and self.life == DEFAULT_LIFE
            and self.equipment == DEFAULT_EQUIPMENT
        )


def _asm(rows, at):
    """Rows with `name:` labels; branch and jump operands may name them."""
    labels, code = {}, []
    for row in rows:
        if row.endswith(':'):
            labels[row[:-1]] = at + len(code) * 4
        else:
            code.append(row)
    out = []
    for i, row in enumerate(code):
        for name in sorted(labels, key=len, reverse=True):
            if row.split(' ')[-1].split(',')[-1] == name:
                row = row[: -len(name)] + f'0x{labels[name]:X}'
                break
        out.append(struct.pack('<I', mips.assemble(row, at + i * 4)))
    return b''.join(out)


def _routine():
    hi, lo = DATA >> 16, DATA & 0xFFFF
    base_hi, base_lo = game_build.halves(BASE)
    items_hi, items_lo = game_build.halves(INVENTORY)
    rows = [
        'addiu sp,sp,-40',
        'sw ra,36(sp)',
        'sw s0,32(sp)',
        'sw s1,28(sp)',
        'sw s2,24(sp)',
        'sw s3,20(sp)',
        'sw s4,16(sp)',
        'sw v1,12(sp)',
        f'lui s0,{base_hi}',
        f'addiu s0,s0,{base_lo}',
        f'lui s1,0x{hi:X}',
        f'ori s1,s1,0x{lo:X}',
        'lbu t0,0(s1)',
        'nop',
        'sb t0,17(s0)',
        'lbu t0,1(s1)',
        'nop',
        'sb t0,13(s0)',
        'lbu t0,2(s1)',
        'nop',
        'sb t0,12(s0)',
        'addiu s2,zero,1',
        'ev_loop:',
        'srl t0,s2,3',
        'addu t0,t0,s1',
        'lbu t0,4(t0)',
        'nop',
        'andi t1,s2,7',
        'srlv t0,t1,t0',
        'andi t0,t0,1',
        'beq t0,zero,ev_next',
        'nop',
        'addu t1,s0,s2',
        'lbu t2,68(t1)',
        'nop',
        'addiu t3,zero,255',
        'beq t2,t3,ev_next',
        'nop',
        'bne t2,zero,ev_started',
        'nop',
        'lhu t0,56(s0)',
        'nop',
        'addiu t0,t0,1',
        'sh t0,56(s0)',
        'addu a0,s2,zero',
        f'jal 0x{EVENT_AP:X}',
        'addu a1,zero,zero',
        'lw t0,4(s0)',
        'nop',
        'addu t0,t0,v0',
        'sw t0,4(s0)',
        'ev_started:',
        'lhu t0,58(s0)',
        'nop',
        'addiu t0,t0,1',
        'sh t0,58(s0)',
        'addu a0,s2,zero',
        f'jal 0x{EVENT_AP:X}',
        'addiu a1,zero,1',
        'lw t0,4(s0)',
        'nop',
        'addu t0,t0,v0',
        'sw t0,4(s0)',
        'addu t1,s0,s2',
        'addiu t3,zero,255',
        'sb t3,68(t1)',
        'ev_next:',
        'addiu s2,s2,1',
        f'slti t0,s2,{EVENT_COUNT + 1}',
        'bne t0,zero,ev_loop',
        'nop',
        'addiu s4,s1,36',
        'it_loop:',
        'lbu a0,0(s4)',
        'addiu t0,zero,255',
        'beq a0,t0,finish',
        'nop',
        'lbu s3,1(s4)',
        f'lui t1,{items_hi}',
        'addu t1,t1,a0',
        f'lbu t2,{items_lo}(t1)',
        'nop',
        'sltu t0,t2,s3',
        'bne t0,zero,it_add',
        'nop',
        'beq t2,s3,it_next',
        'nop',
        'subu a1,t2,s3',
        f'jal 0x{REMOVE_ITEM:X}',
        'nop',
        'j it_next',
        'nop',
        'it_add:',
        'subu a1,s3,t2',
        f'jal 0x{ADD_ITEM:X}',
        'nop',
        'it_next:',
        'addiu s4,s4,2',
        'j it_loop',
        'nop',
        'finish:',
        'lbu t0,32(s1)',
        'nop',
        'sb t0,28(s0)',
        'lbu t0,33(s1)',
        'nop',
        'sb t0,29(s0)',
        'lbu t0,34(s1)',
        'nop',
        'sb t0,30(s0)',
        'lbu t0,35(s1)',
        'nop',
        'sb t0,31(s0)',
        'lbu t0,3(s1)',
        'nop',
        'sh t0,46(s0)',
        'lw v1,12(sp)',
        'lw s4,16(sp)',
        'lw s3,20(sp)',
        'lw s2,24(sp)',
        'lw s1,28(sp)',
        'lw s0,32(sp)',
        'lw ra,36(sp)',
        'nop',
        'jr ra',
        'addiu sp,sp,40',
    ]
    code = _asm(rows, HELPER)
    if len(code) > DATA - HELPER:
        raise ValueError(_tr('Game state routine is too long.'))
    return code


def _data(pairs, events, status, life=DEFAULT_LIFE, equipment=DEFAULT_EQUIPMENT):
    mask = bytearray(28)
    for event in events:
        mask[event >> 3] |= 1 << (event & 7)
    weapon, pants, suit = equipment
    model = SUIT_MODEL[suit]
    if status == INVISIBLE:
        status, suit, model = 0, CLEAR_FRUIT, CLEAR_MODEL
    worn = bytes((weapon, pants - 10, 0, suit))
    table = b''.join(bytes((item, min(quantity, MAX_QUANTITY))) for item, quantity in pairs)
    return bytes((status, life, max(8, life), model)) + bytes(mask) + worn + table + b'\xff\xff'


def _valid_equipment(equipment):
    weapon, pants, suit = equipment
    return 0 <= weapon <= 9 and 10 <= pants <= 12 and (suit == 0 or 14 <= suit <= 22)


def patch(sop, state, main):
    """Replace the skipped intro controller only in the temporary test image."""
    pairs, events, status = state.changes()
    if state.is_fresh():
        return sop
    if not supported() or not all(
        game_build.same_code(
            main[2048:], 0x80010000, globals()[name], struct.unpack('<4I', bytes.fromhex(code))
        )
        for name, code in CODE.items()
    ):
        raise ValueError(_tr('Unrecognized inventory or event routine.'))
    if (
        any(not 0 <= item < pickup_art.ITEM_COUNT or not 0 <= q <= MAX_QUANTITY for item, q in pairs)
        or any(not 1 <= e <= EVENT_COUNT for e in events)
        or status not in dict(STATUSES)
        or not 1 <= state.life <= MAX_LIFE
        or not _valid_equipment(state.equipment)
    ):
        raise ValueError(_tr('Choose valid items and events.'))
    code = _routine()
    blob = _data(pairs, events, status, state.life, state.equipment)
    at = HELPER - BASE_SOP
    end = DATA - BASE_SOP + len(blob)
    if not sop or end > len(sop) or sop[at : at + 16] != bytes.fromhex(CONTROLLER):
        raise ValueError(_tr('Unrecognized intro controller.'))
    out = bytearray(sop)
    out[at : at + len(code)] = code
    out[DATA - BASE_SOP : end] = blob
    return bytes(out)
