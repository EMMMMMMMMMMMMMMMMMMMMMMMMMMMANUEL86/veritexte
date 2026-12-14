import pytest

from conftest import make_text, write_docx, write_odt, write_pdf
from veritexte.extraction import ExtractionError, clean_text, detect_format, extract
from veritexte.normalize import detect_language, tokenize


def test_clean_text_joins_hyphenated_words_and_ligatures():
    assert clean_text("infor-\nmation et ﬁnance") == "information et finance"


def test_pdf_pages(tmp_path):
    pages = [make_text(i, 150) for i in range(3)]
    doc = extract(write_pdf(tmp_path / "a.pdf", pages), ocr=False)
    assert doc.format == "pdf" and doc.page_count == 3
    assert tokenize(doc.text).words[:5] == tokenize(pages[0]).words[:5]
    second = doc.page_spans[1]
    assert doc.page_of(second[0]) == 2


def test_docx_and_odt(tmp_path):
    paras = ["Première partie du mémoire.", "Les poutres en béton armé supportent la dalle."]
    for path in (write_docx(tmp_path / "a.docx", paras), write_odt(tmp_path / "a.odt", paras)):
        doc = extract(path)
        assert "Les poutres en béton armé" in doc.text, path


def test_txt_encodings(tmp_path):
    path = tmp_path / "a.txt"
    path.write_bytes("Évaluation des coûts".encode("cp1252"))
    assert extract(path).text == "Évaluation des coûts"


def test_format_by_content_not_extension(tmp_path):
    pdf = write_pdf(tmp_path / "x.pdf", ["bonjour"])
    renamed = tmp_path / "x.docx"
    pdf.rename(renamed)
    assert detect_format(renamed) == "pdf"


def test_broken_files(tmp_path):
    bad = tmp_path / "bad.docx"
    bad.write_bytes(b"PK\x03\x04 pas une vraie archive")
    with pytest.raises(ExtractionError):
        extract(bad)
    binary = tmp_path / "bin.dat"
    binary.write_bytes(b"\x00\x01\x02" * 100)
    with pytest.raises(ExtractionError):
        extract(binary)


def test_language():
    assert detect_language(tokenize("Le pont est construit avec des poutres en acier et une dalle.").words) == "fr"
    assert detect_language(tokenize("The bridge is built with steel beams and a concrete slab for the road.").words) == "en"
