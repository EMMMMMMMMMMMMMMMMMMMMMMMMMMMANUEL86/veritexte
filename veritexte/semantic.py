"""Détection des reformulations et des traductions (FR ↔ EN) par embeddings.

Chaque phrase est transformée en vecteur par un modèle multilingue
(paraphrase-multilingual-MiniLM-L12-v2, ONNX quantifié, ~240 Mo, sans carte
graphique). Deux phrases de même sens, même dans deux langues différentes, ont
des vecteurs proches.

Règles de décision, étalonnées sur de vraies phrases :
- reformulations : similarité 0,82 à 0,96 ; traductions : 0,73 à 0,99 ;
- phrases différentes sur le même sujet : jusqu'à 0,77 ;
d'où : une phrase est signalée seule au-delà de 0,85 ; entre 0,75 et 0,85,
seulement si une phrase voisine correspond aussi à la même source, au même
endroit (une vraie reformulation porte rarement sur une seule phrase).

Enfin, la correspondance doit être distinctive : une phrase générique (« les
résultats obtenus montrent… ») ressemble un peu à beaucoup de phrases, une
vraie reformulation ressemble nettement plus à une seule. Mesuré sur 11 articles
HAL indépendants du même domaine : écart entre la meilleure et la 20e meilleure
correspondance de 0,21 à 0,39 pour les vraies reformulations, de 0,08 à 0,20
pour la grande majorité des fausses alertes.
"""

from __future__ import annotations

import os
import re
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Protocol

import numpy as np

from .corpus import Corpus
from .matching import Coverage
from .normalize import Tokens, detect_language, tokenize_words
from .sentences import Sentence, split_sentences

MODEL_NAME = "sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2"
STRONG = 0.85  # signalée seule
WEAK = 0.75  # signalée si une voisine confirme
NEIGHBOR = 0.70  # seuil de la voisine qui confirme
NEIGHBOR_SPAN = 2  # voisines regardées : ± 2 phrases
SOURCE_GAP = 20  # la voisine doit correspondre à ± 20 phrases du même endroit de la source
MARGIN = 0.20  # la meilleure source doit dépasser la 20e meilleure d'au moins 0,20
MARGIN_RANK = 20
MIN_WORDS = 8
MAX_SOURCE_SENTENCES = 300_000
BATCH = 64

_WORD = re.compile(r"[^\W_]+", re.UNICODE)


class Embedder(Protocol):
    name: str

    def embed(self, texts: list[str]) -> np.ndarray:
        """Vecteurs normalisés (norme 1), un par texte, en float32."""


class FastEmbedder:
    """Modèle ONNX via fastembed, chargé à la première utilisation."""

    def __init__(self, cache_dir: str | Path, model_name: str = MODEL_NAME, threads: int | None = None):
        self.name = model_name
        self.cache_dir = str(cache_dir)
        self.threads = threads
        self._model = None

    def _load(self):
        if self._model is None:
            from fastembed import TextEmbedding

            self._model = TextEmbedding(self.name, cache_dir=self.cache_dir, threads=self.threads)
        return self._model

    def embed(self, texts: list[str]) -> np.ndarray:
        if not texts:
            return np.zeros((0, 384), dtype=np.float32)
        # Les phrases sont traitées par paquets, complétés jusqu'à la plus longue :
        # les trier par longueur évite beaucoup de calcul inutile.
        order = sorted(range(len(texts)), key=lambda i: len(texts[i]))
        ordered = np.array(list(self._load().embed([texts[i] for i in order], batch_size=BATCH)), dtype=np.float32)
        vectors = np.empty_like(ordered)
        vectors[order] = ordered
        vectors /= np.maximum(np.linalg.norm(vectors, axis=1, keepdims=True), 1e-12)
        return vectors


def default_embedder(data_dir: str | Path) -> FastEmbedder | None:
    """Modèle par défaut, ou None si l'analyse sémantique est désactivée ou si
    fastembed n'est pas installé."""
    if os.environ.get("VERITEXTE_SEMANTIQUE", "1").lower() in {"0", "non", "false", "no"}:
        return None
    try:
        import fastembed  # noqa: F401
    except ImportError:
        return None
    return FastEmbedder(os.environ.get("VERITEXTE_MODELES") or Path(data_dir) / "modeles")


