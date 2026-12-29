# Play as another character

**Mods → Play as Another Character…** puts another body on Tomba's costume slots. He keeps every animation, ability and physics rule; only the body, its bone lengths and its art change. Code: `game/characters/character_swap.py`, dialog `gui/dialogs/character_swap_dialog.py`.

## How the game builds Tomba

Addresses are US retail; `game_build.here()` gives the open release's.

- `appearance & 0xF` (player +0x17E, set from the equipped clothes) picks a start/end pair in chunk 1's IDX trailer. 0 Tomba, 1 Squirrel Suit, 2 Wing Suit, 3 Pig Suit, 4-8 the five Pig Robes, 9 Invisible Clothes, 10 Water Pig Suit.
- That SMST is read into file slot 47 (`0x8017C800`). The next live buffer starts at `0x80182000`, so a costume can be at most `0x5800` bytes. The largest on the retail disc is `0x4FD4`. In the Japanese and European retail games the system chunk is 0x800 longer, so the slot holds only `0x5000` bytes (it is at `0x8017D000` in the Japanese game, `0x8017B000` in the European ones); `max_model(idx)` works out the room for the open release.
- `f_RebuildTombaAppearanceModelParts` attaches group *i* to part *i*. The bone tables are 8-byte records in MAIN.EXE: `0x800A3FA8` (0), `0x800A4030` (1), `0x800A40C8` (2, 19 bones), `0x800A4160` (3 and 10), `0x800A41E8` (4-8), `0x800A4270` (9). Slots that share a table can only change together.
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

- Each costume row has its own **Body**: "Leave as is", or any body loaded in the dialog. Every body remembers its own skeleton and bone map. The ticks above the bone map and the dress colours stay as they are set when another body is picked. **Give every costume this body** fills all rows.
- **Tomba slot as installed** is the costume as the project has it now: Tomba on a retail disc, or the swapped body after an install. To make a costume variant, export it, edit it in Blender, import it and give it to one row.
- On import, a face keeps reading art that is already loaded when two things hold:
  - its `T2_` material's picture matches the resident VRAM at that page and palette, texel for texel over the face's UV box;
  - the page and palette are claimed by chunks 0-2.

  Everything else (repainted pictures, new materials) is copied. The install moves only those packets, places each body's art in turn from one shared pool, and treats reused packets as readers that must not change.
- **Tested:** a pig snout with its own 32×32 picture was added in Blender to the installed Tabby and given to the Pig Suits only. 326 of 374 faces reused loaded art, and only 272 halfwords of VRAM were used (2,428 → 2,156 free in every area). In the emulator, all 11 costumes passed, and the Pig Suits draw the snout.

When a disc character's art has no room only because of its shape, `prepare` tries again with its tall patches cut into bands (`TALL_CUTS`), at full detail. This is how Ice Pig Boss (17,256 bytes) and Last Pig Boss (21,580 of the 22,528 allowed) fit Tomba's costume alone. A cut can shift the pieces beside it by up to half a texel.

## Outfits from Blender (2026-11-30)

- **.blend files** go straight into **Import from Blender**. Blender runs headless (`formats/blender/blend_export.py`):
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

With **Dress follows the pants** ticked (one dress only: the body it was ticked on, else the first one worn; the report names the bodies that keep their colours):
- the palette most of its pelvis faces read goes onto slot 4;
- its coloured entries (saturation over 0.35) are recoloured onto each pants item's ramp (Tomba's shorts, slot 0 entries 0-5) by brightness;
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

## Originals from the source disc (2026-11-30)

An install overwrites what it replaces, so anything that needs the game as it was reads the retail files from the disc image the project records (`Originals`, cached under `%TEMP%\tomba2edit-retail`). `Originals.from_paths` takes extracted files instead. With the disc found:

