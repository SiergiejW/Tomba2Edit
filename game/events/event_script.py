"""Native actor scripts: lossless records, control-flow edges and relocation."""

from dataclasses import dataclass, field
import struct
from pathlib import Path
import resources
from psx.mips import Image
from game.builds import game_build
from game.objects import pickup_edit
from gui.i18n import tr as _tr, N_

BASE = 0x80108F9C
LOAD_SCRIPT = 0x80040D68
# Native entry points that start a script, and the register holding it:
# f_LoadActorScript (a1), f_InitializeActorScript (a2) and
# f_LoadCurrentScriptActorScript (a0).
LOADERS = {LOAD_SCRIPT: 5, 0x80040CDC: 6, 0x80070888: 4}
CALLBACKS = 0x800A3B78
# Command handlers that must be where the open build has them before anything is written.
KNOWN_CALLBACKS = {5: 0x80042090, 30: 0x8004179C, 40: 0x80043720, 47: 0x80043A40}
TICK_HZ = 30
# Edited scripts are stored at the end of the free RAM window. The custom reward table and enlarged
# pickup tables are stored from its start.


def _rebind(build):
    global EVENT_START, EVENT_END
    EVENT_START, EVENT_END = pickup_edit.EVENT_START, pickup_edit.WINDOW_END


game_build.on_change(_rebind)
# Header bits: 0x2000 extended operands, 0x4000 branch pointer, 0x8000 end.
EXTENDED, BRANCH, END = 0x2000, 0x4000, 0x8000
LABELS = {
    0: N_('Show text'),
    1: N_('Show text + gesture'),
    2: N_('Skip presentation'),
    3: N_('End presentation'),
    4: N_('Set progress and wait'),
    5: N_('Wait: timer'),
    6: N_('Wait: area progress'),
    7: N_('Wait: animation to finish'),
    8: N_('Wait: camera to arrive'),
    9: N_('Wait: conversation progress'),
    10: N_('Wait: Tomba under script control'),
    11: N_('Conversation music'),
    12: N_('Change progress'),
    13: N_('Request conversation'),
    14: N_('Run conversation'),
    15: N_('Script actor mode'),
    16: N_('Interaction offset'),
    17: N_('Set position'),
    18: N_('Start quest event'),
    19: N_('Complete quest event'),
    20: N_('Clear item use'),
    21: N_('Camera transform'),
    22: N_('Camera focus'),
    23: N_('Camera angles'),
    24: N_('Focus camera on Tomba'),
    25: N_('Camera control'),
    26: N_('Mirror orientation'),
    27: N_('Apply orientation'),
    28: N_('Change model part'),
    29: N_('Model resources'),
    30: N_('Play animation'),
    31: N_('Turn actor'),
    32: N_('Enable tint'),
    33: N_('Disable tint'),
    34: N_('Change area'),
    35: N_('Move along axis'),
    36: N_('Move to position'),
    37: N_('Orbit movement'),
    38: N_('Spawn pickup'),
    39: N_('Configure pickup'),
    40: N_('Show message'),
    41: N_('Spawn item at Tomba'),
    42: N_('Branch on dialogue selector'),
    43: N_('If area progress'),
    44: N_('If event state'),
    45: N_('Controller vibration'),
    46: N_('Play sound'),
    47: N_('Play voice'),
    48: N_('Shared control flag'),
    49: N_('Move Tomba to coordinate'),
    50: N_('Enter weaponless interior'),
    51: N_('Exit weaponless interior'),
    52: N_('Turn Tomba'),
    53: N_('Sync location from Tomba'),
    54: N_('Set Tomba location'),
    55: N_('Play Tomba animation'),
    56: N_('Turn Tomba toward actor'),
    57: N_('Actor + Tomba animation'),
    58: N_('Actor faces Tomba'),
    59: N_('Turn actor and Tomba toward a point'),
    60: N_('Tomba uses an item'),
    61: N_('Give Tomba an item'),
    62: N_('Run native code'),
}
CONDITION = N_('Condition (-1 always, 0 =, 1 <=, 2 >=, 3 any bit)')
FIELDS = {
    5: (N_('Ticks (completes after N + 1 ticks)'), N_('Unused'), N_('Unused')),
    0: (N_('Presentation resource / flags'), N_('Dialogue entry (-1 = runtime)'), N_('Behavior')),
    1: (N_('Presentation resource / flags'), N_('Dialogue entry (-1 = runtime)'), N_('Actor animation')),
    4: (N_('Progress byte'), N_('Value to write'), N_('Wait until value')),
    6: (N_('Test (0 =, 1 any bit, 2 bits clear)'), N_('Progress byte'), N_('Value / mask')),
    12: (N_('Mode (0 set, 1 OR, 2 AND)'), N_('Progress byte'), N_('Value')),
    17: ('X', N_('Height'), N_('Depth'), N_('Location byte'), N_('Unused'), N_('Unused'), N_('Unused')),
    22: (
        N_('Mode op (0 set, 1 assign, -1 restore)'),
        N_('Camera mode'),
        N_('Focus (0 point, 1 Tomba)'),
        'Focus X',
        N_('Focus height'),
        N_('Focus depth'),
        N_('Unused'),
    ),
    23: (N_('Camera control 1'), N_('Camera control 2'), N_('Camera control 3')),
    30: (N_('Actor / wait flags'), N_('Animation ID (-1 = back to rest)'), N_('Blend ticks (0 = cut)')),
    # f_RunScriptedActorYawCommand: mode 0 = to the angle; 1 = face Tomba, 2 = face away, 3 = face this
    # NPC (angle = offset added); 10 = face the point (X, depth) at 0x100 a tick. 0x8000 = Zippo.
    31: (
        N_('Mode (0 angle, 1 face Tomba, 2 face away, 3 face this NPC, 10 point; 0x8000 = Zippo)'),
        N_('Step per tick (mode 10: point X)'),
        N_('Angle (4096 = 360°; modes 1-3 offset; mode 10: point depth)'),
    ),
    # f_RunScriptedActorTurnCommand: the actor (0x8000 = Zippo) and Tomba both turn to face the point;
    # low bits = step per tick, 0 = face this NPC at 0x100.
    59: (N_('Step per tick (0 = face this NPC); 0x8000 = Zippo'), 'Point X', N_('Point depth')),
    35: (
        N_('Axis (0 X, 1 height, 2 depth)'),
        N_('Terrain probe offset'),
        N_('Target coordinate'),
        N_('Speed (1/256 unit per tick)'),
        N_('Motion sound'),
        N_('Sound frame'),
        N_('Unused'),
    ),
    36: (
        'Target X',
        N_('Target height'),
        N_('Target depth'),
        N_('Speed (high byte = units per tick)'),
        N_('Motion sound'),
        N_('Sound frame'),
        N_('Unused'),
    ),
    40: (N_('Message mode (odd = wait)'), N_('Text / item ID'), N_('Resource selector')),
    42: (N_('Selector value'), N_('Unused'), N_('Unused')),
    43: (CONDITION, N_('Progress byte'), N_('Expected value')),
    44: (CONDITION, N_('Event index'), N_('Expected value')),
    47: (N_('Playback mode'), 'Voice ID', N_('Countdown')),
    46: ('Sound ID', N_('Pitch offset'), N_('Volume offset')),
    11: (N_('Mode (0 = end, else start + letterbox mode)'), 'Cue (1-8)', N_('Unused')),
    18: (N_('Event (-1 = none, only wait)'), N_('Do not wait for the banner (0 = wait)'), N_('Unused')),
    19: (N_('Event'), N_('Do not wait for the banner (0 = wait)'), N_('Unused')),
    49: (N_('Mode (2 = camera-relative)'), N_('Axis (0 X, else depth)'), N_('Target coordinate')),
    62: (N_('Unused'), N_('Code address low'), N_('Code address high')),
    # Decomp: f_WaitForTombaScriptedActionCommand - waits for Tomba to be handed
    # to the cutscene (0x800BF80E), at most 500 ticks; bits pin his X / height.
    10: (N_('Hold (bit 0 = X, bit 1 = height)'), 'Held X', N_('Held height')),
    16: ('Offset X', N_('Offset height'), N_('Offset depth')),
    # f_RunConversationRequestCommand: the NPC's native conversation handler
    # shows the dialogue; flag 0x04 = explicit offset (actor = Tomba - offset).
    13: (
        N_('Conversation handler (0x8000 = do not wait)'),
        'Request ID',
        N_('Flags (0x04 = Tomba offset)'),
        N_('Tomba offset X'),
        N_('Tomba offset height'),
        N_('Tomba offset depth'),
        N_('Unused'),
    ),
    18: ('Event ID', N_('Do not wait for the notice (1)'), N_('Unused')),
    19: ('Event ID', N_('Do not wait for the notice (1)'), N_('Unused')),
    # f_SetTombaScriptedLocationAndPosition: +0x74 X, +0x76 height, +0x64 depth.
    # Callback 0x80043EDC: mode (low 4 bits) 0 = Tomba's yaw := operand 1; 1 = faces the actor;
    # 2 = faces away (yaw - 0x800). Operand 2 picks his action state (0 -> 30, else 35).
    # 0x8000 = then wait until he has finished turning.
    52: (
        N_('Mode (0 angle, 1 face the actor, 2 face away; 0x8000 = wait for the turn)'),
        N_('Angle (mode 0; 4096 = 360°)'),
        N_('Pose (0 or 1)'),
    ),
    # f_SpawnScriptConfiguredLinkedPickup (38): item id in the low 12 bits (0x1000 = from the weapon table).
    38: (N_('Item (low 12 bits; 0x1000 = a weapon)'), N_('Pickup behaviour'), N_('Pickup effect')),
    # f_ConfigureScriptSpawnedLinkedPickup (39): acts on the pickup the last Spawn pickup made.
    39: (
        N_('Phase for it (-1 = release it, starting its own sequence)'),
        N_('Behaviour (-1 form: delay in ticks)'),
        N_('Effect'),
    ),
    # f_RunScriptedItemUseSequence (60) / f_RunScriptedLinkedPickupSequence (61): the low 10 bits are the item
    # (0x1000 weapon table, 0x2000 = a linked reward id instead, 0x4000 hand-off form, 0x0800 keep it in the bag).
    60: (
        N_('Item (low 10 bits) + flags: 0x0800 keep it, 0x1000 weapon, 0x2000 reward, 0x4000 hand-off'),
        N_('Actor animation while it shows'),
        N_('Actor animation after (-1 = none)'),
    ),
    61: (
        N_('Item (low 10 bits) + flags: 0x0800 end early, 0x1000 weapon, 0x2000 reward'),
        N_('Actor animation while handing it over'),
        N_('Actor animation after'),
    ),
    54: (
        N_('Location byte'),
        'Tomba X',
        N_('Tomba height'),
        N_('Tomba depth'),
        N_('Unused'),
        N_('Unused'),
        N_('Unused'),
    ),
    # f_RunScriptedTombaAnimationCommand: mode 0 waits; 2 = held state 0x26.
    55: (
        N_('Mode (0 wait, 1 continue, 2 continue + hold)'),
        N_('Tomba animation ID'),
        N_('Blend ticks'),
        N_('Unused'),
        N_('Sound on animation frame'),
        'Sound ID',
        N_('Unused'),
    ),
    57: (N_('Actor (0x8000 = script actor)'), N_('Actor animation ID'), N_('Tomba animation ID')),
    # f_RunScriptedActorFaceTombaSequence: turn 0x100/tick, then both animations.
    58: (
        N_('Mode (0 wait, 1 continue, 2 turn only; 0x8000 = script actor)'),
        N_('Actor animation ID'),
        N_('Tomba animation ID'),
    ),
}
# Actions offered for insertion, and the defaults a new one starts with.
INSERTABLE = {
    0: (0, 0, 0),
    5: (30, 0, 0),
    1: (5, 0, 3),
    11: (1, 1, 0),
    30: (0, 0, 0),
    40: (1, 0, 0),
    46: (0, 0, 0),
    47: (0, 0, 0),
    17: (0, 0, 0, 0, 0, 0, 0),
    35: (0, 0, 0, 256, 0, 0, 0),
    36: (0, 0, 0, 0x0A00, 0, 0, 0),
    31: (0, 256, 0),
    23: (0, 0, 0),
    24: (0, 0, 0),
    22: (-1, 0, 2),
    6: (0, 0, 1),
    7: (0, 0, 0),
    8: (0, 0, 0),
    9: (0, 0, 0),
    10: (0, 0, 0),
    12: (0, 0, 0),
}
CONDITIONS = ('always', '==', '<=', '>=', '& any')
# Extra insert choices that share an opcode: (label, opcode, operands).
INSERT_VARIANTS = (
    (N_('End conversation music'), 11, (0, 0, 0)),
    (N_('Wait: message to close'), 40, (10, 0, 0)),
    (N_('Wait: quest display to finish'), 18, (-1, 0, 0)),
    # Who moves / turns: this actor, Zippo (script actor) or Tomba.
    (N_('Zippo: turn to an angle'), 31, (-32768, 256, 0)),
    (N_('This actor: face Tomba (turn only)'), 58, (2, 0, 0)),
    (N_('Zippo: face Tomba (turn only)'), 58, (-32766, 0, 0)),
    (N_('Tomba: move along X or depth'), 49, (0, 0, 0)),
    (N_('Tomba: set location'), 54, (0, 0, 0, 0, 0, 0, 0)),
    (N_('Tomba: turn to an angle'), 52, (0, 0, 0)),
    (N_('Tomba: face the actor'), 52, (1, 0, 0)),
    (N_('Tomba: face away from the actor'), 52, (2, 0, 0)),
)

