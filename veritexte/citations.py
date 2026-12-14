"""Repère les passages à exclure du score : citations entre guillemets et
bibliographie. Ils restent affichés dans le rapport, mais ne comptent pas comme
du plagiat (citer correctement une source n'est pas plagier).
"""

from __future__ import annotations

import re
from dataclasses import dataclass

MAX_QUOTE_CHARS = 2000  # au-delà, ce n'est plus une citation mais un bloc recopié

_QUOTES = re.compile(
    r"«[^«»]{1,%d}»"  # guillemets français
    r"|“[^“”]{1,%d}”"  # guillemets anglais typographiques
    r"|\"[^\"]{1,%d}\"" % (MAX_QUOTE_CHARS, MAX_QUOTE_CHARS, MAX_QUOTE_CHARS)
)

_BIBLIO_HEADING = re.compile(
    r"^[ \t]*(?:[0-9IVXLC]+[.)]?[ \t]+)?"
    r"(?:r[ée]f[ée]rences(?:[ \t]+bibliographiques)?|bibliographie|webographie"
    r"|sitographie|bibliography|references|works[ \t]+cited|sources)"
    r"[ \t]*:?[ \t]*$",
    re.IGNORECASE | re.MULTILINE,
)
_AFTER_BIBLIO = re.compile(
    r"^[ \t]*(?:[0-9IVXLC]+[.)]?[ \t]+)?(?:annexes?|appendix|appendices|table[ \t]+des[ \t]+mati[èe]res)\b",
    re.IGNORECASE | re.MULTILINE,
)


@dataclass(frozen=True, slots=True)
class ExcludedSpan:
    start: int
    end: int
    kind: str  # "citation" ou "bibliographie"


def find_quotes(text: str) -> list[ExcludedSpan]:
    spans = []
    for match in _QUOTES.finditer(text):
        inner = match.group()[1:-1]
        # Ignore les guillemets autour de un ou deux mots (« effet de serre ») :
        # ils ne gênent pas, et un vrai plagiat ne s'y cache pas.
        if len(inner.split()) >= 3:
            spans.append(ExcludedSpan(match.start(), match.end(), "citation"))
    return spans


def find_bibliography(text: str) -> ExcludedSpan | None:
    """Prend le dernier titre « Bibliographie / Références » du document (les
    précédents sont souvent dans la table des matières), jusqu'aux annexes."""
    headings = list(_BIBLIO_HEADING.finditer(text))
    if not headings:
        return None
    start = headings[-1].start()
    # Une bibliographie se trouve dans la seconde moitié du document.
    if start < len(text) * 0.4 and len(text) > 5000:
        return None
    after = _AFTER_BIBLIO.search(text, headings[-1].end())
    end = after.start() if after else len(text)
    return ExcludedSpan(start, end, "bibliographie")


def find_excluded(text: str) -> list[ExcludedSpan]:
    spans = find_quotes(text)
    biblio = find_bibliography(text)
    if biblio:
        spans = [s for s in spans if not (biblio.start <= s.start < biblio.end)]
        spans.append(biblio)
    return sorted(spans, key=lambda s: s.start)