# --------------------------------------------------------------------------- #
# Phrases utiles
# --------------------------------------------------------------------------- #


def useful_sentences(text: str) -> list[Sentence]:
    """Phrases assez longues et faites de vrais mots (pas de formules, tableaux,
    numéros de page)."""
    result = []
    for s in split_sentences(text, min_words=MIN_WORDS):
        words = _WORD.findall(s.text)
        if len(words) < MIN_WORDS:
            continue
        alpha = sum(1 for w in words if w.isalpha())
        real = sum(1 for w in words if w.isalpha() and len(w) >= 2)
        if alpha / len(words) >= 0.85 and real / len(words) >= 0.6:
            result.append(s)
    return result


def source_vectors(corpus: Corpus, doc_id: int, embedder: Embedder) -> tuple[np.ndarray, np.ndarray]:
    """Vecteurs des phrases d'une source (calculés une fois, puis gardés en base)."""
    cached = corpus.get_vectors(doc_id, embedder.name)
    if cached is not None:
        return cached
    sentences = useful_sentences(corpus.text(doc_id))
    spans = np.array([(s.start, s.end) for s in sentences], dtype=np.int64).reshape(-1, 2)
    vectors = embedder.embed([s.text for s in sentences])
    corpus.put_vectors(doc_id, embedder.name, spans, vectors)
    return spans, vectors


# --------------------------------------------------------------------------- #
# Recherche
# --------------------------------------------------------------------------- #


def _duration(seconds: float) -> str:
    if seconds < 90:
        return f"{max(1, round(seconds))} s"
    return f"{round(seconds / 60)} min"


@dataclass(frozen=True, slots=True)
class SemanticMatch:
    start: int  # caractères dans le texte analysé
    end: int
    doc_id: int
    source_start: int  # caractères dans la source
    source_end: int
    similarity: float
    kind: str  # "reformulation" ou "traduction"


