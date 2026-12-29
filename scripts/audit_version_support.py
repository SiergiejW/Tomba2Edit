"""Exercise extracted releases without modifying any supplied ROM/project.

python -m scripts.audit_version_support work/version_support [--scenes]
Writes a JSON report in the corpus folder. Fixtures are local game files,
never committed. --scenes also runs each release's opening native actors.
"""

import contextlib
import io
import json
from pathlib import Path
import sys
import tempfile
import struct

from game.builds import game_build
from game.objects import placement
from formats.text import translation
from formats.executable import mainbin_editor as main, sop_editor as sop


def audio_audit(folder, build):
    from formats.audio.voices import voice
    from formats.archive import format_detect
    from formats.audio.voices import voice_link
    from formats.text import txtd
    from gui.level.scene.files import area_files

    image = json.loads((folder / 'image.json').read_text())
    try:
        voice.find_track(image)
    except voice.VoiceError as exc:
        return {'available': False, 'reason': str(exc)}
    needed = resolved = 0
    decoded = None
    missing = []
    for chunk in range(4, 26):
        overlay = folder / 'BIN' / (game_build.area_image(chunk - 4) + '.BIN')
        if not overlay.exists():
            continue
        start, files = area_files(str(folder / 'TOMBA2.IDX'), chunk)
        for _, _, offset, size in files:
            with (folder / 'TOMBA2.DAT').open('rb') as stream:
                kind = format_detect.entry_type(stream, start + offset, size)[0]
            if kind != 'TXTD':
                continue
            masters = txtd.preview(str(folder / 'TOMBA2.DAT'), start + offset, False)['entries']
            link = voice_link.VoiceLink()
            assert link.set_image(image) is None
            link.set_overlay(str(overlay))
            link.set_masters(masters)
            for index, master in enumerate(masters):
                if not voice_link.clips_needed(master):
                    continue
                needed += 1
                if link.resolves(index):
                    resolved += 1
                else:
                    missing.append([chunk, index])
                if decoded is None and (index in link.tables or link.default_table):
                    entry = next(e for e in master['entries'] if voice_link.has_voice(e))
                    samples, rate, _ = link.clip_for(entry, index)
                    assert samples and max(abs(x) for x in samples) > 0
                    decoded = {'samples': len(samples), 'rate': rate}
    return {
        'available': True,
        'masters': needed,
        'resolved': resolved,
        'unresolved': missing,
        'decoded': decoded,
    }


def disc_roundtrip(folder):
    """Export edited native data to a raw track, then open that track again."""
    from disc.iso_handler import ISOHandler
    from formats.archive.bin_writer import patch_track

    image = json.loads((folder / 'image.json').read_text())
    with tempfile.TemporaryDirectory() as work:
        scratch = Path(work)
        source = folder / 'MAIN.EXE'
        entries = main._mainbin_entries(source)
        refs = main.build_reference_index(source, entries)
        entry = next(e for e in entries if refs.get(e['offset']))
        edited = scratch / 'MAIN.EXE'
        main.repack_pool(source, entries, {entry['offset']: 'Test'}, edited)
        overlay = folder / 'BIN/A00.BIN'
        records = placement.load_placements(overlay)
        records[0].x += 7
        native = placement.patch(overlay.read_bytes(), records)
        target = scratch / 'edited.bin'
        patch_track(image, target, {'MAIN.EXE': edited.read_bytes(), 'A00.BIN': native})
        handler = ISOHandler()
        try:
            files = handler.extract_iso(target)
            assert Path(files['MAIN.EXE']).read_bytes() == edited.read_bytes()
            restored = Path(handler.temp_dir) / 'BIN/A00.BIN'
            assert restored.read_bytes() == native
            assert placement.load_placements(restored)[0].x == records[0].x
            assert game_build.identify(files['MAIN.EXE']).name == game_build.identify(source).name
        finally:
            handler.cleanup()
    return {'native_bytes_preserved': True, 'object_edit_reopened': True}