# f_BeginScriptedInteractionAudio: cue byte -> sound ID (cue 0 = cue 1).
MUSIC_SOUNDS = (0x72, 0x73, 0x74, 0x75, 0x76, 0x76, 0x77, 0x78)


def music_sound(cue):
    """The sound ID a conversation-music cue plays, or None if outside the table."""
    index = ((cue & 0xFF) - 1) & 0xFF if cue & 0xFF else 0
    return MUSIC_SOUNDS[index] if index < len(MUSIC_SOUNDS) else None


def music_slot(sound):
    """SEQ slot f_PlaySoundEffect opens for a music sound ID."""
    if 0x70 <= sound <= 0x75:
        return sound - 0x70 + 2
    return {0x76: 10, 0x77: 11, 0x78: 12, 0x79: 13}.get(sound)


@dataclass
class Command:
    address: int
    raw: bytes
    edges: list = field(default_factory=list)
    dead_tail: bool = False

    @property
    def header(self):
        return struct.unpack_from('<H', self.raw)[0]

    @property
    def opcode(self):
        return self.header & 0x7FF

    @property
    def extended(self):
        return bool(self.header & EXTENDED)

    @property
    def operands(self):
        return list(struct.unpack_from('<' + 'h' * (7 if self.extended else 3), self.raw, 2))

    @property
    def label(self):
        return (
            _tr(LABELS[self.opcode])
            if self.opcode in LABELS
            else (
                _tr('Area action 0x{0:X}').format(self.opcode)
                if self.opcode >= 63
                else _tr('Native action 0x{0:X}').format(self.opcode)
            )
        )

    @property
    def fallthrough(self):
        return next((a for a, p in self.edges if p is None), None)

    @property
    def branch(self):
        return next((a for a, p in self.edges if p is not None), None)

    def set_operands(self, values):
        data = bytearray(self.raw)
        struct.pack_into('<' + 'h' * len(self.operands), data, 2, *values)
        self.raw = bytes(data)

    def set_header(self, value):
        data = bytearray(self.raw)
        struct.pack_into('<H', data, 0, value)
        self.raw = bytes(data)


def code_pointer(c):
    o = c.operands
    return (o[1] & 0xFFFF) | (o[2] & 0xFFFF) << 16


def move_speed(c):
    """Units per tick of an interpolated move: the signed high byte of
    extended operand 4, ten when zero."""
    value = (c.operands[3] >> 8) if c.extended else 0
    value = value - 256 if value > 127 else value
    return value or 10


# State banks the conditions read (base 0x800BF870 + 0x44 / + 0x144).
EVENT_STATES = 0x800BF8B4
AREA_PROGRESS = 0x800BF9B4
INVENTORY = 0x800BFAB4  # one quantity byte per item ID (f_AddInventoryQuantity)
EVENT_NAMES = 0x800A33E4  # US: event 2's 12-byte record (event n's is (n - 2) records on); word 0 = its title
EVENT_COUNT = 0x8A
_names = {'events': {}, 'items': {}}


def event_titles(exe):
    """Read the pause menu titles without changing the editor's item labels."""
    from formats.sprites.pickup_art import exe_text

    events = {}
    base = struct.unpack_from('<I', exe, 24)[0]
    for n in range(1, EVENT_COUNT + 1):
        at = (
            EVENT_NAMES + (n - 2) * 12 - base + 0x800
        )  # event 1 is "Find Tabby!", the record just before the first listed
        if not EVENT_NAMES or not 0x800 <= at <= len(exe) - 4:
            break
        pointer = struct.unpack_from('<I', exe, at)[0] - base + 0x800
        if 0x800 <= pointer < len(exe):
            end = exe.find(b'\0', pointer, pointer + 96)
            if end > pointer:
                events[n] = exe_text(exe[pointer:end]).replace('\n', ' ')
    return events


def load_names(exe, exe_path=None):
    events = event_titles(exe)
    items = {}
    if exe_path:
        try:
            from formats.sprites.pickup_art import item_names

            items = item_names(exe_path)
        except Exception:
            pass
    _names.update(events=events, items=items)


def event_label(n):
    name = _names['events'].get(n)
    return _tr('event {0} “{1}”').format(n, name) if name else _tr('event {0}').format(n)


def item_label(n):
    name = _names['items'].get(n)
    return _tr('item {0} “{1}”').format(n, name) if name else _tr('item {0}').format(n)


_OPS = {-1: 'always', 0: '==', 1: '<=', 2: '>=', 3: '& any'}
_NOT = {-1: 'never', 0: '!=', 1: '>', 2: '<', 3: N_('& none of')}


def event_value(value):
    value &= 0xFF
    return {0: _tr('not started'), 255: 'cleared'}.get(value, _tr('step {0}').format(value))


def condition_text(op, mode, index, value, negate=False):
    """f_EvaluateScriptByteCondition, read out: 43 tests area progress,
    44 an event state, 42 the dialogue selector."""
    if op == 42:
        return _tr('dialogue selector {0} {1}').format("!=" if negate else "==", mode)
    what = event_label(index) if op == 44 else _tr('progress {0}').format(index)
    if mode == -1:
        return 'never' if negate else 'always'
    rel = (_NOT if negate else _OPS).get(mode, _tr('mode {0}').format(mode))
    shown = (
        f'{value} ({event_value(value)})'
        if op == 44 and mode in (0, 1, 2)
        else f'0x{value & 0xFF:02X}' if mode == 3 else str(value)
    )
    return f'{what} {rel} {shown}'


def insert_branch(commands, selected, opcode, operands, target):
    """Insert a conditional before row `selected`: when it holds, jump to
    row `target` (an index into `commands` before insertion); otherwise
    run on into the selected row. Branch form 0x4000, pointer at +12."""
    if opcode not in CONDITION_OPS:
        raise ValueError(_tr('Only If commands branch.'))
    if not 0 <= target < len(commands):
        raise ValueError(_tr('Choose the row the If jumps to.'))
    here, there = commands[selected].address, commands[target].address
    identity = min([0] + [c.address for c in commands]) - 1
    operands = list(operands) + [0] * (3 - len(operands))
    raw = struct.pack('<Hhhh', opcode | BRANCH, *operands[:3]) + bytes(4) + bytes(4)
    _redirect(commands, here, identity)
    command = Command(identity, raw, [(here, None), (there, 12)])
    commands.insert(selected, command)
    return command


def set_branch_target(command, target_address):
    if command.branch is None:
        raise ValueError(_tr("This command has no jump."))
    command.edges = [(target_address if p is not None else a, p) for a, p in command.edges]


def summary(c):
    """One readable line per action, RPG-Maker style."""
    o = c.operands
    op = c.opcode

    def cond(mode):
        return CONDITIONS[mode + 1] if -1 <= mode <= 3 else _tr('mode {0}').format(mode)

    if op == 5:
        return _tr('Wait: {0} ticks ({1:.2f} s)').format(o[0] + 1, (o[0] + 1) / TICK_HZ)
    if op in (0, 1):
        entry = '?' if o[1] < 0 else str(o[1])
        # 0x8000: the gesture plays on src_CurrentScriptActor, not this entity.
        who = _tr('Zippo') if o[0] & 0x8000 else 'actor'
        head = _tr('Text') if op == 0 else _tr('Text + gesture')
        return (
            f'{head}: {o[0]&0xfff},{entry}'
            + (_tr('  (entry chosen at run time)') if o[1] < 0 else '')
            + (_tr(', {0} animation {1}').format(who, o[2]) if op == 1 else '')
        )
    if op == 30:
        who = _tr('Zippo') if o[0] & 1 else _tr('this actor')
        # -1: the actor's rest animation (+0x7B), f_RunScriptedActorAnimationCommand.
        if o[1] < 0:
            return _tr('Play idle animation on {0}').format(who) + (', wait' if o[0] & 2 else '')
        return _tr('Play animation {0} on {1}').format(o[1], who) + (', wait' if o[0] & 2 else '')
    if op == 40:
        if o[0] == 10:
            return _tr('Wait: the open message to close')
        kind = {
            0: 'message',
            1: 'message',
            2: _tr('item message'),
            3: _tr('item message'),
            4: _tr('alt message'),
            5: _tr('alt message'),
            10: 'skip',
        }.get(o[0], _tr('mode {0}').format(o[0]))
        return (
            _tr('Show {0} {1}').format(kind, o[1])
            + (_tr(' (group {0})').format(o[2]) if o[0] in (0, 1) else '')
            + (', wait' if o[0] & 1 else '')
        )
    if op == 46:
        return _tr('Play sound 0x{0:02X} (pitch {1:+d}, volume {2:+d})').format(o[0] & 255, o[1], o[2])
    if op == 47:
        return _tr('Stop voice') if o[1] < 0 else _tr('Play voice {0} (mode {1})').format(o[1], o[0])
    if op == 10:
        held = ' and '.join(n for b, n in ((1, f'X {o[1]}'), (2, _tr('height {0}').format(o[2]))) if o[0] & b)
        return _tr('Wait: Tomba to take cutscene control') + (
            _tr(', holding {0}').format(held) if held else ''
        )
    if op in (18, 19):
        # f_RunStartEventCommand / f_RunUpdateEventCommand: waiting for the
        # event banner to finish is the default, so only not waiting is said.
        if op == 18 and o[0] < 0:
            return _tr('Wait: quest display to finish')
        verb = _tr('Start') if op == 18 else _tr('Complete')
        label = event_label(o[0])
        return f'{verb} {label[0].upper()}{label[1:]}' + (
            _tr(" (continues while its banner is shown)") if o[1] else ''
        )

    def _what(value, low=0x3FF):
        if value & 0x2000:
            return _tr('linked reward {0}').format(value & 0xFF)
        if value & 0x1000:
            return _tr('weapon {0}').format(value & low)
        given = _names['items'].get(value & low)
        return (
            _tr('“{0}” (item {1})').format(given, value & low)
            if given
            else _tr('item {0}').format(value & low)
        )

    if op == 38:
        return _tr('Spawn pickup: {0} (behaviour {1}, effect {2})').format(
            _what(o[0] & 0xFFF, 0xFFF), o[1], o[2]
        )
    if op == 39:
        if o[0] == -1:
            return _tr('Release the spawned pickup').format() + (
                _tr(' after {0} ticks').format(o[1]) if o[1] > 0 else ''
            )
        return _tr('Set the spawned pickup: phase {0}, behaviour {1}, effect {2}').format(o[0], o[1], o[2])
    if op == 60:
        kept = '' if o[0] & 0x800 else _tr(", and it is removed from his bag with a message")
        after = _tr(', then animation {0}').format(o[2]) if o[2] >= 0 else ''
        return _tr('Tomba uses {0}{1} (actor animation {2}{3})').format(_what(o[0]), kept, o[1], after)
    if op == 61:
        after = _tr(', then animation {0}').format(o[2]) if o[2] >= 0 else ''
        return _tr("Give Tomba {0}: given by the actor (animation {1}{2})").format(
            _what(o[0]), o[1], after
        )
    if op == 41:
        return _tr('Spawn {0} at Tomba').format(item_label(o[0]))
    if op == 38:
        return _tr('Spawn pickup ({0}, {1}, {2})').format(o[0], o[1], o[2])
    if op == 16:
        return _tr('Interaction offset ({0}, {1}, {2})').format(o[0], o[1], o[2])
    if op == 13:
        where = (
            _tr(', Tomba at offset ({0}, {1}, {2})').format(o[3], o[4], o[5])
            if o[2] & 4 and c.extended
            else ''
        )
        handler = o[0] & 0xFF
        what = (
            _tr('runs conversation script ') + str(o[1])
            if handler == 0
            else (
                _tr("no script of its own. Zippo moves next to Tomba, and this page shows the "
                    "text")
                if handler == 1
                else _tr('area code runs the conversation')
            )
        )
        return _tr('Start conversation {0} (handler {1}: {2}){3}').format(o[1], handler, what, where) + (
            _tr(', no wait') if o[0] & 0x8000 else ''
        )
    if op == 14:
        return _tr('Run the conversation (its native handler shows the dialogue; waits until it ends)')
    if op == 54:
        return _tr('Set Tomba location {0}: X {1}, height {2}').format(o[0], o[1], o[2]) + (
            _tr(', depth {0}').format(o[3]) if c.extended else ''
        )
    if op == 52:
        mode = o[0] & 0xF
        what = (
            _tr('Turn Tomba to {0:.0f}°').format(o[1] * 360 / 4096)
            if mode == 0
            else (
                _tr('Turn Tomba to face the actor')
                if mode == 1
                else (
                    _tr('Turn Tomba away from the actor')
                    if mode == 2
                    else _tr('Turn Tomba (mode {0})').format(mode)
                )
            )
        )
        return what + (_tr(' and wait for the turn') if o[0] & 0x8000 else '')
    if op == 55:
        how = {0: ', wait', 2: ', hold'}.get(o[0], '')
        return _tr('Tomba animation {0}').format(o[1]) + how
    if op == 57:
        who = _tr('Zippo') if o[0] & 0x8000 else _tr('this actor')
        return _tr('Play animation {0} on {1} with Tomba animation {2}').format(o[1], who, o[2])
    if op == 58:
        who = _tr('Zippo') if o[0] & 0x8000 else _tr('Actor')
        mode = o[0] & 0x7FFF
        then = (
            ''
            if mode == 2
            else _tr(', then animation {0} with Tomba animation {1}').format(o[1], o[2])
            + (', wait' if mode == 0 else '')
        )
        return _tr('{0} and Tomba face each other{1}').format(who, then)
    if op == 17:
        return _tr('Set position X {0}, height {1}, depth {2}').format(o[0], o[1], o[2])
    if op == 35:
        speed = f' at {o[3]/256:.2f}/tick' if c.extended else ''
        return _tr('Move {0} to {1}{2}').format(
            ("X", "height", "depth")[o[0]] if 0 <= o[0] <= 2 else "axis " + str(o[0]), o[2], speed
        )
    if op == 36:
        speed = f'{move_speed(c)}/tick' if c.extended else _tr("remaining speed")
        return _tr('Move to X {0}, height {1}, depth {2} at {3}').format(o[0], o[1], o[2], speed)
    if op == 31:
        who, mode = _tr('Zippo') if o[0] & 0x8000 else 'actor', o[0] & 0x7FFF
        if mode == 0:
            return _tr('Turn {0} to {1:.0f}°').format(who, o[2] * 360 / 4096) + (
                _tr(', {0} units a tick').format(o[1]) if o[1] > 0 else _tr(', at once')
            )
        offset = _tr(' (plus {0:.0f}°)').format(o[2] * 360 / 4096) if o[2] and mode in (1, 2, 3) else ''
        if mode == 1:
            return _tr('Turn {0} to face Tomba').format(who) + offset
        if mode == 2:
            return _tr('Turn {0} away from Tomba').format(who) + offset
        if mode == 3:
            return _tr('Turn {0} to face this NPC').format(who) + offset
        if mode == 10:
            return _tr('Turn {0} toward the point X {1}, depth {2}').format(who, o[1], o[2])
        return _tr('Turn {0} (mode {1}) to {2:.0f}°, step {3}').format(who, mode, o[2] * 360 / 4096, o[1])
    if op == 59:
        who, step = _tr('Zippo') if o[0] & 0x8000 else _tr('Actor'), o[0] & 0x7FFF
        point = 'this NPC' if step == 0 else _tr('the point X {0}, depth {1}').format(o[1], o[2])
        return _tr('{0} and Tomba turn to face {1}').format(who, point) + (
            _tr(', {0} units a tick').format(step) if step else ''
        )
    if op == 23:
        return _tr('Camera angles {0}, {1}, {2}').format(o[0], o[1], o[2])
    if op == 22:
        mode = {
            0: _tr('set mode {0}').format(o[1]),
            1: _tr('assign mode {0}').format(o[1]),
            -1: _tr('restore mode'),
        }.get(o[0], f'op {o[0]}')
        focus = (
            _tr(' on Tomba')
            if o[2] == 1
            else f' at ({o[3]}, {o[4]}, {o[5]})' if o[2] == 0 and c.extended else ''
        )
        return _tr('Camera focus: {0}{1}').format(mode, focus)
    if op == 21:
        return _tr('Camera transform 0x{0:08X}').format(code_pointer(c)) + (
            _tr(' over {0} ticks').format(o[4]) if c.extended else ''
        )
    if op in (43, 44):
        return 'If ' + condition_text(op, o[0], o[1], o[2]) + ' -> jump'
    if op == 6:
        return _tr('Wait: area progress[{0}] {1} {2}').format(
            o[1], ("==", "& any", "& none")[o[0]] if 0 <= o[0] <= 2 else "?", o[2]
        )
    if op == 9:
        return _tr('Wait: conversation progress == {0}').format(o[0])
    if op == 42:
        return _tr('If dialogue selector == {0}').format(o[0])
    if op == 12:
        return _tr('area progress[{0}] {1} {2}').format(
            o[1], ("=", "|=", "&=")[o[0]] if 0 <= o[0] <= 2 else "?", o[2]
        )
    if op == 4:
        return _tr('area progress[{0}] = {1}, wait until {2}').format(o[0], o[1], o[2])
    if op == 49:
        return _tr('Move Tomba along {0} to {1}').format("X" if o[1] == 0 else "depth", o[2])
    if op == 11:
        if o[0] == 0:
            return _tr('End conversation music (area track resumes)')
        sound = music_sound(o[1])
        where = (
            _tr('sound 0x{0:02X}, SEQ slot {1}').format(sound, music_slot(sound))
            if sound
            else _tr('cue outside the table')
        )
        return _tr('Start conversation music cue {0} ({1})').format(o[1], where) + (
            _tr(', letterbox {0}').format(o[0]) if o[0] != 1 else ''
        )
    if op == 62:
        return _tr('Run native code 0x{0:08X}').format(code_pointer(c))
    params = ', '.join(str(v) for v in o)
    return f'{c.label} ({params})'


