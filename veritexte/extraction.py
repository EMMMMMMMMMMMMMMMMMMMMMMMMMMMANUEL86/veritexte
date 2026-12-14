"""Extraction du texte des fichiers (PDF, DOCX, ODT, TXT), page par page.

Les fichiers lourds ne sont jamais chargés d'un bloc : les PDF sont lus page par
page, les ODT en flux XML. Seul le texte extrait est gardé en mémoire (un PDF de
70 Mo contient surtout des images ; son texte pèse quelques Mo au plus).
"""

from __future__ import annotations

import re
import unicodedata
import zipfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Iterator
from xml.etree import ElementTree as ET

SUPPORTED_EXTENSIONS = {".pdf", ".docx", ".odt", ".txt", ".md"}

# Nombre de paragraphes regroupés dans une « page » pour les formats sans pages.
PARAGRAPHS_PER_PAGE = 40

ProgressCallback = Callable[[int, int], None]


class ExtractionError(Exception):
    """Le fichier ne peut pas être lu (format inconnu, fichier abîmé, protégé…)."""


@dataclass
class Page:
    number: int
    text: str
    ocr: bool = False


@dataclass
class ExtractedDocument:
    text: str
    page_spans: list[tuple[int, int]]  # (début, fin) de chaque page dans `text`
    format: str
    ocr_pages: list[int] = field(default_factory=list)
    empty_pages: list[int] = field(default_factory=list)

    @property
    def page_count(self) -> int:
        return len(self.page_spans)

    def page_of(self, offset: int) -> int:
        """Numéro de page (à partir de 1) qui contient le caractère `offset`."""
        lo, hi = 0, len(self.page_spans) - 1
        while lo < hi:
            mid = (lo + hi + 1) // 2
            if self.page_spans[mid][0] <= offset:
                lo = mid
            else:
                hi = mid - 1
        return lo + 1


# --------------------------------------------------------------------------- #
# Nettoyage
# --------------------------------------------------------------------------- #

_HYPHEN_BREAK = re.compile(r"(\w)-\n\s*(\w)")
_SPACES = re.compile(r"[ \t  ]+")
_MANY_NEWLINES = re.compile(r"\n{3,}")


def clean_text(text: str) -> str:
    """Normalise l'Unicode (ligatures ﬁ → fi), recolle les mots coupés en fin de
    ligne et réduit les espaces, sans toucher au sens du texte."""
    text = unicodedata.normalize("NFKC", text)
    text = text.replace("\r\n", "\n").replace("\r", "\n").replace("­", "")
    text = _HYPHEN_BREAK.sub(r"\1\2", text)
    text = _SPACES.sub(" ", text)
    text = _MANY_NEWLINES.sub("\n\n", text)
    return text.strip()


# --------------------------------------------------------------------------- #
# Détection du format
# --------------------------------------------------------------------------- #


def detect_format(path: Path) -> str:
    """Détermine le format d'après le contenu (et non seulement l'extension)."""
    with open(path, "rb") as fh:
        head = fh.read(8)
    if head.startswith(b"%PDF"):
        return "pdf"
    if head.startswith(b"PK"):
        try:
            with zipfile.ZipFile(path) as zf:
                names = set(zf.namelist())
                if "word/document.xml" in names:
                    return "docx"
                if "content.xml" in names:
                    mimetype = zf.read("mimetype").decode("ascii", "ignore") if "mimetype" in names else ""
                    if "opendocument.text" in mimetype or not mimetype:
                        return "odt"
        except zipfile.BadZipFile as exc:
            raise ExtractionError("Archive abîmée : le fichier ne peut pas être ouvert.") from exc
        raise ExtractionError("Format non pris en charge (archive ni DOCX ni ODT).")
    ext = path.suffix.lower()
    if ext in {".txt", ".md"} or _looks_like_text(path):
        return "txt"
    raise ExtractionError(
        "Format non pris en charge. Formats acceptés : PDF, DOCX, ODT, TXT."
    )


def _looks_like_text(path: Path) -> bool:
    with open(path, "rb") as fh:
        sample = fh.read(4096)
    return b"\x00" not in sample


# --------------------------------------------------------------------------- #
# Lecteurs par format
# --------------------------------------------------------------------------- #


def _iter_pdf(path: Path, ocr: bool, ocr_language: str) -> Iterator[Page]:
    import pymupdf

    try:
        doc = pymupdf.open(path)
    except Exception as exc:  # fichier abîmé
        raise ExtractionError(f"PDF illisible : {exc}") from exc
    if doc.needs_pass:
        doc.close()
        raise ExtractionError("Ce PDF est protégé par un mot de passe.")
    try:
        for index in range(doc.page_count):
            page = doc.load_page(index)
            text = page.get_text("text")
            used_ocr = False
            if ocr and len(text.strip()) < 10:
                # Page sans couche texte : probablement scannée.
                try:
                    textpage = page.get_textpage_ocr(language=ocr_language, full=True)
                    text = page.get_text("text", textpage=textpage)
                    used_ocr = True
                except Exception:
                    pass  # Tesseract absent ou en échec : la page reste vide.
            yield Page(index + 1, text, ocr=used_ocr)
            del page
    finally:
        doc.close()