class SemanticSearch:
    def __init__(
        self,
        embedder: Embedder,
        *,
        strong: float = STRONG,
        weak: float = WEAK,
        neighbor: float = NEIGHBOR,
        margin: float = MARGIN,
    ):
        self.embedder = embedder
        self.strong, self.weak, self.neighbor, self.margin = strong, weak, neighbor, margin

    def run(
        self,
        text: str,
        tokens: Tokens,
        already_found: Coverage,
        excluded: Coverage,
        candidate_ids: list[int],
        corpus: Corpus,
        language: str,
        progress: Callable[[float, str], None] | None = None,
    ) -> list[SemanticMatch]:
        def report(value: float, message: str) -> None:
            if progress:
                progress(value, message)

        if not candidate_ids:
            return []
        import bisect

        # Phrases du document pas encore expliquées par une copie exacte ni citées.
        queries: list[Sentence] = []
        for s in useful_sentences(text):
            first = bisect.bisect_left(tokens.starts, s.start)
            last = bisect.bisect_left(tokens.starts, s.end)
            if already_found.overlap_ratio(first, last) < 0.5 and excluded.overlap_ratio(first, last) < 0.5:
                queries.append(s)
        if not queries:
            return []

        # Vecteurs des sources candidates.
        report(0.0, "Préparation des sources (sens)")
        doc_of: list[np.ndarray] = []
        idx_of: list[np.ndarray] = []
        span_list: list[np.ndarray] = []
        vec_list: list[np.ndarray] = []
        total = 0
        for n, doc_id in enumerate(candidate_ids):
            spans, vectors = source_vectors(corpus, doc_id, self.embedder)
            if len(vectors) == 0:
                continue
            if total + len(vectors) > MAX_SOURCE_SENTENCES:
                break
            doc_of.append(np.full(len(vectors), doc_id, dtype=np.int64))
            idx_of.append(np.arange(len(vectors), dtype=np.int64))
            span_list.append(spans)
            vec_list.append(vectors.astype(np.float32))
            total += len(vectors)
            report(0.3 * (n + 1) / len(candidate_ids), "Préparation des sources (sens)")
        if not vec_list:
            return []
        source_doc = np.concatenate(doc_of)
        source_idx = np.concatenate(idx_of)
        source_spans = np.concatenate(span_list)
        matrix = np.concatenate(vec_list)

        # Vecteurs des phrases du document, par paquets (progression).
        q_vectors = np.zeros((len(queries), matrix.shape[1]), dtype=np.float32)
        step = 512
        started = time.monotonic()
        for i in range(0, len(queries), step):
            q_vectors[i : i + step] = self.embedder.embed([q.text for q in queries[i : i + step]])
            done = min(len(queries), i + step)
            elapsed = time.monotonic() - started
            remaining = elapsed / done * (len(queries) - done)
            eta = f", environ {_duration(remaining)} restante(s)" if done < len(queries) and elapsed > 5 else ""
            report(0.3 + 0.65 * done / len(queries), f"Reformulations : phrase {done} / {len(queries)}{eta}")

        # Meilleure source pour chaque phrase.
        best_sim = np.empty(len(queries), dtype=np.float32)
        best_pos = np.empty(len(queries), dtype=np.int64)
        kth_sim = np.empty(len(queries), dtype=np.float32)
        rank = min(MARGIN_RANK, matrix.shape[0])
        for i in range(0, len(queries), 2048):
            sims = q_vectors[i : i + 2048] @ matrix.T
            best_pos[i : i + 2048] = sims.argmax(axis=1)
            best_sim[i : i + 2048] = sims[np.arange(len(sims)), best_pos[i : i + 2048]]
            # 20e meilleure similarité (ou la dernière si la source est courte).
            kth_sim[i : i + 2048] = np.partition(sims, -rank, axis=1)[:, -rank]

        languages = {d: (corpus.get(int(d)).language if corpus.get(int(d)) else None) for d in set(source_doc.tolist())}
        texts: dict[int, str] = {}

        def corpus_text(doc_id: int) -> str:
            if doc_id not in texts:
                texts[doc_id] = corpus.text(doc_id)
            return texts[doc_id]

        matches: list[SemanticMatch] = []
        for i, q in enumerate(queries):
            sim = float(best_sim[i])
            if sim < self.weak:
                continue
            if rank == MARGIN_RANK and sim - float(kth_sim[i]) < self.margin:
                continue  # correspondance générique, pas distinctive
            pos = int(best_pos[i])
            doc, idx = int(source_doc[pos]), int(source_idx[pos])
            if sim < self.strong and not self._confirmed(i, doc, idx, best_sim, best_pos, source_doc, source_idx, queries):
                continue
            s_start, s_end = (int(x) for x in source_spans[pos])
            kind = "traduction" if self._languages_differ(
                q.text, corpus_text(doc)[s_start:s_end], language, languages.get(doc)
            ) else "reformulation"
            matches.append(SemanticMatch(q.start, q.end, doc, s_start, s_end, round(sim, 3), kind))
        report(1.0, "Recherche des reformulations")
        return matches

    @staticmethod
    def _languages_differ(query: str, source: str, doc_language: str, source_language: str | None) -> bool:
        """Compare la langue des deux phrases ; à défaut, celle des deux documents."""
        q = detect_language(tokenize_words(query), min_hits=2)
        s = detect_language(tokenize_words(source), min_hits=2)
        if q == "inconnu":
            q = doc_language
        if s == "inconnu":
            s = source_language or "inconnu"
        return q in ("fr", "en") and s in ("fr", "en") and q != s

    def _confirmed(self, i, doc, idx, best_sim, best_pos, source_doc, source_idx, queries) -> bool:
        for k in range(max(0, i - NEIGHBOR_SPAN), min(len(queries), i + NEIGHBOR_SPAN + 1)):
            if k == i or best_sim[k] < self.neighbor:
                continue
            pos = int(best_pos[k])
            if int(source_doc[pos]) == doc and abs(int(source_idx[pos]) - idx) <= SOURCE_GAP:
                return True
        return False
