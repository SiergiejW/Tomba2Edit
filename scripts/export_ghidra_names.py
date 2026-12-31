"""Write scripts/ghidra/tomba2_names.tsv, the function and data names for scripts/ghidra/ImportTomba2Names.java.

Usage: python scripts/export_ghidra_names.py

Names come from decomp/symbols_us.json, from scripts/ghidra/function_names.tsv, and from 2Tombi2Decomp
for addresses that neither names. more_names.tsv adds data,
scratchpad variables, and functions that only Ghidra has: calls into an overlay by plain address
(named after the overlay's function), and data that it took for code (NotCode_). Its rows of kind
'area' name a scratchpad variable that the area uses for something of its own.
"""

import json
from pathlib import Path
import re
import sys
import zipfile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from game.native_code import matching_sources  # noqa: E402

IMAGES = ['MAIN', 'BOOT', 'GAME', 'DEMO', 'OPN', 'SOP', 'CRD', *('A0' + c for c in '0123456789ABCDEFGHIJKL')]
# Names that say something else than the code does, and the right ones.
CORRECTED = {
    # The latched Grapple weapon (0x8006a080) enters state 0x19 and supplies the anchor.
    ('MAIN', 0x80060C60): ('f_UpdateTombaSupportAttachmentAction', 'f_UpdateTombaGrappleAction'),
    ('A00', 0x801401B8): ('f_DrawTownCreatureModelPrimitives', 'f_DrawEnvironmentA00'),
    ('A00', 0x801464C0): ('f_ApplyOverlayModelFrameRange', 'f_PlayAreaDialogueVoiceSegmentA00'),
    # the two tables are the other way round: the code takes the second when no pig was caught yet
    ('A0A', 0x80126F84): ('g_FirstEvilPigCaptureScriptsByArea', 'g_RepeatEvilPigCaptureScriptsByArea'),
    ('A0A', 0x80126F98): ('g_RepeatEvilPigCaptureScriptsByArea', 'g_FirstEvilPigCaptureScriptsByArea'),
    ('A0B', 0x80124420): ('g_FirstEvilPigCaptureScriptsByArea', 'g_RepeatEvilPigCaptureScriptsByArea'),
    ('A0B', 0x80124434): ('g_RepeatEvilPigCaptureScriptsByArea', 'g_FirstEvilPigCaptureScriptsByArea'),
    # steps of scripts, called from a script table
    ('A01', 0x80134454): ('f_UpdatePipeAreaTrolleyNpcDialogue', 'f_RunTombaAlongPathScriptStep'),
    ('A0K', 0x80118410): ('f_UpdateTinyMouseVillageEntranceActor', 'f_WalkTinyTombaAroundNpcScriptStep'),
    ('A02', 0x8012816C): ('f_UpdateTabbyHouseResidentActor', 'f_PlayAreaDialogueVoiceSegmentA02'),
    ('A06', 0x80141A94): ('f_UpdatePotatoBugQuestNpcActor', 'f_DrawTilemapLayerA06'),
    # the first tests g_ButtonsPressedThisFrame, the second g_ButtonsHeld
    ('MAIN', 0x80055824): ('f_IsJumpButtonHeld', 'f_IsJumpButtonPressed'),
    ('MAIN', 0x80055844): ('f_IsJumpButtonPressed', 'f_IsJumpButtonHeld'),
    # the list of places for the travel items (0x5F, 0x60), not equipment
    ('MAIN', 0x800364AC): ('f_ResolvePauseMenuEquipmentIcon', 'f_ResolveTravelDestination'),
    ('MAIN', 0x80036560): ('f_GetPauseMenuEquipmentGroupRange', 'f_GetTravelRegionPlaces'),
    ('MAIN', 0x80036D90): ('f_IsPauseMenuEquipmentGroupBlocked', 'f_IsTravelRegionBlocked'),
    ('MAIN', 0x80036DC4): ('f_IsPauseMenuEquipmentChoiceBlocked', 'f_IsTravelPlaceBlocked'),
    ('MAIN', 0x8003791C): ('f_DrawPauseMenuEquipmentGroups', 'f_DrawTravelRegions'),
    ('MAIN', 0x80037B6C): ('f_DrawPauseMenuEquipmentChoices', 'f_DrawTravelPlaces'),
    ('MAIN', 0x80090750): ('SSSTART_OBJ_0', 'f_StartSequencerTick'),
    # the wheelbarrow and its load of sand
    ('A02', 0x801278D8): ('f_InitializeBlastTheRockActor', 'f_InitializeWheelbarrowActor'),
    ('A02', 0x80127EDC): ('f_UpdateBlastTheRockActor', 'f_UpdateWheelbarrowActor'),
    # these draw the four-point polygons of a model, after the routine that draws its triangles
    ('A04', 0x8013F6E4): ('f_UpdateThirdReadyOrNotKujaraDialogue', 'f_DrawOverlayFoggedGt4Batch'),
    ('A05', 0x8013AF0C): ('f_UpdateThreeSistersCutsceneActorC', 'f_DrawOverlayFoggedGt4Batch'),
    ('A07', 0x801313A0): ('f_UpdateCircusLockerNpcActor', 'f_DrawOverlayGt4Batch'),
    ('A08', 0x801411D8): ('f_UpdateWaterTempleRaftNpcActor', 'f_DrawOverlayGt4Batch'),
    ('A0L', 0x80112FBC): ('f_DispatchEndingAreaCameraSequence', 'f_DrawOverlayGt4Batch'),
}
GENERIC = re.compile(r'(FUN|func|sub|LAB|SUB)_', re.I)


