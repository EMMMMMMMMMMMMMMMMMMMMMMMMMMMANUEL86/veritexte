"""Sources ouvertes et gratuites : Wikipédia, HAL, OpenAlex, CORE, arXiv.

Chaque source reçoit une courte phrase exacte (8 à 10 mots) tirée du document,
jamais le document entier.
"""

from __future__ import annotations

import os
import re
from urllib.parse import quote
from xml.etree import ElementTree as ET

from .base import Candidate, Provider, html_to_text
from .http import Http, SourceError


def _clean_phrase(phrase: str) -> str:
    # Retire tout ce qui a un sens dans les langages de requête (guillemets, :, …).
    return re.sub(r"[\"'“”«»:()\[\]{}\\^~*?!+\-/|&]", " ", phrase).strip()


class Wikipedia(Provider):
    name, label = "wikipedia", "Wikipédia"

    def search(self, http: Http, phrase: str, language: str) -> list[Candidate]:
        lang = language if language in ("fr", "en") else "fr"
        data = http.get_json(
            f"https://{lang}.wikipedia.org/w/rest.php/v1/search/page",
            params={"q": f'"{_clean_phrase(phrase)}"', "limit": 3},
        )
        return [
            Candidate(
                provider=self.name,
                url=f"https://{lang}.wikipedia.org/wiki/{quote(page['key'])}",
                title=f"{page['title']} — Wikipédia ({lang})",
                fetch_url=f"https://{lang}.wikipedia.org/w/rest.php/v1/page/{quote(page['key'], safe='')}/html",
                language=lang,
            )
            for page in data.get("pages", [])
        ]

    def fetch(self, http: Http, candidate: Candidate) -> str:
        return html_to_text(http.get_text(candidate.fetch_url))


class Hal(Provider):
    """Archive ouverte HAL : thèses, mémoires et articles, surtout en français.
    La recherche porte sur le texte intégral."""

    name, label = "hal", "HAL"

    def search(self, http: Http, phrase: str, language: str) -> list[Candidate]:
        data = http.get_json(
            "https://api.archives-ouvertes.fr/search/",
            params={
                "q": f'text:"{_clean_phrase(phrase)}"',
                "wt": "json",
                "rows": 3,
                "fl": "docid,title_s,uri_s,fileMain_s,abstract_s,language_s",
            },
        )
        results = []
        for doc in data.get("response", {}).get("docs", []):
            title = (doc.get("title_s") or ["Sans titre"])[0]
            results.append(
                Candidate(
                    provider=self.name,
                    url=doc.get("uri_s") or f"https://hal.science/{doc['docid']}",
                    title=f"{title} — HAL",
                    text="\n\n".join(doc.get("abstract_s") or []),
                    fetch_url=doc.get("fileMain_s"),
                    language=(doc.get("language_s") or [None])[0],
                )
            )
        return results


class OpenAlex(Provider):
    """Catalogue mondial de publications. Donne surtout les résumés, et le PDF
    quand il est en accès libre. Sans clé : environ 100 recherches par jour ;
    avec une clé gratuite (OPENALEX_API_KEY) : environ 1 000."""

    name, label = "openalex", "OpenAlex"

    def search(self, http: Http, phrase: str, language: str) -> list[Candidate]:
        params = {
            "search": f'"{_clean_phrase(phrase)}"',
            "per-page": 3,
            "select": "id,doi,title,abstract_inverted_index,best_oa_location,language",
        }
        key = os.environ.get("OPENALEX_API_KEY")
        if key:
            params["api_key"] = key
        data = http.get_json("https://api.openalex.org/works", params=params)
        results = []
        for work in data.get("results", []):
            location = work.get("best_oa_location") or {}
            results.append(
                Candidate(
                    provider=self.name,
                    url=work.get("doi") or work["id"],
                    title=f"{work.get('title') or 'Sans titre'} — OpenAlex",
                    text=abstract_from_inverted_index(work.get("abstract_inverted_index")),
                    fetch_url=location.get("pdf_url"),
                    language=work.get("language"),
                )
            )
        return results


