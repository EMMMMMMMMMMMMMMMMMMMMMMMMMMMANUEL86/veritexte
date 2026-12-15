"""Signes d'écriture IA repérables dans le texte lui-même (français et anglais).

Catalogue tiré de la page Wikipédia « Signs of AI writing » (WikiProject AI
Cleanup) et de ses équivalents français. Chaque règle donne une catégorie, un
poids et une explication lisible par l'étudiant.

Ces signes ne prouvent rien : un humain peut écrire « il est important de
noter » ou « en conclusion ». Seuls les restes de conversation avec un
assistant (« J'espère que cela vous aide », « En tant qu'IA »…) et les traces
techniques de copier-coller (utm_source=chatgpt.com, [Nom de l'entreprise])
sont des signes forts. Les autres ne comptent que lorsqu'ils s'accumulent.

Volontairement absents, car trop fréquents dans les textes humains : la règle
de trois, les guillemets, les titres en majuscules, les mots techniques comme
« renforcer » ou « optimiser » (courants en génie civil, en informatique…).
"""

from __future__ import annotations

import re
from dataclasses import dataclass

A = "['’]"  # apostrophe droite ou typographique

CATEGORIES = {
    "chatbot": "Reste de conversation avec un assistant IA",
    "trace": "Trace technique d'un texte généré",
    "markdown": "Mise en forme Markdown brute",
    "formule": "Formule impersonnelle de remplissage",
    "vocabulaire": "Vocabulaire typique des IA",
    "importance": "Importance exagérée",
    "participe": "Participe présent de commentaire",
    "opposition": "Fausse opposition",
    "conclusion": "Conclusion ou résumé stéréotypé",
    "attribution": "Attribution vague",
    "precaution": "Précaution sur le manque d'information",
    "publicite": "Ton publicitaire",
    "tiret": "Tiret long (—)",
    "emoji": "Émoji",
}

EXPLANATIONS = {
    "chatbot": "Phrase adressée à l'utilisateur d'un assistant, oubliée lors du copier-coller.",
    "trace": "Marque laissée par un outil d'IA (lien de suivi, référence interne, zone à remplir).",
    "markdown": "Les assistants écrivent en Markdown (**gras**, ## titres) ; un traitement de texte ne le fait pas.",
    "formule": "Phrase d'annonce qui n'apporte pas d'information, très fréquente dans les textes générés.",
    "vocabulaire": "Mot ou tournure surreprésenté dans les textes générés depuis 2023.",
    "importance": "Affirmation d'importance générale, sans fait précis pour l'appuyer.",
    "participe": "Commentaire ajouté en fin de phrase par un participe présent (« soulignant… »).",
    "opposition": "Construction « non seulement… mais aussi » ou « il ne s'agit pas de… mais de… ».",
    "conclusion": "Formule de clôture ou de résumé, souvent placée à la fin de chaque paragraphe.",
    "attribution": "« Les experts », « de nombreuses études » sans citer qui.",
    "precaution": "L'outil signale qu'il manque d'information au lieu de donner un fait.",
    "publicite": "Adjectifs de brochure touristique ou commerciale.",
    "tiret": "Tiret cadratin pour une incise, beaucoup plus fréquent dans les textes générés.",
    "emoji": "Émoji dans un texte universitaire.",
}

STRONG = {"chatbot", "trace", "markdown"}


@dataclass(frozen=True, slots=True)
class Rule:
    category: str
    weight: float
    pattern: re.Pattern
    language: str | None = None  # None : les deux langues


def _r(category: str, weight: float, pattern: str, language: str | None = None, flags: int = re.IGNORECASE) -> Rule:
    return Rule(category, weight, re.compile(pattern, flags | re.UNICODE), language)


_VOCAB_FR = (
    r"pierre angulaire|véritable (?:levier|pilier|atout|trésor)|riche (?:tapisserie|mosaïque)|"
    r"témoigne(?:nt)? (?:de|d" + A + r")|s" + A + r"inscri(?:t|vent)(?: \w+ment)? dans (?:une|un|le|la) (?:démarche|dynamique|logique|contexte)|"
    r"mettre en lumière|met(?:tent)? en lumière|approche holistique|en constante évolution|"
    r"à l" + A + r"ère d(?:u|e|es)|paysage (?:numérique|actuel|économique|technologique)|"
    r"(?:une|des) synergies?|(?:un|des) levier(?:s)? (?:essentiel|majeur|stratégique)s?|"
    r"incontournable|primordial(?:e|es|s)?|indéniable(?:ment)?|"
    r"plonge(?:r|ons)? (?:au cœur|dans l" + A + r"univers)|naviguer (?:dans|à travers) (?:les|la) complexit"
)
_VOCAB_EN = (
    r"\bdelv(?:e|es|ing)\b|\btapestry\b|\btestament to\b|\bpivotal\b|\bintricate\b|\bunderscor(?:e|es|ing)\b|"
    r"\bshowcas(?:e|es|ing)\b|\b(?:evolving|digital|ever-changing) landscape\b|\brealm\b|\bfoster(?:s|ing)?\b|"
    r"\bgarner(?:s|ed)?\b|\bvibrant\b|\bseamless(?:ly)?\b|\bmultifaceted\b|\bever-evolving\b|"
    r"\bnavigat(?:e|ing) the complexities\b|\bvaluable insights?\b|\bin today" + A + r"s (?:fast-paced|digital|rapidly)\b|"
    r"\bholistic\b|\bparamount\b|\bcommendable\b|\bmeticulous(?:ly)?\b"
)

