"""Choix des phrases du document envoyées aux sources en ligne.

On ne peut pas (et on ne doit pas) envoyer tout le document : on choisit des
extraits courts, répartis sur tout le texte, et assez « distinctifs » pour qu'une
recherche exacte ne trouve que les documents qui contiennent vraiment ce passage.
"""

from __future__ import annotations

import bisect
import re
from dataclasses import dataclass

from .matching import Coverage
from .normalize import Tokens

PHRASE_WORDS = 9

_STOP = set(
    "le la les un une des du de d l et est que qui dans pour pas sur au aux avec ce cette ces son sa ses "
    "il elle ils elles nous vous leur leurs par plus mais ou donc sont ont etre fait comme tout tous en "
    "a se ne y on the an and is are was were that which who in for not on to of with this these those "
    "his her its they we you their by more but or so been have has be as all from at it".split()
)
_SENTENCE_END = re.compile(r"[.!?;:]\s+|\n")


@dataclass(frozen=True)
class Phrase:
    text: str  # mots d'origine (avec accents), sans ponctuation
    first_word: int


def _content_score(words: list[str]) -> float:
    good = sum(1 for w in words if len(w) >= 4 and w not in _STOP and not w.isdigit())
    digits = sum(1 for w in words if any(c.isdigit() for c in w))
    return good - 2 * digits


def max_queries_for(word_count: int) -> int:
    """Environ une recherche pour 250 mots, entre 6 et 40."""
    return max(6, min(40, word_count // 250))


def select_phrases(text: str, tokens: Tokens, excluded: Coverage, max_phrases: int) -> list[Phrase]:
    n = len(tokens)
    if n < PHRASE_WORDS:
        return []
    # Limites de phrases, en indices de mots.
    boundaries = {0, n}
    for match in _SENTENCE_END.finditer(text):
        boundaries.add(bisect.bisect_left(tokens.starts, match.end()))
    bounds = sorted(boundaries)

    segments = max_phrases
    seg_len = n / segments
    chosen: list[Phrase] = []
    for seg in range(segments):
        lo, hi = int(seg * seg_len), int((seg + 1) * seg_len)
        best: tuple[float, int] | None = None
        # Fenêtres de PHRASE_WORDS mots entièrement dans une même phrase.
        for b in range(len(bounds) - 1):
            s_start, s_end = bounds[b], bounds[b + 1]
            if s_end <= lo or s_start >= hi or s_end - s_start < PHRASE_WORDS + 2:
                continue
            for start in range(max(s_start, lo), min(s_end, hi) - PHRASE_WORDS + 1, 3):
                if excluded.overlap_ratio(start, start + PHRASE_WORDS) > 0:
                    continue
                score = _content_score(tokens.words[start : start + PHRASE_WORDS])
                if best is None or score > best[0]:
                    best = (score, start)
        if best and best[0] >= 4:
            start = best[1]
            words = [text[tokens.starts[i] : tokens.ends[i]] for i in range(start, start + PHRASE_WORDS)]
            chosen.append(Phrase(" ".join(words), start))
    return chosen
