# VériTexte

Auto-vérification pour étudiants : **anti-plagiat** (et bientôt **indices d'écriture IA**), en français et en anglais, pour des fichiers PDF, DOCX, ODT ou TXT jusqu'à **70 Mo**.

Voir [PLAN.md](PLAN.md) pour l'architecture et les étapes.

## État : étapes 1, 2 et 3 terminées

### Étape 1 : socle et plagiat local

- Extraction page par page (PDF, DOCX avec tableaux, ODT, TXT en UTF-8/Windows-1252), OCR des pages scannées si Tesseract est installé.
- Empreintes par k-grams et *winnowing* (k = 5, w = 4) : tout passage commun d'au moins **8 mots** est trouvé.
- Base locale SQLite, sans doublons ; les formules toutes faites trop fréquentes sont ignorées.
- Alignement exact des passages, avec leur numéro de page et l'extrait de la source.
- Citations entre guillemets et bibliographie **exclues du score** (mais affichées).
- API avec envoi en flux (limite 70 Mo vérifiée pendant l'envoi) et analyse en arrière-plan avec progression.

### Étape 2 : sources en ligne

- Sources ouvertes et gratuites : **Wikipédia FR/EN**, **HAL** (recherche dans le texte intégral), **OpenAlex**, **CORE**, **arXiv**.
- Seuls de **courts extraits** (9 mots) sont envoyés, environ un tous les 250 mots, répartis sur tout le document, jamais dans les citations ni la bibliographie.
- Les documents trouvés sont téléchargés (PDF ou page web) et ajoutés à la base locale, qui sert de cache et s'enrichit au fil des analyses.
- Une source saturée ou muette est abandonnée rapidement et signalée dans le rapport ; la recherche en ligne dure au plus 2 minutes (plus 1 minute de téléchargement).
- Clés gratuites facultatives, pour des limites plus hautes : `OPENALEX_API_KEY` (environ 1 000 recherches par jour au lieu de 100), `CORE_API_KEY`.

### Étape 3 : reformulations, traductions et ruptures de style

- **Reformulations et traductions FR ↔ EN** : chaque phrase est comparée par son sens, grâce à un modèle multilingue (paraphrase-multilingual-MiniLM-L12-v2, ONNX, environ 240 Mo, téléchargé une seule fois, sans carte graphique).
- Seuils étalonnés sur de vraies phrases : une phrase est signalée seule au-delà de 0,85 de similarité ; entre 0,75 et 0,85, seulement si une phrase voisine correspond aussi à la même source. La correspondance doit aussi être **distinctive** : la meilleure source doit dépasser la 20ᵉ meilleure d'au moins 0,20, ce qui écarte les phrases génériques (« les résultats obtenus montrent… »).
- Les phrases déjà trouvées en copie exacte, les citations, la bibliographie, les formules et les tableaux ne sont pas recalculés.
- Le rapport sépare **copie exacte** et **reformulation / traduction**, avec la similarité de chaque passage.
- Les vecteurs des sources sont calculés une fois puis gardés dans la base.
- **Ruptures de style** (plagiat intrinsèque, sans source) : passages dont la longueur des phrases et des mots, la richesse du vocabulaire, les mots outils, la ponctuation ou la langue tranchent avec le reste du document (documents de 1 500 mots ou plus).

Essais :
- **Détection** : un mémoire de test reprenant un article HAL : copie exacte trouvée, 4 reformulations sur 5, 3 traductions sur 4 (la quatrième, rapprochée du résumé anglais de l'article, est classée « reformulation »), aucune phrase originale signalée.
- **Fausses alertes** : 11 articles HAL indépendants sur le béton armé, comparés entre eux : 0 à 1,7 % du texte signalé comme reformulation (9 phrases en tout), essentiellement entre articles qui semblent venir des mêmes équipes.
- **Vitesse** : environ 25 phrases par seconde sur le serveur de test (4 processeurs partagés) ; un PDF de 500 pages (16 000 phrases) prend environ 11 minutes de plus, un mémoire de 100 pages environ 2 minutes.

Mesure : un PDF de 500 pages et 70 Mo (179 000 mots), comparé à une base de 200 documents, est analysé en **1,6 s** pour environ **240 Mo** de mémoire.

## Installation

```bash
pip install -e ".[dev]"
python -m pytest            # 37 tests, sans accès réseau ni modèle
VERITEXTE_MODELES=~/.veritexte/modeles python -m pytest   # + le test avec le vrai modèle
```

## Utilisation en ligne de commande

```bash
python -m veritexte base ajouter cours.pdf --titre "Cours de béton armé"
python -m veritexte base liste
python -m veritexte analyser memoire.pdf          # rapport lisible (base locale + sources en ligne)
python -m veritexte analyser memoire.pdf --hors-ligne
python -m veritexte analyser memoire.pdf --sans-reformulation   # plus rapide
python -m veritexte base indexer                                # prépare toute la base pour les reformulations
python -m veritexte analyser memoire.pdf --sources hal,wikipedia
python -m veritexte analyser memoire.pdf --json   # rapport complet
```

## API

```bash
python -m veritexte serveur        # http://127.0.0.1:8000/docs
```

| Méthode | Chemin | Rôle |
|---|---|---|
| `POST` | `/api/analyses?filename=memoire.pdf` | Corps = contenu brut du fichier. Renvoie `{id}` (202). `&en_ligne=false` pour rester hors ligne, `&reformulation=false` pour aller plus vite. |
| `GET` | `/api/analyses/{id}` | État, progression (0–1), puis rapport. |
| `GET` | `/api/analyses/{id}/texte` | Texte extrait (pour le surlignage). |
| `POST` | `/api/base?filename=…&title=…` | Ajoute un document de référence. |
| `GET` / `DELETE` | `/api/base`, `/api/base/{id}` | Liste / supprime. |

Variables d'environnement : `VERITEXTE_DATA_DIR` (par défaut `~/.veritexte`), `VERITEXTE_MAX_MB` (par défaut 70), `VERITEXTE_SOURCES` (par exemple `hal,wikipedia`), `OPENALEX_API_KEY`, `CORE_API_KEY`, `VERITEXTE_SEMANTIQUE=0` (désactive les reformulations), `VERITEXTE_MODELES` (dossier du modèle).

## Limites connues (traitées dans les étapes suivantes)

- La recherche des reformulations est la partie la plus lente : environ 15 à 20 phrases par seconde sur le serveur de test (processeurs partagés), sans doute bien plus sur un PC récent. L'avancement affiche le temps restant ; `--sans-reformulation` la désactive.
- Les reformulations ne sont cherchées que dans les sources déjà repérées (copie exacte, recherche en ligne) et dans la base locale : une traduction d'un texte jamais vu par l'application ne peut pas être trouvée.
- Il n'existe pas de moteur de recherche web généraliste gratuit : un copier-coller depuis un blog ou un site de cours n'est trouvé que s'il est dans Wikipédia, les archives ouvertes ou la base locale.
- Wikipédia et Semantic Scholar limitent fortement les requêtes depuis les adresses IP partagées (serveurs) ; sur le PC d'un étudiant, ce n'est normalement pas un problème.
- Les analyses sont gardées en mémoire 6 h ; elles sont perdues au redémarrage du serveur.