RULES: tuple[Rule, ...] = (
    # Restes de conversation : signes forts.
    _r("chatbot", 4, r"j" + A + r"espère que (?:cela|ceci|ce\w*) (?:vous|t" + A + r")(?: \w+)? (?:aide|aidera|sera utile|a aidé)", "fr"),
    _r("chatbot", 4, r"n" + A + r"hésite[zr]? pas à (?:me )?(?:demander|poser|revenir|me faire signe)", "fr"),
    _r("chatbot", 4, r"(?:^|\n)\s*(?:bien sûr|certainement|absolument|excellente question)\s*[!,.]", "fr"),
    _r("chatbot", 4, r"\ben tant qu" + A + r"(?:IA|intelligence artificielle|assistant|modèle de langage)", "fr"),
    _r("chatbot", 4, r"(?:jusqu|à la date)" + A + r"?\s*(?:à )?(?:de )?ma (?:dernière mise à jour|date limite de connaissances)", "fr"),
    _r("chatbot", 4, r"(?:^|\n)\s*voici (?:un|une|le|la|les|quelques) [^.\n]{0,60}(?:que vous|demandé|pour votre|:)", "fr"),
    _r("chatbot", 4, r"\bI hope this helps\b|\bfeel free to (?:ask|reach out|let me know)\b|\blet me know if you\b", "en"),
    _r("chatbot", 4, r"(?:^|\n)\s*(?:certainly|absolutely|great question|of course)\s*[!,.]", "en"),
    _r("chatbot", 4, r"\bas an AI(?: language model)?\b|\bas a large language model\b|\bas of my (?:last|latest) (?:knowledge )?update\b", "en"),
    _r("chatbot", 4, r"(?:^|\n)\s*here(?:" + A + r"s| is) (?:a|an|the|your) [^.\n]{0,60}(?:you requested|for your|:)", "en"),
    # Traces techniques.
    _r("trace", 5, r"utm_source=(?:chatgpt|openai|copilot|perplexity|claude)|oaicite|contentReference\[|turn\d+(?:search|view|news)\d+|\[cite_start\]|:contentReference"),
    _r("trace", 4, r"\[(?:nom|insérer|insert|your|votre|name|date|lien|link|entreprise|company|ville|city)\b[^\]\n]{0,40}\]"),
    # Markdown brut.
    _r("markdown", 2, r"(?:^|\n)#{1,4} \S[^\n]{0,80}", flags=0),
    _r("markdown", 2, r"\*\*[^*\n]{2,60}\*\*", flags=0),
    # Formules impersonnelles.
    _r("formule", 1, r"il (?:est|convient|semble) (?:important|essentiel|crucial|primordial|intéressant|utile)? ?(?:de|d" + A + r") (?:noter|souligner|rappeler|mentionner|préciser)", "fr"),
    _r("formule", 1, r"il convient de (?:noter|souligner|rappeler|mentionner)", "fr"),
    _r("formule", 1, r"force est de constater|dans un monde en (?:constante|perpétuelle) évolution|à l" + A + r"heure où", "fr"),
    _r("formule", 1, r"\bit(?: is|" + A + r"s) (?:important|worth|crucial|essential) (?:to note|noting|to mention|to highlight|to remember)\b", "en"),
    _r("formule", 1, r"\bin today" + A + r"s world\b|\bin an ever-changing world\b|\bplays? a significant role in shaping\b", "en"),
    # Vocabulaire.
    _r("vocabulaire", 0.5, _VOCAB_FR, "fr"),
    _r("vocabulaire", 0.5, _VOCAB_EN, "en"),
    # Importance exagérée.
    _r("importance", 1, r"(?:joue|jouent|jouer|jouant) un rôle (?:clé|crucial|essentiel|central|déterminant|majeur|fondamental|prépondérant|incontournable)", "fr"),
    _r("importance", 1, r"(?:constitue|représente)(?:nt)? (?:un|une) (?:enjeu|pilier|atout|étape|défi|aspect) (?:majeur|essentiel|crucial|incontournable|fondamental|clé)(?:e)?", "fr"),
    _r("importance", 1, r"marque(?:nt)? un tournant (?:décisif|majeur|important)", "fr"),
    _r("importance", 1, r"\bplay(?:s|ing)? a (?:pivotal|crucial|vital|key|central|significant) role\b|\bstands? as a\b|\bserves? as a testament\b|\bmarks? a (?:pivotal|significant) (?:moment|shift|milestone)\b", "en"),
    # Participe présent de commentaire.
    _r("participe", 1, r", (?:soulignant|illustrant|reflétant|témoignant|mettant en (?:évidence|lumière|avant)|renforçant ainsi|garantissant ainsi|contribuant ainsi|permettant ainsi|offrant ainsi|favorisant ainsi)\b", "fr"),
    _r("participe", 1, r", (?:highlighting|underscoring|emphasizing|reflecting|showcasing|ensuring|contributing to|fostering|symbolizing|demonstrating)\b", "en"),
    # Fausses oppositions.
    _r("opposition", 1, r"non seulement\b[^.;]{1,120}?\bmais (?:aussi|également|encore)", "fr"),
    _r("opposition", 1, r"il ne s" + A + r"agit pas (?:seulement |simplement |uniquement |juste )?de\b[^.;]{1,100}?\bmais (?:bien )?de", "fr"),
    _r("opposition", 1, r"\bnot only\b[^.;]{1,120}?\bbut also\b|\bit(?:" + A + r"s| is) not (?:just|merely|only) (?:about )?[^.;]{1,80}?[,;—–-] ?it(?:" + A + r"s| is)\b", "en"),
    # Conclusions et résumés.
    _r("conclusion", 0.5, r"(?:^|[.!?]\s+|\n)(?:en (?:somme|résumé|définitive)|somme toute|en fin de compte|pour (?:conclure|résumer)),", "fr"),
    _r("conclusion", 1, r"ouvre(?:nt)? (?:la voie à|de nouvelles perspectives)|(?:perspectives|avenir) (?:prometteuses?|prometteur)|reste(?:nt)? (?:un défi|des défis) (?:majeur|de taille)", "fr"),
    _r("conclusion", 0.5, r"(?:^|[.!?]\s+|\n)(?:in summary|in conclusion|overall|ultimately|to sum up),", "en"),
    _r("conclusion", 1, r"\bpaves? the way\b|\bdespite (?:these|its|their) challenges\b|\bthe future (?:looks|holds)\b|\bremains? a (?:key|major) challenge\b", "en"),
    # Attributions vagues.
    _r("attribution", 1, r"(?:selon|d" + A + r"après) (?:de nombreux |certains |les )?(?:experts|spécialistes|observateurs|analystes)\b|(?:les|de nombreux) experts s" + A + r"accordent|de nombreuses études (?:montrent|ont montré|suggèrent)", "fr"),
    _r("attribution", 1, r"\b(?:experts|studies|researchers|critics|observers) (?:suggest|argue|believe|agree|note)\b|\bmany experts\b|\bsome critics argue\b", "en"),
    # Précautions.
    _r("precaution", 1, r"il est (?:difficile|impossible) de (?:déterminer|dire|savoir|affirmer) avec (?:certitude|précision)|(?:d" + A + r"après|selon) les informations disponibles|les informations (?:disponibles|publiques) (?:sont limitées|ne permettent pas)", "fr"),
    _r("precaution", 1, r"\bbased on (?:the )?available information\b|\bwhile specific details are (?:limited|scarce)\b|\bit is (?:unclear|difficult to determine) (?:whether|exactly)\b", "en"),
    # Ton publicitaire.
    _r("publicite", 1, r"niché(?:e|es|s)? (?:au cœur|dans)|à couper le souffle|riche patrimoine|incontournable pour (?:tout|les)|cadre idyllique|véritable joyau", "fr"),
    _r("publicite", 1, r"\bnestled\b|\bbreathtaking\b|\brich (?:cultural )?heritage\b|\bmust-visit\b|\bhidden gem\b|\bin the heart of\b", "en"),
    # Typographie.
    _r("tiret", 0.3, r"\w ?— ?\w", flags=0),
    _r("emoji", 1, r"[\U0001F300-\U0001FAFF☀-➿⭐✅]", flags=0),
)


@dataclass(frozen=True, slots=True)
class Sign:
    category: str
    start: int
    end: int
    excerpt: str
    weight: float


def find_signs(text: str, language: str, start: int = 0, end: int | None = None) -> list[Sign]:
    """Signes trouvés dans text[start:end], positions absolues dans text."""
    end = len(text) if end is None else end
    zone = text[start:end]
    found: list[Sign] = []
    for rule in RULES:
        if rule.language and rule.language != language:
            continue
        for m in rule.pattern.finditer(zone):
            a, b = m.span()
            while a < b and zone[a].isspace() or (a < b and zone[a] in ".!?"):
                a += 1
            found.append(Sign(rule.category, start + a, start + b, zone[a:b].strip(), rule.weight))
    found.sort(key=lambda s: s.start)
    # Une même zone de texte ne compte qu'une fois (deux règles qui se recouvrent).
    kept: list[Sign] = []
    for s in found:
        if kept and s.start < kept[-1].end:
            if s.weight > kept[-1].weight:
                kept[-1] = s
            continue
        kept.append(s)
    return kept