# Callbacks that return the branch results 2/3 and so use both edges;
# the others return 0 (wait) or 1 (done), which takes a branch form's pointer.
CONDITION_OPS = frozenset((42, 43, 44))


# Native-code and area callbacks may return either result.
def two_way(opcode):
    return opcode in CONDITION_OPS or opcode >= 62


def read_graph(read, entry, limit=256):
    """Read both conditional paths, preserving headers, padding and pointers.

    Jumps from an area script into a resident one stay external pointers.
    Only conditions need both paths. For any other branch form, unreadable
    bytes after it are a dead fall-through, not part of the script. The first
    of those bytes may still look like commands: they are dropped as well."""
    pending, nodes, came_from = [(entry, None)], {}, {}
    while pending:
        at, parent = pending.pop(0)
        if at in nodes:
            continue
        if len(nodes) >= limit:
            raise ValueError(_tr('Script exceeds the bounded command limit.'))
        try:
            head = struct.unpack('<H', read(at, 2))[0]
            if head & 0x7FF >= 0x52:
                raise ValueError(_tr('Unknown script callback at 0x{0:X}.').format(at))
            mode = head & 0xE000
            size = 24 if mode == 0x6000 else 16 if mode in (0x2000, 0x4000, 0xA000, 0xE000) else 8
            raw = read(at, size)
        except ValueError:
            tail = []
            while parent is not None and (parent.branch is None or parent.opcode in CONDITION_OPS):
                tail.append(parent)
                parent = came_from[parent.address]
            if parent is None or any(node.branch is not None for node in tail):
                raise
            for node in tail:
                del nodes[node.address]
            parent.edges = [(t, p) for t, p in parent.edges if p is not None]
            parent.dead_tail = True
            continue
        edges = [] if mode >= 0x8000 else [(at + size, None)]
        if mode in (0x4000, 0x6000):
            pos = 20 if mode == 0x6000 else 12
            edges.append((struct.unpack_from('<I', raw, pos)[0], pos))
        node = nodes[at] = Command(at, raw, edges)
        came_from[at] = parent
        follow = [t for t, p in edges if not (p is not None and entry >= BASE and t < BASE)]
        pending[0:0] = [(t, node) for t in follow]
    ordered = list(nodes.values())
    if any(target not in nodes for node in ordered for target, at in node.edges if at is None):
        raise ValueError(_tr('Script edges overlap command operands.'))
    for node in ordered:
        if any(other.address < node.address < other.address + len(other.raw) for other in ordered):
            raise ValueError(_tr('Script edges overlap command operands.'))
    return ordered


def compile_graph(commands, base):
    """Place a graph contiguously and relocate both embedded branch pointers."""
    if not commands:
        raise ValueError(_tr('An event must contain at least one action.'))
    locations, at = {}, base
    for command in commands:
        if command.address in locations:
            raise ValueError(_tr('Duplicate action identity.'))
        locations[command.address] = at
        at += len(command.raw)
    out = bytearray()
    for index, command in enumerate(commands):
        raw = bytearray(command.raw)
        for target, pointer in command.edges:
            if target not in locations:
                if pointer is not None and target < BASE:
                    continue  # resident script tail
                raise ValueError(_tr('An action references a missing branch target.'))
            if pointer is None:
                if index + 1 >= len(commands) or commands[index + 1].address != target:
                    raise ValueError(
                        _tr('Fall-through actions must remain adjacent; reorder their full branch together.')
                    )
            else:
                struct.pack_into('<I', raw, pointer, locations[target])
        out.extend(raw)
    return bytes(out)


def _new_command(commands, opcode, operands, flags=0):
    if opcode not in LABELS:
        raise ValueError(_tr('This native action is not supported for insertion.'))
    operands = list(operands)
    extended = len(operands) > 3
    operands += [0] * ((7 if extended else 3) - len(operands))
    identity = min([0] + [c.address for c in commands]) - 1
    head = opcode | (EXTENDED if extended else 0) | flags
    return Command(identity, struct.pack('<H' + 'h' * len(operands), head, *operands))


def _redirect(commands, old, new, skip=None):
    for c in commands:
        if c is skip:
            continue
        c.edges = [(new if a == old else a, p) for a, p in c.edges]


CONTINUE = 0x1000  # header: run the next command in the same tick


def presentation_runs(commands):
    """{row: 'first' | 'middle' | 'last'} for each run of "play an animation,
    show text, (back to rest)" rows, which read as one piece of acting."""
    talk, along = (0, 1, 40), (46, 47, 55)
    targets = {c.branch for c in commands if c.branch is not None}
    out, n = {}, 0
    while n < len(commands):
        head = commands[n]
        if not (head.opcode in (30, 57) and head.operands[1] >= 0 and head.branch is None):
            n += 1
            continue
        zippo = head.operands[0] & 1 if head.opcode == 30 else 0
        end, spoken, k = n, False, n + 1
        while k < len(commands) and commands[k].address not in targets and commands[k].branch is None:
            c = commands[k]
            if c.opcode in talk:
                spoken, end = True, k
            elif c.opcode == 30 and c.operands[0] & 1 == zippo:
                if c.operands[1] < 0:  # back to rest closes the run
                    end = k
                    break
            elif c.opcode not in along:
                break
            k += 1
        if spoken:
            out.update({i: 'middle' for i in range(n, end + 1)})
            out[n], out[end] = 'first', 'last'
            n = end + 1
        else:
            n += 1
    return out


def split_presentation(commands, selected):
    """Replace an "Animate presentation" (1) by its three parts: Play animation X, Show text, Play
    animation -1 (back to rest).

    This is what the game does (f_RunScriptedPresentationAnimationCommand): the gesture starts with
    the line at blend 4, the line waits until it closes, and -1 is the rest animation (+0x7B). Not
    possible for flags 0x2000 (rest in the middle of the line) and 0x8000 (another actor's rest). If
    the command has a jump, the last part keeps it.
    """
    c = commands[selected]
    if c.opcode != 1:
        raise ValueError(_tr('Only "Animate presentation" actions combine text and animation.'))
    o = c.operands
    if c.fallthrough is None:
        raise ValueError(_tr('This presentation ends the script; it cannot be split.'))
    branch = c.branch  # the jump it ends with: it moves to the last of the parts
    if o[0] & 0x8000:
        raise ValueError(
            _tr("It plays a gesture of another actor, whose rest animation cannot be set in a "
                "script.")
        )
    if o[0] & 0x2000:
        raise ValueError(
            _tr("It returns to rest when the gesture ends, before the line ends. Separate blocks "
                "cannot do that.")
        )
    after = c.fallthrough
    gesture = _new_command(commands, 30, (0, o[2], 4), CONTINUE)
    commands.append(gesture)  # so the next identity is unique
    text = _new_command(
        commands,
        0,
        (o[0] & 0xFFF, o[1], 3 if o[0] & 0x1000 else 0),
        CONTINUE if not o[0] & 0x4000 else c.header & 0x1800,
    )
    commands.append(text)
    parts = [gesture, text]
    if not o[0] & 0x4000:
        rest = _new_command(commands, 30, (0, -1, 4), c.header & 0x1800)
        commands.append(rest)
        parts.append(rest)
    del commands[-len(parts) :]
    for a, b in zip(parts, parts[1:]):
        a.edges = [(b.address, None)]
    last = parts[-1]
    last.edges = [(after, None)]
    if branch is not None:
        last.raw = last.raw[:8] + bytes(8)  # the jump form: room for the pointer at +12
        last.set_header(last.header | BRANCH)
        last.edges = [(after, None), (branch, 12)]
    _redirect(commands, c.address, gesture.address, skip=c)
    commands[selected : selected + 1] = parts
    return parts


# The "Move / Turn" action: who moves or turns, and how. (who, what, opcode, operands)
MOVE_TURN = (
    (N_('This actor'), N_('Move to a position'), 36, (0, 0, 0, 0x0A00, 0, 0, 0)),
    (N_('This actor'), N_('Move along an axis'), 35, (0, 0, 0, 256, 0, 0, 0)),
    (N_('This actor'), N_('Set position'), 17, (0, 0, 0, 0, 0, 0, 0)),
    (N_('This actor'), N_('Turn to an angle'), 31, (0, 256, 0)),
    (N_('This actor'), N_('Face Tomba'), 31, (1, 256, 0)),
    (N_('This actor'), N_('Face away from Tomba'), 31, (2, 256, 0)),
    (N_('This actor'), N_('Face a point'), 31, (10, 0, 0)),
    (N_('This actor'), N_('Face Tomba, Tomba faces it (no animation)'), 58, (2, 0, 0)),
    (N_('Zippo'), N_('Turn to an angle'), 31, (-32768, 256, 0)),
    (N_('Zippo'), N_('Face Tomba'), 31, (-32767, 256, 0)),
    (N_('Zippo'), N_('Face away from Tomba'), 31, (-32766, 256, 0)),
    (N_('Zippo'), N_('Face this NPC'), 31, (-32765, 256, 0)),
    (N_('Zippo'), N_('Face a point'), 31, (-32758, 0, 0)),
    (N_('Zippo'), N_('Face Tomba, Tomba faces Zippo (no animation)'), 58, (-32766, 0, 0)),
    (N_('Tomba'), N_('Move along X or depth'), 49, (0, 0, 0)),
    (N_('Tomba'), N_('Set location'), 54, (0, 0, 0, 0, 0, 0, 0)),
    (N_('Tomba'), N_('Turn to an angle'), 52, (0, 0, 0)),
    (N_('Tomba'), N_('Face the actor'), 52, (1, 0, 0)),
    (N_('Tomba'), N_('Face away from the actor'), 52, (2, 0, 0)),
    (N_('This actor and Tomba'), N_('Turn to face a point'), 59, (0x100, 0, 0)),
    (N_('This actor and Tomba'), N_('Turn to face this NPC'), 59, (0, 0, 0)),
    (N_('Zippo and Tomba'), N_('Turn to face a point'), 59, (-32512, 0, 0)),
    (N_('Zippo and Tomba'), N_('Turn to face this NPC'), 59, (-32768, 0, 0)),
)
MOVE_TURN_OPS = frozenset(op for _w, _a, op, _v in MOVE_TURN)


