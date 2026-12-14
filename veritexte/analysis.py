"""Analyse complète d'un fichier : extraction, empreintes, recherche, rapport."""

from __future__ import annotations

import bisect
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Callable

from .citations import find_excluded
from .corpus import Corpus
from .extraction import ExtractedDocument, extract
from .fingerprint import fingerprints
from .matching import Coverage, align, group_hits
from .normalize import Tokens, detect_language, tokenize

# Appelée avec (avancement entre 0 et 1, message lisible).
Progress = Callable[[float, str], None]

MAX_SOURCES = 50  # nombre maximal de sources candidates alignées en détail
EXCERPT_CHARS = 400
MIN_WORDS_FOR_ANALYSIS = 30


@dataclass
class PassageReport:
    start: int  # position (caractères) dans le texte analysé
    end: int
    page: int
    words: int
    cited: bool  # dans une citation ou la bibliographie : ne compte pas
    source_excerpt: str


@dataclass
class SourceReport:
    id: int
    title: str
    source: str
    url: str | None
    score: float  # % des mots du document trouvés dans cette source (hors citations)
    matched_words: int
    passages: list[PassageReport] = field(default_factory=list)


@dataclass
class Report:
    file_name: str
    format: str
    pages: int
    words: int
    language: str
    ocr_pages: list[int]
    empty_pages: list[int]
    score: float  # similarité totale, citations et bibliographie exclues
    score_with_citations: float
    excluded: list[dict]
    sources: list[SourceReport]
    warnings: list[str]
    settings: dict
    duration_s: float

    def to_dict(self) -> dict:
        return asdict(self)


def _token_range(tokens: Tokens, start: int, end: int) -> tuple[int, int]:
    """Indices des mots compris dans les caractères [start, end)."""
    first = bisect.bisect_left(tokens.starts, start)
    last = bisect.bisect_left(tokens.starts, end)
    return first, last


def _percent(part: int, total: int) -> float:
    return round(100.0 * part / total, 1) if total else 0.0


def analyze_text(
    text: str,
    corpus: Corpus,
    *,
    document: ExtractedDocument | None = None,
    file_name: str = "texte",
    exclude_doc_ids: tuple[int, ...] = (),
    progress: Progress | None = None,
) -> Report:
    started = time.monotonic()

    def report_progress(value: float, message: str) -> None:
        if progress:
            progress(value, message)

    config = corpus.config
    min_words = config.guarantee
    warnings: list[str] = []

    report_progress(0.62, "Découpage en mots")
    tokens = tokenize(text)
    language = detect_language(tokens.words)
    if len(tokens) < MIN_WORDS_FOR_ANALYSIS:
        warnings.append("Texte très court : le résultat est peu significatif.")
    if document and document.empty_pages:
        warnings.append(
            f"{len(document.empty_pages)} page(s) sans texte lisible (images ou scan sans OCR) "
            "n'ont pas été analysées."
        )
    if len(corpus) == 0:
        warnings.append("La base de comparaison est vide : ajoutez des documents de référence.")

    # Zones exclues (citations, bibliographie) en indices de mots.
    excluded_spans = find_excluded(text)
    excluded = Coverage()
    for span in excluded_spans:
        excluded.add(*_token_range(tokens, span.start, span.end))

    report_progress(0.68, "Calcul des empreintes")
    query_fp = fingerprints(tokens.words, config)

    report_progress(0.75, "Recherche dans la base")
    hits = corpus.lookup(query_fp, exclude_doc_ids=exclude_doc_ids)
    by_doc = group_hits(hits)
    candidates = sorted(by_doc.items(), key=lambda item: len(item[1]), reverse=True)[:MAX_SOURCES]

    total_cov = Coverage()
    sources: list[SourceReport] = []
    for index, (doc_id, seeds) in enumerate(candidates):
        report_progress(0.8 + 0.18 * index / max(1, len(candidates)), "Alignement des passages")
        meta = corpus.get(doc_id)
        if meta is None:
            continue
        source_text = corpus.text(doc_id)
        source_tokens = tokenize(source_text)
        passages = align(tokens.words, source_tokens.words, seeds, k=config.k, min_words=min_words)
        if not passages:
            continue
        cov = Coverage()
        passage_reports = []
        for p in passages:
            cov.add(p.q_start, p.q_end)
            start, end = tokens.char_span(p.q_start, p.q_end)
            s_start, s_end = source_tokens.char_span(p.s_start, p.s_end)
            excerpt = source_text[s_start:s_end]
            if len(excerpt) > EXCERPT_CHARS:
                excerpt = excerpt[: EXCERPT_CHARS - 1].rstrip() + "…"
            passage_reports.append(
                PassageReport(
                    start=start,
                    end=end,
                    page=document.page_of(start) if document else 1,
                    words=p.length,
                    cited=excluded.overlap_ratio(p.q_start, p.q_end) >= 0.5,
                    source_excerpt=excerpt,
                )
            )
        for s, e in cov.intervals():
            total_cov.add(s, e)
        matched = cov.size_outside(excluded)
        sources.append(
            SourceReport(
                id=meta.id,
                title=meta.title,
                source=meta.source,
                url=meta.url,
                score=_percent(matched, len(tokens)),
                matched_words=matched,
                passages=passage_reports,
            )
        )

    sources.sort(key=lambda s: (s.score, s.matched_words), reverse=True)
    report_progress(1.0, "Terminé")
    return Report(
        file_name=file_name,
        format=document.format if document else "texte",
        pages=document.page_count if document else 1,
        words=len(tokens),
        language=language,
        ocr_pages=document.ocr_pages if document else [],
        empty_pages=document.empty_pages if document else [],
        score=_percent(total_cov.size_outside(excluded), len(tokens)),
        score_with_citations=_percent(total_cov.size(), len(tokens)),
        excluded=[{"start": s.start, "end": s.end, "kind": s.kind} for s in excluded_spans],
        sources=sources,
        warnings=warnings,
        settings={"k": config.k, "w": config.w, "min_words": min_words},
        duration_s=round(time.monotonic() - started, 2),
    )


def analyze_file(
    path: str | Path,
    corpus: Corpus,
    *,
    file_name: str | None = None,
    ocr: bool = True,
    progress: Progress | None = None,
) -> tuple[Report, ExtractedDocument]:
    path = Path(path)
    started = time.monotonic()

    def on_page(done: int, total: int) -> None:
        if progress:
            fraction = min(done / total, 1.0) if total else 0.3
            progress(0.6 * fraction, f"Lecture page {done}" + (f" / {total}" if total else ""))

    document = extract(path, ocr=ocr, progress=on_page)
    report = analyze_text(
        document.text,
        corpus,
        document=document,
        file_name=file_name or path.name,
        progress=progress,
    )
    report.duration_s = round(time.monotonic() - started, 2)
    return report, document
