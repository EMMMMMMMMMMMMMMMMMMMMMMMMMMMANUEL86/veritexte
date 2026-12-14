import random
import zipfile
from pathlib import Path

import pytest

from veritexte.corpus import Corpus

VOCAB = (
    "béton armé structure poutre charge calcul fondation sol résistance acier dalle mur "
    "projet étude chantier coût délai matériau ouvrage pont route eau drainage analyse "
    "méthode résultat modèle essai norme sécurité qualité entreprise client plan réseau "
    "the bridge load design method steel concrete beam column water network quality"
).split()


def make_text(seed: int, words: int) -> str:
    """Texte pseudo-aléatoire déterministe, découpé en phrases et paragraphes."""
    rng = random.Random(seed)
    out, sentence = [], []
    for i in range(words):
        sentence.append(rng.choice(VOCAB))
        if len(sentence) >= rng.randint(8, 18):
            out.append(" ".join(sentence).capitalize() + ".")
            sentence = []
            if rng.random() < 0.2:
                out.append("\n\n")
    if sentence:
        out.append(" ".join(sentence).capitalize() + ".")
    return " ".join(out).replace(" \n\n ", "\n\n")


def write_pdf(path: Path, pages: list[str]) -> Path:
    import pymupdf

    doc = pymupdf.open()
    for text in pages:
        page = doc.new_page()
        page.insert_textbox(pymupdf.Rect(40, 40, 555, 800), text, fontsize=9)
    doc.save(path)
    doc.close()
    return path


def write_docx(path: Path, paragraphs: list[str]) -> Path:
    import docx

    d = docx.Document()
    for p in paragraphs:
        d.add_paragraph(p)
    d.save(path)
    return path


def write_odt(path: Path, paragraphs: list[str]) -> Path:
    from xml.sax.saxutils import escape

    body = "".join(f"<text:p>{escape(p)}</text:p>" for p in paragraphs)
    content = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<office:document-content xmlns:office="urn:oasis:names:tc:opendocument:xmlns:office:1.0" '
        'xmlns:text="urn:oasis:names:tc:opendocument:xmlns:text:1.0">'
        f"<office:body><office:text>{body}</office:text></office:body></office:document-content>"
    )
    with zipfile.ZipFile(path, "w") as zf:
        zf.writestr("mimetype", "application/vnd.oasis.opendocument.text", compress_type=zipfile.ZIP_STORED)
        zf.writestr("content.xml", content)
    return path


@pytest.fixture
def corpus():
    c = Corpus(":memory:")
    yield c
    c.close()
