"""Indices d'écriture par IA : combine les signes de style (ai_signs) et deux
mesures d'un petit modèle de langage local (lm).

Le résultat est un INDICE par passage (faible / modéré / élevé) avec ses
raisons, jamais un verdict. Aucun détecteur, même commercial, n'est fiable au
point de prouver qu'un texte a été écrit par une IA : les textes très
techniques, très formatés ou écrits par des personnes dont ce n'est pas la
langue maternelle sont plus souvent pris à tort pour de l'IA (Liang et al.,
2023, « GPT detectors are biased against non-native English writers »).

Réglage (décembre 2026) : 23 passages humains d'articles HAL publiés avant 2022
et 15 paragraphes écrits par une IA. Avec les seuils ci-dessous, aucun passage
humain n'est au niveau « élevé » et un seul est au niveau « modéré » ; un tiers
des paragraphes d'IA restent « faibles ». L'outil manque donc des textes d'IA
plutôt que d'accuser à tort, ce qui est voulu.
"""

from __future__ import annotations

import os
import threading
import time
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Protocol

from .ai_signs import CATEGORIES, EXPLANATIONS, STRONG, find_signs
from .lm import CHUNK_TOKENS, MIN_TOKENS, ChunkScore, find_model_folder, MODEL_REPO
from .matching import Coverage
from .normalize import detect_language, tokenize_words
from .sentences import split_sentences

SEGMENT_WORDS = 180  # ~256 jetons : la fenêtre du modèle
MIN_SEGMENT_WORDS = 40
MAX_LM_SEGMENTS = 80  # au-delà, échantillon réparti dans le document (~1 min)
MAX_SIGNS_LISTED = 300

# Mesures du modèle : en dessous de ces valeurs, le texte ressemble à de l'IA.
LOG_PPL_HUMAN = 3.9  # surprise moyenne à partir de laquelle on ne soupçonne rien
LOG_PPL_SPAN = 0.8
BURST_HUMAN = 3.25
BURST_SPAN = 0.5
RULES_FULL = 2.0  # points de signes pour 100 mots donnant le score maximal
LM_WEIGHT = 0.6
HIGH = 0.6
MODERATE = 0.4
DOC_SHARE = 0.30  # part du texte analysé à ce niveau pour qualifier le document

LEVELS = ("faible", "modéré", "élevé")

DISCLAIMER = (
    "Ces indices ne prouvent pas qu'un texte a été écrit par une IA, ni qu'il ne l'a pas été. "
    "Les textes très techniques, très normés ou écrits dans une langue qui n'est pas la langue "
    "maternelle de l'auteur ressemblent plus souvent à de l'IA. Servez-vous-en pour relire les "
    "passages signalés, pas comme d'un jugement."
)


class LanguageModel(Protocol):
    def score_text(self, text: str) -> ChunkScore | None: ...


@dataclass
class AiSign:
    category: str
    label: str
    start: int
    end: int
    excerpt: str


@dataclass
class AiSegment:
    start: int
    end: int
    page: int
    words: int
    score: float
    level: str
    style_score: float
    model_score: float | None = None
    log_ppl: float | None = None
    burstiness: float | None = None
    reasons: list[str] = field(default_factory=list)
    signs: list[AiSign] = field(default_factory=list)


@dataclass
class AiReport:
    level: str
    score: float  # moyenne pondérée des passages, 0 à 1
    share_high: float  # % des mots analysés au niveau élevé
    share_moderate: float
    words_analyzed: int
    model_used: bool
    model_segments: int
    sampled: bool
    segments: list[AiSegment]
    sign_counts: dict[str, int]
    strong_signs: int
    disclaimer: str = DISCLAIMER
    warnings: list[str] = field(default_factory=list)
    duration_s: float = 0.0


