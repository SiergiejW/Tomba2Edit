# Your first mod

This guide moves an object, adds a chest, changes a line of dialogue and makes a patch to share. You need
a BIN/CUE image of your own copy of the game, and [DuckStation](https://www.duckstation.org) to test it.

1. Press **Open ROM** and choose `Track 1.bin`.
2. Open the **Level Editor** and select *Town of the Fishermen* in the list on the right.
3. Turn on **Edit mode**. Click an object and drag it. `Ctrl+Z` takes the move back.
4. Drag a chest from the palette at the bottom into the level. Select it to choose what is inside.
5. Press **Test run**, select the DuckStation program and a starting position, and press OK. The level
   starts with your changes.
6. Leave the game running, move another object and press **Live Reload**. See [Live Reload](live-reload.md)
   for what changes at once.
7. Open **Translation > Find and Replace**, search for a line of dialogue and change it.
8. Press **Save Project**. The `.t2p` file holds your changes. The disc image is not changed.
9. Open **File > Check Project**. It lists mistakes such as a door that leads nowhere.
10. Open **Mods > Mod Details** and enter a title, a version and a description. Then use
    **File > Export Patch**. See [sharing a mod](sharing-mods.md).

## Editing several objects

`Ctrl+click` adds an object to the selection or removes it. Dragging, `Ctrl+C`, `Ctrl+V`, `Ctrl+D`
(duplicate) and `Delete` then apply to all of them, and one `Ctrl+Z` takes the whole step back.

An object that brings files from another level has to be pasted on its own.

## A new quest

The game has 138 quests, and one of them was never used. **Mods > Quests > New Quest** gives it a name and a
place in the pause menu. To start and complete it, open a conversation in the event editor and add the
commands that start and complete a quest. There is no room for more: the states of the quests are saved in a
fixed block of memory with other data after it. Other new stories have to use the quests that exist.

## Where the levels lead

**File > Level Map** shows every level and the doors and warps between them. An orange level has no way in or
no way out. In the original game these are the places the story takes Tomba to, such as the intro. For a new
level it usually means that a door is missing.
