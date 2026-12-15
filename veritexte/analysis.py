"""Analyse complète d'un fichier : extraction, empreintes, recherche, rapport."""

from __future__ import annotations

import bisect
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Callable

from .ai import LanguageModel, analyze_ai
from .citations import find_excluded
from .corpus import Corpus
from .extraction import ExtractedDocument, extract
from .fingerprint import fingerprints
from .matching import Coverage, align, group_hits
from .normalize import Tokens, detect_language, tokenize
from .online import OnlineSearch
from .style import find_style_breaks

if TYPE_CHECKING:
    from .semantic import SemanticSearch

# Appelée avec (avancement entre 0 et 1, message lisible).
Progress = Callable[[float, str], None]

MAX_SOURCES = 50  # nombre maximal de sources candidates alignées en détail
EXCERPT_CHARS = 400
MIN_WORDS_FOR_ANALYSIS = 30
LOCAL_SEMANTIC_LIMIT = 200  # documents de la base locale comparés par le sens


@dataclass
class PassageReport:
    start: int  # position (caractères) dans le texte analysé
    end: int
    page: int
    words: int
    cited: bool  # dans une citation ou la bibliographie : ne compte pas
    source_excerpt: str
    kind: str = "copie"  # "copie", "reformulation" ou "traduction"
    similarity: float = 1.0  # 1 pour une copie exacte ; similarité de sens sinon


