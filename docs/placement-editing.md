# Level item placement

The Level Editor palette adds persistent chests, AP crystals, inventory
items, red/blue apples, and weapons. Defaults are a red chest containing
100 AP, a 100 AP crystal, Red Key, a red apple, and Boomerang. Changing an
item also displays the category read from the game's inventory definition:
equipment, usable/contextual, or story/automatic.

Outdoor placements use the actual SCLD collision lane. A chest's heading
comes from that lane; its native record has no independent rotation field.
Town chests use native behavior 4, whose plane byte supplies their yaw.
Interiors currently support chests. Native loose pickups do not receive an
interior ID from the placement-table spawner, so adding them indoors is
disabled.

The editor stages the full native pickup record, including contents,
color, lane, position, and behavior. A new record joins one of the area's
own tables holding the same kind of record: chests go to a chest table
(walked by `f_SpawnPersistentPickupPlacementTable`), everything else to a
loose-pickup table (walked by the 32-record cluster manager). Retail never
mixes the two. Each table holds at most 32 records.

Where an area has no table of the right kind, or its tables are full, it
gets another one (`game/objects/pickup_tables.py`). MAIN.EXE's array of
42 pointers is fully used, so the table lies in the area's own overlay with
a short program in front of it, and a record in the area's object tables
runs that program once. It lends the array's entry to the game's own
routine and puts it back. The memory for moved tables is shared by all
levels; the editor says when it is used up. The one section of Kujara
Village the game loads without objects (section 4) shows none of these.

## Doors, tunnels and machines

- **Doors** come in pairs: drop one, then the other, in the same level or
  another. A door can be for anybody, or only for a laughing, crying or tiny
  Tomba. Using one is Up and Circle on the near side of it. They work in the
  nine main areas; six share two blocks of the NPC region.
- **Minitta tunnel** shrinks Tomba one way and gives his size back the other.
- **Objects of the levels** are freed from their place. In their own level they
  run the program that is there anyway:

  | Level | Objects |
  | --- | --- |
  | Town of the Fishermen (A00) | swing, wooden and tipping barrel, seesaw, pole, springboard, swinging platform, Koma pig, water plants |
  | Large Mine Underground (A01) | hanging chain, fire anemone, Capper, Koma pig |
  | Kujara Ranch (A04) | snowball, egg, tilting plank, ice pillar, sucking anemone, big ice pig, bar to swing on, rope to pull, snowball to roll in, armadillo, red and blue Kokka bird, Koma pig, water plant |
  | Kujara Ranch Summit (A05) | stone and ice block, hanging grab point, Toradako, water plant |
  | Donglin Forest (A06) | climbing swing, fruit with a face, spiked chestnut, horn to swing on, vine ladder, swinging cocoon, basket balance, peg, mushroom, wandering flame, banshee, Koma pig, water plant |
  | Water Temple (A08) | geyser with a platform, turning hammer, crab, swimming Koma pig, flying spiker, water plant |
  | Earth Pig boss (A0D) | bridge that falls apart |
  | Water Pig boss (A0E) | trampoline |

  AP chests and magic flowers are in several levels; one that has its own uses
  it, the others take a guest.

  Each of the five levels with a Koma pig has a kind of its own; it comes first in
  the palette. The others bring their models, moves and program along: the
  town, mine, forest, ranch and temple ones do not fit in every level, and the editor shows a message then.

- A **red plus** at the upper right of a palette picture marks what the open
  level doesn't have yet: its model, and for an object its program, is taken
  from another level first. Once one stands there, the plus is gone.
- **Enemies** each have their own picture in the palette. Others of a level's own
  creatures are copied with Ctrl+C or Duplicate.
- **Save point**: a copy of one of the level's own. Its look (wooden, metal,
  snowy or mossy) is chosen in Selected.

- **In another level** an object is a guest: its routines, models and textures
  are taken along and go into the memory behind that level's program. What
  that means:
  - A00, A01, A04, A05, A06, A08 and A0A to A0F take guests. The towns (A02, A03, A07)
    have no code for grabbing or hitting objects, so guests cannot be added there.
  - The room left decides how many kinds fit, eight at most. A00, A05, A06
    and A08 have about 20 KB, A04 has 54, A01 has 100. More of the same kind
    costs next to nothing.
  - Some are too big for some levels: the anemones fit in A01, A04 and A05
    only, the barrels and the seesaw not in A06 and A08, the chain not in A00
    and A06.
  - Sounds and effects from the guest's own sound bank are left out or
    replaced by common ones. Guest blocks do not stop one another.
- The swinging platform swings along its path and carries Tomba. In A00, its
  own level, it needs a path along the Z axis; so does the tilting plank
  everywhere.
- What can hide an item gives it once per saved game. The ice pig: two hits
  with the Fire or Torch Hammer. The anemones: throw an enemy at one, then hit
  it, the sucking one with the Fire or Torch Hammer, the burning one with the
  Ice or Glacier Boomerang. The burning one can also be picked up and thrown
  while it rests. The flower: use any bucket of water next to it. The rope:
  hang on it. The peg: hammer it in. The mushroom: any hammer.
