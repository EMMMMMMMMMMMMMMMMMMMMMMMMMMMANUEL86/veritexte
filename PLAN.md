# VériTexte — plan technique

Application d'auto-vérification pour étudiants : **anti-plagiat** et **indices d'écriture IA**, en français et en anglais, pour des fichiers jusqu'à **70 Mo**. Deux formes : **site web** et **application PC**, avec le même moteur.

## 1. Architecture

```
               ┌──────────────── Interface (HTML/JS) ────────────────┐
               │  dépôt du fichier · progression · rapport surligné  │
               └───────────────┬─────────────────────────────────────┘
                               │ HTTP (même API en web et sur PC)
┌──────────────────────────────▼─────────────────────────────────────┐
│ API FastAPI : envoi en flux (70 Mo max), tâches en arrière-plan    │
├────────────────────────────────────────────────────────────────────┤
│ Moteur VériTexte (Python)                                          │
│  extraction ─► normalisation ─► ┌─ plagiat externe (empreintes) ─┐ │
│  PDF/DOCX/ODT/TXT, OCR          │─ plagiat sémantique (embeds)   │ │
│  page par page                  │─ plagiat intrinsèque (style)   │ │
│                                 └─ indices IA (règles + modèle) ─┘ │
│                                         ▼                          │
│                               rapport JSON / PDF                   │
├────────────────────────────────────────────────────────────────────┤
│ Base locale SQLite (empreintes indexées) · cache des sources web   │
└────────────────────────────────────────────────────────────────────┘
        ▲ extraits seulement
        │ Wikipédia FR/EN · HAL · OpenAlex · CORE · arXiv · Semantic Scholar
```

- **Version web** : le serveur fait tourner l'API et le moteur.
- **Version PC** : la même interface est emballée (pywebview + PyInstaller) et le moteur tourne sur la machine. Le document ne sort pas du PC ; seuls des extraits partent vers les API de recherche.

## 2. Technologies

| Rôle | Choix | Pourquoi |
|---|---|---|
| Moteur, API | Python 3.11+, FastAPI | Meilleur écosystème pour le texte |
| PDF | PyMuPDF | Rapide, page par page, OCR intégré via Tesseract |
| DOCX | python-docx | Standard |
| ODT | lecture directe du XML (zip) | Aucune dépendance en plus |
| Base locale | SQLite | Un seul fichier, fonctionne aussi sur PC |
| Embeddings | modèle multilingue léger (ex. famille MiniLM multilingue) | Paraphrase et traduction FR↔EN, sans carte graphique |
| Indices IA | règles FR/EN + petit modèle de langage local | Gratuit, confidentiel, explicable |
| Interface | HTML/JS simple, sans framework lourd | Même code en web et en PC |

## 3. Plagiat : fonctionnement

1. **Extraction** page par page, avec la position de chaque mot pour surligner ensuite.
2. **Normalisation** : minuscules, accents et ponctuation retirés, mots outils FR/EN gardés (ils comptent dans le copier-coller).
3. **Exclusions** : citations entre guillemets et bibliographie, repérées puis exclues du score (toujours affichées).
4. **Empreintes** : k-grams de mots (k = 5), hachage, *winnowing* (fenêtre w = 4). Garantie : tout passage commun d'au moins w + k − 1 = 8 mots est trouvé.
5. **Recherche** :
   - base locale (index SQLite des empreintes) ;
   - sources en ligne : on choisit les phrases les plus « distinctives », on interroge les API ouvertes, on télécharge les textes candidats, on les compare avec la même méthode (cache local).
6. **Alignement** : les mots communs voisins sont fusionnés en passages ; un score de similarité est calculé par source et au total.
7. **Paraphrase et traduction** : comparaison par embeddings des paragraphes avec ceux des sources candidates.
8. **Intrinsèque** : rupture de style entre paragraphes (longueur des phrases, richesse du vocabulaire, mots outils).

## 4. Indices IA : fonctionnement

Indice **par passage** (environ 180 mots), jamais un verdict :
- **Règles stylistiques** FR/EN d'après le catalogue Wikipédia *Signs of AI writing* : vocabulaire typique, tournures (« non seulement… mais aussi »), conclusions qui résument, restes de conversation, artefacts (`oaicite`, `turn0search0`). La règle de trois n'est pas utilisée (trop fréquente chez les humains).
- **Statistiques** : perplexité et *burstiness* (variation de la surprise d'un mot à l'autre) mesurées en local par Qwen2.5-0.5B-Instruct. La perplexité croisée Binoculars a été mesurée puis écartée (moins discriminante sur des passages courts en français, deux fois plus coûteuse).
- **Affichage** : passages surlignés avec la raison, et rappel des limites (faux positifs, textes courts, non-natifs).

## 5. Fichiers lourds (70 Mo)

- Envoi en flux vers le disque par blocs de 1 Mo, arrêté dès que 70 Mo sont dépassés.
- Analyse en arrière-plan, avec une progression consultable (`GET /api/analyses/{id}`).
- Lecture page par page ; OCR seulement sur les pages sans texte (si Tesseract est installé).
- Index des empreintes en SQLite (aucun chargement complet en mémoire).
- Plus tard : envoi par morceaux avec reprise (protocole tus) pour les connexions instables.

## 6. Étapes

| # | Étape | Contenu |
|---|---|---|
| 1 | **Socle + plagiat local** ✅ | extraction, normalisation, empreintes, base SQLite, citations exclues, API d'envoi, tests |
| 2 | **Sources en ligne** ✅ | Wikipédia, HAL, OpenAlex, CORE, arXiv, cache dans la base locale |
| 3 | **Paraphrase et style** ✅ | embeddings multilingues, plagiat intrinsèque |
| 4 | **Indices IA** ✅ | signes de style FR/EN, perplexité et burstiness d'un modèle local (Binoculars essayé puis écarté) |
| 5 | **Interface et rapport** ✅ | page web, surlignage, export PDF |
| 6 | **Version PC** ✅ | pywebview + PyInstaller, installateur Windows (Inno Setup), macOS, Linux, construits par GitHub Actions |