def move_turn_key(c):
    """(who, what) of a move / turn command, or None if it is not one of the
    forms in MOVE_TURN."""
    o = c.operands
    for who, what, op, vals in MOVE_TURN:
        if op != c.opcode:
            continue
        v0 = vals[0] & 0xFFFF
        if op in (31, 58) and ((v0 & 0x8000) != (o[0] & 0x8000) or (v0 & 0x7FFF) != (o[0] & 0x7FFF)):
            continue
        if op == 52 and (o[0] & 0xF) != (v0 & 0xF):
            continue
        if op == 59 and ((o[0] & 0x8000) != (v0 & 0x8000) or bool(o[0] & 0x7FFF) != bool(v0 & 0x7FFF)):
            continue
        return who, what
    return None


def retype(commands, selected, opcode, operands):
    """Turn the command at `selected` into another one in place: same place
    in the script, same run flags and end, new action and parameters."""
    c = commands[selected]
    if c.branch is not None:
        raise ValueError(_tr("This command also contains a jump, so it cannot be changed into "
                             "another kind."))
    new = _new_command(commands, opcode, operands, c.header & 0x9800)
    new.address, new.edges = c.address, list(c.edges)
    commands[selected] = new
    return new


def insert_before(commands, selected, opcode, operands=(0, 0, 0)):
    """Insert a basic native action, redirecting incoming edges to it."""
    target = commands[selected].address
    command = _new_command(commands, opcode, operands)
    _redirect(commands, target, command.address)
    command.edges = [(target, None)]
    commands.insert(selected, command)


def insert_after(commands, selected, opcode, operands=(0, 0, 0)):
    """Insert after an action; jumps to its successor still land there."""
    before = commands[selected]
    nxt = before.fallthrough
    if nxt is None:
        raise ValueError(_tr("Actions after an end action do not run. Insert it before the end "
                             "action."))
    command = _new_command(commands, opcode, operands)
    command.edges = [(nxt, None)]
    before.edges = [(command.address if p is None else a, p) for a, p in before.edges]
    commands.insert(selected + 1, command)


def delete(commands, selected):
    gone = commands[selected]
    if gone.branch is not None:
        raise ValueError(_tr("Conditional actions control the flow of the script and cannot be "
                             "removed."))
    nxt = gone.fallthrough
    if nxt is None:
        raise ValueError(_tr('End actions finish the script; they cannot be removed.'))
    if len(commands) < 2:
        raise ValueError(_tr('An event must contain at least one action.'))
    _redirect(commands, gone.address, nxt, skip=gone)
    del commands[selected]


def move_down(commands, selected):
    """Swap an action with the one after it in the same straight run."""
    if not 0 <= selected < len(commands) - 1:
        raise ValueError(_tr("There is no action below to swap with."))
    a, b = commands[selected], commands[selected + 1]
    if a.fallthrough != b.address or b.fallthrough is None:
        raise ValueError(
            _tr("Only actions without an end or jump between them can be swapped.")
        )
    if any(t == b.address for c in commands if c is not a for t, _ in c.edges):
        raise ValueError(
            _tr("Another action jumps to the lower one. Swapping them would change the target of "
                "that jump.")
        )
    after = b.fallthrough
    _redirect(commands, a.address, b.address, skip=b)
    b.edges = [(a.address if p is None else t, p) for t, p in b.edges]
    a.edges = [(after if p is None else t, p) for t, p in a.edges]
    commands[selected], commands[selected + 1] = b, a


def reader(exe, overlay):
    main_base = struct.unpack_from('<I', exe, 24)[0]

    def read(at, size):
        data, offset = (overlay, at - BASE) if at >= BASE else (exe, at - main_base + 0x800)
        if offset < 0 or offset + size > len(data):
            raise ValueError(_tr('Unresolved script address 0x{0:X}.').format(at))
        return data[offset : offset + size]

    return read


@dataclass
class Binding:
    script: int
    hi_at: int
    lo_at: int
    hi_word: int
    lo_word: int
    caller: int
    shared_hi: bool = False
    register: int = 5
    # f_InitializeActorScript also attaches the actor's animation table.
    animations: int = None
    # A data word in a script table (lo_at) instead of a lui/addiu pair.
    table: bool = False
    request: int = None
    # A page for one NPC: the scene-record variant it is for (its lui/addiu are in a stub).
    variant: int = None
    # A conditional page: the tests that must all hold (see stub_words); empty for the handler's own page.
    tests: tuple = ()
    # On a handler page: the test lists of the conditional pages in front of it at this call.
    overridden: tuple = ()
    # A page the handler picks from a script table by an actor byte (the Chef's recipes): the table
    # word (lo_at too) and (actor field offset, value) that selects it. Staged like a table page.
    slot: int = None
    selector: tuple = None


def _dest(i):
    if i.name in ('lui', 'addiu', 'addi', 'ori', 'andi', 'xori', 'slti', 'sltiu') or i.name in (
        'lb',
        'lbu',
        'lh',
        'lhu',
        'lw',
        'lwl',
        'lwr',
    ):
        return i.rt
    if i.name in ('jal', 'bltzal', 'bgezal'):
        return 31
    if i.word >> 26 == 0 and i.name not in (
        'jr',
        'mult',
        'multu',
        'div',
        'divu',
        'mthi',
        'mtlo',
        'syscall',
        None,
    ):
        return i.rd
    if i.word >> 26 == 0x12 and (i.rs in (0, 2)):
        return i.rt  # mfc2/cfc2
    return None


CALLER_SAVED = frozenset(range(1, 16)) | {24, 25, 31}


class Flow:
    """Instruction-level control flow reachable from one native handler.

    Follows both branch paths, jump tables, tail jumps and overlay calls, so call sites after an
    early return are found too. Calls mark their return edge, so that caller-saved registers are
    cleared after them.
    """

    def __init__(self, exe, overlay, start, limit=40000):
        main = struct.unpack_from('<I', exe, 24)[0]
        self.images = (Image(overlay, BASE), Image(exe[0x800:], main))
        self.overlay_end = BASE + len(overlay)
        self.preds, self.calls, self.conversation_calls, self.music_calls = {}, [], [], []
        self.message_calls = []
        self.stub_sites = {}
        seen, work, roots = set(), [start], {start}
        self.roots = roots
        while work and len(seen) < limit:
            at = work.pop()
            while at is not None and at not in seen and len(seen) < limit:
                image = self.image(at)
                if image is None:
                    break
                seen.add(at)
                i = image.at(at)
                if i.name in ('bltzal', 'bgezal'):
                    break  # the game has none: this is data
                if i.name in ('beq', 'bne', 'blez', 'bgtz', 'bltz', 'bgez', 'j', 'jal', 'jr', 'jalr'):
                    slot = at + 4
                    self._edge(at, slot)
                    seen.add(slot)
                    if image.at(slot).name in ('j', 'jal', 'jr', 'beq', 'bne'):
                        break
                    if i.name == 'jal' or i.name == 'jalr':
                        if i.name == 'jal':
                            if i.target in LOADERS:
                                self.calls.append((at, LOADERS[i.target]))
                            elif self._through_stubs(i.target) is not None:
                                chain, loader = self._through_stubs(i.target)
                                self.calls.append((at, LOADERS[loader]))
                                self.stub_sites[at] = chain
                            elif i.target in CONFIGURE_CONVERSATION:
                                self.conversation_calls.append(at)
                            elif i.target == BEGIN_INTERACTION_AUDIO:
                                self.music_calls.append(at)
                            elif i.target in QUEUE_MESSAGES:
                                self.message_calls.append((at, QUEUE_MESSAGES[i.target]))
                            elif BASE <= i.target < self.overlay_end:
                                # The called routine runs under the same conditions as the call, so
                                # a page loaded inside it includes the tests before the call.
                                self._edge(slot, i.target)
                                if i.target not in roots:
                                    roots.add(i.target)
                                    work.append(i.target)
                        self._edge(slot, at + 8, call=True)
                        at += 8
                        continue
                    if i.name == 'j':
                        self._edge(slot, i.target)
                        at = i.target
                        continue
                    if i.name == 'jr':
                        if i.rs != 31:
                            for target in self._table(image, at, i.rs):
                                self._edge(slot, target)
                                work.append(target)
                        break
                    self._edge(slot, i.target)
                    work.append(i.target)
                    if i.name == 'beq' and i.rs == i.rt:
                        break  # unconditional
                    self._edge(slot, at + 8)
                    at += 8
                    continue
                self._edge(at, at + 4)
                at += 4
        self.seen = seen

    def _through_stubs(self, target):
        """(stubs, loader) if `target` is an editor-made variant stub that ends in a script loader."""
        chain = []
        while len(chain) < 8:
            info = stub_info(self.read_word_block, target) if hasattr(self, 'read_word_block') else None
            if info is None:
                break
            chain.append(info)
            target = info['next']
        return (chain, target) if chain and target in LOADERS else None

    def read_word_block(self, at, size):
        raw = self.read(at, size)
        if raw is None or len(raw) < size:
            raise ValueError('outside')
        return raw

    def image(self, at):
        for im in self.images:
            if im.base <= at < im.base + len(im.data) - 3:
                return im
        return None

    def _edge(self, a, b, call=False):
        self.preds.setdefault(b, []).append((a, call))

    def _table(self, image, at, reg):
        """Targets of `lui; addiu; sll; addu; lw reg, lo(x); jr reg` tables."""
        lines = [image.at(at - n * 4) for n in range(1, 16) if at - n * 4 in image]
        load = next((n for n, i in enumerate(lines) if i.name == 'lw' and i.rt == reg), None)
        if load is None:
            return []
        count = next((i.unsigned for i in lines[load:] if i.name == 'sltiu'), 64)
        for n in range(load + 1, len(lines)):
            i = lines[n]
            if i.name != 'lui':
                continue
            low = sum(
                j.imm for j in lines[load + 1 : n] if j.name == 'addiu' and j.rt == i.rt and j.rs == i.rt
            )
            table = (i.unsigned << 16) + low + lines[load].imm
            out = []
            for k in range(min(count, 256)):
                raw = self.read(table + k * 4, 4)
                if raw is None or len(raw) < 4:
                    break
                w = struct.unpack('<I', raw)[0]
                if not (abs(w - at) < 0x8000 and w in image):
                    break
                out.append(w)
            if out:
                return out
        return []

    def read(self, at, size):
        image = self.image(at)
        if image is None:
            return None
        return image.data[at - image.base : at - image.base + size]

    def after(self, reg, at, depth=0, seen=None):
        """[(value, hi_at, lo_at) | None] for `reg` after `at` executes."""
        seen = set() if seen is None else seen
        if depth > 64:
            return [None]
        image = self.image(at)
        i = image.at(at)
        if _dest(i) != reg:
            return self.before(reg, at, depth, seen)
        if i.name == 'lui':
            return [(i.unsigned << 16, at, None)]
        if i.name in ('addiu', 'ori') and i.rs == 0:  # a constant, not an address
            return [((i.imm if i.name == 'addiu' else i.unsigned) & 0xFFFFFFFF, None, None)]
        if i.name in ('addu', 'or') and i.rs == 0 and i.rt == 0:
            return [(0, None, None)]
        if i.name in ('addiu', 'ori') and i.rs != 0:
            out = []
            for v in self.before(i.rs, at, depth + 1, seen):
                if v is None or v[2] is not None or v[1] is None:
                    out.append(None)
                    continue
                value = (v[0] + i.imm) & 0xFFFFFFFF if i.name == 'addiu' else v[0] | i.unsigned
                out.append((value, v[1], at))
            return out
        if i.name in ('addu', 'or') and 0 in (i.rs, i.rt):
            return self.before(i.rt if i.rs == 0 else i.rs, at, depth + 1, seen)
        return [None]

    def before(self, reg, at, depth=0, seen=None):
        key = (reg, at)
        if key in seen:
            return []
        seen.add(key)
        preds = self.preds.get(at)
        if not preds:
            return [None]
        out = []
        for p, call in preds:
            if call and reg in CALLER_SAVED:
                out.append(None)
                continue
            out.extend(self.after(reg, p, depth + 1, seen))
        return out


# --- Conditional pages: a stub in front of a loader call ---
#
# `jal LOADER` at a page's call site becomes `jal stub`. The stub makes a
# list of tests; when all hold, it swaps in the script pointer of an
# editor-made copy of the page, then tail-jumps to the real loader (or the
# next stub), so the original return address stands and whatever the tests
# do not match runs exactly what it ran before - the "else" of an If.
#
# Each test is six words, with t0..t2 as scratch (dead across a call):
#   lui t0, hi(A)  /  addu t0, a0, zero     ; a byte of game memory, or of the actor
#   lbu t0, lo(A)(t0)  /  lbu t0, 3(t0)
#   addiu t1, zero, VALUE
#   xor|sltu t2, ...                        ; == != >= <= on the byte
#   bne|beq t2, zero, SKIP ; nop            ; test failed: keep the original pointer
# then   lui reg, hi(copy) ; addiu reg, reg, lo(copy)   (reg = the loader's script argument)
#        j NEXT ; nop                       (SKIP lands on the j)
TEST_WORDS = 6
_ACTOR_BASE = 0x00804021  # addu t0, a0, zero
_STUB_OPS = {
    'eq': (0x01095026, 0x14000000),
    'ne': (0x01095026, 0x10000000),
    'ge': (0x0109502B, 0x14000000),
    'le': (0x0128502B, 0x14000000),
}
_VARIANT_OFFSET = 3  # actor +3: the scene record's slot, which identifies the NPC among others of its kind (actor_sim.SLOT)
_CONTACT_OFFSET = (
    0x2B  # actor +0x2B: 2 once a thrown / used item has touched it (f_BeginStarvingCharlesItemUse)
)
ACTOR_TESTS = {_VARIANT_OFFSET: 'variant', _CONTACT_OFFSET: 'contact'}
USING_ITEM = 0x800BF80A  # src_UsingItem2: non-zero while Tomba is using an item
LAST_USED_ITEM = 0x800BF80B  # src_LastUsedItem: the id of the item he is using / last used


