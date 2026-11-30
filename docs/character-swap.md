# Play as another character

**Mods → Play as Another Character…** puts another body on Tomba's costume slots. He keeps every animation, ability and physics rule; only the body, its bone lengths and its art change. Code: `game/character_swap.py`, dialog `gui/widgets/character_swap_dialog.py`.

## How the game builds Tomba (US retail)

- `appearance & 0xF` (player +0x17E, set from the equipped clothes) picks a start/end pair in chunk 1's IDX trailer. 0 Tomba, 1 Squirrel Suit, 2 Wing Suit, 3 Pig Suit, 4–8 the five Pig Robes, 9 Invisible Clothes, 10 Water Pig Suit.
- That SMST is read into file slot 47 (`0x8017C800`). The next live buffer starts at `0x80182000`, so a costume can be at most `0x5800` bytes. The largest on the retail disc is `0x4FD4`.
- `f_RebuildTombaAppearanceModelParts` attaches group *i* to part *i*. The bone tables are 8-byte records in MAIN.EXE: `0x800A3FA8` (0), `0x800A4030` (1), `0x800A40C8` (2, 19 bones), `0x800A4160` (3 and 10), `0x800A41E8` (4–8), `0x800A4270` (9). Slots that share a table can only change together.
- Groups 17/18 are spare heads (they stand in for bone 1), 19 and 20 are open hands (bones 4 and 7). The Wing Suit's wing bones 17/18 draw groups 21/22.
- Tomba's TANP only rotates limbs, so a body whose rig has his topology and axes plays every clip once its bone lengths are in the table.

## What an install writes

| File | Change |
|---|---|
| TOMBA2.DAT / IDX | each chosen costume's trail file becomes a composite SMST. Spares point at the bone's own body (the game reads only through the pointer table). |
| MAIN.EXE | the costume's bone records, with the roots lifted so the feet stand where Tomba's did |
| TOMBA2.IMG | the body's art, painted into chunk 1 over texels only the replaced costumes read, then free VRAM. It never goes on the pants palettes `f_RedrawPants` uploads. |

Every other SMST on the disc is checked to still read the same texels; one that wouldn't stops the install. Tomba shares 2,688 of his 3,208 texture cells with the suits, so a body's art usually fits only when all the costumes are swapped together.

## Bodies and skeletons

- **Body**: Tabby (chunk 0x13 file 20), any character an area builds (**Find characters**), or a file from Blender.
- **Skeleton**: the body's own, Tomba's, Tabby's, or any character found in an area. Any body can use any skeleton.
- **Export for Blender** writes the body standing at rest on its skeleton, one object per part (`part_NN_name`), with its texture pages as PNGs.
- **Import from Blender** takes an OBJ or GLB of a whole character at rest:
  - Faces in an object named `part_NN` go to bone NN. Anything else goes to the bone of the nearest surface of the chosen skeleton's own body, so a joined, renamed mesh still splits correctly.
  - Each part is made relative to its joint again, so the body stands exactly as modelled on whichever rig is chosen.
  - With "Its own", a file uses the best-fitting skeleton. The dialog shows each rig's fit score.
  - Textures come from the file's own images (`obj_textures`), are packed to 4-bit, and identical palettes are folded together.
  - Vertex colours on this tool's `T2_` materials read back as exported. Other materials follow the PS1-tool rule, where white means unshaded.
- A body on a rig whose joints don't sit where its limbs bend shows gaps when animated. Pick the closest rig.

## A body per costume, and editing what is installed

- Each costume row has its own **Body**: "Leave as is", or any body loaded in the dialog. Every body remembers its own skeleton and bone map. **Give every costume this body** fills all rows.
- **Tomba slot as installed** is the costume as the project has it now: Tomba on a retail disc, or the swapped body after an install. To make a costume variant, export it, edit it in Blender, import it and give it to one row.
- On import, a face keeps reading art that is already loaded when two things hold:
  - its `T2_` material's picture matches the resident VRAM at that page and palette, texel for texel over the face's UV box;
  - the page and palette are claimed by chunks 0–2.

  Everything else (repainted pictures, new materials) is copied. The install moves only those packets, places each body's art in turn from one shared pool, and treats reused packets as readers that must not change.
- **Tested:** a pig snout with its own 32×32 picture was added in Blender to the installed Tabby and given to the Pig Suits only. 326 of 374 faces reused loaded art, and only 272 halfwords of VRAM were used (2,428 → 2,156 free in every area). In the emulator, all 11 costumes passed, and the Pig Suits draw the snout.

## Outfits from Blender (2026-11-30)

- **.blend files** go straight into **Import from Blender**. Blender runs headless (`formats/models/blend_export.py`):
  - modifiers such as Mirror are applied;
  - every mesh is split by the `bone_N` vertex groups a skinned export leaves, each face going to the group most of its corners carry;
  - the result is written as a GLB with `part_NN` objects.

  Blender is found in Program Files (newest version) or through `BLENDER`.
- **Repeated textures.** UVs past 0..1 (Blender repeats the picture by default) are kept: the picture is tiled out to cover them, since a PS1 face can't wrap.
- **Exported crops are recognised.** A material whose picture is, pixel for pixel, a crop `gltf_export` would write keeps that art instead of copying it as a new picture. The crop index is built for every costume model (and again without the spare heads and hands the viewer hides) and for every SMST on the disc against its own area's VRAM.
  - A crop of resident art is reused in place.
  - A crop of another area's art keeps its page, UVs and palette, and its texels are copied from that area, so they stay exact.

  New pictures narrower than a halfword multiple are padded, not resampled.
