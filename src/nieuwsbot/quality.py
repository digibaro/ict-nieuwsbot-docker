"""Kwaliteitscontroles op het antwoord van Claude."""

from __future__ import annotations

import re
from difflib import SequenceMatcher

_WORD_RE = re.compile(r"\w+", re.UNICODE)


def words(text: str) -> list[str]:
    return [w.lower() for w in _WORD_RE.findall(text or "")]


def longest_copied_run(text: str, source: str) -> tuple[int, str]:
    """Langste reeks opeenvolgende woorden die letterlijk in de bron staat.

    Geeft (aantal woorden, de overgenomen woorden) terug.
    """
    a, b = words(text), words(source)
    if not a or not b:
        return 0, ""
    m = SequenceMatcher(None, a, b, autojunk=False).find_longest_match(0, len(a), 0, len(b))
    return m.size, " ".join(a[m.a : m.a + m.size])


def copied_too_much(text: str, sources: list[str], max_words: int) -> str | None:
    """Het overgenomen fragment als er meer dan `max_words` woorden letterlijk
    uit een van de bronnen komen, anders None."""
    for source in sources:
        size, fragment = longest_copied_run(text, source)
        if size > max_words:
            return fragment
    return None
