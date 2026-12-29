# Version support validation

The December 2026 compatibility changes cover the seven retail executable
layouts (US, English PAL, French, German, Italian, Spanish and Japanese),
US and Japanese standalone demos, September/November prototypes, and three
local Russian images based on US retail. The Polish project supplied for
this investigation uses the US executable layout.

## Changes

- MAIN.EXE and SOP text layouts now include English PAL, French, Italian,
  Japanese, demos and prototypes. Each layout records its own pool bounds,
  pointer tables, executable load address and header identity. The US demo
  loads at 0x80018000 rather than 0x80010000.
- PAL English/French empty item names retain a shared zero byte when text
  moves. The Spanish format string and inverted exclamation stay pinned;
  native code refers to their original addresses.
- Russian MAIN strings which share a suffix keep their dependent pointers
  when the pool moves. If editing the parent ends that sharing, the suffix
  gets its own copy and is included in the live byte budget.
- Code layout detection survives changes to reserved EXE header bytes and
  declared image size. Entry point, GP and text load address identify known
  layouts. This does not discover arbitrary newly compiled engines.
- Older translation projects can recover omitted overlays from their source
  disc. Project overlays always take priority over recovered originals. The
  next save includes all native overlays, including non-gameplay overlays.
  Recovery checks the source/project executable layout and writes to scratch.
- Saving in place keeps the complete BIN list visible, including after
  recovering older projects.
- TXTD voice availability tests the low byte of `extra`: 0xFF disables voice
  regardless of the speaker in the high byte. This fixes localized master
  clip counts and playback markers.
- Voice overlay load addresses are corroborated against native call targets.
  Short localized clip tables no longer shift the inferred base address.
- Area music and sound-command previews use mapped tables from the actual
  executable. Sound bank/program/tone and music-loader checks remain active.

## Reproducible checks

Local extracted fixtures are deliberately excluded from version control.
`scripts/audit_version_support.py` accepts a folder containing one directory
per image, each with MAIN.EXE, BIN/, TOMBA2.DAT and TOMBA2.IDX. Optional
`image.json` holds the corresponding raw disc path for actual XA decoding.

```powershell
venv/Scripts/python -m scripts.audit_version_support work/version_support --scenes --discs
venv/Scripts/python -m unittest tests.test_version_support tests.test_project_placements tests.test_area_settings tests.test_event_script tests.test_snd_rebuild tests.test_event_editor
```

For all 14 local images, the audit changes a referenced MAIN and SOP string,
reopens and saves again, verifies the complete displayed string sequence and
reference counts and every MAIN pointer's displayed bytes, changes an existing native object's position, reads it back,
and builds the opening level scene with native actors. Retail/prototype scenes
contained a room and 64 placements; demos contained a room and 47 placements.
The voice audit decodes a real clip from each image that contains VOICE.XA.
Both standalone demos lack that file.

All 14 images also passed raw-disc export/reopen checks: edited MAIN.EXE and
A00.BIN were written to a new BIN, reopened through the normal disc extractor,
and compared byte for byte. Sources were not overwritten. The focused set
above passed 65 tests. The broader checkout suite was not green: music tests
reported an unsupported `with_audio(stereo=...)` argument and an empty stereo
decode, and the invalid-audio import check stalled in Qt's decoder. A run
excluding that module completed 296 tests with a missing `game.traversal`
module and a placement-palette splitter assertion as its remaining failures.

The supplied Polish v2 project omitted all area overlays. It was opened in the
offscreen application, saved to a separate project with all 28 overlays, and
opened in a fresh application window. Its opening level retained 64 placements
and no error dialogs occurred. The original project was not overwritten.

`scripts/generate_text_layouts.py` reproduces the added layouts from the local
fixtures and existing code maps. It verifies movable MAIN pools have no direct
instruction references and measures SOP's scroll pointer table. It emits only
layout metadata, never game assets.

## What works where

"Full" releases are US, English PAL, French, German, Italian, Spanish and
Japanese retail, the Special Edition (each `.car` image), both prototypes and
the fan translations built on any of them.

| | Full releases | Demos |
| --- | --- | --- |
| Show levels, edit existing objects, test runs | yes | yes |
| New objects, pickups, NPCs, signposts, warp posts | yes | no free memory measured |
| New levels | yes | no |
| Play as another character, gameplay settings, boot options | yes | no |
| Voices for spoken lines | wherever the disc has a recording | no `VOICE.XA` |

All code keeps US retail addresses; `game/builds/game_build.py` maps them to the open
release from `decomp/builds/*.json`.

## Differences worth knowing

- **Japanese texts** are 16-bit units and their tables count units, in the
  resident banks (messages, hints, signposts) as well as in TXTD. New signposts
  are written that way, full width, 20 characters a line.
- **BGM.XA** in the Japanese game and the September prototype is listed in
  MAIN.EXE at file offset 0x85C as eight rows of five pairs. The Japanese disc
  holds the US pieces in another order (`area_settings.JP_ORDER`).
- **The Special Edition mutes a clip** by zeroing its length in the clip table.
  The table goes on after it.
- **Prototypes** carry text for lines whose recordings and clip tables are not
  on the disc yet, so those lines have no voice in the game either.
- **Test runs** use DuckStation at 4x CD reads. At 10x the Japanese game rereads
  one sector for ever.
- **A Test run's suit** is written twice: the item Tomba wears, and the low byte
  of `src_StoredAppearanceAndPhysics` (`BASE + 0x2E`). The area loader picks the
  costume's model from the second before the game works it out from the first.
- **The Chinese translation's item names** are drawn with its own glyphs, so items
  are listed by number there.
- **Unused items** 13 "(empty)" and 85 "(not use1)" can be picked like any other,
  but "100% complete" leaves them out. The game's table calls 13 pants, and there
  are colours for three pairs only, so a Test run can't start with it worn.
- **Object lists of areas 4, 6 and 8** (all releases, US included) are named in
  the spawner's code, one per section of the area, and the scene table is read
  for rooms only. `new_npc.append_record` adds to every section's list and
  repoints the code; `new_npc.follow_sections` keeps their copies alike.

The voice report's `unresolved` list means TXTD still contains a non-FF clip
number but no matching dispatch was found. Such a number is not proof of audio:
for example, English PAL A08 master 16 retains one clip number, but its native
dispatch goes directly to the return instruction.

Run the source application to use these changes; the pre-existing packaged
executable is not updated by editing Python sources.