- An added bridge gets its boards back once Tomba is far away.
  The crab and the swimming pig belong in water; without any, the pig swims at
  the height it was put at.
- The vine ladder is left with a jump and a direction, as in Donglin Forest.
  The arm of the basket balance runs along the path.
- An object in its own level can need a package there too. It holds only what
  had to be changed; the rest is used where the level has it.
- Five objects share a block of the NPC region, ten when they are water plants.
  The demos have none of this.

- After an object is added the level is not simulated anew: what was on screen
  stays, and only the new object is run (`gui/level/loading/scene_growth.py`).

`game/objects/warp_doors.py`, `game/objects/door_models.py` and `game/objects/machines.py` have the
code they run on; `game/objects/transplant.py` takes routines out of a level's program,
`game/objects/guests.py` puts them into another, `game/objects/guest_look.py` brings the models.

## Props with a model of your own

Drop **Prop** and choose one of three sources: a model this level has, a model
of another level (it is copied into this one with its textures), or a file (GLB,
OBJ, FBX, Blender). It works in the game's levels and in added ones. Undo takes
the object away again; the model stays in the level and can be used once more.
`gui/level/placing/own_prop.py` puts it in.

## RAM used by added data

The game uses every byte of its 2 MB. Measured over 70 retail savestates
in every area, the only range that is never written is **0x8014E944
(the end of A00, the largest overlay) .. 0x80157002**:

| RAM | contents |
| --- | --- |
| 0x80108F9C .. overlay end | the area overlay's code and data |
| overlay end .. 0x8014E944 | free behind the smaller overlays; guests from other levels go here |
| **0x8014E960 .. 0x80157000** | **free: editor extension window** |
| 0x80157000 .. 0x80158000 | live 4 KB block |
| 0x80158000 .. 0x8017C800 | resident System chunk: shared pickup sprites, chest models |
| 0x8017C800 .. 0x8018A000 | live |
| 0x8018A000 .. | the area's own data chunk |

A table that becomes larger is moved to its own slot in that window. It is stored in the overlay file,
which is padded up to the slot, and MAIN.EXE's pointer is updated.
Original overlay code and data keep their addresses; MAIN.EXE keeps its
retail size. Slots are globally distinct, so one overlay's padding never
reads as another's table.

The first version of this feature put its data at overlay `+0x70000`,
which is inside the resident System chunk. Loading any padded overlay
zeroed the shared sprite bank; the sprite part loop
(`f_DrawActorSpriteParts`) then read a part count of 0, never ended, and
its GPU packets overran BSS into the BIOS interrupt chain at 0x80102440.
Every level crashed on load. Projects saved that way are repaired
automatically when opened (`pickup_edit.repair_legacy_layout`).

New records receive unique persistence bits from the upper half of the
game's 128-byte collection banks. All project area overlays are checked;
shipped/scripted placements keep the lower half. Existing saves preserve
their collected items. Apples and other pickups use separate banks.

## Inventory items beyond the native reward list

Inventory item IDs and ground reward selectors are different. The US
retail game has 51 native ground rewards; Red Key has an inventory
definition but no ground reward. The editor can prepare up to 77 additional
reward definitions on the verified US executable layout. All 22 area
overlays receive the same extended table at the head of the free window
(0x8014E960). Five audited MAIN.EXE instruction pairs then select that
table. Every reader acts on a live pickup actor, which only exists while
an area overlay is loaded, so no copy is kept in MAIN.EXE.

Rewards drawn from an area's own sprite bank (Boomerang, Hammer, keys,
pig nose panels...) are numbered in that area's own sprite file and
sequence table. They are offered only in areas whose shipped records show
them; elsewhere the index names a different sprite or runs off the end
of the table. The inventory item is still available as a shared-icon
custom reward.

Additional items use the resident Lunch Box pickup presentation. The UI
labels these with **shared pickup icon**. Their inventory item ID and
acquired-item message are the chosen item's, including Red Key; a key is
not silently replaced by another reward. Native item-grant behavior still
applies, including equipment and quest effects. Harp/pearl components whose
native grant deliberately requires a quest-specific actor are disabled.
Other builds retain their native supported reward choices until their
custom-reward patch has been verified.

Enabling this extension stages MAIN.EXE and all 22 overlays as one project
transaction. Keep those files together when exporting; the Level Editor
does this automatically. The extension refuses unknown instructions,
inconsistent overlay tables, occupied reserved addresses, and unsupported
build layouts.

## Verification

`python -m unittest tests.test_pickup_edit` checks table growth, repeat
saves, collision-lane/configuration persistence, save-bit isolation,
capacity limits, independent relocation across areas, custom reward
transactions, and executable guards. When local US retail files are
present, it also executes the edited MIPS initializer and item-grant code:
custom Red Key resolves to inventory ID 29, increments its actual inventory
quantity, and queues acquired-item message `(29, 2)` without unmapped memory
accesses. Message display, sound, and effects are stubbed in that check.

The native-code check and editor round trips do not replace an emulator
playthrough covering collection, chest opening, save/load, and area changes.
