# UI translations

English stays in the code. Translations are `locales/<code>.py`.

## New or changed label

    QPushButton(_tr("Apply changes"))                 # from gui.i18n import tr as _tr
    QCheckBox(_tr("Play", "animation preview"))       # context, when a word needs it

Nothing else is required: an untranslated label shows in English. Wrap labels
changed later with `setText` / `setTabText` too, or they revert to English (the
checker doesn't look for those).

Add a context when the same English word means something else in another
place, or is ambiguous alone ("Lines": ropes, not lines of text). The locale
entry is `("animation preview", "Play"): "..."`.

Don't wrap game data, file names, or text the code compares against
(`if action.text() == ...`) unless both sides use `_tr`.

## Catching up (now and then, e.g. before a release)

    python scripts/check_i18n.py --all

Add the missing entries to every locale and delete the unused ones. Keep `&`
(menu shortcut letter; CJK and Indic use `編集(&E)`), `\t...` and trailing `...`.

## New language

Add `locales/<code>.py` and a line in `LANGUAGES` in `__init__.py`
(and `RIGHT_TO_LEFT` if needed).

## Scope

The goal is every string the user can see. Literals passed straight to a
widget or popup in `gui/`, `formats/` and `psx/` are wrapped. Not wrapped yet:
text held in variables or tables, and error messages raised in `game/` and
`formats/`. Locales cover only the first menu and label set so far; the rest
shows in English until translated. The translations were machine-written and
not reviewed by native speakers.
