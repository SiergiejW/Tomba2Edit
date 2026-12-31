"""Display-only C annotations. Never change line numbers used by the asset links."""

import re

from game.native_code import code_index, local_names

# Only annotate a literal occupying the entire indicated argument. The same number
# can mean a sound, a model, a menu entry or just a count in the same statement.
_IDS = {
    **code_index.ASSET_CALLS,
    'f_SetTombaAnimation': (1, 'Tomba animation'),
    'f_SetTombaHeadAndHandModels': (1, 'Tomba animation'),
    'f_StartActorSkeletalAnimation': (2, 'Animation'),
    'f_StartActorSkeletalAnimationBlend': (2, 'Animation'),
    'f_SetTrolleyActorAnimation': (1, 'Animation'),
    'f_PlaySoundEffectWithPitchOffset': (0, 'Sound effect'),
    'f_SpawnFlaggedTransientEffectAtFixedPosition': (0, 'Effect'),
    'f_SpawnTransientEffectAtShortPosition': (0, 'Effect'),
    'f_QueueResourceMessage': (0, 'Message'),
    **dict.fromkeys(('f_StartEvent', 'f_UpdateEvent', 'f_GetEventAPReward'), (0, 'Event')),
    **dict.fromkeys((
        'f_AddInventoryQuantity', 'f_AddItemWithMessage', 'f_AddItemWithoutMessage',
        'f_RemoveItemWithMessage', 'f_RemoveItemWithoutMessage', 'f_RemoveItemWithAltMessage',
        'f_QueueItemMessage', 'f_QueueItemMessageMode0', 'f_QueueItemMessageMode3',
        'f_CompactInventoryAfterRemoval', 'f_SetEquippedBackItemActor',
    ), (0, 'Item')),
}
_PREFIX = {'Sound effect': 'SFX', 'Animation': 'ANIM', 'Tomba animation': 'TOMBA_ANIM'}
_FIELD = re.compile(r'field\d*_0x([0-9a-f]+)$')
_PLAYER = {
    0x5F: 'side_contact_flags',
    0x60: 'push_animation_enabled',
    0x96: 'skid_blend_ticks',
    0x145: 'airborne_phase',
    0x146: 'weapon_attack_state',
    0x149: 'movement_direction_flags',
}
_STORAGE = re.compile(r'(stack0x|register0x|sRam)([0-9a-f]{8})$')
_SLICE = re.compile(r'_(\d+)_(\d+)_$')
_ACTOR = {
    **local_names.ACTOR,
    0x2C: 'fixed_x', 0x30: 'fixed_y', 0x34: 'fixed_z',
}
_CONSTANT = re.compile(r'(0[xX][\da-fA-F]+|[0-9]+)[uUlL]*$')

# f_UpdateTombaActionState dispatches the US player enum to these handlers.
_ACTIONS = {
    '01': 'GROUND_MOVEMENT', '02': 'JUMP', '04': 'HANG', '05': 'GROUND_ATTACK',
    '06': 'AIR_ATTACK', '07': 'LEDGE_HANG', '08': 'SWING', '09': 'HANG_ATTACK',
    '0C': 'UPWARD_PLANE', '0D': 'DOWNWARD_PLANE', '0E': 'COMPOUND_CONTACT_JUMP',
    '0F': 'DIRECTED_CONTACT', '13': 'DAMAGE_KNOCKBACK', '14': 'CLIMB',
    '15': 'AREA_CLIMB', '16': 'SWINGING_PLATFORM_CLIMB', '1C': 'PIG_SUIT_BOUNCE',
    '25': 'START_NPC_CONVERSATION', '38': 'LAUGHING', '39': 'CRYING',
}
_ENUM = {
    **{f'STATE_{key}_UNRESOLVED': name for key, name in _ACTIONS.items()},
    'SUPPORT_ATTACHMENT_19': 'GRAPPLE',
    'STATE_32_SHARED_WITH_05': 'ALTERNATE_GROUND_ATTACK',
    'AREA_SPECIFIC_18': 'SHED_OR_WATER_ACTION', 'AREA_SPECIFIC_1A': 'FROZEN_STRUGGLE',
    'AREA_SPECIFIC_1D': 'AREA_SWIMMING', 'OVERLAY_ACTION_29': 'SCRIPTED_DROP',
    'OVERLAY_ACTION_2A': 'SWIM_PLANE_SWITCH', 'OVERLAY_ACTION_2B': 'SWIM_PLANE_TRANSITION',
    'OVERLAY_ACTION_2C': 'SWIM_SCENE_ENTRY', 'OVERLAY_ACTION_33': 'ICE_SLIDE_OR_TOWER_ROCK',
    'OVERLAY_ACTION_34': 'CONTACT_SLIDE', 'OVERLAY_ACTION_35': 'ICE_SLIDE',
    'OVERLAY_ACTION_36': 'SLIDE_JUMP', 'OVERLAY_ACTION_37': 'STEERED_ICE_SLIDE',
    'OVERLAY_ACTION_3B': 'EVIL_PIG_DOOR_TRANSITION',
}
_ID_VARS = {'item_id': 'Item', 'event_id': 'Event', 'sound_id': 'Sound effect',
            'effect_id': 'Effect', 'packed_effect_id': 'Effect', 'model_id': 'Model',
            'animation_id': 'Animation', 'message_id': 'Message', 'src_CurrentArea': 'Area'}
