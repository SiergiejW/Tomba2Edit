# Translating the game

**Translation > Export Text > Whole Script** saves all texts in one of four formats:

| Format | For |
| --- | --- |
| JSON | Scripts and other tools |
| CSV | Excel, LibreOffice, Google Sheets. The file is UTF-8 |
| PO | Poedit, Weblate |
| TXT | Reading, or a plain text editor |

Each entry has the original line, the speaker's name where it is known (a name with `?` is a guess), and the
text. The original lines come from the original disc, so the editor may ask for it. Keep the ids. In CSV and PO
an empty translation is skipped when you import it. In Excel save as *CSV UTF-8*, or accented letters are lost.

**Translation > Import Translated Text** reads the file back and lists what does not fit.

## Checking a translation

**Translation > Find and Replace** shows the original line next to yours. It can list the texts that are

- not translated yet
- too long for the screen
- marked **Needs Review**
- missing a word from the glossary

*Needs Review* marks are saved with the project. They are the *fuzzy* marks of a PO file.

## Glossary

**Translation > Glossary** keeps the translations of names and items, so that everyone uses the same ones.
**Add Characters and Items** fills in the original names. Separate several forms with `;`. For a word that
changes its ending enter only the part that stays the same.