def _iter_docx(path: Path) -> Iterator[Page]:
    import docx
    from docx.table import Table
    from docx.text.paragraph import Paragraph

    try:
        document = docx.Document(str(path))
    except Exception as exc:
        raise ExtractionError(f"DOCX illisible : {exc}") from exc

    def blocks() -> Iterator[str]:
        # Paragraphes et tableaux dans l'ordre du document.
        for child in document.element.body.iterchildren():
            tag = child.tag.rsplit("}", 1)[-1]
            if tag == "p":
                yield Paragraph(child, document).text
            elif tag == "tbl":
                for row in Table(child, document).rows:
                    cells: list[str] = []
                    for cell in row.cells:
                        if cell.text not in cells:  # cellules fusionnées répétées
                            cells.append(cell.text)
                    yield " | ".join(cells)

    yield from _group_paragraphs(blocks())


_ODT_TEXT_NS = "urn:oasis:names:tc:opendocument:xmlns:text:1.0"


def _iter_odt(path: Path) -> Iterator[Page]:
    p_tag, h_tag = f"{{{_ODT_TEXT_NS}}}p", f"{{{_ODT_TEXT_NS}}}h"

    def odt_text(elem: ET.Element) -> str:
        parts: list[str] = [elem.text or ""]
        for child in elem:
            local = child.tag.rsplit("}", 1)[-1]
            if local == "s":
                parts.append(" " * int(child.get(f"{{{_ODT_TEXT_NS}}}c", "1")))
            elif local == "tab":
                parts.append("\t")
            elif local == "line-break":
                parts.append("\n")
            elif local in {"note", "p", "h"}:
                pass  # notes et paragraphes imbriqués : lus séparément
            else:
                parts.append(odt_text(child))
            parts.append(child.tail or "")
        return "".join(parts)

    def paragraphs() -> Iterator[str]:
        try:
            with zipfile.ZipFile(path) as zf, zf.open("content.xml") as fh:
                for _event, elem in ET.iterparse(fh, events=("end",)):
                    if elem.tag in (p_tag, h_tag):
                        yield odt_text(elem)
                        # Libère la mémoire en vidant le contenu déjà lu.
                        elem.text = None
                        for child in list(elem):
                            elem.remove(child)
        except (KeyError, zipfile.BadZipFile, ET.ParseError) as exc:
            raise ExtractionError(f"ODT illisible : {exc}") from exc

    yield from _group_paragraphs(paragraphs())


def _iter_txt(path: Path) -> Iterator[Page]:
    raw = path.read_bytes()
    for encoding in ("utf-8-sig", "utf-16") if raw[:2] in (b"\xff\xfe", b"\xfe\xff") else ("utf-8-sig", "cp1252", "latin-1"):
        try:
            text = raw.decode(encoding)
            break
        except UnicodeDecodeError:
            continue
    else:  # pragma: no cover - latin-1 décode tout
        raise ExtractionError("Encodage du fichier texte inconnu.")
    yield from _group_paragraphs(re.split(r"\n\s*\n", text))


def _group_paragraphs(paragraphs) -> Iterator[Page]:
    """Regroupe des paragraphes en « pages » virtuelles (pour la progression)."""
    buffer: list[str] = []
    number = 0
    for para in paragraphs:
        buffer.append(para)
        if len(buffer) >= PARAGRAPHS_PER_PAGE:
            number += 1
            yield Page(number, "\n\n".join(buffer))
            buffer = []
    if buffer or number == 0:
        yield Page(number + 1, "\n\n".join(buffer))


# --------------------------------------------------------------------------- #
# Point d'entrée
# --------------------------------------------------------------------------- #


def iter_pages(path: str | Path, *, ocr: bool = True, ocr_language: str = "fra+eng") -> Iterator[Page]:
    path = Path(path)
    fmt = detect_format(path)
    if fmt == "pdf":
        return _iter_pdf(path, ocr, ocr_language)
    if fmt == "docx":
        return _iter_docx(path)
    if fmt == "odt":
        return _iter_odt(path)
    return _iter_txt(path)


def page_count_hint(path: Path) -> int | None:
    """Nombre de pages connu à l'avance (PDF seulement), pour la progression."""
    try:
        if detect_format(path) == "pdf":
            import pymupdf

            with pymupdf.open(path) as doc:
                return doc.page_count
    except Exception:
        return None
    return None


def extract(
    path: str | Path,
    *,
    ocr: bool = True,
    ocr_language: str = "fra+eng",
    progress: ProgressCallback | None = None,
) -> ExtractedDocument:
    path = Path(path)
    fmt = detect_format(path)
    total = page_count_hint(path) or 0
    chunks: list[str] = []
    spans: list[tuple[int, int]] = []
    ocr_pages: list[int] = []
    empty_pages: list[int] = []
    offset = 0
    for page in iter_pages(path, ocr=ocr, ocr_language=ocr_language):
        text = clean_text(page.text)
        if page.ocr:
            ocr_pages.append(page.number)
        if not text:
            empty_pages.append(page.number)
        if chunks:
            chunks.append("\n\n")
            offset += 2
        chunks.append(text)
        spans.append((offset, offset + len(text)))
        offset += len(text)
        if progress:
            progress(page.number, total)
    return ExtractedDocument(
        text="".join(chunks),
        page_spans=spans,
        format=fmt,
        ocr_pages=ocr_pages,
        empty_pages=empty_pages,
    )