def test_address(test):
    """Where a test reads: ('actor', offset) or ('memory', address)."""
    kind, index = test['kind'], test['index']
    if kind == 'variant':
        return 'actor', _VARIANT_OFFSET
    if kind == 'contact':
        return 'actor', _CONTACT_OFFSET
    if kind == 'using':
        return 'memory', USING_ITEM
    if kind == 'used':
        return 'memory', LAST_USED_ITEM
    if kind == 'item':
        return 'memory', INVENTORY + index
    if kind == 'event':
        return 'memory', EVENT_STATES + index
    if kind == 'progress':
        return 'memory', AREA_PROGRESS + index
    raise ValueError(_tr('Unknown test {0}').format(kind))


def stub_size(tests):
    return 4 * (TEST_WORDS * len(tests) + 4)


def stub_words(tests, copy, reg, next_target, address):
    if not tests or len(tests) > 8:
        raise ValueError(_tr('A page needs between one and eight conditions.'))
    words = []
    skip = address + 4 * TEST_WORDS * len(tests) + 8  # the `j`
    for n, test in enumerate(tests):
        if test['op'] not in _STUB_OPS:
            raise ValueError(_tr('Unknown comparison {0}').format(test["op"]))
        if not 0 <= test['value'] <= 255:
            raise ValueError(_tr('A condition value is a byte (0-255).'))
        base, where = test_address(test)
        compare, branch = _STUB_OPS[test['op']]
        if base == 'actor':
            first, load = _ACTOR_BASE, 0x91080000 | where
        else:
            first, load = 0x3C080000 | (((where + 0x8000) >> 16) & 0xFFFF), 0x91080000 | (where & 0xFFFF)
        at = address + 4 * TEST_WORDS * n
        offset = (skip - (at + 16 + 4)) // 4
        words += [
            first,
            load,
            0x24090000 | test['value'],
            compare,
            branch | (10 << 21) | (offset & 0xFFFF),
            0,
        ]
    high = (copy + 0x8000) >> 16
    words += [
        0x3C000000 | (reg << 16) | (high & 0xFFFF),
        0x24000000 | (reg << 21) | (reg << 16) | (copy & 0xFFFF),
        0x08000000 | ((next_target >> 2) & 0x3FFFFFF),
        0,
    ]
    return struct.pack(f'<{len(words)}I', *words)


def stub_info(read, address):
    """The fields of an editor-made conditional-page stub at `address`, or None."""
    if not EVENT_START <= address < EVENT_END or address & 3:
        return None

    def word(k):
        return struct.unpack('<I', read(address + 4 * k, 4))[0]

    try:
        tests, k = [], 0
        while word(k) == _ACTOR_BASE or word(k) >> 16 == 0x3C08:
            if len(tests) == 8:
                return None
            w = [word(k + j) for j in range(TEST_WORDS)]
            k += TEST_WORDS
            if w[5] != 0 or w[2] >> 16 != 0x2409 or w[1] >> 16 != 0x9108:
                return None
            op = next(
                (
                    name
                    for name, (cmp_, br) in _STUB_OPS.items()
                    if cmp_ == w[3] and (w[4] & 0xFC000000) == br
                ),
                None,
            )
            if op is None:
                return None
            if w[0] == _ACTOR_BASE:
                kind = ACTOR_TESTS.get(w[1] & 0xFFFF)
                if kind is None:
                    return None
                test = {'kind': kind, 'index': 0}
            else:
                low = w[1] & 0xFFFF
                low = low - 0x10000 if low >= 0x8000 else low
                a = (((w[0] & 0xFFFF) << 16) + low) & 0xFFFFFFFF
                if a == USING_ITEM:
                    test = {'kind': 'using', 'index': 0}
                elif a == LAST_USED_ITEM:
                    test = {'kind': 'used', 'index': 0}
                elif INVENTORY <= a < INVENTORY + 0x100:
                    test = {'kind': 'item', 'index': a - INVENTORY}
                elif EVENT_STATES <= a < EVENT_STATES + 0x100:
                    test = {'kind': 'event', 'index': a - EVENT_STATES}
                elif AREA_PROGRESS <= a < AREA_PROGRESS + 0x100:
                    test = {'kind': 'progress', 'index': a - AREA_PROGRESS}
                else:
                    return None
            test.update(op=op, value=w[2] & 0xFFFF)
            tests.append(test)
        if not tests:
            return None
        lui, addiu, jump, nop = word(k), word(k + 1), word(k + 2), word(k + 3)
    except (ValueError, struct.error):
        return None
    reg = (lui >> 16) & 31
    if (
        lui >> 26 != 15
        or addiu >> 26 != 9
        or (addiu >> 21) & 31 != reg
        or (addiu >> 16) & 31 != reg
        or jump >> 26 != 2
        or nop
    ):
        return None
    low = addiu & 0xFFFF
    low = low - 0x10000 if low >= 0x8000 else low
    variant = next((t['value'] for t in tests if t['kind'] == 'variant' and t['op'] == 'eq'), None)
    return dict(
        tests=tests,
        variant=variant,
        copy=(((lui & 0xFFFF) << 16) + low) & 0xFFFFFFFF,
        reg=reg,
        next=0x80000000 | ((jump & 0x3FFFFFF) << 2),
        lui_at=address + 4 * k,
        addiu_at=address + 4 * k + 4,
        jump_at=address + 4 * k + 8,
        address=address,
        size=4 * (k + 4),
    )


def test_text(test):
    """A test in the editor's words."""
    kind, op, value, index = test['kind'], test['op'], test['value'], test['index']
    if kind == 'variant':
        return _tr('actor variant (scene record) {0} {1}').format(
            ({"eq": "==", "ne": "!=", "ge": ">=", "le": "<="})[op], value
        )
    if kind == 'using':
        return (
            _tr('Tomba is using an item')
            if (op, value) in (('ne', 0), ('ge', 1))
            else (
                _tr('Tomba is not using an item')
                if (op, value) in (('eq', 0), ('le', 0))
                else _tr('item-use state {0} {1}').format(op, value)
            )
        )
    if kind == 'used':
        given = _names['items'].get(value)
        name = f'“{given}”' if given else _tr('item {0}').format(value)
        return (
            _tr('the item Tomba used is {0}').format(name)
            if op == 'eq'
            else (
                _tr('the item Tomba used is not {0}').format(name)
                if op == 'ne'
                else _tr('the item Tomba used id {0} {1}').format(op, value)
            )
        )
    if kind == 'contact':
        if op == 'eq' and value == 2:
            return _tr("an item was used on this NPC")
        if op == 'ne' and value == 2:
            return _tr("no item was used on this NPC")
        return _tr('NPC contact state {0} {1}').format(
            ({"eq": "==", "ne": "!=", "ge": ">=", "le": "<="})[op], value
        )
    if kind == 'item':
        given = _names['items'].get(index)
        name = f'“{given}”' if given else _tr('item {0}').format(index)
        if op == 'ge':
            return (
                _tr('Tomba has {0}').format(name)
                if value == 1
                else _tr('Tomba has at least {0} × {1}').format(value, name)
            )
        if op == 'le':
            return (
                _tr('Tomba has no {0}').format(name)
                if value == 0
                else _tr('Tomba has at most {0} × {1}').format(value, name)
            )
        if op == 'eq':
            return (
                _tr('Tomba has no {0}').format(name)
                if value == 0
                else _tr('Tomba has exactly {0} × {1}').format(value, name)
            )
        return (
            _tr('Tomba has {0}').format(name)
            if value == 0
            else _tr('Tomba does not have exactly {0} × {1}').format(value, name)
        )
    mode = {'eq': 0, 'le': 1, 'ge': 2, 'ne': 0}[op]
    return condition_text(44 if kind == 'event' else 43, mode, index, value, negate=op == 'ne')


def invert_test(test):
    """The opposite test (for the page that keeps running when these do not hold)."""
    op, value = test['op'], test['value']
    if op == 'eq':
        return dict(test, op='ne')
    if op == 'ne':
        return dict(test, op='eq')
    if op == 'ge':
        return dict(test, op='le', value=value - 1) if value >= 1 else None
    return dict(test, op='ge', value=value + 1)


def tests_else_text(tests):
    """What holds for the page that runs when `tests` do not all hold."""
    if len(tests) == 1 and invert_test(tests[0]) is not None:
        return test_text(invert_test(tests[0]))
    return 'unless ' + ' and '.join(test_text(t) for t in tests)


def writable():
    """Whether edited pages have somewhere to go in the open build."""
    return pickup_edit.window_supported()


def _verify_layout(exe, overlay):
    if not writable():
        raise ValueError(
            _tr("Writing events is not supported in this version of the game, because its free "
                "RAM is not known.")
        )
    for opcode, target in KNOWN_CALLBACKS.items():
        if not target or struct.unpack('<I', reader(exe, overlay)(CALLBACKS + opcode * 4, 4))[0] != target:
            raise ValueError(_tr("The native command table is not at the expected address for "
                                 "this version of the game."))


def _call_chain(read, caller):
    """(stubs at this loader call, the real loader) - following `jal` through editor stubs."""
    jal = struct.unpack('<I', read(caller, 4))[0]
    if jal >> 26 != 3:
        raise ValueError(_tr("The loader call is not at the expected address. Reopen Events."))
    target = ((caller + 4) & 0xF0000000) | ((jal & 0x3FFFFFF) << 2)
    chain = []
    while len(chain) < 8:
        info = stub_info(read, target)
        if info is None:
            break
        chain.append(info)
        target = info['next']
    return chain, target


def _same_tests(a, b):
    key = lambda ts: sorted((t['kind'], t['index'], t['op'], t['value']) for t in ts)
    return key(a) == key(b)


def specialise(exe, overlay, binding, commands, tests):
    """Give a page a condition: when all of `tests` hold (each a dict with
    kind 'variant' | 'item' | 'event' | 'progress', index, op 'eq' | 'ne' |
    'ge' | 'le', value), the NPC runs a copy of the page (`commands`, as it
    stands) instead; otherwise it runs what it ran before. Returns the new
    area file."""
    _verify_layout(exe, overlay)
    if isinstance(tests, int):
        tests = [dict(kind='variant', index=0, op='eq', value=tests)]
    if binding.table or binding.tests or binding.slot is not None:
        raise ValueError(_tr("Conditions can only be added to a page that is loaded by the NPC’s "
                             "code."))
    for t in tests:
        test_address(t)
    if not tests or len(tests) > 8:
        raise ValueError(_tr('A page needs between one and eight conditions.'))
    read = reader(exe, overlay)
    chain, loader = _call_chain(read, binding.caller)
    if any(_same_tests(c['tests'], tests) for c in chain):
        raise ValueError(_tr('A page with exactly these conditions already exists at this call.'))
    if loader not in LOADERS or LOADERS[loader] != binding.register or binding.register == 4:
        raise ValueError(
            _tr('This loader does not pass the actor in a0, so the page cannot be made conditional here.')
        )
    out = bytearray(overlay)
    if len(out) > EVENT_END - BASE:
        raise ValueError(_tr('The area file extends past the free RAM window.'))
    if len(out) < EVENT_START - BASE:
        out.extend(bytes(EVENT_START - BASE - len(out)))
    size = sum(len(c.raw) for c in commands)
    copy = _allocate(out, size, None, 0, binding.lo_at)
    payload = compile_graph(commands, copy)
    end = copy - BASE + len(payload)
    if len(out) < end:
        out.extend(bytes(end - len(out)))
    out[copy - BASE : end] = payload
    stub = _allocate(out, stub_size(tests), None, 0, binding.lo_at)
    if stub + stub_size(tests) > EVENT_END:
        raise ValueError(_tr('The event extension region is full.'))
    first = chain[0]['address'] if chain else loader  # what the call jumps to now
    if len(out) < stub - BASE + stub_size(tests):
        out.extend(bytes(stub - BASE + stub_size(tests) - len(out)))
    out[stub - BASE : stub - BASE + stub_size(tests)] = stub_words(tests, copy, binding.register, first, stub)
    struct.pack_into('<I', out, binding.caller - BASE, 0x0C000000 | ((stub >> 2) & 0x3FFFFFF))
    return bytes(out)


def unspecialise(exe, overlay, binding):
    """Take a conditional page back out: the call (or the stub before it)
    jumps past its stub again, and the stub and copy are cleared."""
    _verify_layout(exe, overlay)
    if not binding.tests:
        raise ValueError(_tr('This is the handler’s own page, not a conditional one.'))
    read = reader(exe, overlay)
    chain, _loader = _call_chain(read, binding.caller)
    for n, info in enumerate(chain):
        if info['lui_at'] == binding.hi_at:
            break
    else:
        raise ValueError(_tr('The page is no longer in the script; reopen Events.'))
    out = bytearray(overlay)
    word = lambda target, op: op | ((target >> 2) & 0x3FFFFFF)
    if n == 0:
        struct.pack_into('<I', out, binding.caller - BASE, word(info['next'], 0x0C000000))
    else:
        struct.pack_into('<I', out, chain[n - 1]['jump_at'] - BASE, word(info['next'], 0x08000000))
    try:
        size = sum(len(c.raw) for c in read_graph(read, info['copy']))
    except ValueError:
        size = 0
    out[info['copy'] - BASE : info['copy'] - BASE + size] = bytes(size)
    out[info['address'] - BASE : info['address'] - BASE + info['size']] = bytes(info['size'])
    return bytes(out)


