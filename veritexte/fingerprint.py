"""Empreintes de documents par k-grams et winnowing.

Référence : Schleimer, Wilkerson et Aiken, « Winnowing: Local Algorithms for
Document Fingerprinting », SIGMOD 2003 (algorithme de MOSS).

Garantie : deux textes qui partagent un passage d'au moins `k + w - 1` mots
(après normalisation) ont au moins une empreinte en commun.
"""

from __future__ import annotations

import hashlib
from collections import deque
from dataclasses import dataclass

DEFAULT_K = 5  # longueur d'un k-gram, en mots
DEFAULT_W = 4  # taille de la fenêtre de winnowing


@dataclass(frozen=True, slots=True)
class FingerprintConfig:
    k: int = DEFAULT_K
    w: int = DEFAULT_W

    @property
    def guarantee(self) -> int:
        """Longueur (en mots) au-delà de laquelle un passage commun est toujours trouvé."""
        return self.k + self.w - 1


def _hash_kgram(words: list[str]) -> int:
    digest = hashlib.blake2b(" ".join(words).encode("utf-8"), digest_size=8).digest()
    # Entier signé 64 bits : stockable tel quel dans SQLite.
    return int.from_bytes(digest, "big", signed=True)


def kgram_hashes(words: list[str], k: int = DEFAULT_K) -> list[int]:
    """Empreinte de chaque k-gram ; l'indice i correspond aux mots i … i+k-1."""
    if len(words) < k:
        return []
    return [_hash_kgram(words[i : i + k]) for i in range(len(words) - k + 1)]


def winnow(hashes: list[int], w: int = DEFAULT_W) -> list[tuple[int, int]]:
    """Garde le minimum (le plus à droite en cas d'égalité) de chaque fenêtre de
    `w` empreintes. Renvoie des couples (empreinte, position du k-gram).

    Complexité linéaire grâce à une file monotone.
    """
    n = len(hashes)
    if n == 0:
        return []
    if n < w:
        # Texte très court : une seule fenêtre incomplète.
        best = min(range(n), key=lambda i: (hashes[i], -i))
        return [(hashes[best], best)]
    selected: list[tuple[int, int]] = []
    window: deque[int] = deque()  # indices, empreintes strictement croissantes
    last = -1
    for i, value in enumerate(hashes):
        while window and hashes[window[-1]] >= value:
            window.pop()
        window.append(i)
        if window[0] <= i - w:
            window.popleft()
        if i >= w - 1:
            current = window[0]
            if current != last:
                selected.append((hashes[current], current))
                last = current
    return selected


def fingerprints(words: list[str], config: FingerprintConfig = FingerprintConfig()) -> list[tuple[int, int]]:
    return winnow(kgram_hashes(words, config.k), config.w)
