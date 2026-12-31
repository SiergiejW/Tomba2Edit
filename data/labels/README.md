# Labels

`TOMBA2.DAT` does not contain file names. The IDX gives each SDAT entry a
type id, and `formats/archive/format_detect.py` detects the type of a trail file from its
contents. The tree can therefore show the type and address of a file, such as "the MDAT at 0x1B724",
but not its name.

The names were assigned by hand and are stored in a **labels file**: a list of addresses in one build of
`TOMBA2.DAT`, each with a name. Every `.json` in this folder is loaded at startup. To support another
build, add its file here.

## Selecting the labels file

A checksum cannot be used, because it changes when a disc is edited. Each labels file gets a score
instead: the share of its addresses that exist in the disc's IDX. The correct file scores 1.00 and a
wrong one about 0.02. A score under 0.5 is not a match.

If files were moved by repacking a disc, the score is lower and the program shows a warning, because
names could be assigned to the wrong files.

**File → Load Labels…** loads your own labels file. It is used until you select
**File → Use Built-in Labels**, also after the ISO is opened again.

## Format

```json
{
  "name": "Tomba! 2: The Evil Swine Return (USA)",
  "build": "us-retail",
  "source": "TOMBAMAP_us.txt",
  "dat_size": 9537536,
  "entries": [
    {"start": "053724", "end": "075FDB", "type": "MDAT",
     "name": "Town of the Fishermen"}
  ]
}
```

- `start`, `end` - hex offsets into `TOMBA2.DAT`, `end` inclusive, as in the `TOMBAMAP`
  txt files. Only `start` is used to match a file; `end` is kept for reference.
- `type` - the type in the original map. The program detects the type itself (`formats/archive/format_detect.py`)
  and uses this value in two cases: the tooltip shows when the two are different (two entries in
  `us-retail.json`, where the detected type is correct), and it selects the name of animation files,
  because TANP, BETP, ALFD, ALFP and MDAP have the same format and are all detected as "ANMP". There is
  no table of ids, because ids have different meanings in different builds.
- `name` - the name shown in the tree. Leave it out or use `""` for a file that is not identified; its row
  only shows the address.
- `dat_size`, `serial` - for information only. The disc is identified by the addresses (see above).

## Other sections

```json
  "bins": {"A0F.BIN": "Last Pig Boss", "SOP.BIN": "Intro"},
  "areas": {"0C": "Water Temple"}
```

- `bins` - a description of each overlay in the disc's `BIN/` folder, shown in the BINs tab.
- `areas` - a name for an `AREA_nn` folder in the tree. Optional: an area is
  normally named after the level inside it, taken from its MDAT's own entry, so this is only needed for areas without an MDAT or with a different
  name. Keys are the hex chunk number.

```json
  "poses": {"3f7a9c1e5b0d2468": {"0": "Stand", "4": "Jump start"}}
```

- `poses` - names for poses inside an ANMP, typed in the ANMP tab. Keyed by
  the ANMP's content hash, then pose index.

## Builds

`us-retail.json` is SCUS-94454 and `us-demo.json` the US standalone demo. Other
regions are different builds with different addresses and need their own file -
SLPS-02350 and the SCES discs are not covered by these.

## Converting an old TOMBAMAP

```
python -m game.labels convert docs/reference/TOMBAMAP_us.txt data/labels/us-retail.json \
    --name "Tomba! 2 (USA)" --build us-retail --dat-size 9537536
```

Both files here were made that way, from `docs/reference/TOMBAMAP_us.txt` and
`docs/reference/TOMBAMAPdemo_us.txt`.

## Variable names in decompiled code

`local_names.tsv` is not a labels file. It has variable names for the C code in the BINs and MAIN.EXE
tabs. `game/native_code/local_names.py` derives most names from the code; a line in this file replaces
a derived name. The columns are the BIN (`A0A`, or `MAIN`), the routine, Ghidra's name (shown in the comment after the declaration)
and the new name, separated by tabs. If a variable holds unrelated values one after another, list one
name for each, in code order: `ticks_left,frame`. The program reads the file once, so restart it after a change.

The code tabs and the event editor apply these names when displaying C. They keep the raw routine
keys for searching, following calls and playing routines. When a role cannot be inferred, a name
such as `byte_buffer` or `saved_s3` describes the type or storage. The original identifier appears
in a comment. A name such as `actor_work_84` identifies an offset in an actor record whose purpose
can vary by routine.

Function and global names come from `scripts/ghidra/tomba2_names.tsv`. Regenerate that file with
`python scripts/export_ghidra_names.py` after editing the source lists in the same folder.
`game/native_code/preview_names.py` adds local jump targets, fields and symbolic constants to the
display. For example, `SFX_129 /* 0x81 */` names a sound ID in a call and preserves its spelling.
An arithmetic expression in the same argument stays an expression. The C export, matching source
archive, Ghidra project and game binaries are unchanged.