def default_lm(data_dir: str | Path, *, download: bool = True):
    """Modèle local, ou None s'il est désactivé (VERITEXTE_IA_MODELE=0) ou absent."""
    if os.environ.get("VERITEXTE_IA_MODELE", "1") == "0":
        return None
    try:
        import onnxruntime  # noqa: F401
        import tokenizers  # noqa: F401
    except ImportError:
        return None
    cache = Path(os.environ.get("VERITEXTE_MODELES") or Path(data_dir) / "modeles") / "lm"
    if not download and find_model_folder(cache, MODEL_REPO) is None:
        return None
    return LazyLM(cache, download=download)


class LazyLM:
    """Charge (et télécharge au besoin, ~512 Mo une fois) le modèle au premier usage."""

    def __init__(self, cache_dir: Path, *, download: bool = True):
        self.cache_dir, self.download = cache_dir, download
        self._lm = None
        self._lock = threading.Lock()

    @property
    def available(self) -> bool:
        return find_model_folder(self.cache_dir, MODEL_REPO) is not None

    def score_text(self, text: str) -> ChunkScore | None:
        with self._lock:
            if self._lm is None:
                from .lm import load_lm

                self._lm = load_lm(self.cache_dir, download=self.download)
        return self._lm.score_text(text)


def _clip(x: float) -> float:
    return min(1.0, max(0.0, x))


def model_score(chunk: ChunkScore) -> float:
    a = _clip((LOG_PPL_HUMAN - chunk.log_ppl) / LOG_PPL_SPAN)
    b = _clip((BURST_HUMAN - chunk.burstiness) / BURST_SPAN)
    return (a + b) / 2


def _level(score: float) -> str:
    return "élevé" if score >= HIGH else "modéré" if score >= MODERATE else "faible"


def _segments(text: str, skip: Coverage) -> list[tuple[int, int, int]]:
    """Passages d'environ SEGMENT_WORDS mots, faits de phrases entières, hors zones exclues."""
    out: list[tuple[int, int, int]] = []
    start = end = words = 0
    for s in split_sentences(text, min_words=1, max_words=SEGMENT_WORDS):
        length = s.end - s.start
        if skip.overlap_ratio(s.start, s.end) > 0.5 or length == 0:
            if words >= MIN_SEGMENT_WORDS:
                out.append((start, end, words))
            words = 0
            continue
        if words == 0:
            start = s.start
        end, words = s.end, words + s.words
        if words >= SEGMENT_WORDS:
            out.append((start, end, words))
            words = 0
    if words >= MIN_SEGMENT_WORDS:
        out.append((start, end, words))
    return out


def _mostly_text(text: str) -> bool:
    """Écarte les formules, tableaux et listes de chiffres (le modèle les trouve « prévisibles »)."""
    letters = sum(c.isalpha() for c in text)
    digits = sum(c.isdigit() for c in text)
    words = text.split()
    single = sum(1 for w in words if len(w) == 1 and w.isalpha() and w.lower() not in "aày")
    return (
        letters >= 0.6 * len(text.replace(" ", ""))
        and digits <= 0.1 * max(1, letters)
        and single <= 0.08 * max(1, len(words))
    )


def _sample(n: int, k: int) -> list[int]:
    if n <= k:
        return list(range(n))
    return sorted({round(i * (n - 1) / (k - 1)) for i in range(k)})


