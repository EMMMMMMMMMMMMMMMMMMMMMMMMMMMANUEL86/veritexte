"""Interface commune des sources en ligne."""

from __future__ import annotations

import re
import tempfile
from dataclasses import dataclass
from html.parser import HTMLParser
from pathlib import Path

from .http import Http, SourceError


@dataclass
class Candidate:
    """Document trouvé par une source, pas encore téléchargé."""

    provider: str
    url: str  # adresse affichée à l'étudiant, sert aussi d'identifiant
    title: str
    text: str = ""  # texte déjà disponible (résumé…), utilisé si le téléchargement échoue
    fetch_url: str | None = None  # PDF ou page HTML du texte intégral
    language: str | None = None


class Provider:
    name = "source"
    label = "Source"
    languages: tuple[str, ...] = ("fr", "en")  # langues de documents couvertes

    def search(self, http: Http, phrase: str, language: str) -> list[Candidate]:
        raise NotImplementedError

    def fetch(self, http: Http, candidate: Candidate) -> str:
        """Texte intégral du candidat (ou, à défaut, le texte déjà connu)."""
        if candidate.fetch_url:
            try:
                return download_text(http, candidate.fetch_url)
            except SourceError:
                if not candidate.text:
                    raise
        return candidate.text


# --------------------------------------------------------------------------- #
# Conversion des documents téléchargés en texte
# --------------------------------------------------------------------------- #


class _HtmlText(HTMLParser):
    SKIP = {"script", "style", "noscript", "sup", "math", "table", "figure", "nav", "footer", "head"}
    BLOCK = {"p", "div", "li", "h1", "h2", "h3", "h4", "h5", "h6", "section", "br", "tr", "dd", "dt", "blockquote"}

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.parts: list[str] = []
        self.skip_depth = 0

    def handle_starttag(self, tag, attrs):
        if tag in self.SKIP:
            self.skip_depth += 1
        elif tag in self.BLOCK:
            self.parts.append("\n\n")

    def handle_endtag(self, tag):
        if tag in self.SKIP and self.skip_depth:
            self.skip_depth -= 1
        elif tag in self.BLOCK:
            self.parts.append("\n\n")

    def handle_data(self, data):
        if not self.skip_depth:
            self.parts.append(data)


def html_to_text(html: str) -> str:
    parser = _HtmlText()
    parser.feed(html)
    text = "".join(parser.parts)
    text = re.sub(r"[ \t]+", " ", text)
    return re.sub(r"\s*\n\s*\n\s*", "\n\n", text).strip()


def bytes_to_text(data: bytes, content_type: str) -> str:
    from ..extraction import ExtractionError, extract

    if data.startswith(b"%PDF") or "pdf" in content_type:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "source.pdf"
            path.write_bytes(data)
            try:
                return extract(path, ocr=False).text
            except ExtractionError as exc:
                raise SourceError(str(exc)) from exc
    text = data.decode("utf-8", errors="replace")
    if "html" in content_type or text.lstrip()[:15].lower().startswith(("<!doctype", "<html")):
        return html_to_text(text)
    return text


def download_text(http: Http, url: str) -> str:
    data, content_type = http.download(url)
    return bytes_to_text(data, content_type)