def respecialise(exe, overlay, handler, binding, commands, tests):
    """Change the conditions of a conditional page made by the editor: the page and its stub are
    removed and added again with `tests` (and `commands`) at the same call. Returns the new area
    file.
    """
    base_overlay = unspecialise(exe, overlay, binding)
    base = next(
        (
            b
            for b in discover(exe, base_overlay, handler)
            if b.caller == binding.caller and not b.tests and b.register == binding.register
        ),
        None,
    )
    if base is None:
        raise ValueError(_tr("The original page was not found. Reopen Events."))
    return specialise(exe, base_overlay, base, commands, tests)


def discover(exe, overlay, handler, *, flow=None):
    """Every literal script a handler's reachable code passes to the loader.

    Dynamic script tables are left unresolved; no branch choice is invented.
    A call site whose pointer is built on several paths yields one binding
    per path; a `lui` shared by several of them is flagged.
    """
    flow = flow or Flow(exe, overlay, handler)
    read = reader(exe, overlay)
    found = {}
    for call, register in flow.calls:
        for value in flow.after(register, call + 4):
            if value is None or value[1] is None or value[2] is None:
                continue
            address, hi, lo = value
            if (hi, lo) in found:
                continue
            try:
                read_graph(read, address)
            except ValueError:
                continue
            tables = {v[0] for v in flow.after(5, call + 4) if v} if register == 6 else set()
            found[(hi, lo)] = Binding(
                address,
                hi,
                lo,
                struct.unpack('<I', read(hi, 4))[0],
                struct.unpack('<I', read(lo, 4))[0],
                call,
                register=register,
                animations=tables.pop() if len(tables) == 1 else None,
            )
    # Pages an editor stub hands to one variant at a call site.
    for call, chain in flow.stub_sites.items():
        for info in chain:
            try:
                read_graph(read, info['copy'])
            except ValueError:
                continue
            found[(info['lui_at'], info['addiu_at'])] = Binding(
                info['copy'],
                info['lui_at'],
                info['addiu_at'],
                struct.unpack('<I', read(info['lui_at'], 4))[0],
                struct.unpack('<I', read(info['addiu_at'], 4))[0],
                call,
                register=info['reg'],
                variant=info['variant'],
                tests=tuple(info['tests']),
            )
    for b in found.values():
        if not b.tests and b.caller in flow.stub_sites:
            b.overridden = tuple(tuple(i['tests']) for i in flow.stub_sites[b.caller])
    by_hi = {}
    for b in found.values():
        by_hi.setdefault(b.hi_at, []).append(b)
    for group in by_hi.values():
        if len(group) > 1:
            for b in group:
                b.shared_hi = True
    # Several bindings at one lo (merged paths) cannot be retargeted apart.
    by_lo = {}
    for b in found.values():
        by_lo.setdefault(b.lo_at, []).append(b)
    pages = [b for g in by_lo.values() if len(g) == 1 for b in g]
    # Scripts the handler picks from a table by an actor byte: one page per table slot.
    known = {(b.script, b.caller) for b in pages}
    tables = indexed_pages(exe, overlay, flow, read)
    animations = next((b.animations for b in pages if b.animations is not None), None)
    for b in tables:
        if (b.script, b.caller) not in known:
            if b.animations is None:
                b.animations = animations
            pages.append(b)
    return pages


def pages_for_variant(exe, overlay, handler, variant):
    """Possible bindings for one actor identity, across all quest states.

    None means analysis is inconclusive; an empty list is a proven no-page
    variant. Bindings retain the original addresses used for editing.
    """
    from game.events.event_page_flow import specialise

    flow = specialise(Flow(exe, overlay, handler), handler, variant & 0xFF)
    if flow is None:
        return None
    return [
        b
        for b in discover(exe, overlay, handler, flow=flow)
        if not (b.selector and b.selector[0] == 3 and b.selector[1] != variant)
        and all(
            t['op'] not in ('eq', 'ne', 'ge', 'le')
            or {
                'eq': variant == t['value'],
                'ne': variant != t['value'],
                'ge': variant >= t['value'],
                'le': variant <= t['value'],
            }[t['op']]
            for t in b.tests
            if t['kind'] == 'variant'
        )
    ]


_LOADS = {'lw': 4, 'lh': 2, 'lhu': 2, 'lb': 1, 'lbu': 1}


def indexed_load(image, call, reg, window=40):
    """How `reg` got its value at the call `call`, when it was read from a table
    indexed by a byte or half-word of memory (`lui/addiu base; lbu idx,F(x); sll
    idx,idx,k; addu t,base,idx; lw reg,0(t)`): {'table', 'stride', 'field', 'size'}
    or None. A straight read of the code just before the call; branches are
    ignored, the last definition of `reg` wins."""
    consts, scaled, addrs = {}, {}, {}
    found = None
    for at in range(call - 4 * window, call + 8, 4):
        if at not in image:
            continue
        i = image.at(at)
        n, d = i.name, _dest(i)
        load, new = None, None
        if n in _LOADS and i.rs in addrs:
            base, (field, shift) = addrs[i.rs]
            load = dict(table=(base + i.imm) & 0xFFFFFFFF, stride=1 << shift, field=field, size=_LOADS[n])
        elif n == 'lui':
            new = (consts, i.unsigned << 16)
        elif n in ('addiu', 'ori') and i.rs in consts:
            new = (consts, (consts[i.rs] + (i.imm if n == 'addiu' else i.unsigned)) & 0xFFFFFFFF)
        elif n in _LOADS and i.rs not in consts:
            new = (scaled, (i.imm, 0))
        elif n == 'sll' and i.rt in scaled:
            new = (scaled, (scaled[i.rt][0], scaled[i.rt][1] + i.shift))
        elif n == 'addu':
            for a, b in ((i.rs, i.rt), (i.rt, i.rs)):
                if a in consts and b in scaled:
                    new = (addrs, (consts[a], scaled[b]))
        if d is not None:
            consts.pop(d, None)
            scaled.pop(d, None)
            addrs.pop(d, None)
            if d == reg:
                found = load
        if new:
            new[0][d] = new[1]
    return found


def indexed_pages(exe, overlay, flow, read):
    """Bindings for the scripts a loader call takes from a table of script
    pointers indexed by an actor byte: slot k is the page that runs when the
    byte holds k. Entries are read while they are valid scripts."""
    out = []
    for call, register in flow.calls:
        image = flow.image(call)
        info = indexed_load(image, call, register) if image is not None else None
        if not info or info['stride'] != 4 or info['size'] != 4:
            continue
        for k in range(32):
            slot = info['table'] + 4 * k
            try:
                target = struct.unpack('<I', read(slot, 4))[0]
                if not BASE <= target < BASE + len(overlay):
                    break
                read_graph(read, target)
            except (ValueError, struct.error):
                break
            out.append(
                Binding(
                    target,
                    slot,
                    slot,
                    0,
                    target,
                    call,
                    register=register,
                    slot=slot,
                    selector=(info['field'], k),
                )
            )
    return out


_REDIRECTS = {}


def redirect_handler(exe, overlay, handler, slot):
    """The routine a dispatcher handler hands an actor of scene-record `slot` over to: the
    handler runs its setup in the emulator on a blank actor and the callback it leaves in
    actor +0x1C is the real one (Coal Mining Town's 0x8011D4E8 picks one of its miners from a
    table by slot). None when it keeps its own."""
    key = (handler, slot, len(overlay))
    if key in _REDIRECTS:
        return _REDIRECTS[key]
    found = None
    try:
        from psx.cpu import CPU

        cpu = CPU()
        cpu.mem.load(struct.unpack_from('<I', exe, 24)[0], exe[0x800:])
        cpu.mem.load(BASE, overlay)
        for target in _own_calls(overlay, handler):
            cpu.hooks[target] = lambda c: 0
        actor = 0x801E0000
        for k in range(0, 0x100, 4):
            cpu.mem.write(actor + k, 4, 0)
        cpu.mem.write(actor + 3, 1, slot & 0xFF)
        cpu.call(handler, (actor,), sp=0x801FF000, budget=200000)
        new = cpu.mem.read(actor + 0x1C, 4)
        if new != handler and not new & 3 and BASE <= new < BASE + len(overlay):
            found = new
    except Exception:
        found = None
    _REDIRECTS[key] = found
    return found


def handler_for(scene, instance):
    if instance.placement is not None:
        handler = instance.placement.handler
        try:
            exe = Path(scene.exe_path).read_bytes()
            overlay = Path(scene.overlay_path).read_bytes()
            real = redirect_handler(exe, overlay, handler, instance.placement.slot)
            # Only when the dispatcher itself has no page and the routine it calls does.
            own = lambda h: any(b.script >= BASE for b in discover(exe, overlay, h))
            if real and not own(handler) and own(real):
                return real
        except Exception:
            pass
        return handler
    if instance.pickup is not None and instance.pickup.chest:
        from game.simulation.actor_sim import CHEST_HANDLER

        return CHEST_HANDLER
    if instance.index in getattr(scene, 'event_handlers', {}):
        return scene.event_handlers[instance.index]
    world = getattr(scene, 'world', None)
    actors = getattr(world, 'actors', ())
    matching = [a.handler for a in actors if scene.handler_name(a.handler) in instance.label]
    return matching[0] if len(set(matching)) == 1 else None


def variant_for(scene, instance):
    """The selected NPC's authored identity, without guessing from its model."""
    variant = getattr(scene, 'event_variants', {}).get(getattr(instance, 'index', None))
    if variant is None:
        variant = getattr(getattr(instance, 'placement', None), 'slot', None)
    return variant


def _referenced(data, address, own_lo):
    """Whether anything but `own_lo` could still point at `address`.

    Conservative: any data word, or low-half immediate on a register a lui
    gave the high half anywhere before, counts."""
    low, highs = address & 0xFFFF, {9: address + 0x8000 >> 16, 13: address >> 16}
    lifted = set()  # (register, high half) some lui made
    for off in range(0, len(data) - 3, 4):
        if BASE + off == own_lo:
            continue
        w = struct.unpack_from('<I', data, off)[0]
        if w == address:
            return True
        if w >> 26 == 15:
            lifted.add((w >> 16 & 31, w & 0xFFFF))
        if (
            w >> 26 in (9, 13)
            and w & 0xFFFF == low
            and EVENT_START - BASE > off
            and (w >> 21 & 31, highs[w >> 26]) in lifted
        ):
            return True
    return False


def _allocate(data, size, current, current_size, own_lo):
    """Where in the event region a script of `size` bytes goes."""
    if (
        current is not None
        and EVENT_START <= current < EVENT_END
        and size <= current_size
        and not _referenced(data, current, own_lo)
    ):
        return current
    region = data[EVENT_START - BASE : EVENT_END - BASE]
    last = max((n for n, b in enumerate(region) if b), default=None)
    # The last record may end in zero operands; leave a full record's gap.
    at = EVENT_START if last is None else (EVENT_START + last + 24 + 7) & ~7
    if at + size > EVENT_END:
        raise ValueError(_tr('The event extension region is full.'))
    return at


def _reads(i, reg):
    if i.name in ('lui', 'j', 'jal') or i.name is None:
        return False
    if i.word >> 26 == 0:
        return reg in (i.rs, i.rt)
    if i.name in ('beq', 'bne') or i.name in ('sb', 'sh', 'sw', 'swl', 'swr'):
        return reg in (i.rs, i.rt)
    return i.rs == reg


def _scratch_dies(read, hi_at, lo_at, base, reg):
    """Whether a `lui base` only feeds the `addiu reg, base` at lo_at.

    Straight-line check: between them nothing else reads `base`, and after it `base` is rewritten
    (or clobbered by a call) before any other read or branch. If base == reg, the pointer register
    is the target.
    """
    from psx.mips import Instruction

    if base == reg:
        return True
    at = hi_at + 4
    for _ in range(24):
        i = Instruction(at, struct.unpack('<I', read(at, 4))[0])
        if at != lo_at:
            if _reads(i, base):
                return False
            if _dest(i) == base:
                return at > lo_at
            if i.name == 'jal' and at > lo_at and base in CALLER_SAVED:
                return True
            if i.name in ('j', 'jr', 'jalr', 'beq', 'bne', 'blez', 'bgtz', 'bltz', 'bgez'):
                if at < lo_at:
                    return False
                # The delay slot runs first; after it the scratch register must not be used.
                slot = Instruction(at + 4, struct.unpack('<I', read(at + 4, 4))[0])
                if _reads(slot, base):
                    return False
                return _dest(slot) == base or (i.name == 'jal' and base in CALLER_SAVED)
        at += 4
    return False


