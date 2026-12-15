"""Plagiat intrinsèque : repère les passages dont le style tranche avec le reste
du document (longueur des phrases et des mots, richesse du vocabulaire, mots
outils, ponctuation, langue). Aucune source n'est nécessaire.

Un passage signalé n'est pas une preuve : c'est un endroit à relire (passage
recopié d'un autre auteur, ou rédigé par un outil d'IA, ou simplement une partie
plus technique).
"""

from __future__ import annotations

import bisect
import math
import re
import statistics
from dataclasses import dataclass

from .matching import Coverage
from .normalize import Tokens, detect_language
from .sentences import split_sentences

SEGMENT_WORDS = 250
MIN_DOCUMENT_WORDS = 1500
MIN_SEGMENTS = 6
FLAG_SCORE = 3.0  # écart global (en écarts types robustes) pour signaler
MAX_FLAGGED_SHARE = 0.15

_STOP = set(
    "le la les un une des du de d l et est que qui dans pour pas sur au aux avec ce cette ces son sa ses "
    "il elle ils elles nous vous leur leurs par plus mais ou donc sont ont etre fait comme tout tous en "
    "a se ne y on the an and is are was were that which who in for not on to of with this these those "
    "his her its they we you their by more but or so been have has be as all from at it".split()
)

FEATURES = {
    "sentence_len": ("phrases", "plus longues", "plus courtes"),
    "word_len": ("mots", "plus longs", "plus courts"),
    "ttr": ("vocabulaire", "plus varié", "plus répétitif"),
    "stop_rate": ("mots outils", "plus fréquents", "plus rares"),
    "comma_rate": ("virgules", "plus fréquentes", "plus rares"),
}


@dataclass
class StyleBreak:
    start: int
    end: int
    score: float
    reasons: list[str]


def _features(text: str, tokens: Tokens, first: int, last: int, start: int, end: int) -> dict[str, float]:
    words = tokens.words[first:last]
    sentences = split_sentences(text[start:end], min_words=3)
    lengths = [s.words for s in sentences] or [len(words)]
    sample = words[:200]
    return {
        "sentence_len": statistics.mean(lengths),
        "word_len": statistics.mean(len(w) for w in words),
        "ttr": len(set(sample)) / len(sample),
        "stop_rate": sum(1 for w in words if w in _STOP) / len(words),
        "comma_rate": text.count(",", start, end) / len(words),
    }


def _robust_z(values: list[float]) -> list[float]:
    median = statistics.median(values)
    mad = statistics.median(abs(v - median) for v in values) * 1.4826
    if mad < 1e-9:
        spread = statistics.pstdev(values)
        mad = spread if spread > 1e-9 else 1.0
    return [(v - median) / mad for v in values]


def find_style_breaks(text: str, tokens: Tokens, excluded: Coverage) -> list[StyleBreak]:
    n = len(tokens)
    if n < MIN_DOCUMENT_WORDS:
        return []
    doc_language = detect_language(tokens.words)

    # Segments d'environ SEGMENT_WORDS mots, coupés en fin de phrase.
    ends = sorted({bisect.bisect_left(tokens.starts, s.end) for s in split_sentences(text, min_words=1)} | {n})
    segments: list[tuple[int, int]] = []
    first = 0
    for e in ends:
        if e - first >= SEGMENT_WORDS:
            segments.append((first, e))
            first = e
    if n - first >= SEGMENT_WORDS // 2:
        segments.append((first, n))
    elif segments:
        segments[-1] = (segments[-1][0], n)

    kept = []
    for a, b in segments:
        words = tokens.words[a:b]
        numeric = sum(1 for w in words if any(c.isdigit() for c in w)) / len(words)
        if excluded.overlap_ratio(a, b) > 0.3 or numeric > 0.2:
            continue  # bibliographie, citations, tableaux, formules : non comparables
        kept.append((a, b))
    if len(kept) < MIN_SEGMENTS:
        return []

    feats = []
    for a, b in kept:
        start, end = tokens.starts[a], tokens.ends[b - 1]
        feats.append(_features(text, tokens, a, b, start, end))
    z = {name: _robust_z([f[name] for f in feats]) for name in FEATURES}

    candidates: list[StyleBreak] = []
    for i, (a, b) in enumerate(kept):
        zs = {name: z[name][i] for name in FEATURES}
        score = math.sqrt(sum(v * v for v in zs.values()) / len(zs))
        reasons = []
        for name, value in sorted(zs.items(), key=lambda kv: -abs(kv[1])):
            if abs(value) >= 2.5:
                label, up, down = FEATURES[name]
                reasons.append(f"{label} {up if value > 0 else down} que dans le reste du document")
        segment_language = detect_language(tokens.words[a:b])
        if doc_language in ("fr", "en") and segment_language in ("fr", "en") and segment_language != doc_language:
            score = max(score, 10.0)
            reasons.insert(0, "passage en " + ("anglais" if segment_language == "en" else "français")
                           + " dans un document en " + ("français" if doc_language == "fr" else "anglais"))
        if score >= FLAG_SCORE and reasons:
            candidates.append(StyleBreak(tokens.starts[a], tokens.ends[b - 1], round(score, 1), reasons))

    candidates.sort(key=lambda c: -c.score)
    limit = max(1, int(len(kept) * MAX_FLAGGED_SHARE))
    return sorted(candidates[:limit], key=lambda c: c.start)
