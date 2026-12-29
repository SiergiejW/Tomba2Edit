"""Area-local NPC registrations and complete character resource imports.

The IDX entries contain the model and pose bytes. Skeletons and native sequence graphs are in the
overlay extension, so their addresses do not change when the DAT is repacked. Preparation is
read-only; commit installs the verified files as one bundle.
"""

from dataclasses import dataclass
import hashlib
import json
import os
from pathlib import Path
import struct

from game.builds import game_build
from game.characters import new_npc
from game.objects import pickup_edit
from psx import mips
from gui.i18n import tr as _tr
from game.characters import npc_swap

TAG = b'T2NPC_MODEL_V1\0\0'
HEADER = struct.Struct('<16s4I')
BASE = game_build.US_OVERLAY_BASE
_BUILD = game_build.Addresses(globals(), main=('BASE',))
# Leave the game's stack and high runtime workspace above the area buffer.
AREA_LIMIT = 0x73000


class NpcResourceError(ValueError):
    pass


def _records(overlay):
    start = pickup_edit.EVENT_START - BASE
    end = min(len(overlay), pickup_edit.WINDOW_END - BASE)
    at = start
    while at < end:
        at = overlay.find(TAG, at, end)
        if at < 0:
            break
        if at + HEADER.size > end:
            raise NpcResourceError(_tr('Truncated NPC registration header.'))
        _tag, size, json_size, bones_at, sequences_at = HEADER.unpack_from(overlay, at)
        if (
            size < HEADER.size + json_size + 1
            or at + size > end
            or not HEADER.size + json_size <= bones_at <= sequences_at < size
            or overlay[at + size - 1] != 0xA5
        ):
            raise NpcResourceError(_tr('Invalid NPC registration boundaries.'))
        try:
            record = json.loads(overlay[at + HEADER.size : at + HEADER.size + json_size])
            if record.get('version') != 1:
                raise ValueError(_tr('Unknown registration version.'))
            if (
                not isinstance(record.get('name'), str)
                or not 1 <= record['parts'] <= 32
                or not 0 <= record['file_id'] < 64
                or not 0 <= record['anim_file'] < 64
                or sequences_at - bones_at < record['parts'] * 8
                or len(record['scale']) != 3
                or any(not isinstance(v, int) or not 0 < v <= 0x7FFF for v in record['scale'])
                or len(record['box']) != 4
                or record['transform'] not in new_npc.TRANSFORMS
            ):
                raise ValueError(_tr('Unsupported NPC model parameters.'))
            record.update(
                address=BASE + at, size=size, layout=BASE + at + bones_at, anim_table=BASE + at + sequences_at
            )
        except (ValueError, TypeError, KeyError, UnicodeError) as exc:
            raise NpcResourceError(_tr('Invalid NPC registration metadata.')) from exc
        yield record
        at += size


def registered_models(overlay):
    """The NPCs explicitly registered for this area's picker."""
    out = []
    for r in _records(overlay):
        try:
            out.append(
                new_npc.ModelChoice(
                    r['name'],
                    0,
                    r['file_id'],
                    r['parts'],
                    r['layout'],
                    r['anim_file'],
                    r['anim_table'],
                    tuple(r['box']),
                    scale=tuple(r['scale']),
                    transform=r['transform'],
                )
            )
        except (KeyError, TypeError) as exc:
            raise NpcResourceError(_tr('Incomplete NPC registration.')) from exc
    return out


def _fingerprint(recipe):
    h = hashlib.sha256()
    for data in (recipe.model_data, recipe.animation_data, recipe.bones_data):
        h.update(struct.pack('<I', len(data)))
        h.update(data)
    # Sequence pointers are relocated to the same synthetic address for identity.
    sequences = recipe.sequences.relocate(0x80155000)
    if isinstance(sequences, tuple):
        sequences = sequences[0]
    h.update(sequences)
    h.update(repr((tuple(recipe.scale), recipe.transform, tuple(recipe.box))).encode())
    return h.hexdigest()