- **The rig is fitted to the body.** Each bone's reference part (the skeleton's own model) is slid into the faces of that bone, or into the unnamed faces, and the joint goes where it fits (median residual ≤ 10 units). Bones that don't fit keep their place relative to their parent. A re-proportioned outfit therefore bends where it was modelled.

  The rig is picked by **shape**: each rig's parts are fitted, and the one whose parts then agree best wins. For example, the squirrel scored 4.1 against Squirrel Suit and 7.3 or more against everything else. `RETAIL_ROWS` keeps every retail costume table, because an install overwrites them.
- **Variants** (`variant()`, the Make variant button): a body re-dressed the way costume A becomes costume B.
  - Faces reusing A's art first look for A faces with exactly the same texture corners, picking among them by geometry; otherwise they're mapped barycentrically. They take the matching spot and palette of the corresponding B face.
  - The method reproduces Tomba's own Water Pig Suit from his Pig Suit exactly (21/21 parts).
- **Texture moves are grouped by where the art comes from** (resident, an area's chunk, a file's own pictures), so art shared by several bodies is copied once. `texture_migrate.plan_many` packs every patch of every group in one biggest-first queue.

## A dress that follows the pants

`f_RedrawPants` uploads five palettes per pants item from MAIN.EXE (`PANTS_TABLES`) to x=496 on rows `PANTS_ROWS`, when pants are equipped and when the player is set up. Item 0 is green, 1 blue, 2 red. Slot 4 (0xD9BE0) is read only by Invisible Clothes on the retail disc, so a body can take it.

With **Dress follows the pants** ticked for a body:
- the palette most of its pelvis faces read goes onto slot 4;
- its coloured entries (saturation over 0.35) are recoloured onto each pants item's ramp (Tomba's shorts, slot 0 entries 0–5) by brightness;
- greys and whites stay as they are;
- the item nearest its own hue keeps the original.

For Tabby: green pants give a green dress, blue pants her own, red pants red, checked in the emulator.

An imported object whose median distance from the rig's own body exceeds 120 units is named in the import note, because it is usually a slip in Blender. The original squirrel file triggers it (the suit object was moved 3.7 units to one side).

## Tomba where Tabby was

`TABBY_TARGETS`: intro (chunk 3 file 19, table SOP.BIN 0x3A14), last pig boss and petrified (chunk 0x13 files 20/21, A0F 0x16294), outro (chunk 0x19 file 22, A0L 0xE39C, groups 15/16 = alternate head/chest). The tables were found by shape, and each is used by her alone. `prepare_npcs` does the following per target:
- builds the composite in that area's SDAT;
- writes the body's bone lengths into the overlay table;
- keeps faces whose texels are still in place in that area's VRAM;
- copies the rest into that area's own IMG chunk, over the replaced character's art first. A chunk near `MAX_CHUNK` is recompressed (`img_writer.recompressed`, every shard verified).

Two targets have extras:
- **Petrified:** gets stone palettes, learned per brightness level from Tabby's own normal/petrified pair.
- **Intro:** wears Tomba's open-mouth head (group 17), because she falls into the vortex screaming.

The body has to be captured with its art before a costume install paints over it. The dialog does this when "Tomba replaces Tabby" is ticked.

## Verified in an emulator (2026-11-24)

A disc with Tabby on all 11 costumes was booted from scratch in the headless Beetle core (`work/blender_geometry/emulator/run_core.py`). It played 9,600 frames: the opening, walking around Town and the scripted dialogues, with no crash. Read back from the emulator's memory:

- The costume buffer at `0x8017C800` equals the installed model.
- The bone table at `0x800A3FA8` is Tabby's.
- All 17 parts point into her groups.
- All 2,886 halfwords she samples in live VRAM match the install.
- All 1,281 texel reads and 10 palettes are identical to Tabby in her own area.

**Costume changes.** All 11 costumes were also changed in the emulator through the game's own action 0x3A, the way A06's Invisible Clothes event triggers it: Tomba's state word is saved to `0x1F80023C`, the clothes byte is set at `0x800E7EEF`, and the state word is set to action 0x3A, phase 0. The test patches main RAM and scratchpad inside a serialized state. It also has to run under lifecycle 1 (the action dispatcher), because 5 and 6 are the OPN.BIN opening. For every costume:

- The buffer holds that costume's model.
- That costume's bone table is in place.
- Each part draws its intended group, including the Wing Suit's 19 parts.
- Invisible Clothes hides parts 0, 2, 3, 5, 6, 10 and 13.
- Live VRAM has 0 differences.

**Blender body.** A Tabby edited in Blender (joined into one mesh, renamed, 5% bigger, exported as GLB) passed the same checks on its own disc.

**2026-11-30, the full mod** (squirrel, pink pig, water pig, Tabby on the rest, Tomba on every Tabby): boot to free play, then all 11 costume changes. Buffer, bones, parts and live VRAM all matched, and the intro vortex shows Tomba falling, mouth open. The last pig boss area (normal and petrified) and the outro were checked offline only (every texel read verified in the install), not in an emulator.

Runtime VRAM uploads other than the pants palettes are only known from savestates you add.
