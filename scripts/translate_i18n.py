"""Fill missing locale entries with a local Ollama model.

    python scripts/translate_i18n.py            all languages
    python scripts/translate_i18n.py de fr      only these
    python scripts/translate_i18n.py --limit 60 de    trial

Resumable. A line that loses a placeholder or gains junk stays English.
"""

import json
import re
from concurrent.futures import ThreadPoolExecutor
import os
import runpy
import string
import sys
import time
import urllib.request

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import check_i18n as check

MODEL = "gemma3:12b"
URL = "http://127.0.0.1:11434/api/chat"
BATCH = 25
MAX_LOAD = 100  # no pauses: the card itself is power-limited (nvidia-smi -pl)
WORKERS = 4  # start Ollama with OLLAMA_NUM_PARALLEL=4
NAMES = {
    "zh": "Simplified Chinese",
    "ru": "Russian",
    "ja": "Japanese",
    "uk": "Ukrainian",
    "es": "Spanish",
    "de": "German",
    "fr": "French",
    "it": "Italian",
    "fi": "Finnish",
    "sv": "Swedish",
    "nl": "Dutch",
    "pt": "Brazilian Portuguese",
    "cs": "Czech",
    "lv": "Latvian",
    "tr": "Turkish",
    "ar": "Arabic",
    "sl": "Slovenian",
    "et": "Estonian",
    "hi": "Hindi",
    "bn": "Bengali",
    "id": "Indonesian",
    "ur": "Urdu",
    "hy": "Armenian",
}
SYSTEM = """You translate the user interface of a desktop modding editor for the \
PlayStation game Tomba! 2 from English into {language}.
You get a JSON object of numbered strings. Reply with a JSON object with the same \
keys, each value translated.
Rules: keep every {{0}} style placeholder exactly; keep line breaks, HTML tags, \
file names, extensions, addresses and technical terms (VRAM, CLUT, UV, MDAT, SMST, \
SCLD, IDX, DAT, IMG, NPC, Tomba) unchanged; keep & before a menu letter. Use \
short, normal software wording. A value in the form "text [context: x]" means \
translate only the text, using x as a hint. Never use em dashes."""


TERMS = {}
if os.path.exists(os.path.join(os.path.dirname(__file__), "game_terms.json")):
    with open(os.path.join(os.path.dirname(__file__), "game_terms.json"), encoding="utf-8") as f:
        TERMS = json.load(f)


def terms_for(batch):
    """What the game's own German/French/Spanish/Italian releases call things
    the batch mentions: context so the new language keeps the same ideas."""
    text = " ".join(str(v) for v in batch.values()).lower()
    found = []
    for name, row in TERMS.items():
        if len(name) >= 3 and re.search(r"\b" + re.escape(name.lower()) + r"\b", text):
            found.append("%s = %s" % (name, "; ".join("%s: %s" % kv for kv in row.items())))
    return "\n".join(found[:12])


def fields(text):
    return sorted(
        (name, spec or "")
        for _, name, spec, _ in string.Formatter().parse(text)
        if name is not None and spec != ".0"
    )


def acceptable(english, text):
    if not isinstance(text, str) or not text.strip() or "[context:" in text:
        return None
    text = text.replace("—", "-")
    try:
        if "{" in english and fields(english) != fields(text):
            return None
    except ValueError:
        return None
    # the join points of composed strings must survive
    for edge in ("\n", " "):
        if english.startswith(edge) and not text.startswith(edge):
            text = edge + text.lstrip()
        if english.endswith(edge) and not text.endswith(edge):
            text = text.rstrip() + edge
    if len(text) > 3 * len(english) + 40:
        return None
    return text


def ask(language, batch):
    hint = terms_for(batch)
    body = {
        "model": MODEL,
        "stream": False,
        "format": "json",
        "options": {"temperature": 0.2, "num_ctx": 4096, "num_predict": 6000},
        "messages": [
            {
                "role": "system",
                "content": SYSTEM.format(language=language)
                + (
                    "\nThe game's own releases word these terms as follows; keep the same "
                    "idea in %s (do not copy abbreviations):\n%s" % (language, hint)
                    if hint
                    else ""
                ),
            },
            {"role": "user", "content": json.dumps(batch, ensure_ascii=False)},
        ],
    }
    request = urllib.request.Request(URL, json.dumps(body).encode(), {"Content-Type": "application/json"})
    started = time.time()
    try:
        with urllib.request.urlopen(request, timeout=600) as reply:
            return json.loads(json.load(reply)["message"]["content"])
    finally:
        time.sleep((time.time() - started) * (100 - MAX_LOAD) / MAX_LOAD)


def save(code, strings):
    path = os.path.join("gui", "i18n", "locales", code + ".py")
    with open(path, encoding="utf-8") as f:
        head = f.read().split("STRINGS", 1)[0]
    with open(path + ".tmp", "w", encoding="utf-8", newline="\n") as f:
        f.write(head + "STRINGS = {\n")
        f.write("".join("    %r: %r,\n" % item for item in strings.items()))
        f.write("}\n")
    os.replace(path + ".tmp", path)


def translate(code, keys, limit):
    path = os.path.join("gui", "i18n", "locales", code + ".py")
    strings = runpy.run_path(path)["STRINGS"]
    todo = sorted((k for k in keys - set(strings) if k not in check.SKIP), key=str)
    if limit:
        todo = todo[:: max(1, len(todo) // limit)][:limit]
    started, failed = time.time(), 0

    def run(at):
        chunk = todo[at : at + BATCH]
        batch = {
            str(i): (
                (k[1] if k[0] == "label" else "%s [context: %s]" % (k[1], k[0]))
                if isinstance(k, tuple)
                else k
            )
            for i, k in enumerate(chunk)
        }
        try:
            return at, chunk, ask(NAMES[code], batch)
        except (OSError, ValueError, KeyError) as error:
            print(code, "batch at", at, "failed:", error, flush=True)
            return at, chunk, {}

    with ThreadPoolExecutor(WORKERS) as pool:
        for done, (at, chunk, reply) in enumerate(pool.map(run, range(0, len(todo), BATCH))):
            for i, key in enumerate(chunk):
                english = key[1] if isinstance(key, tuple) else key
                text = acceptable(english, reply.get(str(i)))
                if text is None:
                    failed += 1
                else:
                    strings[key] = text
            if done % 8 == 7:
                save(code, strings)
                print(code, at + len(chunk), "/", len(todo), flush=True)
    save(code, strings)
    print(
        "%s done: %d of %d, %d left English, %.0fs"
        % (code, len(todo) - failed, len(todo), failed, time.time() - started),
        flush=True,
    )


def main(argv):
    limit = 0
    if argv[:1] == ["--limit"]:
        limit, argv = int(argv[1]), argv[2:]
    keys, _ = check.scan()
    for code in argv or NAMES:
        translate(code, keys, limit)


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    main(sys.argv[1:])
