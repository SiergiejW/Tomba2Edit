"""UI translations. See README.md here before adding labels or languages.

The English text stays in the code: tr("Open") looks "Open" up in locales/<code>.py and returns it
unchanged if there is no entry.

When one English word needs different translations in different places, add a context: tr("Play",
"animation preview"). The entry is then ("animation preview", "Play"), and without one the plain
"Play" is used.
"""

import contextlib
import importlib
import json
import lzma
import re
from pathlib import Path

from PyQt6.QtCore import QLibraryInfo, QLocale, QSettings, Qt, QTranslator
from PyQt6.QtWidgets import QApplication

# code -> the language's own name, in menu order
LANGUAGES = {
    "en": "English",
    "id": "Bahasa Indonesia",
    "cs": "Čeština",
    "de": "Deutsch",
    "et": "Eesti",
    "es": "Español",
    "fr": "Français",
    "it": "Italiano",
    "lv": "Latviešu",
    "nl": "Nederlands",
    "pl": "Polski",
    "pt": "Português",
    "sl": "Slovenščina",
    "fi": "Suomi",
    "sv": "Svenska",
    "tr": "Türkçe",
    "ru": "Русский",
    "uk": "Українська",
    "hy": "Հայերեն",
    "ar": "العربية",
    "ur": "اردو",
    "hi": "हिन्दी",
    "bn": "বাংলা",
    "ja": "日本語",
    "zh": "简体中文",
}
RIGHT_TO_LEFT = {"ar", "ur"}


def _settings():
    return QSettings("Tomba2Edit", "Tomba2Edit")


def system_language(preferred=None):
    """The first of the system's display languages that has a translation, or English."""
    for name in QLocale.system().uiLanguages() if preferred is None else preferred:
        code = re.split(r"[-_]", name)[0].lower()
        if code in LANGUAGES:
            return code
    return "en"


def saved_language():
    """The language chosen in the menu. Until one is chosen, the system's."""
    code = _settings().value("language")
    return code if code in LANGUAGES else system_language()


def save_language(code):
    _settings().setValue("language", code)


def load_catalog(code):
    """{english or (context, english): translation}; empty for English or a
    broken locale file."""
    if code == "en":
        return {}
    try:
        folder = Path(__file__).parent / "catalogs"
        if (folder / "keys.xz").is_file() and code in LANGUAGES:

            def read(name):
                with lzma.open(folder / (name + ".xz"), "rt", encoding="utf-8") as stream:
                    return json.load(stream)

            keys = (tuple(k) if isinstance(k, list) else k for k in read("keys"))
            data = dict(zip(keys, read(code), strict=True))
        else:
            data = importlib.import_module("gui.i18n.locales." + code).STRINGS
        return {k: v for k, v in data.items() if isinstance(v, str) and v}
    except Exception:
        return {}


# English until install(): scripts and tests don't follow the user's setting.
language = "en"
_catalog = {}
_qt_translator = None


def N_(text):
    """Mark a table entry for translation; tr() it where it is shown."""
    return text


def tr(text, context=None):
    if context:
        found = _catalog.get((context, text))
        if found:
            return found
    return _catalog.get(text, text)


_KINDS = ("Model", "Models", "Animation", "Collision", "Level", "Background", "Text", "Sprites")


def label(text):
    """A name out of data/labels/*.json for display; the stored name stays English. Keeps a "14.0 "
    number or "(3)" count round it, and leaves names without a translation unchanged.
    """
    if not _catalog or not text:
        return text
    head, core, tail = re.match(r"^((?:\u29d6 )?(?:\d+\.\d+ )?)(.*?)((?: \(\d+\))?)$", text, re.S).groups()
    name, _, kind = core.rpartition(" ")
    if kind in _KINDS and name:
        form = _catalog.get(("label", "{0} " + kind), "{0} " + kind)
        core = form.format(_catalog.get(("label", name), name))
    else:
        core = _catalog.get(("label", core), core)
    return head + core + tail


def label_compound(text):
    """label() for joined names: "A / B 01", "Room (Area)"."""
    if not _catalog or not text:
        return text
    if " / " in text:
        return " / ".join(label_compound(p) for p in text.split(" / "))
    m = re.match(r"^(.*?) \((.*)\)$", text, re.S)
    if m:
        return f"{label_compound(m.group(1))} ({label_compound(m.group(2))})"
    out = label(text)
    if out == text:
        m = re.match(r"^(.*\D) (\d+)$", text)
        if m:
            out = f"{label(m.group(1))} {m.group(2)}"
    return out


def use(code):
    """Load a language without a window, for the level loader's process."""
    global language, _catalog
    language = code
    _catalog = load_catalog(code)


@contextlib.contextmanager
def english():
    """For text that code reads back, such as names made out of a sentence."""
    global _catalog
    kept, _catalog = _catalog, {}
    try:
        yield
    finally:
        _catalog = kept


_to_english = None


def in_english(text):
    """On-screen text back in English, for code that reads names off widgets."""
    global _to_english
    if language == "en":
        return text
    if _to_english is None or _to_english[0] != language:
        from gui.i18n import live

        _to_english = language, live.Translator(_catalog, {})
    return _to_english[1](text)


def translator_from(written_in):
    """For strings in a different language than the current one, for example from a loader started
    before a switch. None if no change is needed.
    """
    if written_in == language:
        return None
    from gui.i18n import live

    return live.Translator(load_catalog(written_in), _catalog)


def install(app):
    """Start the app in the chosen language or the system's."""
    global language, _catalog
    language = saved_language()
    _catalog = load_catalog(language)
    _apply(app)


def _apply(app):
    """Layout direction, and Qt's own strings (Yes/No, file dialogs)."""
    global _qt_translator
    app.setLayoutDirection(
        Qt.LayoutDirection.RightToLeft if language in RIGHT_TO_LEFT else Qt.LayoutDirection.LeftToRight
    )
    if _qt_translator is not None:
        app.removeTranslator(_qt_translator)
        _qt_translator = None
    if language == "en":
        return
    translator = QTranslator(app)
    folder = QLibraryInfo.path(QLibraryInfo.LibraryPath.TranslationsPath)
    name = {"zh": "zh_CN", "pt": "pt_BR"}.get(language, language)
    if translator.load("qtbase_" + name, folder):
        app.installTranslator(translator)
        _qt_translator = translator


def set_language(code):
    """Switch now: new widgets use tr() as usual, existing ones are relabelled."""
    global language, _catalog
    save_language(code)
    if code == language:
        return
    old = _catalog
    language, _catalog = code, load_catalog(code)
    app = QApplication.instance()
    _apply(app)
    from gui.i18n import live

    live.relabel(app, old, _catalog)