def register_recipe(overlay, recipe, file_id, anim_file, name=None, resource_hashes=None):
    """Copy bones/sequence graph and persist one selectable area-local model."""
    if not pickup_edit.window_supported():
        raise NpcResourceError(
            _tr("Custom NPCs are not supported in this version of the game, because its free RAM "
                "is not known.")
        )
    if not 1 <= recipe.parts <= 32 or len(recipe.bones_data) != recipe.parts * 8:
        raise NpcResourceError(_tr('A custom NPC needs a verified skeleton of 1-32 parts.'))
    if (
        len(recipe.scale) != 3
        or any(not 0 < v <= 0x7FFF for v in recipe.scale)
        or recipe.transform not in new_npc.TRANSFORMS
        or not 0 <= file_id < 64
        or not 0 <= anim_file < 64
    ):
        raise NpcResourceError(_tr('The NPC has unsupported scale, transform or resource parameters.'))
    fingerprint = _fingerprint(recipe)
    for r in _records(overlay):
        if (r['fingerprint'], r['file_id'], r['anim_file']) == (fingerprint, file_id, anim_file):
            return bytes(overlay), next(m for m in registered_models(overlay) if m.layout == r['layout'])
    box = tuple(recipe.box)
    if len(box) != 4 or box[0] <= 0 or box[1] <= 0 or box[3] <= 0:
        box = new_npc.DEFAULT_BOX
    metadata = dict(
        version=1,
        name=name or recipe.name,
        fingerprint=fingerprint,
        source_chunk=recipe.chunk,
        source_handler=recipe.handler,
        file_id=file_id,
        anim_file=anim_file,
        parts=recipe.parts,
        scale=list(recipe.scale),
        transform=recipe.transform,
        box=list(box),
    )
    if resource_hashes:
        metadata.update(resource_hashes)
    encoded = json.dumps(metadata, ensure_ascii=False, separators=(',', ':')).encode('utf8')
    bones_at = (HEADER.size + len(encoded) + 3) & ~3
    sequences_at = (bones_at + len(recipe.bones_data) + 3) & ~3
    prototype = recipe.sequences.relocate(0x80155000)
    if isinstance(prototype, tuple):
        prototype = prototype[0]
    size = (sequences_at + len(prototype) + 1 + 7) & ~7
    from game.events import event_script

    out = bytearray(overlay)
    if len(out) > pickup_edit.WINDOW_END - BASE:
        raise NpcResourceError(_tr('The overlay extends past the verified extension window.'))
    address = event_script._allocate(out, size, None, 0, None)
    sequences = recipe.sequences.relocate(address + sequences_at)
    if isinstance(sequences, tuple):
        sequences, table = sequences
        if table != address + sequences_at:
            raise NpcResourceError(_tr('The relocated sequence table must lead the sequence graph.'))
    blob = bytearray(size)
    HEADER.pack_into(blob, 0, TAG, size, len(encoded), bones_at, sequences_at)
    blob[HEADER.size : HEADER.size + len(encoded)] = encoded
    blob[bones_at : bones_at + len(recipe.bones_data)] = recipe.bones_data
    blob[sequences_at : sequences_at + len(sequences)] = sequences
    blob[-1] = 0xA5  # Keeps later event allocations beyond zero-ended native data.
    at = address - BASE
    if len(out) < at + size:
        out.extend(bytes(at + size - len(out)))
    out[at : at + size] = blob
    choice = registered_models(out)[-1]
    return bytes(out), choice


