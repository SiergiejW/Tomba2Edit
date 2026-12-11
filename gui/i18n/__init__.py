"""UI translations. See README.md here before adding labels or languages.

The English text stays in the scripts: tr("Open") looks "Open" up in the
chosen locales/<code>.py and returns it unchanged when there's no entry.

Where one English word needs different translations in different places,
give a short context: tr("Play", "animation preview"). The locale entry is
then ("animation preview", "Play"); without one the plain "Play" is used.
"""
import contextlib
import importlib
import re

from PyQt6.QtCore import QLibraryInfo, QSettings, Qt, QTranslator
from PyQt6.QtGui import QAction
from PyQt6.QtWidgets import (QAbstractButton, QApplication, QGroupBox, QLabel,
                             QLineEdit, QMenu, QTableWidget, QTabWidget,
                             QTreeWidget, QWidget)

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

def saved_language():
    code = _settings().value("language", "en")
    return code if code in LANGUAGES else "en"

def save_language(code):
    _settings().setValue("language", code)

def load_catalog(code):
    """{english or (context, english): translation}; empty for English or a
    broken locale file."""
    if code == "en":
        return {}
    try:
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

_KINDS = ("Model", "Models", "Animation", "Collision", "Level", "Background",
          "Text", "Sprites")

def label(text):
    """A name out of labels/*.json for display; the stored name stays English.
    Keeps a "14.0 " number or "(3)" count round it, and leaves names the
    catalogue doesn't know (the user's own) alone."""
    if not _catalog or not text:
        return text
    head, core, tail = re.match(r"^((?:\u29d6 )?(?:\d+\.\d+ )?)(.*?)((?: \(\d+\))?)$",
                                text, re.S).groups()
    name, _, kind = core.rpartition(" ")
    if kind in _KINDS and name:
        form = _catalog.get(("label", "{0} " + kind), "{0} " + kind)
        core = form.format(_catalog.get(("label", name), name))
    else:
        core = _catalog.get(("label", core), core)
    return head + core + tail

def use(code):
    """Load a language without a window - for the level loader's process."""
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

def install(app):
    """Start the app in the saved language."""
    global language, _catalog
    language = saved_language()
    _catalog = load_catalog(language)
    _apply(app)

def _apply(app):
    """Layout direction, and Qt's own strings (Yes/No, file dialogs)."""
    global _qt_translator
    app.setLayoutDirection(Qt.LayoutDirection.RightToLeft if language in RIGHT_TO_LEFT
                           else Qt.LayoutDirection.LeftToRight)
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
    # translation on screen -> catalog key; a plain entry wins over a context one
    back = {}
    for key, value in sorted(_catalog.items(), key=lambda kv: isinstance(kv[0], str)):
        back[value] = key
    old = _catalog
    language, _catalog = code, load_catalog(code)
    app = QApplication.instance()
    _apply(app)
    _relabel(app, back, old)

# What the app appends to a tab name (unsaved, playing).
_MARKS = (" *", " \u266b", "*", "\u266b")

def _swap(obj, slot, shown, back, old):
    """One label in the new language; text that isn't ours comes back as it
    was. The English is remembered on the object, so later switches are exact."""
    mark = ""
    for m in _MARKS:
        if shown.endswith(m):
            shown, mark = shown[:-len(m)], m + mark
    key = None
    saved = obj.property("i18n_" + slot)
    if saved:
        context, text = saved
        key = (context, text) if context else text
        # The code may have put something else there since.
        if old.get(key, old.get(text, text)) != shown:
            key = None
    if key is None:
        key = back.get(shown, shown)
    context, text = key if isinstance(key, tuple) else ("", key)
    obj.setProperty("i18n_" + slot, [context, text])
    return tr(text, context) + mark

def _relabel(app, back, old):
    objects = {}
    for top in app.topLevelWidgets():
        for obj in [top] + top.findChildren(QWidget) + top.findChildren(QAction):
            objects[id(obj)] = obj
    for obj in objects.values():
        def apply(slot, get, put):
            new = _swap(obj, slot, get(), back, old) if get() else ""
            if new != get():
                put(new)
        if isinstance(obj, (QAction, QAbstractButton, QLabel)):
            apply("text", obj.text, obj.setText)
        if isinstance(obj, QAction):
            apply("icon", obj.iconText, obj.setIconText)
        if isinstance(obj, (QMenu, QGroupBox)):
            apply("title", obj.title, obj.setTitle)
        if isinstance(obj, QLineEdit):
            apply("hint", obj.placeholderText, obj.setPlaceholderText)
        if isinstance(obj, QWidget) and obj.isWindow():
            apply("window", obj.windowTitle, obj.setWindowTitle)
        if isinstance(obj, QTabWidget):
            for i in range(obj.count()):
                apply("tab%d" % i, lambda: obj.tabText(i), lambda t: obj.setTabText(i, t))
        if isinstance(obj, (QTreeWidget, QTableWidget)):
            for i in range(obj.columnCount()):
                item = (obj.headerItem() if isinstance(obj, QTreeWidget)
                        else obj.horizontalHeaderItem(i))
                if item is None:
                    continue
                if isinstance(obj, QTreeWidget):
                    apply("head%d" % i, lambda: item.text(i), lambda t: item.setText(i, t))
                else:
                    apply("head%d" % i, item.text, item.setText)
