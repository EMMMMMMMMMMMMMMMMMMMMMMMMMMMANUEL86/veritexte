import time

from fastapi.testclient import TestClient

from conftest import make_text, write_docx
from veritexte.api import create_app


def wait(client, job_id, timeout=30):
    deadline = time.time() + timeout
    while time.time() < deadline:
        data = client.get(f"/api/analyses/{job_id}").json()
        if data["status"] in ("termine", "erreur"):
            return data
        time.sleep(0.05)
    raise AssertionError("analyse trop longue")


def test_full_flow(tmp_path):
    source = make_text(1, 1500)
    with TestClient(create_app(tmp_path / "data", providers=[], embedder=False, lm=False)) as client:
        src = tmp_path / "cours.txt"
        src.write_text(source, encoding="utf-8")
        r = client.post("/api/base", params={"filename": "cours.txt", "title": "Cours"}, content=src.read_bytes())
        assert r.status_code == 201, r.text
        assert client.get("/api/base").json()[0]["title"] == "Cours"

        student = write_docx(tmp_path / "m.docx", [make_text(2, 300), " ".join(source.split()[:80])])
        r = client.post("/api/analyses", params={"filename": "m.docx"}, content=student.read_bytes())
        assert r.status_code == 202, r.text
        data = wait(client, r.json()["id"])
        assert data["status"] == "termine", data
        report = data["report"]
        assert report["sources"][0]["title"] == "Cours" and report["score"] > 15
        text = client.get(f"/api/analyses/{data['id']}/texte").json()["text"]
        p = report["sources"][0]["passages"][0]
        assert text[p["start"] : p["end"]].split()[:3] == source.split()[:3]
        assert report["ai"]["level"] in ("faible", "modéré", "élevé") and not report["ai"]["model_used"]

        r = client.post("/api/analyses", params={"filename": "m.docx", "ia": "false"}, content=student.read_bytes())
        assert wait(client, r.json()["id"])["report"]["ai"] is None


def test_size_limit_and_bad_format(tmp_path):
    with TestClient(create_app(tmp_path / "data", max_mb=1, providers=[], embedder=False, lm=False)) as client:
        big = b"a " * (600 * 1024)  # 1,2 Mo
        r = client.post("/api/analyses", params={"filename": "gros.txt"}, content=big)
        assert r.status_code == 413
        assert list((tmp_path / "data" / "envois").iterdir()) == []
        assert client.post("/api/analyses", params={"filename": "x.exe"}, content=b"abc").status_code == 415
        assert client.post("/api/analyses", params={"filename": "vide.txt"}, content=b"").status_code == 400


def test_corrupted_file_reports_error(tmp_path):
    with TestClient(create_app(tmp_path / "data", providers=[], embedder=False, lm=False)) as client:
        r = client.post("/api/analyses", params={"filename": "x.pdf"}, content=b"%PDF-1.4 broken")
        data = wait(client, r.json()["id"])
        assert data["status"] == "erreur" and data["error"]


def test_web_interface_and_pdf_report(tmp_path):
    import pymupdf

    source = make_text(3, 1200)
    with TestClient(create_app(tmp_path / "data", providers=[], embedder=False, lm=False)) as client:
        page = client.get("/")
        assert page.status_code == 200 and "VériTexte" in page.text and "app.js" in page.text
        assert client.get("/app.js").status_code == 200 and client.get("/style.css").status_code == 200

        src = tmp_path / "cours.txt"
        src.write_text(source, encoding="utf-8")
        client.post("/api/base", params={"filename": "cours.txt", "title": "Cours de béton"}, content=src.read_bytes())
        student = write_docx(tmp_path / "mémoire.docx", [make_text(4, 400), " ".join(source.split()[:120])])
        job = client.post("/api/analyses", params={"filename": "mémoire.docx"}, content=student.read_bytes()).json()
        assert client.get(f"/api/analyses/{job['id']}/rapport.pdf").status_code in (200, 409)
        data = wait(client, job["id"])
        assert client.get(f"/api/analyses/{data['id']}/texte").json()["pages"]

        r = client.get(f"/api/analyses/{data['id']}/rapport.pdf")
        assert r.status_code == 200 and r.headers["content-type"] == "application/pdf"
        assert "attachment" in r.headers["content-disposition"]
        doc = pymupdf.open("pdf", r.content)
        text = " ".join(p.get_text() for p in doc)
        assert "Rapport VériTexte" in text and "Cours de béton" in text and "Copie exacte" in text
        assert "Indices d'écriture par IA" in text and f"page 1 / {doc.page_count}" in text
        assert client.get("/api/analyses/inconnue/rapport.pdf").status_code == 404


def test_pdf_report_limits_passages():
    from veritexte.report_pdf import MAX_PASSAGES, build_html

    text = "mot " * 50000
    passages = [
        {"start": i * 40, "end": i * 40 + 30, "page": 1, "words": 8, "cited": False, "source_excerpt": "x",
         "kind": "copie", "similarity": 1.0}
        for i in range(MAX_PASSAGES + 50)
    ]
    report = {
        "file_name": "a.txt", "pages": 1, "words": 50000, "language": "fr", "score": 12.5, "score_copy": 12.5,
        "score_rephrased": 0, "score_with_citations": 13, "warnings": ["<script>"], "online": None, "ai": None,
        "style_breaks": [], "sources": [{"title": "S <b>", "source": "local", "url": None, "score": 12.5,
                                          "copied_words": 10, "rephrased_words": 0, "passages": passages}],
    }
    html = build_html(report, text)
    assert html.count("Copie exacte") == MAX_PASSAGES and "50 autre(s) passage(s)" in html
    assert "<script>" not in html and "S &lt;b&gt;" in html and "12,5 %" in html