def code_addresses(image):
    """The addresses that 2Tombi2Decomp lists as functions."""
    with zipfile.ZipFile(ROOT / 'decomp/2Tombi2Decomp.zip') as archive:
        text = archive.read(f'config/symbol_addrs_{image.lower()}.txt').decode('utf-8')
    listed = {int(at, 16) for at in re.findall(r'=\s*(0x[0-9a-fA-F]+)\s*;[^\n]*type:func', text)}
    return listed | set(matching_sources.functions(image))


def names():
    """[(image, address, 'func', 'data' or 'area', name, source, wrong name it replaces or '')], one per address."""
    own = {}
    for name, (image, address) in json.loads(
        (ROOT / 'decomp/symbols_us.json').read_text(encoding='utf-8')
    ).items():
        if not GENERIC.match(name):
            own.setdefault(image, {}).setdefault(address, name)
    added = {}
    for line in (ROOT / 'scripts/ghidra/function_names.tsv').read_text(encoding='utf-8').splitlines():
        image, at, name, _reason = line.split('\t')
        added.setdefault(image, {})[int(at, 16)] = name
    fixed = lambda image: {at for where, at in CORRECTED if where == image}
    rows = []
    for image in IMAGES:
        mine = own.get(image, {})
        code = code_addresses(image)
        for at, name in mine.items():
            wrong, right = CORRECTED.get((image, at), ('', name))
            if name != wrong:
                wrong, right = '', name
            kind = 'func' if at in code or name.startswith('f_') else 'data'
            rows.append((image, at, kind, right, 'Tomba2Edit', wrong))
        for at, name in added.get(image, {}).items():
            if at not in mine and at not in fixed(image) and name not in mine.values():
                mine[at] = name
                rows.append((image, at, 'func', name, 'Tomba2Edit', ''))
        used = set(mine.values())
        for name, at in matching_sources.symbols(image).items():
            if at in mine or name in used or GENERIC.match(name) or re.match(r'jtbl_|D_', name):
                continue
            wrong, right = CORRECTED.get((image, at), ('', name))
            source = 'Tomba2Edit' if wrong else '2Tombi2Decomp'
            rows.append((image, at, 'func' if at in code else 'data', right, source, wrong))
    named, used = {row[:2] for row in rows}, {(row[0], row[3]) for row in rows}
    for line in (ROOT / 'scripts/ghidra/more_names.tsv').read_text(encoding='utf-8').splitlines():
        image, at, kind, name, _reason = line.split('\t')
        if (image, int(at, 16)) not in named:
            if (image, name) in used:
                name += f'_{at.upper()}'
            rows.append((image, int(at, 16), kind, name, 'Tomba2Edit', ''))
    return sorted(rows)


if __name__ == '__main__':
    target = ROOT / 'scripts/ghidra/tomba2_names.tsv'
    rows = names()
    target.write_text(''.join(f'{i}\t{a:08x}\t{k}\t{n}\t{s}\t{w}'.rstrip() + '\n' for i, a, k, n, s, w in rows), encoding='utf-8', newline='\n')
    print(f'{len(rows)} names -> {target}')
