"""The project's list of fixed translations of names and items, and which texts do not use them.

A term is (word in the original, its translation, note). The translation can have several forms with ;
between them. A form also matches inside a longer word, so for a word that changes its ending it is
enough to give the part that stays the same.
"""

import re


def missing(terms, original, text):
    """[(word, translation)] of the terms in the original line that its translation does not use."""
    found = []
    if text == original:
        return found
    flat = " ".join(text.split()).casefold()
    line = " ".join(original.split())
    for word, translation, *_note in terms:
        forms = [" ".join(form.split()).casefold() for form in translation.split(";") if form.strip()]
        if not word.strip() or not forms or any(form in flat for form in forms):
            continue
        if re.search(rf"(?<!\w){re.escape(' '.join(word.split()))}(?!\w)", line, re.IGNORECASE):
            found.append((word, translation))
    return found
