"""Reformulations, traductions et ruptures de style.

Les tests de logique utilisent un faux modèle (sac de mots) : rapide et sans
téléchargement. Le test avec le vrai modèle ne s'exécute que s'il est déjà en
cache (variable VERITEXTE_MODELES)."""

import hashlib
import os

import numpy as np
import pytest

from conftest import make_text
from veritexte.analysis import analyze_text
from veritexte.semantic import SemanticSearch, source_vectors, useful_sentences
from veritexte.sentences import split_sentences
from veritexte.style import find_style_breaks
from veritexte.normalize import tokenize
from veritexte.matching import Coverage


class BagOfWords:
    """Faux modèle : deux phrases ont le même vecteur si elles ont les mêmes mots,
    dans n'importe quel ordre. Un petit dictionnaire « traduit » l'anglais."""

    name = "faux-modele"
    TRANSLATE = {"the": "le", "bridge": "pont", "load": "charge", "steel": "acier", "concrete": "beton",
                 "beam": "poutre", "water": "eau", "network": "reseau", "quality": "qualite",
                 "design": "calcul", "method": "methode", "column": "poteau", "uses": "utilise",
                 "and": "et", "for": "pour", "number": "numero"}

    def __init__(self):
        self.calls = 0

    def embed(self, texts):
        self.calls += len(texts)
        out = np.zeros((len(texts), 256), dtype=np.float32)
        for i, t in enumerate(texts):
            for w in tokenize(t).words:
                w = self.TRANSLATE.get(w, w)
                out[i, int(hashlib.md5(w.encode()).hexdigest(), 16) % 256] += 1
        return out / np.maximum(np.linalg.norm(out, axis=1, keepdims=True), 1e-9)


def shuffle_sentences(text, seed=0):
    """« Reformule » : mêmes mots, ordre différent dans chaque phrase."""
    import random

    rng = random.Random(seed)
    out = []
    for s in split_sentences(text, min_words=1):
        words = s.text.rstrip(".").split()
        rng.shuffle(words)
        out.append(" ".join(words).capitalize() + ".")
    return " ".join(out)


def test_sentence_split_keeps_abbreviations_and_positions():
    text = "M. Dupont a calculé la poutre. Voir p. 12 pour le détail des charges appliquées ! Ensuite, la dalle."
    sentences = split_sentences(text, min_words=1)
    assert [s.text for s in sentences] == [
        "M. Dupont a calculé la poutre.",
        "Voir p. 12 pour le détail des charges appliquées !",
        "Ensuite, la dalle.",
    ]
    assert all(text[s.start : s.end] == s.text for s in sentences)


def test_formulas_are_not_useful_sentences():
    text = "N = 0,85 x fc28 x B + 1,5 x 2 x 3 x 4 x 5. " + "Le poteau reprend les charges de la dalle et les transmet aux fondations."
    assert [s.text[:9] for s in useful_sentences(text)] == ["Le poteau"]


def test_rephrased_passage_is_found_and_vectors_are_cached(corpus):
    source = make_text(1, 1500)
    corpus.add("Source", source)
    rephrased = shuffle_sentences(" ".join(source.split()[300:600]))
    student = make_text(2, 500) + "\n\n" + rephrased + "\n\n" + make_text(3, 500)
    embedder = BagOfWords()
    report = analyze_text(student, corpus, semantic=SemanticSearch(embedder))
    assert report.score_copy < 3  # l'ordre des mots a changé : plus de copie exacte
    assert 15 < report.score_rephrased < 30
    src = report.sources[0]
    assert src.rephrased_words > 200
    assert {p.kind for p in src.passages if p.kind != "copie"} == {"reformulation"}
    # Deuxième analyse : les phrases de la source ne sont pas recalculées.
    before = embedder.calls
    analyze_text(student, corpus, semantic=SemanticSearch(embedder))
    assert embedder.calls - before < len(useful_sentences(student)) + 5


def test_isolated_weak_match_is_not_flagged(corpus):
    corpus.add("Source", "Le pont en acier supporte la charge du réseau d'eau sans difficulté particulière ce matin.")
    sentences = [
        "Ce matin le réseau d'eau sans difficulté particulière supporte la charge du pont en acier.",  # même sens
    ]
    student = make_text(5, 300) + " " + sentences[0] + " " + make_text(6, 300)
    weak_only = SemanticSearch(BagOfWords(), strong=1.01, weak=0.5)  # aucune phrase « forte »
    report = analyze_text(student, corpus, semantic=weak_only)
    assert report.score_rephrased == 0  # isolée et non confirmée par une voisine
    strong = analyze_text(student, corpus, semantic=SemanticSearch(BagOfWords()))
    assert strong.score_rephrased > 0


