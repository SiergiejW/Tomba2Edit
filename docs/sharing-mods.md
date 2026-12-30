# Sharing a mod

A patch has only your changes, so it can be shared. A disc image has the whole game and must not be.

1. Open **Mods > Mod Details** and enter the title, author, version and description. They are saved with the
   project.
2. Use **File > Export Patch** and choose the format.
3. Share the patch and the text file next to it. The text file has the details, the release of the game the
   patch needs, the checksum of that disc and the installation steps. It is only written if there are details.

| | xdelta | PPF |
| --- | --- | --- |
| Size | Small | Large when files have grown |
| Checks the original disc | Yes | Only a small part of it |
| Can make the disc longer | Yes | Not in every program |

Use xdelta unless your players need PPF.

## Applying a patch

**File > Apply Patch** makes a patched copy of an original disc. Other programs work too: xdelta UI, Delta
Patcher or `xdelta3` for `.xdelta`, and PPF-O-Matic for `.ppf`.

If the patch is refused, the disc is not the same as the one it was made from. Compare its MD5 checksum with the
one in the text file. In PowerShell:

```powershell
Get-FileHash -Algorithm MD5 "Track 1.bin"
```