def stage(exe, overlay, binding, commands):
    """Copy a script into the event region and rebind this call site."""
    _verify_layout(exe, overlay)
    read = reader(exe, overlay)
    if binding.table or binding.slot is not None:
        return _stage_table(read, overlay, binding, commands)
    if (
        struct.unpack('<I', read(binding.hi_at, 4))[0] != binding.hi_word
        or struct.unpack('<I', read(binding.lo_at, 4))[0] != binding.lo_word
    ):
        raise ValueError(_tr('The event binding changed; reopen Events before saving.'))
    if binding.hi_at < BASE or binding.lo_at < BASE:
        raise ValueError(_tr('Resident shared bindings are read-only.'))
    hi, lo = binding.hi_word, binding.lo_word
    if hi >> 26 != 15 or lo >> 26 not in (9, 13):
        raise ValueError(_tr('Unverified script pointer instructions.'))
    reg = binding.register
    base = (hi >> 16) & 31
    if (
        (lo >> 21) & 31 != base
        or (lo >> 16) & 31 != reg
        or not _scratch_dies(read, binding.hi_at, binding.lo_at, base, reg)
    ):
        raise ValueError(_tr('This shared pointer materialization cannot yet be redirected safely.'))
    size = sum(len(c.raw) for c in commands)
    try:
        current_size = sum(len(c.raw) for c in read_graph(read, binding.script))
    except ValueError:
        current_size = 0
    out = bytearray(overlay)
    if len(out) > EVENT_END - BASE:
        raise ValueError(_tr('The area file extends past the free RAM window.'))
    if len(out) < EVENT_START - BASE:
        out.extend(bytes(EVENT_START - BASE - len(out)))
    address = _allocate(out, size, binding.script, current_size, binding.lo_at)
    payload = compile_graph(commands, address)
    if address == binding.script:
        out[address - BASE : address - BASE + current_size] = bytes(current_size)
    end = address - BASE + len(payload)
    if len(out) < end:
        out.extend(bytes(end - len(out)))
    out[address - BASE : end] = payload
    high = (address + 0x8000) >> 16 if lo >> 26 == 9 else address >> 16
    if binding.shared_hi and high != hi & 0xFFFF:
        raise ValueError(
            _tr(
                'This call site shares its high address half with another script, and the new location needs a different one.'
            )
        )
    struct.pack_into('<I', out, binding.hi_at - BASE, (hi & 0xFFFF0000) | (high & 0xFFFF))
    struct.pack_into('<I', out, binding.lo_at - BASE, (lo & 0xFFFF0000) | (address & 0xFFFF))
    return bytes(out)


def _stage_table(read, overlay, binding, commands):
    """stage() for a script reached through a table word: copy it into the
    event region and point that one word at the copy."""
    if binding.lo_at < BASE or struct.unpack('<I', read(binding.lo_at, 4))[0] != binding.script:
        raise ValueError(_tr('The conversation table changed; reopen Events before saving.'))
    size = sum(len(c.raw) for c in commands)
    try:
        current_size = sum(len(c.raw) for c in read_graph(read, binding.script))
    except ValueError:
        current_size = 0
    out = bytearray(overlay)
    if len(out) > EVENT_END - BASE:
        raise ValueError(_tr('The area file extends past the free RAM window.'))
    if len(out) < EVENT_START - BASE:
        out.extend(bytes(EVENT_START - BASE - len(out)))
    address = _allocate(out, size, binding.script, current_size, binding.lo_at)
    payload = compile_graph(commands, address)
    if address == binding.script:
        out[address - BASE : address - BASE + current_size] = bytes(current_size)
    end = address - BASE + len(payload)
    if len(out) < end:
        out.extend(bytes(end - len(out)))
    out[address - BASE : end] = payload
    struct.pack_into('<I', out, binding.lo_at - BASE, address)
    return bytes(out)


# Request conversation (13) with handler 0: f_UpdateScriptActorConversationState
# calls 0x800713F8, which loads script table[request] (table = the word at
# CONVERSATION_TABLES[area byte 0x800BF870]) through the 0x80040CDC loader with
# animation table 0x8001B860. Only one area has such a table: A00.
CONVERSATION_TABLES = 0x800A4BBC
CONVERSATION_ANIMATIONS = 0x8001B860

# f_ConfigureScriptActorConversation(handler, request, flags) and its
# explicit-offset form, as NPC code calls them directly.
CONFIGURE_CONVERSATION = (0x80070724, 0x8007074C)
QUEUE_MESSAGES = {
    0x8004EA94: 'system',
    0x8004EA0C: 'item',
    0x8004F738: 'popup',
}  # f_Queue{Resource,Item,Popup}Message
BEGIN_INTERACTION_AUDIO = 0x80042354  # f_BeginScriptedInteractionAudio(mode, cue)
# f_HandleAreaScriptActor: the actor for conversations started by area code
# (f_UpdateFishermensTownProgressTriggers) and not by an NPC.
AREA_SCRIPT_ACTOR = 0x80071A3C
# Requests per area: A00's table (0x80149E50) runs up to its area
# conversation-handler table (0x80149E74), nine slots.
CONVERSATION_COUNT = {0: 9}


def native_requests(exe, overlay, handler):
    """[(conversation handler, request)] a native handler configures with
    constant arguments (a0, a1) on any path."""
    flow = Flow(exe, overlay, handler)
    out = []
    for call in flow.conversation_calls:
        handlers = {v[0] & 0xFF for v in flow.after(4, call + 4) if v and v[1] is None}
        requests = {v[0] & 0xFF for v in flow.after(5, call + 4) if v and v[1] is None}
        out.extend((h, r) for h in sorted(handlers) for r in sorted(requests))
    return sorted(set(out))


def native_music(exe, overlay, handler):
    """Conversation-music cues this handler's native code starts
    (f_BeginScriptedInteractionAudio with a constant cue), sorted."""
    flow = Flow(exe, overlay, handler)
    cues = set()
    for call in flow.music_calls:
        for v in flow.after(5, call + 4):
            if v and v[1] is None:
                cues.add(v[0] & 0xFF)
    return sorted(cues)


def conversations(exe, overlay, area, pages, requests=()):
    """Bindings for the conversation scripts that `pages` (lists of
    Commands) request through handler 0, or `requests` (request IDs native
    code asks handler 0 for), in order, deduplicated."""
    if area != 0:
        return []
    read = reader(exe, overlay)
    try:
        table = struct.unpack('<I', read(CONVERSATION_TABLES, 4))[0]
    except ValueError:
        return []
    out, seen = [], set()
    pending = [r for r in requests] + [c for nodes in pages for c in nodes]
    while pending:
        c = pending.pop(0)
        if isinstance(c, int):
            request = c
        else:
            o = c.operands
            if c.opcode != 13 or o[0] & 0xFF != 0:
                continue
            request = o[1]
        if not 0 <= request < 0x80 or request in seen:
            continue
        seen.add(request)
        slot = table + request * 4
        try:
            target = struct.unpack('<I', read(slot, 4))[0]
            if not BASE <= target < BASE + len(overlay):
                continue
            nodes = read_graph(read, target)
        except ValueError:
            continue
        out.append(
            Binding(
                target,
                slot,
                slot,
                0,
                target,
                slot,
                register=-1,
                animations=CONVERSATION_ANIMATIONS,
                table=True,
                request=request,
            )
        )
        pending.extend(nodes)  # a conversation may request another
    return out


# --- why a page runs: the native branches that lead to its loader call ---

# Actor bytes used by handlers that have a name (the actor is a0 / s-registers).
ACTOR_FIELDS = {
    0x03: N_('variant (scene record)'),
    0x5E: 'behaviour',
    0x60: N_('item it hands back'),
    0x04: 'state',
    0x05: 'phase',
    0x06: 'step',
    0x07: 'sub-step',
    0x2B: 'item contact',
    0x70: 'script state',
    0x7A: N_('dialogue selector'),
    0xBF: N_('conversation handler'),
}
# What a test on such a byte means, in words: (what it reads, relation, value) -> sentence.
_PLAIN = {
    ('NPC item contact', '==', 2): N_("an item was used on this NPC"),
    ('NPC item contact', '!=', 2): N_("no item was used on this NPC"),
    ('NPC item contact', '==', 3): N_('this NPC is in its other contact state (3)'),
    ('NPC item contact', '==', 0): N_("this NPC was not changed"),
    ('NPC script state', '==', 255): N_('no script is running on this NPC (the last one has finished)'),
    ('NPC script state', '!=', 255): N_('a script is running on this NPC'),
    ('NPC script state', '==', 0): N_('this NPC’s script is between commands'),
    ('NPC script state', '!=', 0): N_('this NPC’s script is not between commands'),
}
GLOBALS = {
    0x800BF870: 'area',
    0x800BF817: 'interior',
    0x800BF816: N_('weaponless interior'),
    0x800BF80E: N_('Tomba cutscene control'),
    0x800BF830: N_('conversation request'),
    0x800BF831: N_('conversation flags'),
}
_BUILD = game_build.Addresses(
    globals(),
    main=(
        'BASE',
        'LOAD_SCRIPT',
        'CALLBACKS',
        'KNOWN_CALLBACKS',
        'EVENT_STATES',
        'AREA_PROGRESS',
        'INVENTORY',
        'EVENT_NAMES',
        'USING_ITEM',
        'LAST_USED_ITEM',
        'CONVERSATION_TABLES',
        'CONVERSATION_ANIMATIONS',
        'CONFIGURE_CONVERSATION',
        'BEGIN_INTERACTION_AUDIO',
        'AREA_SCRIPT_ACTOR',
    ),
    keyed=('LOADERS', 'QUEUE_MESSAGES', 'GLOBALS'),
)
_COND = {
    'beq': ('==', '!='),
    'bne': ('!=', '=='),
    'blez': ('<= 0', '> 0'),
    'bgtz': ('> 0', '<= 0'),
    'bltz': ('< 0', '>= 0'),
    'bgez': ('>= 0', '< 0'),
}
_symbols = None


def _symbol(address):
    global _symbols
    if _symbols is None:
        _symbols = {}
        try:
            import json
            from pathlib import Path as _P

            path = _P(resources.bundled('decomp', 'symbols_us.json'))
            for name, value in json.loads(path.read_text(encoding='utf-8')).items():
                if isinstance(value, list) and len(value) == 2:
                    _symbols[value[1]] = name
        except (OSError, ValueError):
            pass
    build = game_build.current()
    # Overlays share their addresses, so elsewhere only a MAIN.EXE routine can be told by address.
    us = address if build.identity else build.us(address) if address < build.overlay_base else None
    return _symbols.get(us, f'0x{address:08X}')


def _global(address):
    if EVENT_STATES <= address < EVENT_STATES + 0x100:
        return event_label(address - EVENT_STATES)
    if INVENTORY <= address < INVENTORY + 0x100:
        return _tr('count of {0}').format(item_label(address - INVENTORY))
    if AREA_PROGRESS <= address < AREA_PROGRESS + 0x100:
        return _tr('progress {0}').format(address - AREA_PROGRESS)
    return GLOBALS.get(address, _tr('game byte 0x{0:08X}').format(address))


def _describe(flow, image, reg, at, depth=0):
    """The value of register `reg` just before `at`: a constant, a named actor byte or global, or a
    call's result. Found by reading straight code backwards.
    """
    if reg == 0:
        return 0
    if depth > 3:
        return _carried(flow, reg, at)
    lui = None
    for back in range(1, 16):
        a = at - back * 4
        if a not in image:
            break
        i = image.at(a)
        if i.name in ('j', 'jr') and back > 1:
            break
        if i.name == 'jal' and reg in CALLER_SAVED:
            return f'{_symbol(i.target)}()' if reg == 2 else '?'
        if _dest(i) != reg:
            continue
        if i.name in ('addiu', 'ori') and i.rs == 0:
            return i.imm if i.name == 'addiu' else i.unsigned
        if i.name == 'lui':
            return i.unsigned << 16
        if i.name in ('addu', 'or') and 0 in (i.rs, i.rt):
            return _describe(flow, image, i.rt if i.rs == 0 else i.rs, a, depth + 1)
        if i.name in ('lb', 'lbu', 'lh', 'lhu', 'lw'):
            base = _describe(flow, image, i.rs, a, depth + 1)
            if isinstance(base, int) and base & 0x80000000:
                return _global((base + i.imm) & 0xFFFFFFFF)
            if i.rs in (4, 16, 17, 18, 19):
                name = ACTOR_FIELDS.get(i.imm)
                if name is None:
                    return _tr('NPC byte {0}').format(i.imm)
                if name.startswith('variant'):
                    return _tr('actor {0}').format(name)
                if name in ('item contact', 'script state'):
                    return f'NPC {name}'
                return (
                    _tr('NPC {0} counter').format(name)
                    if name in ('state', 'phase', 'step', 'sub-step', 'control')
                    else _tr('actor {0}').format(name)
                )
            return '?'
        if i.name == 'addiu':
            base = _describe(flow, image, i.rs, a, depth + 1)
            return (base + i.imm) & 0xFFFFFFFF if isinstance(base, int) else '?'
        if i.name == 'andi':
            return f'({_describe(flow, image, i.rs, a, depth + 1)} & 0x{i.unsigned:X})'
        if i.name in ('slti', 'sltiu'):
            return f'({_describe(flow, image, i.rs, a, depth + 1)} < {i.imm})'
        return '?'
    return _carried(flow, reg, at)


def _carried(flow, reg, at):
    """A constant `reg` holds on every path into `at` (set earlier in the routine, out of the short
    window read above), else '?'."""
    try:
        values = flow.before(reg, at, 0, set())
    except (RecursionError, KeyError):
        return '?'
    known = {v[0] for v in values if v is not None and v[1] is None and v[2] is None}
    if values and len(known) == 1 and all(v is not None and v[1] is None and v[2] is None for v in values):
        return known.pop()
    return '?'


def _shown(value):
    return (
        f'{value}'
        if isinstance(value, int) and -256 <= value <= 255
        else (f'0x{value & 0xFFFFFFFF:X}' if isinstance(value, int) else value)
    )