def text_roundtrip(module, path, scratch):
    build = module.detect_build(path)
    read = module._mainbin_entries if module is main else module.sop_entries
    entries = read(path)
    refs = module.build_reference_index(path, entries)
    editable = [e for e in entries if refs.get(e['offset'])]
    assert editable, path
    chosen = editable[len(editable) // 2]
    original = chosen['text']
    # Shrink one entry so subsequent pointers have to move. Preserve codecs.
    changed = 'Test'
    target = scratch / (path.name + '.edited')
    module.repack_pool(path, entries, {chosen['offset']: changed}, target)
    module.detect_build(target)
    reopened = read(target)
    expected = [changed if e['offset'] == chosen['offset'] else e['text'] for e in entries]
    assert [e['text'] for e in reopened] == expected, str(path) + ': text loss'
    after_refs = module.build_reference_index(target, reopened)
    assert sum(map(len, refs.values())) == sum(map(len, after_refs.values())), str(path) + ': pointer loss'
    # Check the displayed text of every MAIN pointer, including empty names and suffix references
    # that a count alone could miss.
    if module is main:
        before, after = path.read_bytes(), target.read_bytes()
        base = build.get('ram_base', main.RAM_BASE) - 0x800
        lo, hi = build['flow_region_start'], build['flow_region_end']
        for table in build['tables']:
            for slot in range(table['range'][0], table['range'][1] + 4, 4):
                old = struct.unpack_from('<I', before, slot)[0] - base
                if not lo <= old < hi:
                    continue
                new = struct.unpack_from('<I', after, slot)[0] - base
                expected_bytes = (
                    main.encode_bytes(changed)
                    if old == chosen['offset']
                    else before[old : before.index(0, old)]
                )
                assert 0 <= new < len(after)
                assert (
                    after[new : after.index(0, new)] == expected_bytes
                ), f'{path}: changed pointer content at {slot:#x}'
    # Save the reopened edited file again; this catches stale original offsets.
    again = scratch / (path.name + '.again')
    module.repack_pool(target, reopened, {}, again)
    assert [e['text'] for e in read(again)] == expected
    return {'entries': len(entries), 'referenced': len(editable), 'edit_reopen_save': True}


def audit(root, scenes=False, discs=False):
    result = {}
    for folder in sorted(Path(root).iterdir()):
        exe = folder / 'MAIN.EXE'
        if not exe.is_file():
            continue
        row = {}
        result[folder.name] = row
        build = game_build.use(exe)
        row['code_build'] = build.name
        translation.use_build('jp-retail' if build.japanese else 'us-retail')
        try:
            with tempfile.TemporaryDirectory() as work:
                row['main'] = text_roundtrip(main, exe, Path(work))
                row['sop'] = text_roundtrip(sop, folder / 'BIN/SOP.BIN', Path(work))
                source = folder / 'BIN/A00.BIN'
                native = source.read_bytes()
                records = placement.load_placements(source)
                row['objects'] = len(records)
                assert records
                records[0].x += 7
                target = Path(work) / 'A00.BIN'
                target.write_bytes(placement.patch(native, records))
                reopened = placement.load_placements(target)
                assert len(reopened) == len(records)
                assert reopened[0].x == records[0].x
                row['object_edit_reopen'] = True
                if scenes:
                    from gui.level.level_scene import LevelScene

                    scene = LevelScene()
                    with contextlib.redirect_stdout(io.StringIO()):
                        scene.load(
                            str(folder / 'TOMBA2.DAT'),
                            str(folder / 'TOMBA2.IDX'),
                            4,
                            str(target),
                            str(exe),
                            fast=True,
                        )
                    row['scene'] = {
                        'rooms': len(scene.rooms),
                        'objects': len(scene.placements),
                        'instances': len(scene.instances),
                        'notes': scene.notes,
                    }
                    assert scene.rooms and scene.instances
                if (folder / 'image.json').exists():
                    row['voice'] = audio_audit(folder, build)
                    if discs:
                        row['rebuilt_disc'] = disc_roundtrip(folder)
        except Exception as exc:
            row['error'] = f'{type(exc).__name__}: {exc}'
        print(folder.name, json.dumps(row, ensure_ascii=True), flush=True)
        (Path(root) / 'audit.json').write_text(json.dumps(result, indent=2), encoding='utf-8')
    return result


if __name__ == '__main__':
    rows = audit(sys.argv[1], '--scenes' in sys.argv, '--discs' in sys.argv)
    sys.exit(int(any('error' in row for row in rows.values())))