_ESCAPES = {f"'\\{letter}'": i for i, letter in enumerate('abtnvfr', 7)}
_COMMAND_RESULTS = ('SCRIPT_WAIT', 'SCRIPT_FINISH', 'SCRIPT_FALL_THROUGH', 'SCRIPT_JUMP')
_INLINE = {
    'inl_9C48': 'inline_SetTrolleyActorAnimation',
    'inl_4e18': 'inline_PickRanchPigAttackStep',
    'inl_C8AC': 'inline_SpawnBallSnowTrail',
    'inl_C9E0': 'inline_TestBallWallContact',
    'inl_CA80': 'inline_BreakBallOnWall',
    'inl_CA80_af9c': 'inline_BreakBallOnWall',
    'inl_CA80_92e2': 'inline_BreakBallOnWall',
}


def _source_locals(taken):
    """K&R arguments and inner-scope temporaries outside the flow reader's declarations."""
    aliases = {}
    if '_SsContDataEntry' in taken:
        aliases.update(arg0='sequence_id', arg1='track_index', arg2='control_value')
    if '_SsSeqPlay' in taken:
        aliases['var_s0'] = 'accumulated_delta'
    if 'SpuClearReverbWorkArea' in taken:
        aliases['var_s3'] = 'clear_pending'
    if 'M2C_FIELD' in taken and 'rcos' in taken and 'rsin' in taken:
        aliases.update(temp_s0='contact_offset_x', temp_lo='scaled_contact_offset_z')
    return {k: v for k, v in aliases.items() if v not in taken}


def _literal(token):
    if token in _ESCAPES:
        return _ESCAPES[token]
    match = _CONSTANT.fullmatch(token)
    if match:
        return int(match[1], 16 if match[1].lower().startswith('0x') else 10)
    if token == r"'\0'":
        return 0
    if re.fullmatch(r"'\\x[0-9a-fA-F]{1,2}'", token):
        return int(token[3:-1], 16)
    return None


def _constant(kind, value, labeler):
    title = labeler(kind, value) if labeler else None
    if not title and kind == 'Tomba animation':
        from formats.animation.sequences import TOMBA_CLIP_NAMES

        title = TOMBA_CLIP_NAMES.get(value)
    if not labeler and kind in ('Event', 'Item'):
        from game.events import event_script

        title = event_script._names[kind.lower() + 's'].get(value)
    prefix = _PREFIX.get(kind, kind.upper().replace(' ', '_'))
    label = re.sub('[^A-Za-z0-9]+', '_', title or '').strip('_').upper()
    return f'{prefix}_{label}_{value}' if label else f'{prefix}_{value}'


def _arguments(tokens, opening):
    """Bounds of the top-level arguments, including nested expressions and casts."""
    start, depth = opening + 1, 0
    for i in range(start, len(tokens)):
        t = tokens[i]
        if not depth and t in (',', ')'):
            yield start, i
            start = i + 1
            if t == ')':
                break
        elif t in ('(', '['):
            depth += 1
        elif t in (')', ']'):
            depth -= 1
        elif t in (';', '{', '}'):
            break