def _branch_text(flow, image, b, taken):
    yes, no = _COND[b.name]
    rel = yes if taken else no
    left = _describe(flow, image, b.rs, b.address)
    if b.name in ('beq', 'bne'):
        right = _describe(flow, image, b.rt, b.address)
        if right == 0 and isinstance(left, str) and left.startswith('(') and left.endswith(')'):
            inner = left[1:-1]
            return inner if rel == '!=' else f'not {inner}'
        if right == 0 and isinstance(left, str) and left.endswith('()'):
            return f'{left} {_tr("returns non-zero") if rel == "!=" else "returns 0"}'
        if isinstance(left, str) and left.startswith('count of ') and right == 0 and rel in ('==', '!='):
            return _tr('Tomba {0} {1}').format(_tr("has no") if rel == "==" else "has", left[9:])
        if (
            isinstance(left, str)
            and left.startswith('event ')
            and isinstance(right, int)
            and rel in ('==', '!=')
        ):
            state = event_value(right)
            return f'{left} {"is" if rel == "==" else _tr("is not")} {state}'
        plain = _PLAIN.get((left, rel, right)) if isinstance(left, str) else None
        if plain:
            return plain
        return f'{_shown(left)} {rel} {_shown(right)}'
    return f'{_shown(left)} {rel}'


def page_conditions(exe, overlay, handler, caller, merges=48, flow=None, memo=None):
    """The native tests that hold whenever a page's loader call is reached,
    nearest first: each conditional branch and jump-table case crossed on
    the way back from the call. Where paths merge, only the tests every
    incoming path makes are kept; a path through a loop adds nothing."""
    flow = flow or Flow(exe, overlay, handler)
    memo = {} if memo is None else memo  # may be shared by calls for several pages of one handler

    def step(p, at):
        image = flow.image(p)
        if image is None or p - 4 not in image:
            return None
        b = image.at(p - 4)
        if b.name in _COND and b.target is not None:
            return _branch_text(flow, image, b, at == b.target)
        if b.name == 'jr' and b.rs != 31:
            targets = flow._table(image, b.address, b.rs)
            cases = [k for k, t in enumerate(targets) if t == at]
            bound = next(
                (
                    image.at(b.address - n * 4)
                    for n in range(1, 16)
                    if image.at(b.address - n * 4).name == 'sltiu'
                ),
                None,
            )
            index = _describe(flow, image, bound.rs, bound.address) if bound else '?'
            if cases:
                return f'{_shown(index)} == {cases[0]}' if len(cases) == 1 else f'{_shown(index)} in {cases}'
        return None

    def back(at, budget, visiting):
        """Tests on every path into `at` (a list, nearest first)."""
        if at in memo:
            return memo[at]
        if budget <= 0 or at in visiting:
            return None  # loop / too deep: no claim
        visiting = visiting | {at}
        found = []
        while True:
            preds = flow.preds.get(at, ())
            if not preds:
                break  # the handler's entry
            if len(preds) == 1:
                p = preds[0][0]
                if p in visiting:
                    return None
                t = step(p, at)
                if t:
                    found.append(t)
                at = p
                visiting = visiting | {at}
                continue
            paths = []
            for p, _call in preds:
                t = step(p, at)
                rest = back(p, budget - 1, visiting)
                if rest is None:
                    continue  # a loop edge: ignore it
                paths.append(([t] if t else []) + rest)
            if paths:
                common = [t for t in paths[0] if all(t in other for other in paths[1:])]
                found.extend(dict.fromkeys(common))
            break
        memo[at] = found
        return found

    return _tidy(back(caller, merges, frozenset()) or [])


_WORDS = {
    '==': 'is',
    '!=': N_('is not'),
    '<=': N_('is at most'),
    '>=': N_('is at least'),
    '<': N_('is below'),
    '>': N_('is above'),
}


def plain_condition(text):
    """A condition line in words for display: 'NPC step counter == 0' reads
    'NPC step counter is 0'. The strings the editor reasons about keep their symbols."""
    import re

    m = re.match(r'^(.*?) (<= 0|> 0)$', text)
    if m:
        return f'{m.group(1)} is {_tr("0 or less") if m.group(2) == "<= 0" else _tr("more than 0")}'
    m = re.match(r'^(.*?) (==|!=|<=|>=|<|>) (.+)$', text)
    if m and not m.group(1).startswith('not '):
        return f'{m.group(1)} {_WORDS[m.group(2)]} {m.group(3)}'
    m = re.match(r'^(.*?) in (\[.*\])$', text)
    if m:
        return _tr('{0} is one of {1}').format(m.group(1), m.group(2))
    return text


def progress_writers(scene, exe, overlay):
    """{progress index: [(entity, page, row, text)]}: every script row in the
    area that sets an area-progress byte (commands 4 and 12). Native handler
    code that writes progress itself is not covered."""
    read = reader(exe, overlay)
    done, out = {}, {}
    for inst in scene.instances:
        try:
            handler = handler_for(scene, inst)
        except Exception:
            handler = None
        if not handler or handler in done:
            continue
        done[handler] = inst.label
        try:
            bindings = discover(exe, overlay, handler)
        except Exception:
            continue
        for page, b in enumerate(bindings, 1):
            try:
                nodes = read_graph(read, b.script)
            except ValueError:
                continue
            for row, c in enumerate(nodes, 1):
                if c.opcode == 12:
                    index = c.operands[1]
                elif c.opcode == 4:
                    index = c.operands[0]
                else:
                    continue
                out.setdefault(index, []).append((inst.label, page, row, summary(c)))
    return out


def facing(source, target):
    """Game yaw (4096 = 360) from `source` to `target`, both (x, height,
    depth): ratan2(source depth - target depth, target x - source x)."""
    import math

    return int(round(math.atan2(source[2] - target[2], target[0] - source[0]) * 4096 / (2 * math.pi))) & 0xFFF


def turn_plan(c, positions):
    """What a turn command (31, 59) turns, as the game's own routines work
    it out: [(who, target yaw, step per tick)], who being 'self', 'zippo' or
    'tomba'. `positions` maps those names to (x, height, depth) or None; a
    turn that needs a position that is not known is left out. A step below 1
    turns at once."""
    o = c.operands
    who = 'zippo' if o[0] & 0x8000 else 'self'
    here = positions.get(who)
    if c.opcode == 31:
        mode, step = o[0] & 0x7FFF, o[1]
        if mode == 0:
            target = o[2] & 0xFFF
        elif mode in (1, 2, 3):
            ref = positions.get('tomba' if mode in (1, 2) else 'self')
            if here is None or ref is None:
                return []
            target = (facing(here, ref) - (0x800 if mode == 2 else 0) + o[2]) & 0xFFF
        elif mode == 10:
            if here is None:
                return []
            target, step = facing(here, (o[1], 0, o[2])), 0x100
        else:
            return []
        return [(who, target, step)]
    if c.opcode == 58:
        # f_RunScriptedActorFaceTombaSequence: the actor (0x8000 = Zippo) turns to Tomba and Tomba to it, 0x100 a tick.
        tomba = positions.get('tomba')
        if here is None or tomba is None:
            return []
        return [(who, facing(here, tomba), 0x100), ('tomba', facing(tomba, here), 0x100)]
    if c.opcode == 59:
        step = o[0] & 0x7FFF
        point = positions.get('self') if step == 0 else (o[1], 0, o[2])
        step = step or 0x100
        if point is None:
            return []
        out = []
        if here is not None:
            out.append((who, facing(here, point), step))
        if positions.get('tomba') is not None:
            out.append(('tomba', facing(positions['tomba'], point), step))
        return out
    return []


def variant_allows(conditions, variant):
    """Whether an actor whose scene record's variant byte is `variant` can
    pass the 'actor variant (scene record)' tests among a page's conditions.
    Other tests are not judged here."""
    import ast
    import re

    for text in conditions:
        m = re.match(r'actor variant \(scene record\) (==|!=|<=|>=|<|>|in) (.+)$', text)
        if not m:
            continue
        op, rest = m.groups()
        try:
            if op == 'in':
                ok = variant in ast.literal_eval(rest)
            else:
                n = int(rest, 0)
                ok = {
                    '==': variant == n,
                    '!=': variant != n,
                    '<=': variant <= n,
                    '>=': variant >= n,
                    '<': variant < n,
                    '>': variant > n,
                }[op]
        except (ValueError, SyntaxError):
            continue
        if not ok:
            return False
    return True


def _own_calls(overlay, handler):
    """The `jal` targets in the handler's own body (not in what it calls)."""
    from psx.mips import Image

    image = Image(overlay, BASE)
    farthest, out, at = handler, [], handler
    for _ in range(2000):
        if at not in image:
            break
        i = image.at(at)
        if i.name == 'jal':
            out.append(i.target)
        if (
            i.name in ('beq', 'bne', 'blez', 'bgtz', 'bltz', 'bgez', 'j')
            and i.target is not None
            and i.target >= at
        ):
            farthest = max(farthest, i.target)
        if i.name == 'jr' and i.rs == 31 and at + 8 > farthest:
            break
        at += 4
    return sorted(set(out))


def pages_for_slot(exe, overlay, handler, slot):
    """The loader calls of the routines this handler uses for an NPC of scene-record slot `slot`, or
    None if that cannot be worked out.

    The handler runs in the emulator with the actor in its running state, and each routine it calls
    is noted and skipped. The pages are those found in these routines, including one that serves
    every NPC alike.
    """
    from psx.cpu import CPU

    main = struct.unpack_from('<I', exe, 24)[0]
    cpu = CPU()
    cpu.mem.load(main, exe[0x800:])
    cpu.mem.load(BASE, overlay)
    hits = []
    for target in _own_calls(overlay, handler):
        cpu.hooks[target] = lambda c, t=target: (hits.append(t), 0)[1]
    actor = 0x801E0000
    cpu.mem.write(actor + 3, 1, slot & 0xFF)
    cpu.mem.write(actor + 4, 1, 1)
    try:
        cpu.call(handler, (actor,), sp=0x801FF000, budget=200000)
    except Exception:
        return None
    routines = [t for t in hits if BASE <= t < BASE + len(overlay)]
    if not routines:
        return None
    callers = set()
    for routine in routines:
        try:
            callers.update(b.caller for b in discover(exe, overlay, routine))
        except (ValueError, IndexError):
            continue
    return callers


def native_music_sites(exe, overlay, handler):
    """[(address, cue)]: the instruction that sets the conversation-music cue
    (register a1) before each call of f_BeginScriptedInteractionAudio in this
    handler's code - where the cue can be changed in place. It may load the
    number itself or copy it from the mode register; either is rewritten as
    `addiu a1, zero, cue`, the same size."""
    flow = Flow(exe, overlay, handler)
    out = []
    for call in flow.music_calls:
        image = flow.image(call)
        values = [v for v in flow.after(5, call + 4) if v and v[1] is None and v[2] is None]
        if len(values) != 1:
            continue
        for back in range(0, 9):
            at = call + 4 - back * 4
            if at not in image:
                break
            if _dest(image.at(at)) == 5:
                out.append((at, values[0][0] & 0xFF))
                break
            if image.at(at).name in ('jal', 'jr', 'j') and at != call:
                break
    return sorted(set(out))


def native_messages(exe, overlay, handler):
    """[(kind, number)] of the messages this handler's code queues with a
    constant number ('system' = the resident System table, 'item' = an item
    message, 'popup'), sorted."""
    flow = Flow(exe, overlay, handler)
    out = set()
    for call, kind in flow.message_calls:
        for v in flow.after(4, call + 4):
            if v and v[1] is None:
                out.add((kind, v[0] & 0xFFFF))
    return sorted(out)


def native_selectors(exe, overlay, handler):
    """[(value, address, conditions)]: every constant the handler's code
    stores into the actor's dialogue selector (+0x7A) - the entry a
    'runtime-selected' Show text uses - with the tests that hold there."""
    flow = Flow(exe, overlay, handler)
    out = []
    for at in sorted(flow.seen):
        image = flow.image(at)
        i = image.at(at) if image is not None else None
        if i is None or i.name not in ('sb', 'sh') or i.imm != 0x7A:
            continue
        values = [(0, None, None)] if i.rt == 0 else flow.before(i.rt, at, 0, set())
        for v in values:
            if v and v[1] is None and v[2] is None:
                out.append((v[0] & 0xFF, at, page_conditions(exe, overlay, handler, at)))
    return sorted(set((v, a, tuple(c)) for v, a, c in out))


def _tidy(conditions):
    """Readable: 'not x < 2' as 'x >= 2', and a jump table's bound check
    ('x < 5') dropped where its exact case ('x == 3') is already there."""
    import re

    out = []
    for c in conditions:
        m = re.fullmatch(r'not (.+) < (-?\d+)', c)
        out.append(f'{m.group(1)} >= {m.group(2)}' if m else c)
    exact = {re.match(r'(.+) (==|in) ', c).group(1) for c in out if re.match(r'(.+) (==|in) ', c)}
    return [
        c
        for c in out
        if not (re.fullmatch(r'(.+) < -?\d+', c) and re.fullmatch(r'(.+) < -?\d+', c).group(1) in exact)
    ]


def sound_calls(text):
    """[(sound ID, pitch offset, volume offset)] of the f_PlaySoundEffect calls in a C listing."""
    import ast
    import re

    def number(word):
        word = word.strip()
        try:
            value = ord(ast.literal_eval(word)) if word.startswith("'") else int(word, 0)
        except (ValueError, SyntaxError, TypeError):
            return 0  # a variable: no offset
        return (value + 128 & 255) - 128

    calls = []
    for sound, pitch, volume in re.findall(
        r"f_PlaySoundEffect\(\s*(0x[0-9a-fA-F]+|\d+)\s*,([^,]+),([^)]+)\)", text
    ):
        call = (int(sound, 0) & 255, number(pitch), number(volume))
        if call not in calls:
            calls.append(call)
    return calls
