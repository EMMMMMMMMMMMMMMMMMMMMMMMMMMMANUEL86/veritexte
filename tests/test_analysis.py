from conftest import make_text, write_pdf
from veritexte.analysis import analyze_file, analyze_text
from veritexte.citations import find_bibliography, find_quotes


def test_copied_passage_is_found_and_located(corpus):
    source = make_text(1, 2000)
    corpus.add("Cours de structures", source, url="https://exemple.org/cours")
    copied = " ".join(source.split()[100:160])  # 60 mots recopiés
    student = make_text(2, 400) + "\n\n" + copied + "\n\n" + make_text(3, 400)
    report = analyze_text(student, corpus)
    assert len(report.sources) == 1
    src = report.sources[0]
    assert src.title == "Cours de structures"
    assert src.matched_words >= 58
    passage = max(src.passages, key=lambda p: p.words)
    assert copied[:40] in student[passage.start : passage.end + 1] or student[passage.start : passage.end] in copied
    assert 6 < report.score < 9  # ~60 mots sur ~860


def test_original_text_scores_zero(corpus):
    corpus.add("Autre document", make_text(10, 3000))
    report = analyze_text(make_text(11, 1000), corpus)
    assert report.score == 0 and report.sources == []


def test_paraphrase_breaks_short_matches_only(corpus):
    """Changer un mot sur six empêche le copier-coller d'être vu par les
    empreintes : c'est le rôle de l'analyse sémantique (étape 3)."""
    source = make_text(1, 600).split()
    corpus.add("Source", " ".join(source))
    altered = [("modifie" if i % 6 == 0 else w) for i, w in enumerate(source)]
    report = analyze_text(" ".join(altered), corpus)
    assert report.score < 5


def test_quotes_and_bibliography_are_excluded(corpus):
    source = make_text(1, 1000)
    corpus.add("Source", source)
    copied = " ".join(source.split()[200:260])
    student = (
        make_text(5, 500)
        + f"\n\nComme l'écrit l'auteur : « {copied} »\n\n"
        + make_text(6, 500)
        + "\n\nBibliographie\n\nDupont, J. (2020). Cours de structures. Éditions du Pont."
    )
    report = analyze_text(student, corpus)
    assert report.score == 0
    assert report.score_with_citations > 4
    assert all(p.cited for p in report.sources[0].passages)
    kinds = {e["kind"] for e in report.excluded}
    assert kinds == {"citation", "bibliographie"}


def test_find_quotes_ignores_short_scare_quotes():
    assert find_quotes("L'« effet » est connu.") == []
    assert len(find_quotes('He said "this is a real quote" today.')) == 1


def test_bibliography_takes_last_heading():
    text = "Table des matières\nBibliographie\n" + "x " * 4000 + "\nBibliographie\nDupont 2020\nAnnexes\nA1"
    span = find_bibliography(text)
    assert text[span.start : span.end].startswith("Bibliographie\nDupont") and "Annexes" not in text[span.start : span.end]


def test_duplicate_documents_are_not_stored_twice(corpus):
    a = corpus.add("A", "Un texte de référence assez long pour être indexé correctement ici.")
    b = corpus.add("B", "un texte de reference, assez long pour etre indexe correctement ici !")
    assert a == b and len(corpus) == 1


def test_analyze_pdf_file_with_pages(tmp_path, corpus):
    source = make_text(1, 1500)
    corpus.add("Source", source)
    pages = [make_text(20 + i, 300) for i in range(4)]
    pages[2] += " " + " ".join(source.split()[500:560])
    report, doc = analyze_file(write_pdf(tmp_path / "m.pdf", pages), corpus, ocr=False)
    assert report.pages == 4
    assert report.sources and all(p.page == 3 for p in report.sources[0].passages)