def abstract_from_inverted_index(index: dict[str, list[int]] | None) -> str:
    if not index:
        return ""
    positions = [(pos, word) for word, places in index.items() for pos in places]
    return " ".join(word for _, word in sorted(positions))


class Core(Provider):
    """Agrégateur d'articles en accès libre, souvent avec le texte intégral.
    Clé gratuite facultative (CORE_API_KEY) pour des limites plus hautes."""

    name, label = "core", "CORE"

    def _headers(self) -> dict[str, str]:
        key = os.environ.get("CORE_API_KEY")
        return {"Authorization": f"Bearer {key}"} if key else {}

    def search(self, http: Http, phrase: str, language: str) -> list[Candidate]:
        data = http.get_json(
            "https://api.core.ac.uk/v3/search/works/",
            params={"q": f'"{_clean_phrase(phrase)}"', "limit": 3},
            headers=self._headers(),
        )
        results = []
        for work in data.get("results", []):
            display = next((l["url"] for l in work.get("links", []) if l.get("type") == "display"), None)
            results.append(
                Candidate(
                    provider=self.name,
                    url=display or work.get("downloadUrl") or f"https://core.ac.uk/works/{work['id']}",
                    title=f"{work.get('title') or 'Sans titre'} — CORE",
                    text=work.get("abstract") or "",
                    fetch_url=f"https://api.core.ac.uk/v3/works/{work['id']}",
                    language=(work.get("language") or {}).get("code"),
                )
            )
        return results

    def fetch(self, http: Http, candidate: Candidate) -> str:
        try:
            work = http.get_json(candidate.fetch_url, headers=self._headers())
        except SourceError:
            if candidate.text:
                return candidate.text
            raise
        return work.get("fullText") or candidate.text


_ATOM = "{http://www.w3.org/2005/Atom}"


class Arxiv(Provider):
    """Prépublications scientifiques (surtout en anglais). arXiv demande au
    moins 3 secondes entre deux requêtes."""

    name, label = "arxiv", "arXiv"
    languages = ("en",)

    def search(self, http: Http, phrase: str, language: str) -> list[Candidate]:
        xml = http.get_text(
            "https://export.arxiv.org/api/query",
            params={"search_query": f'all:"{_clean_phrase(phrase)}"', "max_results": 3},
        )
        try:
            root = ET.fromstring(xml)
        except ET.ParseError as exc:
            raise SourceError("arXiv : réponse illisible") from exc
        results = []
        for entry in root.iter(f"{_ATOM}entry"):
            url = (entry.findtext(f"{_ATOM}id") or "").strip()
            if not url:
                continue
            pdf = next(
                (l.get("href") for l in entry.iter(f"{_ATOM}link") if l.get("title") == "pdf"),
                url.replace("/abs/", "/pdf/"),
            )
            title = " ".join((entry.findtext(f"{_ATOM}title") or "Sans titre").split())
            results.append(
                Candidate(
                    provider=self.name,
                    url=url,
                    title=f"{title} — arXiv",
                    text=" ".join((entry.findtext(f"{_ATOM}summary") or "").split()),
                    fetch_url=pdf,
                    language="en",
                )
            )
        return results


ALL_PROVIDERS: dict[str, type[Provider]] = {
    p.name: p for p in (Wikipedia, Hal, OpenAlex, Core, Arxiv)
}

# Délais minimaux entre deux requêtes vers un même site (secondes).
HOST_INTERVALS = {
    "fr.wikipedia.org": 1.0,
    "en.wikipedia.org": 1.0,
    "api.archives-ouvertes.fr": 0.5,
    "api.openalex.org": 0.2,
    "api.core.ac.uk": 1.0,
    "export.arxiv.org": 3.0,
    "arxiv.org": 3.0,
}