def _target(tokens, n):
    """Describe the first operation reached by a jump, keeping different destinations distinct."""
    t = tokens[n]
    if t == 'return':
        return 'return_result' if tokens[n + 1] != ';' else 'exit_routine'
    if t.startswith('f_') and tokens[n + 1] == '(':
        return 'call_' + local_names._snake(t[2:])
    if tokens[n + 1] == '=' and t.isidentifier():
        if tokens[n+2].startswith('f_') and tokens[n+3] == '(':
            return 'call_' + local_names._snake(tokens[n+2][2:])
        return 'set_' + t
    return {'if': 'check_condition', 'while': 'check_loop', 'do': 'loop_body',
            'break': 'leave_block', 'switch': 'dispatch_case'}.get(t, 'branch_target')


def _routine(tokens, start, end, edits, labeler):
    taken = set(tokens[start:end])
    interpreter = 'f_RunActorScriptInterpreter' in taken
    aliases = _source_locals(taken)
    byte_pointers = {tokens[i+2] for i in range(start, end)
                     if tokens[i] in ('u8', 's8', 'byte', 'char', 'uchar') and tokens[i+1] == '*'}
    byte_actors = set()
    actors, players, labels, seen = set(), set(), {}, set()
    for i in range(start, end):
        t = tokens[i]
        if t in ('f_SetActorAnimation', 'f_RunActorScriptInterpreter', 'f_InitializeActorScript',
                 'f_AdvanceActorAnimationAndStoreCompletion', 'f_DestroyActor') and tokens[i+1] == '(':
            if tokens[i+3] in (',', ')') and tokens[i+2] in byte_pointers:
                byte_actors.add(tokens[i+2])
        if t in ('Tomba2PickupObject', 'Tomba2PlayerActor') and tokens[i+1] == '*' and tokens[i+2].isidentifier():
            owners = players if t == 'Tomba2PlayerActor' else actors
            owners.add(tokens[i+2])
            # A split local may be declared as *actor, *other_actor.
            j = i + 3
            while tokens[j:j+2] == [',', '*']:
                owners.add(tokens[j+2])
                j += 3
        if t.startswith(('LAB_', 'code_r0x', 'joined_r0x', 'switchD_')) and tokens[i+1] == ':':
            base = _target(tokens, i + 2)
            name, number = base, 1
            while name in taken:
                number += 1
                name = f'{base}_{number}'
            labels[t] = name
            taken.add(name)

    if 'a' in byte_actors and 'actor' not in taken:
        aliases['a'] = 'actor'
    for i in range(start, end):
        t = tokens[i]
        if t in byte_actors and t not in actors and tokens[i+1] in ('[', '+') and tokens[i+3] in (']', ')'):
            offset = _literal(tokens[i+2])
            if offset in _ACTOR:
                edits[i+2] = f'ACTOR_{_ACTOR[offset].upper()} /* {tokens[i+2]} */'
        if t in labels:
            edits[i] = labels[t] + (f' /* {t} */' if tokens[i+1] == ':' else '')
            continue
        elif t in aliases and tokens[i-1] not in ('->', '.'):
            edits[i] = aliases[t]
        elif t in _INLINE:
            edits[i] = _INLINE[t]
        elif t in _ENUM:
            edits[i] = 'TOMBA_' + _ENUM[t]
        elif t == 'g_TombaActionState' and tokens[i+1] in ('=', '==', '!=') and tokens[i+3] in (';', ')', '&&', '||'):
            value = _literal(tokens[i+2])
            if value is not None:
                action = 'GRAPPLE' if value == 0x19 else _ACTIONS.get(f'{value:02X}')
                if action:
                    edits[i+2] = f'TOMBA_{action} /* {tokens[i+2]} */'
            continue
        elif t == 'appearance_and_physics' and tokens[i+1] == '&' and _literal(tokens[i+2]) == 0x180 and tokens[i+3] == ')':
            edits[i+2] = f'TOMBA_PIG_SUIT_MASK /* {tokens[i+2]} */'
            continue
        elif (t == 'contact_animation_base' and tokens[i-2] in players and tokens[i-1] == '->'
              and tokens[i+1] in ('=', '==', '!=') and tokens[i+2] == "'n'" and tokens[i+3] in (';', ')')):
            # Ghidra prints byte-sized animation ID 0x6E as the character 'n'.
            edits[i+2] = _constant('Tomba animation', 0x6E, labeler) + " /* 'n' */"
            continue
        elif interpreter and t == 'command_result' and tokens[i+1] in ('==', '!=', '<', '>') and tokens[i+3] == ')':
            value = _literal(tokens[i+2])
            if value is not None and value < len(_COMMAND_RESULTS):
                edits[i+2] = f'{_COMMAND_RESULTS[value]} /* {tokens[i+2]} */'
            continue
        elif t in _ID_VARS and tokens[i+1] in ('=', '==', '!=') and tokens[i+3] in (';', ')', ',', '&&', '||'):
            value = _literal(tokens[i+2])
            if value is not None:
                edits[i+2] = f'{_constant(_ID_VARS[t], value, labeler)} /* {tokens[i+2]} */'
            continue
        elif t in _IDS and tokens[i+1] == '(':
            position, kind = _IDS[t]
            for index, (a, b) in enumerate(_arguments(tokens, i+1)):
                if (index == 1 and t in ('f_StartActorSkeletalAnimation', 'f_StartActorSkeletalAnimationBlend')
                        and tokens[a:b] == ['&', 'g_ActorModelResourcesAnimations']):
                    kind = 'Tomba animation'
                if index != position:
                    continue
                if b-a == 4 and tokens[a] == '(' and tokens[a+2] == ')' and local_names._TYPE_WORD.match(tokens[a+1]):
                    a += 3
                if b-a == 1 and (value := _literal(tokens[a])) is not None:
                    edits[a] = f'{_constant(kind, value, labeler)} /* {tokens[a]} */'
                break
            continue
        elif t.startswith('field') and tokens[i-1] in ('.', '->') and (field := _FIELD.fullmatch(t)):
            offset = int(field[1], 16)
            owner = tokens[i-2]
            actor = owner in actors or owner == 'linked_object'
            name = _ACTOR.get(offset) if actor else None
            if owner in players:
                name = _PLAYER.get(offset)
                if offset == 0x149 and tokens[i+1] == '&' and _literal(tokens[i+2]) == 4 and tokens[i+3] == ')':
                    edits[i+2] = f'TOMBA_SKID_FLAG /* {tokens[i+2]} */'
            if not name:
                name = ('actor_work_' if actor else 'member_') + f'{offset:02x}'
            edits[i] = name
        elif match := _STORAGE.fullmatch(t):
            prefix = {'stack0x': 'stack_slot', 'register0x': 'register_at', 'sRam': 'ram_short'}[match[1]]
            edits[i] = f'{prefix}_{int(match[2], 16):x}'
        elif tokens[i-1] == '.' and (part := _SLICE.fullmatch(t)):
            edits[i] = f'u{8 * int(part[2])}_at_byte_{part[1]}'
        elif t.startswith('_') and local_names.GENERATED.fullmatch(t[1:]):
            # A widened access overlapping the original slot, not the original variable itself.
            edits[i] = 'wide_' + local_names._snake(t[1:]).replace('local_', 'slot_').replace('param_', 'input_')
        else:
            continue
        if edits[i] not in seen:
            seen.add(edits[i])
            edits[i] += f' /* {t} */'


def annotate(text, labeler=None):
    matches = [m for m in local_names._TOKEN.finditer(text) if not m[0].startswith(('//', '/*'))]
    tokens = [m[0] for m in matches] + [''] * 4
    edits, depth, start = {}, 0, 0
    for i in range(len(matches)):
        if tokens[i] == '{':
            depth += 1
        elif tokens[i] == '}':
            depth -= 1
            if not depth:
                _routine(tokens, start, i+1, edits, labeler)
                start = i+1
    if start < len(matches):
        _routine(tokens, start, len(matches), edits, labeler)
    parts, last = [], 0
    for i in sorted(edits):
        parts.extend((text[last:matches[i].start()], edits[i]))
        last = matches[i].end()
    return ''.join(parts) + text[last:]
