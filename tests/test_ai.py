import os
from pathlib import Path

import pytest

from veritexte import ai as ai_mod
from veritexte.ai import analyze_ai, model_score
from veritexte.ai_signs import find_signs
from veritexte.analysis import analyze_text
from veritexte.lm import ChunkScore
from veritexte.matching import Coverage

from test_semantic import french_prose

HUMAN = (
    "Les poteaux ont été coulés le 12 mars, puis décoffrés après sept jours. Sur les six éprouvettes, "
    "deux ont cassé avant 25 MPa : on soupçonne un mauvais vibrage, car le béton venait d'une toupie "
    "arrivée en retard. Le chef de chantier a refusé de recommencer, faute de temps."
)
AI_FR = (
    "Le béton armé joue un rôle crucial dans la construction moderne. Il est important de noter que ce "
    "matériau offre non seulement une grande résistance, mais aussi une durabilité remarquable, "
    "garantissant ainsi la sécurité des ouvrages. "
)


class FakeLM:
    """Renvoie des mesures « IA » pour les passages contenant « crucial », « humaines » sinon."""

    def __init__(self, fail=False):
        self.calls, self.fail = 0, fail

    def score_text(self, text):
        self.calls += 1
        if self.fail:
            raise RuntimeError("modèle absent")
        if "crucial" in text:
            return ChunkScore(256, 2.8, 2.6)
        return ChunkScore(256, 4.4, 3.5)


def test_chatbot_and_trace_signs():
    signs = find_signs("Voici le plan que vous avez demandé : ... J'espère que cela vous aide !", "fr")
    assert {s.category for s in signs} == {"chatbot"}
    signs = find_signs("See https://example.org/page?utm_source=chatgpt.com for details.", "en")
    assert signs[0].category == "trace"
    signs = find_signs("As an AI language model, I cannot browse. I hope this helps!", "en")
    assert len([s for s in signs if s.category == "chatbot"]) == 2
    assert find_signs("Contactez [Nom de l'entreprise] avant le 3 mai.", "fr")[0].category == "trace"


def test_common_ai_phrasing_and_language_filter():
    cats = [s.category for s in find_signs(AI_FR, "fr")]
    assert {"importance", "formule", "opposition", "participe"} <= set(cats)
    assert find_signs(AI_FR, "en") == []  # règles françaises seulement pour un texte français
    assert find_signs(HUMAN, "fr") == []


def test_model_score_bounds():
    assert model_score(ChunkScore(256, 4.5, 3.6)) == 0
    assert model_score(ChunkScore(256, 2.5, 2.5)) == 1


def test_human_text_is_low_and_ai_text_is_flagged():
    human = french_prose(1, 120)
    lm = FakeLM()
    r = analyze_ai(human, language="fr", skip=Coverage(), page_of=lambda o: 1, lm=lm)
    assert r.level == "faible" and r.model_used and r.share_high == 0
    text = human + "\n\n" + AI_FR * 6 + "\n\n" + french_prose(2, 60)
    r = analyze_ai(text, language="fr", skip=Coverage(), page_of=lambda o: 1, lm=FakeLM())
    flagged = [s for s in r.segments if s.level == "élevé"]
    assert flagged and all("crucial" in text[s.start : s.end] for s in flagged)
    assert any("prévisible" in reason for s in flagged for reason in s.reasons)
    assert r.sign_counts["importance"] >= 6


def test_excluded_text_is_not_examined():
    text = french_prose(3, 40) + "\n\n" + AI_FR * 6 + "\n\n" + french_prose(4, 40)
    a = text.index(AI_FR)
    skip = Coverage()
    skip.add(a, a + len(AI_FR) * 6)
    r = analyze_ai(text, language="fr", skip=skip, page_of=lambda o: 1, lm=FakeLM())
    assert r.level == "faible" and not r.sign_counts


def test_strong_sign_makes_document_high_even_without_model():
    text = french_prose(5, 80) + " En tant qu'IA, je ne peux pas consulter ce document. " + french_prose(6, 40)
    r = analyze_ai(text, language="fr", skip=Coverage(), page_of=lambda o: 1, lm=None)
    assert r.level == "élevé" and r.strong_signs == 1 and not r.model_used
    assert any("style" in w for w in r.warnings)


def test_model_failure_falls_back_to_style(monkeypatch):
    lm = FakeLM(fail=True)
    r = analyze_ai(french_prose(7, 200), language="fr", skip=Coverage(), page_of=lambda o: 1, lm=lm)
    assert lm.calls == 1 and not r.model_used
    assert any("modèle absent" in w for w in r.warnings)


def test_long_documents_are_sampled(monkeypatch):
    monkeypatch.setattr(ai_mod, "MAX_LM_SEGMENTS", 5)
    lm = FakeLM()
    r = analyze_ai(french_prose(8, 1500), language="fr", skip=Coverage(), page_of=lambda o: 1, lm=lm)
    assert lm.calls == 5 and r.model_segments == 5 and r.sampled


def test_analysis_report_skips_copied_passages(corpus):
    source = AI_FR * 8
    corpus.add("Source", source)
    text = french_prose(9, 80) + "\n\n" + source + "\n\n" + french_prose(10, 60)
    report = analyze_text(text, corpus, ai=True, lm=FakeLM())
    assert report.score > 10
    assert report.ai["level"] == "faible" and report.ai["share_high"] == 0
    assert analyze_text(text, corpus).ai is None


MODELS = os.environ.get("VERITEXTE_MODELES")


@pytest.mark.skipif(
    not MODELS or not (Path(MODELS) / "lm").exists(), reason="modèle de langue local absent (VERITEXTE_MODELES)"
)
def test_real_model_separates_examples(tmp_path):
    lm = ai_mod.default_lm(tmp_path, download=False)
    assert lm is not None
    human = (
        "Les essais ont été menés sur douze poutres de 3 m, dont quatre renforcées par des lamelles de carbone "
        "collées après fissuration. Deux poutres témoins se sont rompues plus tôt que prévu, à cause d'un défaut "
        "d'ancrage des cadres que nous avons découvert en sciant les éprouvettes. Nous avons donc écarté ces deux "
        "résultats, ce qui réduit l'échantillon mais évite de surestimer le gain apporté par le renfort. "
        "Le banc de flexion quatre points, prêté par le laboratoire de Cergy, ne permettait pas de dépasser 250 kN, "
        "si bien que la dernière série a été chargée jusqu'à la limite de la presse sans atteindre la rupture."
    )
    ai_text = (
        "La gestion des déchets de chantier représente aujourd'hui un enjeu majeur pour le secteur de la "
        "construction. Dans ce contexte, la mise en place d'une démarche de tri à la source apparaît comme une "
        "solution pertinente, permettant à la fois de réduire les coûts d'élimination et de limiter l'impact "
        "environnemental des travaux. Le tri sélectif sur chantier repose sur plusieurs principes clés. Tout "
        "d'abord, il s'agit d'identifier dès la phase de préparation les différents flux de déchets susceptibles "
        "d'être générés. Ensuite, il convient d'aménager des zones de stockage clairement identifiées."
    )
    h, a = lm.score_text(human), lm.score_text(ai_text)
    assert model_score(a) > model_score(h)
