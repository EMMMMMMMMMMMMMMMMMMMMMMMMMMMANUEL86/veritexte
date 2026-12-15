"""Découpage d'un texte en phrases (français et anglais), avec leurs positions.

Les phrases trop longues sont coupées en morceaux : le modèle d'embeddings ne lit
que les 128 premiers sous-mots d'une phrase.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

MAX_WORDS = 50
MIN_WORDS = 6

# Fin de phrase : . ! ? … suivis d'un espace puis d'une majuscule, d'un chiffre
# ou d'un guillemet ; ou paragraphe vide. Les abréviations courantes sont évitées.
_ABBREV = r"(?<!\bM)(?<!\bMme)(?<!\bDr)(?<!\bp)(?<!\bcf)(?<!\bex)(?<!\bfig)(?<!\bvol)(?<!\bno)(?<!\bet al)(?<!\be\.g)(?<!\bi\.e)"
_BOUNDARY = re.compile(_ABBREV + r"[.!?…]+[\"»”)]*\s+(?=[A-ZÀ-ÖØ-Þ0-9«\"“(])|\n\s*\n")
_WORD = re.compile(r"[^\W_]+", re.UNICODE)


@dataclass(frozen=True, slots=True)
class Sentence:
    start: int
    end: int
    text: str
    words: int


def split_sentences(text: str, *, min_words: int = MIN_WORDS, max_words: int = MAX_WORDS) -> list[Sentence]:
    sentences: list[Sentence] = []
    pos = 0
    bounds = [m.end() for m in _BOUNDARY.finditer(text)] + [len(text)]
    for end in bounds:
        _add(text, pos, end, sentences, min_words, max_words)
        pos = end
    return sentences


def _add(text: str, start: int, end: int, out: list[Sentence], min_words: int, max_words: int) -> None:
    words = list(_WORD.finditer(text, start, end))
    if len(words) < min_words:
        return
    # Phrase trop longue : morceaux de max_words mots.
    for i in range(0, len(words), max_words):
        chunk = words[i : i + max_words]
        if len(chunk) < min_words and i > 0:
            # Dernier morceau trop court : rattaché au précédent.
            prev = out.pop()
            s, e = prev.start, chunk[-1].end()
            out.append(Sentence(s, e, " ".join(text[s:e].split()), prev.words + len(chunk)))
            continue
        s, e = chunk[0].start(), chunk[-1].end()
        # Garde la ponctuation finale, y compris après une espace (« appliquées ! »).
        probe = e
        while probe < end and text[probe] in " \u00a0\u202f":
            probe += 1
        if probe < end and text[probe] in "!?;:" and probe > e:
            e = probe
        while e < end and text[e] in ".!?…»”\")":
            e += 1
        out.append(Sentence(s, e, " ".join(text[s:e].split()), len(chunk)))
