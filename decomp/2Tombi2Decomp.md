# Additional US retail C sources

`2Tombi2Decomp.zip` is an offline source snapshot from
[afsenovilla/2Tombi2Decomp](https://github.com/afsenovilla/2Tombi2Decomp),
commit `135b5310ac707a9c78e690b2bbf872f4a94fd0b9` (2026-12-31, 100 % of the code bytes matched according to its README;
routines written by hand in assembly have no C).

It contains C sources, headers, US symbol maps, the upstream README and
third-party notices. No game binaries, assets or generated assembly are included.
The upstream attribution is preserved in `THIRD_PARTY_NOTICES.md` inside the ZIP.
These are reconstructed sources, not original Whoopee Camp source files.

The code viewer first uses its annotated Ghidra export. When a function is
missing, `game/native_code/matching_sources.py` looks up its C definition by **image and
address** in this snapshot. Named functions use `config/symbol_addrs_*.txt`;
`func_80xxxxxx` names encode their own addresses. An `INCLUDE_ASM` declaration
is not treated as an available C definition. Each displayed additional function
includes its upstream path and commit. This does not change disc export or
execute the added sources.
The event editor's Handler code window also shows this C, whenever there is any, in
its own Matching C tab next to Ghidra's. The addresses describe the US retail build only.

To reproduce or refresh the snapshot, download a GitHub source tarball at the
desired commit, then run:

```powershell
python scripts/import_matching_sources.py path/to/source.tar.gz --commit FULL_COMMIT_SHA
```

Update this provenance note when changing the pinned commit. PyInstaller bundles
the ZIP so source viewing also works offline in packaged builds.

## Names for Ghidra

`../scripts/ghidra/ImportTomba2Names.java` names the functions and data of a Ghidra project from
`../scripts/ghidra/tomba2_names.tsv`. That list combines `symbols_us.json`, the names from this snapshot
and `../scripts/ghidra/function_names.tsv`, which names functions that the other two leave unnamed.
The last column of `function_names.tsv` gives the reason for each name. Some of these names only say
part of what the function is for:

- `f_UpdateCapperState1_7`: runs while the bytes +4 and +5 of the actor are 1 and 7.
- `f_DrawAreaEffect03`: draws entry 3 in the effect table of the area.

`more_names.tsv` names data, scratchpad variables, and functions that only Ghidra has:

- `g_StuckFishhookQuestNpcScript_80149564`: data, named by the routine that uses it and by how it is used.
- `g_Tomba_x0DC`, `g_Save_x048`: the byte at that offset in Tomba's actor or in the saved game.
- `g_AreaFile20`: pointer to file 20 of the area.
- `g_SharedActorB`: a variable that each area uses for something else. The names per area, such as
  `g_EvilPigActor` in the boss areas, are in the rows of kind `area`. Ghidra shows them in a comment.
- `f_InitializeMineTomba_A01`: a call into an overlay by plain address.
- `NotCode_8014DCAA`: data that Ghidra took for a function.

The BINs and MAIN.EXE tabs of Tomba2Edit show the same names (`game/native_code/game_names.py`).

Default names (`FUN_...`, `DAT_...`) are replaced, and so are partial names from an earlier import,
such as `f_UpdateObject13Actor`. Where a name set by hand differs, it is
kept and the difference is printed to the console.

1. Open the US retail program in Ghidra (`MAIN.EXE_US_DECOMP.gzf` or a project made from it).
2. In Window > Script Manager, add the folder `scripts/ghidra` under Manage Script Directories.
3. Run `ImportTomba2Names.java` from the category Tomba2. One Undo reverts it.

The overlays have to be in address spaces named after them (`A00`, `SOP`, ...). Overlays that the
program does not contain are skipped. Run `python scripts/export_ghidra_names.py` to rebuild the
list after any of the three sources changes.