- **Original (retail)** in a costume row puts that costume back exactly: model, bone table and art.
  - Each packet's art is painted back at its own coordinates when nothing still drawn reads what is there now. Otherwise it moves like any new art.
  - Retail costume cells that nothing reads any more count as reclaimable (`costume_art`).
  - Putting a dressed costume back also puts back the pants slot the dress took (`retail_exe`).
  - Verified on the Play-as-Tabby project: all 11 back gives retail models and a byte-identical MAIN.EXE. Tomba alone did not fit there (Tabby's art sits in 782 of his cells, still drawn by 7 costumes); with Tabby re-placed on the rest in the same install it does.
- **Put Tabby back where Tomba replaced her** (`restore_npcs`): her files, overlay tables and texels where they were, for every `TABBY_TARGETS` entry. Other models in each area are checked to still draw the same. SOP/A0F/A0L come out byte-identical.
- **Tomba replaces Tabby** works on a project that has replaced Tomba: his model and art come from the disc. The petrified stone palettes are always learned from her retail pair.
- **Rigs** keep their reference models (for fitting Blender imports), and **Tabby** is offered from the disc once her area has changed.
- **Exported retail art is recognised** after an install: T2 pages and crops matching the retail resident VRAM keep their page, UVs and palette, with texels copied from the disc. A retail Tomba export came back with 170 faces from the disc, instead of 8 new pictures.
- **Variants** read the retail costume pair. Faces moved onto art the project no longer has bring it from the disc (`variant(..., art=, resident=)`). Only pairs with the same faces are offered.

Bodies are rebuilt in their own face order, whichever of their packets were reused, painted back or moved.

## A dress colour per pants item

The three pants buttons under **Dress follows the pants** pick a colour for that item. Each coloured entry takes the colour's hue; its saturation and brightness are scaled so the dress's middle tone lands on the picked colour. Right-click goes back to auto (Tomba's shorts ramp, or the dress's own).

## The outro's tuxedo Tomba (2026-12-01)

The ending shows Tomba in a black (chunk 0x19 file 38) or red (file 39) tuxedo. A0L builds both on the table at 0x801178E0 (A0L 0xE944, code at 0x801093D0 / 0x801094FC), and they have a costume's spare heads and hands (groups 17-20). `TUXEDO_TARGETS` lists them, and **Other characters** in the dialog gives each one a body (or "Original (retail)"). Because they share a skeleton, the two bodies must be on the same rig; a body and its recolour are.

`prepare_npcs` takes a body per target and places every target of an area in one pass, so all the replaced models' art is free at once. Bodies whose art agrees wherever both read it (a body and its recolour) share one copy, and all patches go in one split, biggest-first queue (`plan_many`).

`recoloured(source, change, bones)` makes such a copy: a palette goes through `change` (rgb → rgb) on the chosen parts, and changed palettes are written once to empty spots of the body's VRAM. The Play-as-Tabby mod uses it for the red tuxedo: the white dress becomes black (one black range for whites and their pale-blue shading), blues become pink, and the sandals become black with pink bows.

### Making it fit: chunk 0x19's free VRAM is short bands

Chunk 0x19's free VRAM is 64-halfword bands only 11-16 rows tall (pages 9-13, 29). The imported dress needed about 7,000 halfwords and had 3,270 in a single hair card. On import a file body is now:
- **slimmed:** a big textured quad that is mostly see-through (a hair card) is cut into strips; strips with no opaque texel are dropped and the rest are trimmed to their opaque columns. Its top and bottom edges must be level in the picture; its sides may slant.
- **banded:** every face is cut along the picture's 10-row grid, and each band gets its own copy of its rows (closing row included) in staging. No patch is taller than 11 rows, and faces sharing texels move together band by band. A triangle maps affinely and a quad is cut as two triangles, so the picture stays put to within a texel. New corners on a cut are rounded to whole units, which shifts the pieces beside them by up to half a texel.
- `texture_migrate.clusters` now joins only faces that read a texel in common, not faces that merely touch. Neighbouring bands and strips can then go into different holes.

The dress then needed 4,608 halfwords of patches plus 26 palettes, with 1,016 halfwords of chunk 0x19 left over.

### Import fixes found on the dress

- **Mirrored arms:** a Mirror modifier copies `bone_N` groups to the other side unrenamed. A named face on the far side of the body from its bone goes to that bone's mirror partner (`_mirror_partners`).
- **Hanging cards:** a face off the body, or a big card across it, belongs to the bone at its highest corner. Of the bones at that corner (a skirt's waist is both chest and pelvis), it takes the one nearest where the face hangs.
- **Loose accessories:** in an object that is 75% or more on one bone, a face as near that bone as another joins it. A joined body has no such bone, so it is unaffected.
- **Narrow pictures:** faces carry the file's own UVs (`Face.fine`). A picture that isn't a 256×256 page reads them at its own size and rounds once, so a seam on a one-pixel border column lands on the right texel. A UV of 1.0 is the last texel.
- **16 colours:** reduction gives every distinct colour a say (weight: the square root of its count) and seeds farthest first, so a small, clearly different detail keeps its own entry. A gold zipper on a white dress kept its gold; median cut had merged it into skin. A picture over 16 colours whose faces form separate UV islands gets a palette per island.

**Putting a body on again** (the same dress with its bow's baked shading set to neutral) copies nothing: each new face that has the same corners as an installed face, and reads the same texels, takes over that face's page, palette and UVs (`_take_over`). Whatever does need copying goes into the replaced art first (`plan_many(prefer=)`), because free space means new shards and chunk 0x19 is near the size the game reads. The rebuild changed only TOMBA2.DAT.

Two app fixes came out of scripting the installs:
- Reading the originals finds the source disc without attaching it. Attaching restarts the voice loader, and the install's project reload then pulls the disc image away from that thread mid-read, which caused a Windows access violation.
- The project save waits out a file Windows briefly holds, such as one being virus-scanned (`project._replace`).

Verified on the built disc: both tuxedos read their dress's texels (4,881 each, 0 differ), spares alias Tabby's head and hands, everything else matches the previous disc, and the outro's Tomba reads the same texels as before. The ending itself was not reached in an emulator.

## A second outro dress, modelled separately (2026-12-22)

The red tuxedo can now be its own .blend instead of a recolour of the white dress. What that needed, all in the importer, so any file benefits:

- **Unpacked pictures.** A .blend saved without Pack Resources only names its pictures. The importer looks for them by file name beside the file, then asks for a folder, a .zip, pictures, or another .blend that has them packed (`blend_export.PicturesMissing`, `_picture_files`).
- **Vertex colours are the author's.** Colours painted in Blender are never changed. When some parts have none, the app says which and offers to shade only those (`shaded`): how light falls with facing, height and depth is fitted on the skeleton's own model, with each part's own brightness and range. The checkbox under **From a file** switches it later.
- **Texture detail.** Pictures painted finer than `DETAILS` texels per game unit are scaled down (the game's characters have 0.2 to 0.7). **Automatic** takes the finest detail that fits (`finest_fit`). Texels no face uses are filled in first, so a border does not bleed in, and soles seen only from below keep less. **Keep sharp...** picks the pictures that keep `SHARP` (1.8) times the detail of the rest: laces, buckles, prints. The rest then settles a step lower.
- **Using all of the leftover VRAM.** Art goes where it fits tightest (`_snug_spot`), cells earlier installs painted count as free and are blanked when nothing uses them, and new uploads that lie close are joined (`_gathered`), since each costs at least a sector. The outro's image chunk must stay within 0x53000 bytes; both dresses with sharp boots take exactly that at 0.43.
- **Pieces hold together** (`assign`). A connected piece with 75% of its faces on one bone rides it whole, judged a side at a time for a pair of boots. In any other piece a face goes with the bone it shares the most edge with (`_short_seams`), so no slit opens at the waist.
- **Slanted cards** are cut along their slanted sides and only when that saves at least a third, so a skirt no longer shows bits of its picture outside its UVs.
- **Identical art is stored once** (`plan_many(vrams=, area=)`): two bodies, and the costumes already loaded, share any equal patch or palette wherever it is. Art of characters replaced earlier counts as free.
- **Bands are cut at install** (`in_bands`), only for characters placed in an area's leftover VRAM. They need two to three times the faces, too many for a costume's 0x5800 bytes.

**A skeleton per tuxedo.** Retail A0L builds both tuxedos on one bone table, so a body in platform boots would sink into the ground or have its limbs turn about the wrong points. `split_tuxedo_tables` changes the two builders (0x801093C4 and 0x801094F0) to read `0x80112660 + (file - 38) * 256`, inside a function nothing on the disc calls or points at. Putting both tuxedos back restores the overlay. Checked by running both builders in the interpreter: each outfit asks for its own file and gets its own offsets.

The Play-as-Tabby mod uses corrected copies of the two files, in `mods/Play-as-Tabby/sources`: `tabbers dress (fixed).blend` and `tabbers dressblack (fixed).blend`. Both have closed hips under the skirt (the thighs are open at the top, which showed as a hole from behind). The black one also has its pictures packed and nine red vertex-colour corners on the thighs back to grey.

The ending has still not been reached in an emulator.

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

Runtime VRAM uploads other than the pants palettes are not known to the install.

**See-through bodies.** Every boss pig's model is authored semi-transparent, and the actor draws it solid (render mode 1 with +0x1B clear). `npc_catalogue.bake_blend` writes that into the captured model, so the preview and the installed costume are solid too.