def analyze_ai(
    text: str,
    *,
    language: str,
    skip: Coverage,
    page_of: Callable[[int], int],
    lm: LanguageModel | None = None,
    progress: Callable[[float, str], None] | None = None,
) -> AiReport:
    t0 = time.monotonic()
    warnings: list[str] = []
    segments = [seg for seg in _segments(text, skip) if _mostly_text(text[seg[0] : seg[1]])]
    to_score = set(_sample(len(segments), MAX_LM_SEGMENTS)) if lm is not None else set()
    if to_score and progress and getattr(lm, "available", True) is False:
        progress(0.0, "Téléchargement du modèle de langue (~500 Mo, une seule fois)")
    done = 0
    results: list[AiSegment] = []
    for i, (start, end, words) in enumerate(segments):
        chunk_text = text[start:end]
        seg_language = detect_language(tokenize_words(chunk_text), min_hits=2) or language
        signs = [s for s in find_signs(text, seg_language, start, end) if skip.overlap_ratio(s.start, s.end) < 0.5]
        points = sum(s.weight for s in signs)
        style = _clip(points * 100 / words / RULES_FULL)
        chunk = None
        if i in to_score:
            try:
                chunk = lm.score_text(chunk_text)
            except Exception as exc:  # modèle absent, téléchargement impossible…
                warnings.append(f"Mesures du modèle de langue indisponibles : {exc}")
                lm, to_score = None, set()
            done += 1
            if progress:
                progress(done / max(1, len(to_score)), f"Indices IA : passage {done} / {len(to_score)}")
        m = model_score(chunk) if chunk else None
        score = style if m is None else LM_WEIGHT * m + (1 - LM_WEIGHT) * style
        strong = [s for s in signs if s.category in STRONG]
        if strong:
            score = max(score, 0.9)
        reasons = []
        if strong:
            reasons.append(f"{CATEGORIES[strong[0].category]} : « {strong[0].excerpt[:80]} »")
        counts = Counter(s.category for s in signs if s.category not in STRONG)
        for cat, n in counts.most_common(3):
            reasons.append(f"{CATEGORIES[cat]} ({n})")
        if chunk and m is not None and m >= 0.5:
            reasons.append("Texte très prévisible pour un modèle de langue, avec peu de variation")
        results.append(
            AiSegment(
                start=start,
                end=end,
                page=page_of(start),
                words=words,
                score=round(score, 3),
                level=_level(score),
                style_score=round(style, 3),
                model_score=None if m is None else round(m, 3),
                log_ppl=None if chunk is None else round(chunk.log_ppl, 3),
                burstiness=None if chunk is None else round(chunk.burstiness, 3),
                reasons=reasons,
                signs=[AiSign(s.category, CATEGORIES[s.category], s.start, s.end, s.excerpt[:200]) for s in signs],
            )
        )

    total = sum(s.words for s in results)
    high = sum(s.words for s in results if s.level == "élevé")
    moderate = sum(s.words for s in results if s.level == "modéré")
    all_signs = [sign for seg in results for sign in seg.signs]
    strong_count = sum(1 for sign in all_signs if sign.category in STRONG)
    if strong_count or (total and high / total >= DOC_SHARE):
        level = "élevé"
    elif total and (high + moderate) / total >= DOC_SHARE:
        level = "modéré"
    else:
        level = "faible"
    if not results:
        warnings.append("Pas assez de texte rédigé (hors citations et passages copiés) pour donner un indice IA.")
    elif lm is None and not any(s.model_score is not None for s in results):
        warnings.append("Seuls les signes de style ont été examinés (modèle de langue non utilisé).")
    if language not in ("fr", "en"):
        warnings.append("Langue non reconnue : les signes de style sont prévus pour le français et l'anglais.")
    # Le rapport ne garde le détail que des passages qui méritent une relecture.
    shown = [s for s in results if s.level != "faible" or s.signs]
    budget = MAX_SIGNS_LISTED
    for seg in shown:
        seg.signs = seg.signs[: max(0, budget)]
        budget -= len(seg.signs)
    scored = sum(1 for s in results if s.model_score is not None)
    return AiReport(
        level=level,
        score=round(sum(s.score * s.words for s in results) / total, 3) if total else 0.0,
        share_high=round(100 * high / total, 1) if total else 0.0,
        share_moderate=round(100 * moderate / total, 1) if total else 0.0,
        words_analyzed=total,
        model_used=scored > 0,
        model_segments=scored,
        sampled=scored < len(results) and scored > 0,
        segments=shown,
        sign_counts=dict(Counter(sign.category for sign in all_signs)),
        strong_signs=strong_count,
        warnings=list(dict.fromkeys(warnings)),
        duration_s=round(time.monotonic() - t0, 2),
    )


__all__ = [
    "AiReport",
    "AiSegment",
    "AiSign",
    "CHUNK_TOKENS",
    "EXPLANATIONS",
    "LEVELS",
    "MIN_TOKENS",
    "analyze_ai",
    "default_lm",
    "model_score",
]