def test_translation_kind(corpus):
    english = " ".join(
        f"The {a} {b} {c} design method uses steel and concrete for the bridge number {i}."
        for i, (a, b, c) in enumerate([("beam", "column", "load")] * 3 + [("water", "network", "quality")] * 3)
    )
    corpus.add("English source", english + " " + make_text(9, 400).replace("é", "e"))
    corpus._db.execute("UPDATE documents SET language='en'")
    french = " ".join(
        f"Le {a} {b} {c} calcul méthode utilise acier et béton pour le pont numéro {i}."
        for i, (a, b, c) in enumerate([("poutre", "poteau", "charge")] * 3 + [("eau", "réseau", "qualité")] * 3)
    )
    student = "Le projet porte sur un pont dans la ville. " * 3 + french + " La conclusion de cette étude est positive."
    report = analyze_text(student, corpus, semantic=SemanticSearch(BagOfWords()))
    kinds = {p.kind for s in report.sources for p in s.passages}
    assert "traduction" in kinds


def french_prose(seed: int, sentences: int) -> str:
    """Phrases françaises plausibles (avec mots outils), pour tester le style."""
    import random

    rng = random.Random(seed)
    sujets = ["Le chantier", "La dalle", "Notre équipe", "Le bureau d'études", "Le poteau", "La poutre", "Le client"]
    verbes = ["a reçu", "présente", "nécessite", "a validé", "supporte", "a vérifié", "attend"]
    complements = ["les plans de la structure", "une charge importante", "le rapport de la semaine",
                   "des fissures sur la façade", "les essais du laboratoire", "le planning des travaux"]
    liens = ["mais", "car", "et", "puis", "donc"]
    out = []
    for _ in range(sentences):
        phrase = f"{rng.choice(sujets)} {rng.choice(verbes)} {rng.choice(complements)}"
        if rng.random() < 0.6:
            phrase += f", {rng.choice(liens)} {rng.choice(sujets).lower()} {rng.choice(verbes)} {rng.choice(complements)}"
        out.append(phrase + ".")
    return " ".join(out)


def test_style_break_detects_foreign_language():
    french = french_prose(3, 260)
    english = ("The results of the experimental campaign show that the strengthening of the columns with carbon fibre "
               "fabric increases both the strength and the ductility of the members, which is consistent with the "
               "models found in the literature and with the observations made on the site during the tests. ") * 4
    half = len(french) // 2
    half = french.index(". ", half) + 2
    text = french[:half] + "\n\n" + english + "\n\n" + french[half:]
    tokens = tokenize(text)
    breaks = find_style_breaks(text, tokens, Coverage())
    start = text.index("The results")
    hits = [b for b in breaks if b.start <= start + 300 and b.end >= start]
    assert hits and any("anglais" in r for b in hits for r in b.reasons)
    # Le reste du document, homogène, n'est pas signalé.
    assert len(breaks) <= 2


def test_homogeneous_document_has_no_style_break():
    text = french_prose(4, 400)
    assert find_style_breaks(text, tokenize(text), Coverage()) == []


def test_short_document_has_no_style_analysis():
    text = make_text(1, 800)
    assert find_style_breaks(text, tokenize(text), Coverage()) == []


@pytest.mark.skipif(not os.environ.get("VERITEXTE_MODELES"), reason="modèle réel non disponible")
def test_real_model_finds_paraphrase_and_translation(corpus):
    from veritexte.semantic import FastEmbedder

    source = (
        "Les poteaux en béton armé sont des éléments importants dans les structures des bâtiments. "
        "Avant de s'engager dans la réhabilitation des structures présentant des dégradations, il est indispensable "
        "de procéder à un diagnostic pour déterminer les causes. L'épaisseur du renforcement conditionne le "
        "confinement de l'élément et donc améliore sa résistance à la contrainte axiale. Ce phénomène est "
        "communément appelé confinement du béton dans la littérature scientifique."
    )
    corpus.add("Article HAL", source)
    student = (
        "Notre stage s'est déroulé dans une entreprise de génie civil à Abidjan pendant quatre mois. "
        "Dans un bâtiment, les poteaux en béton armé jouent un rôle structurel tout à fait essentiel. "
        "Un diagnostic doit obligatoirement précéder toute réhabilitation d'une structure dégradée, afin d'en identifier les causes. "
        "Plus le renfort est épais, plus l'élément est confiné, ce qui augmente sa résistance sous charge axiale. "
        "Nous avons ensuite participé au coulage des fondations du nouveau bâtiment administratif."
    )
    report = analyze_text(student, corpus, semantic=SemanticSearch(FastEmbedder(os.environ["VERITEXTE_MODELES"])))
    flagged = [p for s in report.sources for p in s.passages if p.kind == "reformulation"]
    assert len(flagged) >= 2
    assert not any("stage" in student[p.start : p.end] or "coulage" in student[p.start : p.end] for p in flagged)
