# Boot mods: straight to the title, skip the story intro

Two checkable entries under **Mods** (every full release, found by code pattern). Code: `game/playtest/skip_intro.py`, menu `gui/main_window/skip_intro.py`.

- **Boot Straight to the Title** removes the Whoopee Camp logo (`MOVIE/LOGO.STR`) and the opening anime (`MOVIE/OP.STR`, about a minute). The game boots to the New Game / Load Game menu.
- **Skip the Story Intro** means New Game goes straight to the first area. The story intro is skipped: the letter, the vortex and Tomba jumping into the sea. In retail, Start also skips it.

![A disc built from a project with both mods: title, Loading, then area 0](screenshots/skip-intro.png)

## What a retail boot shows (no buttons pressed, Beetle PSX, 60 fps frames)

| frames | what | from |
|---|---|---|
| 0-1100 | Sony and PlayStation logos | BIOS |
| 1200-1400 | "Sony Computer Entertainment America presents" | `SCUS_944.54` |
| 1800-2370 | Whoopee Camp (`LOGO.STR`). Its last frame stays up while MAIN.EXE loads, until ~3150. | `SCUS_944.54` |
| 3300-7100 | opening anime (`OP.STR`) | DEMO.BIN |
| 7350 | title menu | DEMO.BIN |

With **Boot Straight to the Title**, the game skips its Sony presentation, Whoopee Camp logo and opening movie. The console BIOS still runs and MAIN.EXE takes time to load. The title still cycles through its attract demos when left idle.

## Boot Straight to the Title

- `SCUS_944.54` is the boot executable from `SYSTEM.CNF`, loaded at `0x80010000`. Its `main` (`0x800111B4`) first runs the anti-modchip CD checks (`0x80011A0C`, `0x80011A78`) and "presents" (`0x80010D54`). Then it loops `jal 0x8001138C` / `beq v0, zero` at `0x800112BC`. `0x8001138C` plays `\MOVIE\LOGO.STR` and returns nonzero at the end. After the loop, `main` LoadExecs `cdrom:\MAIN.EXE;1`.
- DEMO.BIN is the title overlay at `0x80106228`, with its state in worker `+0x48`. State 0 sets up. State 1 (`0x8010641C`) calls the movie player `0x80106F80(0)` (`\MOVIE\OP.STR`) until it returns 1, and any button ends it early. State 2 is the menu. After about 7.5 seconds idle, state 7 plays a demo and goes back to state 0.
- Patch: both calls become `addiu v0, zero, 1`, so each loop takes its own "finished" exit at once. That is `SCUS_944.54` `0x800112BC` (file `0x1ABC`) `0C0044E3` → `24020001`, and DEMO.BIN `0x8010641C` (file `0x1F4`) `0C041BE0` → `24020001`. The presentation renderer initializes its state at `0x80010E8C` to 3, which runs the display cleanup immediately. The disc checks still run.

## Skip the Story Intro

- GAME.BIN is loaded at `0x80106228`. It runs the top-level state in the main worker's `+0x48` (state), `+0x4A` (step) and `+0x4C`/`+0x4E` (sub-steps). The worker pointer is at `0x1F800138`.
- New Game (`0x801086E0`) calls `f_NewGameSetDefaultValues`. That clears the save block at `0x800BF870` (0x5F4 bytes), leaves area 0 and sets `src_IntroCutscene` (`0x800BF89C`) to 2. Then it sets state (2,0).
- The (2,0) handler is `0x8010882C`. It calls SOP.BIN's intro controller `0x80109450` every frame. SOP is loaded at `0x80108F9C`, and its state is at `+0x50`. SOP's last state (`0x801096FC`) stops its worker and the CD, zeroes `+0x4E..+0x54`, bumps `+0x4C` and clears `0x800BF9B4`. The handler then moves to (2,1), the area load that Load Game (`0x80108720`) also uses. Area 0 sees `src_IntroCutscene == 2`, loads OPN.BIN and plays Tomba washing ashore.
- Patch: GAME.BIN `0x801088A8` (file `0x2680`). `jal 0x80109450` · `nop` · `j 0x801088C8` · `nop` becomes `lw v1, 312(s0)` · `nop` · `sh zero, 78(v1)` · `sh zero, 82(v1)`. It does what SOP's last state leaves behind, then falls into the handler's own "intro done" path at `0x801088B8`. SOP.BIN is not touched, so the editor's intro scene and the attract demos still use it.
- At the first frame of the area-0 opening, the save block and the BSS before it were byte-identical to a retail run that watched the whole intro. The only differences were stale bytes in freed actor-pool records. The fisherman, the burning house and free play all ran normally after it.

## Files

- Patched files go in the working project, never the source disc: `BIN/DEMO.BIN`, `BIN/GAME.BIN` and `SCUS_944.54` at the project root. Each starts from the project's copy, the opened game folder's copy or the source disc. The patched words are checked against retail (or the patch) first, and anything else is refused. Turning a mod off writes the retail words back.
- The first toggle also copies the other mod's files unchanged into the project, so a project made from a plain game folder never needs the disc for the second one.
- Build Disc, Save ISO and Export ship the patched files. The `BIN/` files go in the manifest's `overlays` list and the boot executable under `boot_exe`, so Save Project and a packed `.t2p` keep them.
