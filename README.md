# VériTexte

Auto-vérification pour étudiants : **anti-plagiat** (et bientôt **indices d'écriture IA**), en français et en anglais, pour des fichiers PDF, DOCX, ODT ou TXT jusqu'à **70 Mo**.

Voir [PLAN.md](PLAN.md) pour l'architecture et les étapes.

## État : étapes 1 et 2 terminées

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

Mesure : un PDF de 500 pages et 70 Mo (179 000 mots), comparé à une base de 200 documents, est analysé en **1,6 s** pour environ **240 Mo** de mémoire.

## Installation

```bash
pip install -e ".[dev]"
python -m pytest            # 29 tests, sans accès réseau
```

## Utilisation en ligne de commande

```bash
python -m veritexte base ajouter cours.pdf --titre "Cours de béton armé"
python -m veritexte base liste
python -m veritexte analyser memoire.pdf          # rapport lisible (base locale + sources en ligne)
python -m veritexte analyser memoire.pdf --hors-ligne
python -m veritexte analyser memoire.pdf --sources hal,wikipedia
python -m veritexte analyser memoire.pdf --json   # rapport complet
```

## API

```bash
python -m veritexte serveur        # http://127.0.0.1:8000/docs
```

| Méthode | Chemin | Rôle |
|---|---|---|
| `POST` | `/api/analyses?filename=memoire.pdf` | Corps = contenu brut du fichier. Renvoie `{id}` (202). `&en_ligne=false` pour rester hors ligne. |
| `GET` | `/api/analyses/{id}` | État, progression (0–1), puis rapport. |
| `GET` | `/api/analyses/{id}/texte` | Texte extrait (pour le surlignage). |
| `POST` | `/api/base?filename=…&title=…` | Ajoute un document de référence. |
| `GET` / `DELETE` | `/api/base`, `/api/base/{id}` | Liste / supprime. |

Variables d'environnement : `VERITEXTE_DATA_DIR` (par défaut `~/.veritexte`), `VERITEXTE_MAX_MB` (par défaut 70), `VERITEXTE_SOURCES` (par exemple `hal,wikipedia`), `OPENALEX_API_KEY`, `CORE_API_KEY`.

## Limites connues (traitées dans les étapes suivantes)

- La **paraphrase** (un mot changé tous les 5 ou 6 mots) n'est pas vue par les empreintes : ce sera le rôle de l'analyse sémantique (étape 3).
- Il n'existe pas de moteur de recherche web généraliste gratuit : un copier-coller depuis un blog ou un site de cours n'est trouvé que s'il est dans Wikipédia, les archives ouvertes ou la base locale.
- Wikipédia et Semantic Scholar limitent fortement les requêtes depuis les adresses IP partagées (serveurs) ; sur le PC d'un étudiant, ce n'est normalement pas un problème.
- Les analyses sont gardées en mémoire 6 h ; elles sont perdues au redémarrage du serveur.