@dataclass
class SourceReport:
    id: int
    title: str
    source: str
    url: str | None
    score: float  # % des mots du document trouvés dans cette source (hors citations)
    matched_words: int
    copied_words: int = 0  # dont copie exacte
    rephrased_words: int = 0  # dont reformulation ou traduction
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
    score: float  # similarité totale (copie + reformulation), citations et bibliographie exclues
    score_copy: float  # dont copie exacte
    score_rephrased: float  # dont reformulation ou traduction
    score_with_citations: float
    excluded: list[dict]
    sources: list[SourceReport]
    style_breaks: list[dict]
    warnings: list[str]
    online: dict | None
    semantic: dict | None
    ai: dict | None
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
    online: OnlineSearch | None = None,
    semantic: "SemanticSearch | None" = None,
    ai: bool = False,
    lm: LanguageModel | None = None,
    progress: Progress | None = None,
) -> Report:
    started = time.monotonic()

    def report_progress(value: float, message: str) -> None:
        if progress:
            progress(value, message)

    config = corpus.config
    min_words = config.guarantee
    warnings: list[str] = []

    report_progress(0.35, "Découpage en mots")
    tokens = tokenize(text)
    language = detect_language(tokens.words)
    if len(tokens) < MIN_WORDS_FOR_ANALYSIS:
        warnings.append("Texte très court : le résultat est peu significatif.")
    if document and document.empty_pages:
        warnings.append(
            f"{len(document.empty_pages)} page(s) sans texte lisible (images ou scan sans OCR) "
            "n'ont pas été analysées."
        )
    # Zones exclues (citations, bibliographie) en indices de mots.
    excluded_spans = find_excluded(text)
    excluded = Coverage()
    for span in excluded_spans:
        excluded.add(*_token_range(tokens, span.start, span.end))

    online_report = None
    if online is not None:
        report_progress(0.36, "Recherche en ligne")
        online_report = online.run(
            text, tokens, excluded, language, corpus,
            progress=lambda value, message: report_progress(0.36 + 0.29 * value, message),
        )
        labels = {p.name: p.label for p in online.providers}
        if online_report.timed_out:
            warnings.append("Recherche en ligne écourtée (temps maximal atteint) : certaines sources n'ont pas été vérifiées.")
        for name in online_report.stopped:
            warnings.append(
                f"{labels.get(name, name)} n'a pas pu être interrogé jusqu'au bout "
                f"({online_report.errors.get(name, 'erreur')})."
            )

    if len(corpus) == 0:
        warnings.append("La base de comparaison est vide : ajoutez des documents de référence.")

    report_progress(0.65, "Calcul des empreintes")
    query_fp = fingerprints(tokens.words, config)

    report_progress(0.66, "Recherche dans la base")
    hits = corpus.lookup(query_fp, exclude_doc_ids=exclude_doc_ids)
    by_doc = group_hits(hits)
    candidates = sorted(by_doc.items(), key=lambda item: len(item[1]), reverse=True)[:MAX_SOURCES]

    def page_of(offset: int) -> int:
        return document.page_of(offset) if document else 1

    def excerpt_of(source_text: str, start: int, end: int) -> str:
        excerpt = " ".join(source_text[start:end].split())
        return excerpt if len(excerpt) <= EXCERPT_CHARS else excerpt[: EXCERPT_CHARS - 1].rstrip() + "…"

    # --- Copies exactes -------------------------------------------------- #
    copy_cov: dict[int, Coverage] = {}
    passages_of: dict[int, list[PassageReport]] = {}
    exact_total = Coverage()
    for index, (doc_id, seeds) in enumerate(candidates):
        report_progress(0.67 + 0.08 * index / max(1, len(candidates)), "Alignement des passages")
        if corpus.get(doc_id) is None:
            continue
        source_text = corpus.text(doc_id)
        source_tokens = tokenize(source_text)
        passages = align(tokens.words, source_tokens.words, seeds, k=config.k, min_words=min_words)
        if not passages:
            continue
        cov = copy_cov.setdefault(doc_id, Coverage())
        for p in passages:
            cov.add(p.q_start, p.q_end)
            exact_total.add(p.q_start, p.q_end)
            start, end = tokens.char_span(p.q_start, p.q_end)
            passages_of.setdefault(doc_id, []).append(
                PassageReport(
                    start=start,
                    end=end,
                    page=page_of(start),
                    words=p.length,
                    cited=excluded.overlap_ratio(p.q_start, p.q_end) >= 0.5,
                    source_excerpt=excerpt_of(source_text, *source_tokens.char_span(p.s_start, p.s_end)),
                )
            )

    # --- Reformulations et traductions ------------------------------------ #
    rephrase_cov: dict[int, Coverage] = {}
    semantic_info = None
    if semantic is not None:
        sem_candidates = list(dict.fromkeys(
            [doc_id for doc_id, _ in candidates]
            + (online_report.found_ids if online_report else [])
            + corpus.ids_with_vectors(semantic.embedder.name)
            + [d.id for d in corpus.list() if d.source == "local"][:LOCAL_SEMANTIC_LIMIT]
        ))
        sem_candidates = [d for d in sem_candidates if d not in exclude_doc_ids]
        try:
            matches = semantic.run(
                text, tokens, exact_total, excluded, sem_candidates, corpus, language,
                progress=lambda value, message: report_progress(0.75 + 0.15 * value, message),
            )
            semantic_info = {"sources_compared": len(sem_candidates), "sentences_flagged": len(matches)}
        except Exception as exc:  # modèle absent, téléchargement impossible…
            matches = []
            warnings.append(f"Recherche des reformulations indisponible : {exc}")
        source_texts: dict[int, str] = {}
        for m in matches:
            first, last = _token_range(tokens, m.start, m.end)
            rephrase_cov.setdefault(m.doc_id, Coverage()).add(first, last)
            if m.doc_id not in source_texts:
                source_texts[m.doc_id] = corpus.text(m.doc_id)
            passages_of.setdefault(m.doc_id, []).append(
                PassageReport(
                    start=m.start,
                    end=m.end,
                    page=page_of(m.start),
                    words=last - first,
                    cited=excluded.overlap_ratio(first, last) >= 0.5,
                    source_excerpt=excerpt_of(source_texts[m.doc_id], m.source_start, m.source_end),
                    kind=m.kind,
                    similarity=m.similarity,
                )
            )

    # --- Scores ---------------------------------------------------------- #
    total_cov, copy_total, rephrase_total = Coverage(), Coverage(), Coverage()
    sources: list[SourceReport] = []
    for doc_id, passage_reports in passages_of.items():
        meta = corpus.get(doc_id)
        both = Coverage()
        for cov, agg in ((copy_cov.get(doc_id), copy_total), (rephrase_cov.get(doc_id), rephrase_total)):
            if cov:
                for a, b in cov.intervals():
                    both.add(a, b)
                    agg.add(a, b)
                    total_cov.add(a, b)
        copied = copy_cov[doc_id].size_outside(excluded) if doc_id in copy_cov else 0
        rephrased = rephrase_cov[doc_id].size_outside(excluded) if doc_id in rephrase_cov else 0
        matched = both.size_outside(excluded)
        sources.append(
            SourceReport(
                id=meta.id,
                title=meta.title,
                source=meta.source,
                url=meta.url,
                score=_percent(matched, len(tokens)),
                matched_words=matched,
                copied_words=copied,
                rephrased_words=rephrased,
                passages=sorted(passage_reports, key=lambda p: p.start),
            )
        )
    sources.sort(key=lambda s: (s.score, s.matched_words), reverse=True)

    # --- Ruptures de style ------------------------------------------------ #
    report_progress(0.90, "Analyse du style")
    style_breaks = [
        {"start": b.start, "end": b.end, "page": page_of(b.start), "score": b.score, "reasons": b.reasons}
        for b in find_style_breaks(text, tokens, excluded)
    ]

    # --- Indices d'écriture IA ------------------------------------------- #
    ai_info = None
    if ai:
        report_progress(0.91, "Indices IA")
        # Ce qui n'est pas de l'étudiant (citations, bibliographie, passages trouvés
        # dans une source) n'est pas examiné : on ne mesure que son propre texte.
        not_own = Coverage()
        for span in excluded_spans:
            not_own.add(span.start, span.end)
        for a, b in total_cov.intervals():
            not_own.add(*tokens.char_span(a, b))
        ai_report = analyze_ai(
            text, language=language, skip=not_own, page_of=page_of, lm=lm,
            progress=lambda value, message: report_progress(0.91 + 0.08 * value, message),
        )
        warnings.extend(ai_report.warnings)
        ai_info = asdict(ai_report)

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
        score_copy=_percent(copy_total.size_outside(excluded), len(tokens)),
        score_rephrased=_percent(rephrase_total.size_outside(excluded), len(tokens)),
        score_with_citations=_percent(total_cov.size(), len(tokens)),
        excluded=[{"start": s.start, "end": s.end, "kind": s.kind} for s in excluded_spans],
        sources=sources,
        style_breaks=style_breaks,
        warnings=warnings,
        online=online_report.to_dict() if online_report else None,
        semantic=semantic_info,
        ai=ai_info,
        settings={"k": config.k, "w": config.w, "min_words": min_words},
        duration_s=round(time.monotonic() - started, 2),
    )


def analyze_file(
    path: str | Path,
    corpus: Corpus,
    *,
    file_name: str | None = None,
    ocr: bool = True,
    online: OnlineSearch | None = None,
    semantic: "SemanticSearch | None" = None,
    ai: bool = False,
    lm: LanguageModel | None = None,
    progress: Progress | None = None,
) -> tuple[Report, ExtractedDocument]:
    path = Path(path)
    started = time.monotonic()

    def on_page(done: int, total: int) -> None:
        if progress:
            fraction = min(done / total, 1.0) if total else 0.5
            progress(0.35 * fraction, f"Lecture page {done}" + (f" / {total}" if total else ""))

    document = extract(path, ocr=ocr, progress=on_page)
    report = analyze_text(
        document.text,
        corpus,
        document=document,
        file_name=file_name or path.name,
        online=online,
        semantic=semantic,
        ai=ai,
        lm=lm,
        progress=progress,
    )
    report.duration_s = round(time.monotonic() - started, 2)
    return report, document
