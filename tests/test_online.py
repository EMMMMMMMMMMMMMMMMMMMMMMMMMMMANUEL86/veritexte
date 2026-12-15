"""Sources en ligne, avec des réponses simulées (aucun accès réseau)."""

import json
import time

import httpx
import pytest
from fastapi.testclient import TestClient

from conftest import make_text, write_pdf
from veritexte.analysis import analyze_text
from veritexte.matching import Coverage
from veritexte.normalize import tokenize
from veritexte.online import OnlineSearch
from veritexte.queries import PHRASE_WORDS, select_phrases
from veritexte.sources import Http, default_providers
from veritexte.sources.base import html_to_text
from veritexte.sources.providers import abstract_from_inverted_index

SOURCE = make_text(42, 1500)
WIKI_HTML = "<html><body><p>" + SOURCE.replace("\n\n", "</p><p>") + "</p><sup>[1]</sup><script>x()</script></body></html>"


def fake_web(calls, *, wiki_status=200, hal_pdf: bytes = b""):
    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        host, path = request.url.host, request.url.path
        if host.endswith(".wikipedia.org") and path.endswith("/search/page"):
            if wiki_status != 200:
                return httpx.Response(wiki_status, headers={"retry-after": "0"})
            q = request.url.params["q"].strip('"').lower()
            hit = q in " ".join(SOURCE.lower().split())
            pages = [{"key": "Béton_armé", "title": "Béton armé"}] if hit else []
            return httpx.Response(200, json={"pages": pages})
        if host.endswith(".wikipedia.org") and path.endswith("/html"):
            return httpx.Response(200, text=WIKI_HTML, headers={"content-type": "text/html"})
        if host == "api.archives-ouvertes.fr":
            docs = [{"docid": "1", "title_s": ["Mémoire HAL"], "uri_s": "https://hal.science/hal-1",
                     "fileMain_s": "https://hal.science/hal-1/document", "language_s": ["fr"]}]
            return httpx.Response(200, json={"response": {"docs": docs}})
        if host == "hal.science":
            return httpx.Response(200, content=hal_pdf, headers={"content-type": "application/pdf"})
        return httpx.Response(404)

    return Http(transport=httpx.MockTransport(handler), default_interval=0, sleep=lambda s: None)


def test_phrases_are_spread_and_skip_quotes():
    text = make_text(1, 4000)
    tokens = tokenize(text)
    excluded = Coverage()
    excluded.add(0, 2000)  # première moitié « citée »
    phrases = select_phrases(text, tokens, excluded, 10)
    assert phrases and all(p.first_word >= 2000 for p in phrases)
    assert all(len(p.text.split()) == PHRASE_WORDS for p in phrases)
    flat = " ".join(text.replace(".", " ").split())
    assert all(p.text in flat for p in phrases)  # mots d'origine, accents compris
    assert len({p.first_word for p in phrases}) == len(phrases)


def test_wikipedia_copy_is_found_and_cached(tmp_path, corpus):
    calls = []
    http = fake_web(calls)
    student = make_text(7, 600) + "\n\n" + " ".join(SOURCE.split()[300:700]) + "\n\n" + make_text(8, 600)
    search = OnlineSearch(default_providers(["wikipedia"]), http, max_queries=12)
    report = analyze_text(student, corpus, online=search)
    assert report.online["downloaded"] == 1
    assert report.sources and report.sources[0].source == "wikipedia"
    assert report.sources[0].url.endswith(".wikipedia.org/wiki/B%C3%A9ton_arm%C3%A9")
    assert 20 < report.score < 30  # ~400 mots copiés sur ~1600
    # Seuls de courts extraits ont été envoyés.
    sent = [r.url.params["q"] for r in calls if r.url.path.endswith("/search/page")]
    assert sent and all(len(q.split()) == PHRASE_WORDS for q in sent)
    # Deuxième analyse : la page est déjà en base, pas de nouveau téléchargement.
    calls.clear()
    again = analyze_text(student, corpus, online=search)
    assert again.online["downloaded"] == 0 and again.online["already_known"] == 1
    assert not any(r.url.path.endswith("/html") for r in calls)


def test_rate_limited_source_is_stopped_with_warning(corpus):
    calls = []
    http = fake_web(calls, wiki_status=429)
    search = OnlineSearch(default_providers(["wikipedia"]), http, max_queries=10)
    report = analyze_text(make_text(3, 3000), corpus, online=search)
    assert report.online["stopped"] == ["wikipedia"]
    assert any("Wikipédia" in w for w in report.warnings)
    assert len(calls) <= 3  # 1 essai + 2 nouvelles tentatives, puis arrêt


def test_hal_pdf_is_downloaded_and_compared(tmp_path, corpus):
    pdf = write_pdf(tmp_path / "hal.pdf", [SOURCE[:3000], SOURCE[3000:6000]]).read_bytes()
    http = fake_web([], hal_pdf=pdf)
    student = make_text(9, 300) + "\n\n" + " ".join(SOURCE[:3000].split()[50:150])
    report = analyze_text(student, corpus, online=OnlineSearch(default_providers(["hal"]), http, max_queries=4))
    assert report.sources[0].title == "Mémoire HAL — HAL"
    assert report.sources[0].matched_words >= 95


def test_html_to_text_and_openalex_abstract():
    assert html_to_text("<p>Un <b>pont</b></p><script>x</script><p>solide<sup>[2]</sup></p>") == "Un pont\n\nsolide"
    assert abstract_from_inverted_index({"béton": [1], "Le": [0], "armé": [2]}) == "Le béton armé"


def test_api_offline_switch(tmp_path):
    calls = []
    from veritexte.api import create_app

    app = create_app(tmp_path / "d", providers=default_providers(["wikipedia"]), http=fake_web(calls), embedder=False, lm=False)
    with TestClient(app) as client:
        r = client.post("/api/analyses", params={"filename": "a.txt", "en_ligne": "false"},
                        content=make_text(1, 2000).encode())
        job = r.json()["id"]
        for _ in range(200):
            data = client.get(f"/api/analyses/{job}").json()
            if data["status"] != "en_cours" and data["status"] != "en_attente":
                break
            time.sleep(0.02)
        assert data["status"] == "termine" and data["report"]["online"] is None
        assert calls == []


def test_time_budget_stops_search(corpus):
    calls = []
    search = OnlineSearch(default_providers(["wikipedia"]), fake_web(calls), max_queries=10, time_budget_s=0)
    report = analyze_text(make_text(3, 3000), corpus, online=search)
    assert report.online["timed_out"] and calls == []
    assert any("écourtée" in w for w in report.warnings)
