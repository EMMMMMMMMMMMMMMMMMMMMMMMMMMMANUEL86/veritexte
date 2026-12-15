"""Découpage en mots et normalisation (français et anglais).

Chaque mot garde sa position dans le texte d'origine, pour pouvoir surligner
exactement les passages trouvés.
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass

# Lettres et chiffres (toutes langues), apostrophes et tirets séparent les mots :
# « l'homme » → « l », « homme » ; « porte-monnaie » → « porte », « monnaie ».
_WORD = re.compile(r"[^\W_]+", re.UNICODE)


@dataclass(frozen=True, slots=True)
class Tokens:
    """Mots normalisés d'un texte et leur position (caractères) dans ce texte."""

    words: list[str]
    starts: list[int]
    ends: list[int]

    def __len__(self) -> int:
        return len(self.words)

    def char_span(self, first: int, last_exclusive: int) -> tuple[int, int]:
        """Positions (début, fin) dans le texte des mots first … last_exclusive-1."""
        return self.starts[first], self.ends[last_exclusive - 1]


def strip_accents(word: str) -> str:
    decomposed = unicodedata.normalize("NFKD", word)
    return "".join(c for c in decomposed if not unicodedata.combining(c))


def normalize_word(word: str) -> str:
    return strip_accents(word.casefold())


def tokenize(text: str) -> Tokens:
    words: list[str] = []
    starts: list[int] = []
    ends: list[int] = []
    for match in _WORD.finditer(text):
        words.append(normalize_word(match.group()))
        starts.append(match.start())
        ends.append(match.end())
    return Tokens(words, starts, ends)


def tokenize_words(text: str) -> list[str]:
    """Version légère : seulement les mots normalisés (pour les sources)."""
    return [normalize_word(m.group()) for m in _WORD.finditer(text)]


# --------------------------------------------------------------------------- #
# Détection de la langue (français / anglais) par les mots outils
# --------------------------------------------------------------------------- #

_FR = set(
    "le la les un une des du de et est que qui dans pour pas sur au aux avec ce cette "
    "ces son sa ses il elle ils elles nous vous leur leurs par plus mais ou donc sont "
    "ont etre fait comme tout tous entre aussi selon".split()
)
_EN = set(
    "the a an and is are was were that which who in for not on to of with this these "
    "those his her its they we you their by more but or so been have has be as all "
    "from also between according".split()
)


def detect_language(words: list[str], sample: int = 20000, min_hits: int = 5) -> str:
    """Renvoie 'fr', 'en' ou 'inconnu' selon la proportion de mots outils."""
    fr = en = 0
    for word in words[:sample]:
        if word in _FR:
            fr += 1
        if word in _EN:
            en += 1
    if fr + en < min_hits:
        return "inconnu"
    if fr > en * 1.5:
        return "fr"
    if en > fr * 1.5:
        return "en"
    return "fr" if fr >= en else "en"
