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

A translation must keep every `{0}` field. To drop an English plural ending that
is passed as a field, keep it as `{1:.0}`, which prints nothing.

Don't wrap game data, file names, or text the code compares against
(`if action.text() == ...`) unless both sides use `_tr`.

Strings held in a module-level table are marked with `N_("...")` and passed to
`_tr()` where they are shown, so a language switch reaches them.
`make_panel_title` and `make_info_label` translate their argument themselves.

## Catching up (now and then, e.g. before a release)

    python scripts/check_i18n.py --all

Add the missing entries to every locale and delete the unused ones. Keep `&`
(menu shortcut letter; CJK and Indic use `編集(&E)`), `\t...` and trailing `...`.

## New language

Add `locales/<code>.py` and a line in `LANGUAGES` in `__init__.py`
(and `RIGHT_TO_LEFT` if needed).

## Live switching

Widgets keep only the finished string, so `live.py` matches what is on screen
back to the catalogue: whole entries, `{0}` templates, then pieces of joined
text. A widget or panel holding translated text of its own can define
`retranslate(tr)`. Code that reads names off widgets uses `in_english(text)`.
A new language needs nothing for this; anything it lacks shows in English.

Drop-downs whose text the code compares must keep the English key as item data
(`addItem(_tr(text), text)`, then `currentData()`).

Never use em dashes in English or translated text.

## Scope

The goal is every string the user can see. Polish covers everything the checker
finds; the other locales cover only the first menu and label set, so the rest
shows in English there. Not covered: sentences generated from the game's code
(native blocks and decompiled actions in the event editor) and game data. The
translations were machine-written and not reviewed by native speakers.
