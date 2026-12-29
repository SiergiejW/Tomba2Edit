# Additional US retail C sources

`2Tombi2Decomp.zip` is an offline source snapshot from
[afsenovilla/2Tombi2Decomp](https://github.com/afsenovilla/2Tombi2Decomp),
commit `283a67e30e5dae0a128ee81fec9af2d278990480` (2026-12-24, 95.0 % of the code bytes matched).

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
