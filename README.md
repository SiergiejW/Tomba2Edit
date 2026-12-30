# Tomba2Edit

**An editor for _Tomba! 2: The Evil Swine Return_ (PlayStation). It opens a disc image of the game, edits its contents, and builds a new disc image that you can play. It supports translating the game into other languages and testing levels directly in the DuckStation emulator.**

You can add new levels, move objects, edit dialogue and event scripts, translate the game into another language, replace
music, play as another character, edit collision, and export levels and models to Blender and back.
**Test run** starts the open level in DuckStation with your current edits, and **Build ROM** creates the
new disc image.

None of this requires knowledge of the file formats. The known formats are documented in the code and
in `docs/`.

The project is based on years of research by the
**[Tomba Club](https://tomba.club/wiki/Tomba!_2:_The_Evil_Swine_Return/Technical_information)**. See
[Credits](#credits).

[![Watch the Tomba2Edit trailer](https://img.youtube.com/vi/URcoukT6tPk/maxresdefault.jpg)](https://www.youtube.com/watch?v=URcoukT6tPk)

---

## Features

### Level editor

Select a level from the list on the right. The camera starts at Tomba's starting position. The editor
runs the game's own code to create the objects of the level, so enemies, crystals, windmills and
waterfalls have the same positions and animations as in the game.

![The Town of the Fishermen in the level editor](docs/screenshots/level-editor.png)

### Editing and adding objects

Click an object to select it, then drag it or type its position. Chests, crystals, items, weapons and
enemies can be added from the palette at the bottom. `Ctrl+click` selects several objects, to move, copy,
duplicate or delete them together. *Test run* starts the level in DuckStation to test the change.

![A barrel seesaw selected in the town](docs/screenshots/level-objects.png)

### Playtest in DuckStation

*Test run* builds a temporary disc image with your current edits and starts the open level in
[DuckStation](https://www.duckstation.org), without going through the title screen and the intro. A window
opens first, where you select the starting position and Tomba's equipment, items, completed events and life.
In boss levels it can also skip the boss's intro dialogue.
DuckStation is not included and has to be installed separately.

![The Test run window with the starting position and Tomba's equipment](docs/screenshots/playtest.png)

* `F5` runs the level again with your latest edits and the same settings.
* **Live Reload** changes the game that is already running, and Tomba stays where he is. Changes to level
  geometry, collision, dialogue, event scripts and object settings are visible at once. Added and removed
  objects, textures and music appear after you enter the level again. If a change does not fit in the running
  game, the editor says so and leaves it as it was. It needs the *Quick start* option, and works on Windows
  and with the DuckStation AppImage on Linux (not tried there yet). See [Live Reload](docs/live-reload.md).

### Adding new levels

New levels are added to the game without replacing the original ones. A project can have up to 16.

1. Click **Add new level...** above the level list and select the level to copy.
2. Select **Full copy** to copy everything, or **Bare terrain** to copy only the terrain, collision,
   textures, background, doors, passages and rooms. With **Empty dialogue texts** the bare level starts
   with blank texts to write your own in; the original keeps its own.
3. Under **Opens at**, tick the entrances that should open the new level instead of the original. If no
   entrance is ticked, the level can only be reached with *Test run*, or through a door or warp post that
   you add in the editor.
4. Edit the new level like any other: replace its geometry with your own from Blender, draw its
   collision, and add objects, NPCs, doors and music.

![The Add new level window](docs/screenshots/new-level.png)

**Important:**

* A new level keeps the area number of the level it was copied from, so both share the same story
  progress. Crystals and chests are counted separately.
* Imported geometry has no collision. Tomba passes through it until collision is added in the
  [collision editor](docs/collision-editing.md).
* New levels work in every full release of the game, but not in the demos. See
  [version support](docs/version-support.md).

### Collision editor

Floors, walls, ceilings and water are edited as lines in the 3D view. New geometry has no collision
until you add it here. See [collision editing](docs/collision-editing.md).

![The collision editor in the Large Mine](docs/screenshots/collision.png)

### Event editor

Every conversation is shown as a list of actions: turn to Tomba, play an animation, show text, wait,
move the camera. Actions can be edited, reordered, added and deleted.

![A conversation in the event editor](docs/screenshots/events.png)

### Text and translation

The game can be translated into other languages: dialogue, item names, menus and place names. Edited
text is previewed in the game's dialogue box, and its voice clip can be played. The whole script can be
exported to JSON, a spreadsheet (CSV), Poedit and Weblate (PO) or plain text, translated in another program
and imported again. See [translating the game](docs/translating.md).

![A line of dialogue with its preview](docs/screenshots/text-editing.png)

Missing letters can be drawn on the font page. The large menu words are images and can be edited there
too.

![The font page with the word Items selected](docs/screenshots/translation.png)

### Main character

Each of Tomba's costumes can be replaced with another character from the game, or with your own model
from Blender.

![Tomba in the Main Character tab](docs/screenshots/main-character.png)

### Models, animations and sprites

![Tomba in one of his 239 animations](docs/screenshots/animation.png)

![An apple in the sprite editor](docs/screenshots/sprites.png)

### Level geometry

![The ground and houses of the Town of the Fishermen](docs/screenshots/level-geometry.png)

### Music and movies

Play the music, edit its notes or replace a track, and save the movies as video files.

![The list of music](docs/screenshots/music.png)

![A frame of the opening movie](docs/screenshots/movies.png)

---

## Getting started

1. Make a disc image of **your own copy** of the game. A **BIN/CUE** of the US release works best: only
   BIN/CUE keeps the music, the voices and the movie sound.
2. Download Tomba2Edit from the [Releases page](https://github.com/SiergiejW/Tomba2Edit/releases), or
   [run it from source](#running-from-source). The Windows version is the `.exe`. Releases that also have
   macOS and Linux versions list them as separate files: `macOS-arm64` for Apple processors,
   `macOS-x86_64` for Intel Macs, and `Linux-x86_64`. The macOS version is not signed, so the first time
   open it with right-click > Open.
3. Press **Open ROM** and choose `Track 1.bin`.
4. Make your changes and press **Save Project**.
5. Press **Build ROM** to create a disc image that you can play.

Your original disc image is never changed by saving a project.

[Your first mod](docs/first-mod.md) goes through these steps with an example.

ISO images, extracted folders and Special Edition CAR images are supported too, but a plain ISO cannot
contain the voices and the streamed music. See [disc images](docs/disc-images.md) for details and
[version support](docs/version-support.md) for the European, Japanese and demo releases.

> Tomba2Edit does not include the game. You need your own disc.

---

## All features

**Levels**
* Add pickups, chests, doors, signs, save points, machines, NPCs and enemies. See
  [placement editing](docs/placement-editing.md). Levels whose lists of pickups are full, or that have none,
  get another one by themselves
* Connect doors and exits to other places. See [warp destinations](docs/warp-destinations.md).
* Add up to 16 new levels. See [adding new levels](#adding-new-levels).
* Export a level to Blender and import the edited version. See the
  [Blender guide](docs/blender-geometry.md).
* Change a level's weather, haze and music
* See how much memory a level still has for textures, models, objects and code
* Test a level in DuckStation from a selected position, with selected equipment, items and events
* Update a running test with Live Reload

**Characters and pictures**
* See each character, enemy, animal and boss in 3D with its animations, and click a line of dialogue to hear it
* Play the actions and attacks of enemies and bosses on a timeline, with their projectiles and sounds, and go
  from an action to its animation or its sound
* Change how an enemy behaves, for example how far it sees, how fast it moves and how often it shoots. Which
  settings there are depends on the enemy
* Export models with their textures and animations as glTF/GLB, or as OBJ
* Import your own models and animations. See [character swap](docs/character-swap.md).
* Paint sprites and textures, or import them from PNG
* Save an animation or a level view as a GIF

**Text**
* Export the whole script with the original lines and speakers to JSON, CSV, PO or plain text, and import the
  translation
* Keep a glossary of names, and mark the lines that need another look
* Find and replace in all texts, and list the ones that are not translated or too long for the screen
* Edit item names, menus and place names
* Edit quests: their names, AP rewards and order in the menu, and which quest a place in the game uses
* Add one new quest, in the only record that the game left empty
* Japanese text, including characters from the console's BIOS font

**Sound and movies**
* Export music, voices and sound effects to WAV or MP3
* Export and import MIDI, or change the notes in the editor
* Save movies as pictures or, with [ffmpeg](https://ffmpeg.org) installed, as MP4, MKV or AVI
* Replace the picture or the sound of a movie with your own video or audio file (also needs ffmpeg)

**Projects and discs**
* Share a mod as an xdelta or PPF patch, which does not contain the whole game, and apply such patches. A text
  file with the mod's title, version and required disc is written next to it. See
  [sharing a mod](docs/sharing-mods.md).
* Check a project before building it: doors that lead nowhere, floors without collision, letters missing
  from the font and full memory
* See which level leads to which on a map, with the levels that have no way in or out
* List what a project changes, restore parts of it, and merge another project into it. See
  [working with other people](docs/merging-projects.md).
* Recover unsaved work after a crash from an automatic copy, saved every 5 minutes
* Replace any file and rebuild the disc
* [Skip the intro](docs/skip-intro.md) and go straight to the title screen
* View the game's code next to its decompiled C code

**Interface languages (25):** English, Arabic, Armenian, Bengali, Chinese (Simplified), Czech, Dutch, Estonian,
Finnish, French, German, Hindi, Indonesian, Italian, Japanese, Latvian, Polish, Portuguese, Russian,
Slovenian, Spanish, Swedish, Turkish, Ukrainian and Urdu.

---

## Controls in 3D views

Hold the **right mouse button** to look around and move with the keys.

| Do this                         | To                               |
| ------------------------------- | -------------------------------- |
| Hold right button, move mouse   | Look around                      |
| ... with `W` `A` `S` `D`        | Move                             |
| ... with `Q` / `E`              | Move up / down                   |
| ... with the wheel              | Change speed                     |
| `Shift`                         | Move faster                      |
| Middle-drag                     | Orbit                            |
| `Shift` + middle-drag           | Pan                              |
| Wheel                           | Zoom                             |
| Click                           | Select; click again for one part |
| `Ctrl` + click                  | Select several objects           |
| `Ctrl` + `D`                    | Duplicate the selection          |
| `F`                             | Move to the selection            |

**On a trackpad:** scroll or pinch to zoom, `Shift` + scroll to pan, and drag with `Alt` (`Option` on
a Mac) to orbit.

---

## Running from source

Python 3.10 is required, which is also the version used for the release builds.

```bash
pip install -r requirements.txt
python main.py
```

An optional C module makes levels load much faster. Building it requires Visual Studio's C++ tools on
Windows, or `cc` on other systems. Without it the program works the same, but slower.

```bash
python -m psx.native.build
```

`pip install lameenc` adds MP3 export. To build an executable, run `pyinstaller main.spec`.

`python scripts/run_tests.py` runs the tests. The ones that need the game's files are skipped if those
are not in `tomba2/`. GitHub runs the others on Windows, macOS and Linux after every push.

---

## Code structure

The `__init__.py` of each folder describes its contents.

```
main.py        starts the program

formats/       the game's file formats, one folder per type:
                 levels (level_geometry, level_collision, level_background, level_drawmaps),
                 models, animation, textures, sprites, text, audio, movies
game/          code specific to Tomba! 2: objects, characters, events, new levels
psx/           PlayStation hardware: CPU, GPU packets and VRAM
disc/          reading and writing disc images
gui/           the user interface
  main_window/   the main window and its menus
  level/         the level editor
  dialogs/       larger dialogs
  widgets/       widgets shared by several views

data/          names of the game's files and sounds
decomp/        names and addresses of the game's code, for each release
docs/          guides, format notes and screenshots
examples/      small research tools and older experiments
icons/         icons used by the program
scripts/       development tools
tests/         automatic tests
```

Each folder in `formats/` contains the parser, the renderer and the user interface panel of its file
type.

| Content | File type | Folder |
| --- | --- | --- |
| The ground and buildings of a level | `MDAT` | `formats/level_geometry/` |
| Floors and walls | `SCLD` | `formats/level_collision/` |
| Level backgrounds | `BGMP` | `formats/level_background/` |
| Visible parts of a level | `DRWA`, `DRWB` | `formats/level_drawmaps/` |
| Characters, enemies and items | `SMST` | `formats/models/` |
| Animations | `ANMP`, `TANP` | `formats/animation/` |
| Sprites, such as pickups | `SPRT` | `formats/sprites/` |
| Textures | `IMG` | `formats/textures/` |
| Dialogue, menus and the font | `TXTD`, `TXT2` | `formats/text/` |
| Music, sounds and voices | `SEQ`, `VAB`, `XA`, `VAG` | `formats/audio/` |
| Movies | `STR` | `formats/movies/` |
| The archive with most of the files | `DAT`, `IDX` | `formats/archive/` |
| The game's code | `MAIN.EXE`, `*.BIN` | `formats/executable/` |

The [development notes](docs/discoveries.html) describe how the formats and the game code were
analysed, and contain the original code comments. Download the file and open it in a browser.

---

## Contributing

To report a bug, [open an issue](https://github.com/SiergiejW/Tomba2Edit/issues) with the release of the
game and the steps to reproduce it. After a crash, Tomba2Edit offers to open an issue with the error filled in,
without the names of your folders. The full log is `crash.log` in the program's folder.

Suggestions, translations, documentation, code and research on the game's files are welcome. Research
tools are in `examples/research/`, and format notes in `docs/reference/`.

The project is in active development. Text, levels, models, sprites and disc building are fully usable.
Some parts of the game's data are not documented yet.

---

## Credits

Tomba2Edit is developed by **SiergiejW**. It is based on the research of the
**Tomba Club** reverse-engineering community, in which **Vervalkon**,
**SiergiejW** and other members took part. Thanks to everyone who contributed
research, testing, documentation and technical discoveries.

* **[Tomba Club Wiki](https://tomba.club/wiki/Tomba!_2:_The_Evil_Swine_Return/Technical_information)** - technical documentation
* **[Tomba Club Discord](https://discord.gg/7RPgnxrTt)** - discussion and collaboration

With thanks to the **Tomba Club** as a whole, and to **Vervalkon**, **Folkin**,
**Tramontane**, **RiSNFoX**, **Zerovii**, **Dada**, **AtanoKSi** and
**Dedok179**.

---

## Licence

The code is under the [MIT licence](LICENSE): use, change and share it,
keeping the notice that credits SiergiejW as the author of the application and
the [Tomba Club](https://tomba.club) as the source of the research. The licence
does not cover Tomba! 2 itself, its data or its artwork, which belong to their
owners.

---

## Keywords

**Tomba! 2, Tomba 2, Tombi 2, Tomba 2: The Evil Swine Return, Tombi 2: The Evil Swine Return, Tomba 2 Evil Swine Return, Tombi 2 Evil Swine Return, Tomba 2 PlayStation, Tomba 2 PS1, Tomba 2 PSX, Tomba 2 game, Tomba 2 tools, Tomba 2 editor, Tomba 2 game editor, Tomba 2 modding, Tomba 2 modding tool, Tomba 2 modding tools, Tomba 2 ROM hack, Tomba 2 ROM hacking, Tomba 2 ROM hacking tools, Tomba 2 hack, Tomba 2 fan translation, Tomba 2 translation, Tomba 2 translation tool, Tomba 2 localization, Tomba 2 text editor, Tomba 2 text editing, Tomba 2 repacker, Tomba 2 exporter, Tomba 2 extractor, Tomba 2 asset extractor, Tomba 2 asset extraction, Tomba 2 data extraction, Tomba 2 DAT extractor, Tomba 2 DAT repacker, Tomba 2 IDX, Tomba 2 DAT IDX, Tomba 2 ISO editor, Tomba 2 ISO builder, Tomba 2 BIN CUE, Tomba 2 disc image, Tomba 2 game files, Tomba 2 file formats, Tomba 2 reverse engineering, Tomba 2 research, Tomba 2 game data, Tomba 2 game assets, Tomba 2 resources, Tomba 2 archive editor, Tomba 2 archive extractor, Tomba 2 level editor, Tomba 2 level viewer, Tomba 2 level modding, Tomba 2 collision editor, Tomba 2 collision viewer, Tomba 2 map editor, Tomba 2 map viewer, Tomba 2 3D editor, Tomba 2 3D viewer, Tomba 2 3D models, Tomba 2 model viewer, Tomba 2 model extractor, Tomba 2 model exporter, Tomba 2 character models, Tomba 2 animation, Tomba 2 animation viewer, Tomba 2 animation exporter, Tomba 2 skeleton, Tomba 2 textures, Tomba 2 texture viewer, Tomba 2 texture extractor, Tomba 2 sprites, Tomba 2 sprite editor, Tomba 2 sprite extractor, Tomba 2 spritesheet, Tomba 2 VRAM, Tomba 2 graphics, Tomba 2 background graphics, Tomba 2 audio extraction, Tomba 2 sound effects, Tomba 2 BGM, Tomba 2 music extraction, Tomba 2 WAV, Tomba 2 MP3, Tomba 2 glTF, Tomba 2 GLB, Tomba 2 Blender, Tomba 2 3D export, Tomba 2 asset viewer, PlayStation modding tools, PS1 modding tools, PSX modding tools, PlayStation ROM hacking, PS1 ROM hacking, PSX ROM hacking, PlayStation reverse engineering, PS1 reverse engineering, PSX reverse engineering, PlayStation game editor, PS1 game editor, PS1 asset extraction, retro game modding, classic game modding, game preservation, video game preservation, fan localization, fan translation tools, ROM hacking tools, game reverse engineering, game asset extraction, DAT file editor, DAT file extractor, DAT repacker, IDX file, ISO9660, glTF exporter, GLB exporter, Blender game assets, Python, PyQt6.**
