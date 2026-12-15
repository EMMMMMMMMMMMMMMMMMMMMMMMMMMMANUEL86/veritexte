"""Recherche des sources en ligne pour un document, puis ajout des documents
trouvés à la base locale (qui sert ainsi de cache et s'enrichit au fil du temps).
"""

from __future__ import annotations

import threading
import time
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass, field
from typing import Callable

from .corpus import Corpus
from .matching import Coverage
from .normalize import Tokens
from .queries import Phrase, max_queries_for, select_phrases
from .sources import Candidate, Http, Provider, RateLimited, SourceError

MAX_CONSECUTIVE_ERRORS = 2
DEFAULT_TIME_BUDGET_S = 120.0
DEFAULT_MAX_DOWNLOADS = 20


@dataclass
class OnlineReport:
    providers: list[str]
    queries: int = 0  # phrases envoyées (par source)
    candidates: int = 0  # documents différents trouvés
    downloaded: int = 0  # documents ajoutés à la base
    already_known: int = 0
    found_ids: list[int] = field(default_factory=list)  # documents trouvés (déjà en base ou ajoutés)
    timed_out: bool = False  # temps maximal atteint : recherche écourtée
    errors: dict[str, str] = field(default_factory=dict)  # source → dernier problème
    stopped: list[str] = field(default_factory=list)  # sources arrêtées en cours de route

    def to_dict(self) -> dict:
        return dict(self.__dict__)


class OnlineSearch:
    def __init__(
        self,
        providers: list[Provider],
        http: Http,
        *,
        max_queries: int | None = None,
        max_downloads: int = DEFAULT_MAX_DOWNLOADS,
        time_budget_s: float = DEFAULT_TIME_BUDGET_S,
    ) -> None:
        self.time_budget_s = time_budget_s
        self.providers = providers
        self.http = http
        self.max_queries = max_queries
        self.max_downloads = max_downloads

    def run(
        self,
        text: str,
        tokens: Tokens,
        excluded: Coverage,
        language: str,
        corpus: Corpus,
        progress: Callable[[float, str], None] | None = None,
    ) -> OnlineReport:
        report = OnlineReport(providers=[p.name for p in self.providers])
        providers = [p for p in self.providers if language in p.languages or language == "inconnu"]
        phrases = select_phrases(text, tokens, excluded, self.max_queries or max_queries_for(len(tokens)))
        report.queries = len(phrases)
        if not phrases or not providers:
            return report

        deadline = time.monotonic() + self.time_budget_s
        lock = threading.Lock()
        found: dict[str, Candidate] = {}
        votes: dict[str, int] = defaultdict(int)
        done = [0]
        total = len(phrases) * len(providers)

        def tick(message: str) -> None:
            with lock:
                done[0] += 1
                if progress:
                    progress(0.7 * done[0] / total, message)

        def search_with(provider: Provider) -> None:
            consecutive = 0
            for index, phrase in enumerate(phrases):
                if time.monotonic() > deadline:
                    report.timed_out = True
                    with lock:
                        done[0] += len(phrases) - index - 1
                    tick(f"Recherche en ligne ({provider.label})")
                    return
                try:
                    results = provider.search(self.http, phrase.text, language)
                    consecutive = 0
                except RateLimited as exc:
                    report.errors[provider.name] = str(exc)
                    report.stopped.append(provider.name)
                    with lock:  # compte les recherches abandonnées dans la progression
                        done[0] += len(phrases) - index - 1
                    tick(f"Recherche en ligne ({provider.label})")
                    return
                except (SourceError, KeyError, TypeError, ValueError) as exc:
                    report.errors[provider.name] = str(exc) or type(exc).__name__
                    consecutive += 1
                    if consecutive >= MAX_CONSECUTIVE_ERRORS:
                        report.stopped.append(provider.name)
                        with lock:
                            done[0] += len(phrases) - index - 1
                        tick(f"Recherche en ligne ({provider.label})")
                        return
                    results = []
                with lock:
                    for cand in results:
                        found.setdefault(cand.url, cand)
                        votes[cand.url] += 1
                tick(f"Recherche en ligne ({provider.label})")

        with ThreadPoolExecutor(max_workers=len(providers), thread_name_prefix="source") as pool:
            list(pool.map(search_with, providers))

        report.candidates = len(found)
        ranked = sorted(found, key=lambda url: votes[url], reverse=True)
        to_fetch: list[Candidate] = []
        for url in ranked:
            known = corpus.find_by_url(url)
            if known is not None:
                report.already_known += 1
                report.found_ids.append(known)
            elif len(to_fetch) < self.max_downloads:
                to_fetch.append(found[url])

        by_name = {p.name: p for p in providers}
        fetched = [0]

        def fetch(cand: Candidate) -> None:
            if time.monotonic() > deadline + 60:  # téléchargements : une minute de plus au maximum
                report.timed_out = True
                with lock:
                    fetched[0] += 1
                return
            try:
                text = by_name[cand.provider].fetch(self.http, cand)
            except SourceError as exc:
                report.errors[cand.provider] = str(exc)
                return
            finally:
                with lock:
                    fetched[0] += 1
                    if progress:
                        progress(0.7 + 0.3 * fetched[0] / max(1, len(to_fetch)), "Téléchargement des sources")
            if text and len(text.split()) >= 30:
                doc_id = corpus.add(cand.title, text, source=cand.provider, url=cand.url)
                with lock:
                    report.downloaded += 1
                    report.found_ids.append(doc_id)

        with ThreadPoolExecutor(max_workers=4, thread_name_prefix="telechargement") as pool:
            for future in as_completed([pool.submit(fetch, c) for c in to_fetch]):
                future.result()
        return report
