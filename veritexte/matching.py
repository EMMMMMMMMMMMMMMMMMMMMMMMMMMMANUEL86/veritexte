"""Transforme les empreintes communes en passages alignés et calcule les scores.

Chaque empreinte commune sert de « graine » : on prolonge la correspondance mot à
mot vers la gauche et vers la droite dans les deux textes, ce qui retrouve les
limites exactes du passage copié (y compris les mots que le winnowing n'a pas
retenus).
"""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass

from .corpus import Hit


@dataclass(frozen=True, slots=True)
class Passage:
    """Passage commun : mots [q_start, q_end) du document analysé et
    [s_start, s_end) de la source."""

    q_start: int
    q_end: int
    s_start: int
    s_end: int

    @property
    def length(self) -> int:
        return self.q_end - self.q_start


def align(
    query_words: list[str],
    source_words: list[str],
    seeds: list[tuple[int, int]],
    *,
    k: int,
    min_words: int,
) -> list[Passage]:
    """Prolonge chaque graine (position k-gram requête, position k-gram source)
    en un passage maximal de mots identiques."""
    passages: list[Passage] = []
    covered: dict[int, set[int]] = defaultdict(set)  # décalage → positions requête déjà couvertes
    nq, ns = len(query_words), len(source_words)
    for qpos, spos in sorted(seeds):
        offset = spos - qpos
        if qpos in covered[offset]:
            continue  # déjà dans un passage trouvé sur la même diagonale
        # Vérifie la graine (une collision d'empreinte reste possible).
        if query_words[qpos : qpos + k] != source_words[spos : spos + k]:
            continue
        qs, ss = qpos, spos
        while qs > 0 and ss > 0 and query_words[qs - 1] == source_words[ss - 1]:
            qs -= 1
            ss -= 1
        qe, se = qpos + k, spos + k
        while qe < nq and se < ns and query_words[qe] == source_words[se]:
            qe += 1
            se += 1
        covered[offset].update(range(qs, qe))
        if qe - qs >= min_words:
            passages.append(Passage(qs, qe, ss, se))
    return merge_passages(passages)


def merge_passages(passages: list[Passage], gap: int = 0) -> list[Passage]:
    """Supprime les passages contenus dans un autre (même zone du document)."""
    passages = sorted(passages, key=lambda p: (p.q_start, -p.length))
    result: list[Passage] = []
    for p in passages:
        if result and p.q_end <= result[-1].q_end + gap and p.q_start >= result[-1].q_start:
            continue
        result.append(p)
    return result


def group_hits(hits: list[Hit]) -> dict[int, list[tuple[int, int]]]:
    by_doc: dict[int, list[tuple[int, int]]] = defaultdict(list)
    for hit in hits:
        by_doc[hit.doc_id].append((hit.query_pos, hit.source_pos))
    return by_doc


class Coverage:
    """Ensemble de mots couverts, sous forme d'intervalles (économe en mémoire
    pour les très longs documents)."""

    def __init__(self) -> None:
        self._intervals: list[tuple[int, int]] = []
        self._dirty = False

    def add(self, start: int, end: int) -> None:
        if end > start:
            self._intervals.append((start, end))
            self._dirty = True

    def intervals(self) -> list[tuple[int, int]]:
        if self._dirty:
            merged: list[tuple[int, int]] = []
            for s, e in sorted(self._intervals):
                if merged and s <= merged[-1][1]:
                    merged[-1] = (merged[-1][0], max(merged[-1][1], e))
                else:
                    merged.append((s, e))
            self._intervals = merged
            self._dirty = False
        return self._intervals

    def size(self) -> int:
        return sum(e - s for s, e in self.intervals())

    def size_outside(self, excluded: "Coverage") -> int:
        """Nombre de mots couverts qui ne sont pas dans `excluded`."""
        total = 0
        ex = excluded.intervals()
        j = 0
        for s, e in self.intervals():
            total += e - s
            while j < len(ex) and ex[j][1] <= s:
                j += 1
            m = j
            while m < len(ex) and ex[m][0] < e:
                total -= max(0, min(e, ex[m][1]) - max(s, ex[m][0]))
                m += 1
        return total

    def overlap_ratio(self, start: int, end: int) -> float:
        """Part de [start, end) couverte par cet ensemble."""
        if end <= start:
            return 0.0
        inside = 0
        for s, e in self.intervals():
            if s >= end:
                break
            inside += max(0, min(e, end) - max(s, start))
        return inside / (end - start)