def _referenced_slots(exe, overlay):
    """Conservatively retain literal file-table accesses in native code."""
    used = set(range(32)) | set(range(47, 64))
    for data, base in ((exe[0x800:], struct.unpack_from('<I', exe, 24)[0]), (overlay, BASE)):
        regs = {}
        for at in range(0, len(data) - 3, 4):
            ins = mips.Instruction(base + at, struct.unpack_from('<I', data, at)[0])
            if ins.name in mips.LOADS or ins.name in mips.STORES:
                address = regs.get(ins.rs)
                if address is not None:
                    address = (address + ins.imm) & 0xFFFFFFFF
                    if new_npc.FILE_TABLE <= address < new_npc.FILE_TABLE + 64 * 4:
                        used.add((address - new_npc.FILE_TABLE) // 4)
            if ins.name == 'lui':
                regs[ins.rt] = ins.unsigned << 16
            elif ins.name in ('addiu', 'ori'):
                v = 0 if ins.rs == 0 else regs.get(ins.rs)
                if v is not None:
                    regs[ins.rt] = ((v + ins.imm) if ins.name == 'addiu' else v | ins.unsigned) & 0xFFFFFFFF
                else:
                    regs.pop(ins.rt, None)
            elif ins.name == 'addu':
                a, b = (0 if n == 0 else regs.get(n) for n in (ins.rs, ins.rt))
                if a is not None and b is not None:
                    regs[ins.rd] = (a + b) & 0xFFFFFFFF
                else:
                    regs.pop(ins.rd, None)
            elif ins.name in mips.LOADS:
                regs.pop(ins.rt, None)
            elif ins.name == 'jr':
                regs.clear()
    return used


def _entry_bytes(dat, chunk):
    entries = []
    pointers = chunk['sdat_pointers']
    for n, (file_id, offset) in enumerate(pointers):
        stop = pointers[n + 1][1] if n + 1 < len(pointers) else chunk['dat_end'] - chunk['dat_start']
        entries.append((file_id, dat[chunk['dat_start'] + offset : chunk['dat_start'] + stop]))
    return entries


def _copy_textures(model, source_chunk, destinations, idx_path, img_path):
    """(model, {chunk: rectangles to upload}, report): what the model draws with, copied
    to where neither the files nor the code of these chunks write (vram_map.free_for)."""
    from game.levels import texture_migrate
    from game.characters.npc_swap import _gathered
    from psx import vram_map
    from psx.vram_viewer import decode_vram_bytes

    idx, img = Path(idx_path).read_bytes(), Path(img_path).read_bytes()
    shards = vram_map.chunk_shards(idx_path, img_path)
    cache = {}

    def chunk_vram(number):
        if number not in cache:
            start, end = struct.unpack_from('<II', idx, number * 2048)
            cache[number] = decode_vram_bytes(img[start:end]) if end > start else None
        return cache[number]

    source = vram_map.loaded_vram(shards, chunk_vram, source_chunk)
    targets = [vram_map.loaded_vram(shards, chunk_vram, chunk) for chunk in destinations]
    pages, cluts = texture_migrate.needed_for(model, source, targets)
    if tuple(map(len, (pages, cluts))) == tuple(map(len, texture_migrate.survey(model))):
        return model, {}, _tr('Textures and palettes already loaded in the destination.')
    free, steady = vram_map.free_for(shards, destinations), _steady(shards, destinations, targets)
    whole, original, problem = model, source, None
    for size in range(16, 5, -2):  # smaller only when it does not fit whole
        if size < 16:
            model, source = texture_migrate.shrunk(whole, original, size, pages)
        try:
            (plan,) = texture_migrate.plan_many(
                [model], free, pages=vram_map.USABLE_PAGES, vrams=[source], area=targets[0], stays=steady
            )
            break
        except texture_migrate.MigrationError as error:
            problem = problem or error
    else:
        raise NpcResourceError(
            _tr('The textures of this character do not fit in this area: {0}').format(problem)
        ) from problem
    moved = texture_migrate.retarget(model, plan)
    additions = texture_migrate.shards_for(plan, source)
    barred = (
        vram_map.display_map()
        | vram_map.runtime_map(destinations)
        | vram_map.claims_of(shards, vram_map.ALWAYS_RESIDENT)
    )
    updated = {}
    for chunk, target in zip(destinations, targets):
        after = bytes(texture_migrate.patch(target, additions))
        if texture_migrate.verify(model, moved, source, after)[1]:
            raise NpcResourceError(
                _tr('The imported texture coordinates did not reproduce the source pixels.')
            )
        updated[chunk] = _gathered(additions, after, barred)
    report = _tr('Copied {0} texture regions and {1} palettes.').format(
        sum(not move.reuse for move in plan.moves), len(plan.cluts) - len(plan.reused)
    )
    if size < 16:
        report += ' ' + _tr(
            'This area is almost full, so the new textures are at {0}% of their size.'
        ).format(size * 100 // 16)
    return moved, updated, report


def _steady(shards, destinations, targets):
    """Halfwords that are the same in every destination and are never rewritten, so art found there
    can be shared.
    """
    import numpy as np
    from psx import vram_map

    first = np.frombuffer(bytes(targets[0]), '<u2').reshape(512, 1024)
    out = ~(vram_map.display_map() | vram_map.runtime_map(destinations))
    for chunk, target in zip(destinations, targets):
        out &= vram_map.claims_of(shards, (0, 1, chunk)) & (
            first == np.frombuffer(bytes(target), '<u2').reshape(512, 1024)
        )
    return out


@dataclass
class PreparedImport:
    files: dict
    originals: dict
    model: object
    report: str
    chunks: tuple = ()


def prepare_import(
    exe_path, overlay_path, dat_path, idx_path, img_path, destination_chunk, recipe, name=None
):
    from formats.archive import repacker
    from formats.textures import img_writer
    from psx import vram_map

    game_build.use(str(exe_path))
    if not pickup_edit.window_supported() or not 4 <= destination_chunk < 26:
        raise NpcResourceError(
            _tr("NPC imports need a gameplay area in a supported version of the game.")
        )
    paths = [Path(p) for p in (dat_path, idx_path, img_path, overlay_path)]
    originals = {p: p.read_bytes() for p in paths}
    dat, idx, img, overlay = (originals[p] for p in paths)
    exe = Path(exe_path).read_bytes()
    chunks = repacker.parse_idx_bytes(idx)
    # the purified area runs the same overlay on its own files, so they go into both
    twin = destination_chunk + vram_map.PURIFIED
    places = (destination_chunk,) + ((twin,) if twin < len(chunks) and chunks[twin]['sdat_pointers'] else ())
    held = {chunk: dict(_entry_bytes(dat, chunks[chunk])) for chunk in places}
    registrations = list(_records(overlay))
    fingerprint = _fingerprint(recipe)
    for registration in registrations:
        if registration['fingerprint'] != fingerprint:
            continue
        hashes = (('model', registration['file_id']), ('animation', registration['anim_file']))
        if all(
            key + '_hash' in registration
            and key + '_size' in registration
            and slot in actual
            and len(actual[slot]) >= registration[key + '_size']
            and hashlib.sha256(actual[slot][: registration[key + '_size']]).hexdigest()
            == registration[key + '_hash']
            for key, slot in hashes
            for actual in held.values()
        ):
            model = next(m for m in registered_models(overlay) if m.layout == registration['layout'])
            return PreparedImport(
                dict(originals),
                originals,
                model,
                _tr('{0} is already registered in this area.').format(model.name),
                places,
            )
    model_data, images, texture_report = _copy_textures(
        recipe.model_data, recipe.chunk, places, idx_path, img_path
    )
    used = _referenced_slots(exe, overlay)
    for chunk in (0, 1, 2) + places:
        used.update(i for i, _offset in chunks[chunk]['sdat_pointers'])
    free_ids = [i for i in range(32, 47) if i not in used]
    added = {chunk: [] for chunk in places}
    registered_ids = {r[key] for r in registrations for key in ('file_id', 'anim_file')}

    def same(chunk, file_id, data):
        there = held[chunk].get(file_id, b'')
        return len(there) >= len(data) and there[: len(data)] == data and not any(there[len(data) :])

    def resource(data, source_id, trail_index):
        stable = registered_ids | {i for i, _d in added[destination_chunk]}
        if destination_chunk == recipe.chunk and trail_index is None:
            stable.add(source_id)
        for file_id in held[destination_chunk]:
            missing = [c for c in places if not same(c, file_id, data)]
            if (
                file_id in stable
                and destination_chunk not in missing
                and not any(file_id in held[c] for c in missing)
                and (not missing or file_id in registered_ids)
            ):
                break
        else:
            if not free_ids:
                raise NpcResourceError(_tr('The area has no unused stable NPC resource slots (32-46).'))
            file_id, missing = free_ids.pop(0), places
        for chunk in missing:
            added[chunk].append((file_id, data))
            held[chunk][file_id] = data
        return file_id

    model_id = resource(model_data, recipe.file_id, recipe.trail_index)
    anim_id = resource(recipe.animation_data, recipe.anim_file, recipe.animation_trail_index)
    new_dat, new_idx = dat, idx
    for chunk in places:
        new_dat, new_idx = repacker.append_sdat_files(new_dat, new_idx, chunk, added[chunk])
        grown = repacker.parse_idx_bytes(new_idx)[chunk]
        over = grown['dat_end'] - grown['dat_start'] - AREA_LIMIT
        if over > 0:
            text = (
                _tr(
                    "This area does not have enough free memory for this character: its model "
                    "and animations are {0} KB too big."
                )
                if chunk == destination_chunk
                else _tr(
                    "The purified version of this area does not have enough free memory for this "
                    "character: its model and animations are {0} KB too big."
                )
            )
            raise NpcResourceError(text.format(-(-over // 1024)))
    hashes = dict(
        model_hash=hashlib.sha256(model_data).hexdigest(),
        model_size=len(model_data),
        animation_hash=hashlib.sha256(recipe.animation_data).hexdigest(),
        animation_size=len(recipe.animation_data),
    )
    new_overlay, model = register_recipe(overlay, recipe, model_id, anim_id, name, hashes)
    try:
        new_idx, new_img = npc_swap._paint_chunks(
            new_idx, img, {chunk: ([], rects) for chunk, rects in images.items()}, []
        )
    except img_writer.IMGWriteError as error:
        raise NpcResourceError(
            _tr('The textures of this character do not fit in this area: {0}').format(error)
        ) from error
    files = dict(zip(paths, (new_dat, new_idx, new_img, new_overlay)))
    return PreparedImport(
        files,
        originals,
        model,
        _tr('{0}: model slot {1}, animation slot {2}; {3} new IDX entries. {4}').format(
            model.name, model_id, anim_id, len(added[destination_chunk]), texture_report
        ),
        places,
    )


def commit(prepared):
    """Install a prepared bundle. Rejects stale files and rolls back on failure."""
    if any(p.read_bytes() != data for p, data in prepared.originals.items()):
        raise NpcResourceError(_tr('The project changed during NPC import. Prepare the import again.'))
    staged, written = [], []
    try:
        for path, data in prepared.files.items():
            temporary = path.with_name(path.name + '.npc-writing')
            if temporary.exists():
                raise NpcResourceError(
                    _tr("A previous NPC import is still staged next to {0}.").format(path.name)
                )
            temporary.write_bytes(data)
            staged.append((path, temporary))
        for path, temporary in staged:
            os.replace(temporary, path)
            written.append(path)
    except Exception:
        for path in reversed(written):
            path.write_bytes(prepared.originals[path])
        raise
    finally:
        for _path, temporary in staged:
            if temporary.exists():
                temporary.unlink()
