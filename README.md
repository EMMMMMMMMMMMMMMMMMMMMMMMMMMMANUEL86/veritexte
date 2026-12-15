# VériTexte

Auto-vérification pour étudiants : **anti-plagiat** (et bientôt **indices d'écriture IA**), en français et en anglais, pour des fichiers PDF, DOCX, ODT ou TXT jusqu'à **70 Mo**.

Voir [PLAN.md](PLAN.md) pour l'architecture et les étapes.

## État : les 6 étapes sont terminées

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

### Étape 4 : indices d'écriture par IA

Pour chaque passage d'environ 180 mots rédigé par l'étudiant (citations, bibliographie et passages trouvés dans une source sont laissés de côté), l'application donne un **indice faible, modéré ou élevé**, avec ses raisons. Ce n'est jamais un verdict : le rapport le rappelle.

- **Signes de style** (français et anglais), d'après la page Wikipédia « Signs of AI writing » : restes de conversation (« J'espère que cela vous aide », « En tant qu'IA »), traces techniques (`utm_source=chatgpt.com`, `[Nom de l'entreprise]`), Markdown brut, formules impersonnelles (« il est important de noter »), importance exagérée (« joue un rôle crucial »), participes présents de commentaire (« …, garantissant ainsi »), « non seulement… mais aussi », attributions vagues, conclusions stéréotypées, vocabulaire typique, ton publicitaire, tirets longs, émojis. Les restes de conversation et les traces techniques suffisent à eux seuls pour un indice élevé ; les autres signes ne comptent que s'ils s'accumulent.
- **Modèle de langue local** (Qwen2.5-0.5B-Instruct, ONNX int8, environ 500 Mo téléchargés une seule fois) : un texte d'IA est régulièrement prévisible (faible perplexité) et cette prévisibilité varie peu d'un mot à l'autre (faible *burstiness*). Le score Binoculars, qui demande un second modèle, a été essayé puis écarté : il séparait moins bien les textes sur des passages courts, techniques et en français (AUC 0,74 contre 0,89).
- Au-delà de 80 passages, le modèle examine un échantillon réparti dans tout le document ; les signes de style, eux, sont cherchés partout.

Essais :
- **Textes humains** : 11 articles HAL de génie civil (environ 33 000 mots) : tous à l'indice **faible**, aucun passage élevé, 2 passages modérés (un paragraphe plein de pourcentages, un paragraphe à deux participes présents).
- **Textes d'IA** jamais vus pendant le réglage (un rapport sur les déchets de chantier, en français et en anglais) : indice **modéré** sur tout le texte. Les paragraphes d'IA écrits « comme un étudiant » restent souvent à l'indice faible : l'outil préfère manquer un texte d'IA plutôt qu'accuser à tort.
- **Coût** : PDF de 500 pages : environ 1 minute de plus ; environ 1,6 Go de mémoire pendant cette étape. `--ia-style-seul` garde les signes de style sans le modèle (instantané, sans téléchargement).

Les détecteurs d'IA se trompent plus souvent sur les textes très techniques et sur ceux écrits dans une langue qui n'est pas la langue maternelle de l'auteur (Liang et al., 2023) : l'indice sert à savoir quels passages relire, pas à juger.

### Étape 5 : interface web et rapport PDF

```bash
python -m veritexte serveur        # puis ouvrir http://127.0.0.1:8000
```

- **Envoi** par glisser-déposer, avec barre de progression de l'envoi puis de l'analyse ; refus immédiat des fichiers trop lourds ou d'un format non pris en charge ; options : recherche en ligne, reformulations, indices IA.
- **Rapport** : similarité (copie exacte / reformulation-traduction / avec citations), indice IA, avertissements ; à gauche les sources (passages côte à côte avec la source, lien vers l'original), les indices IA avec leurs raisons et les ruptures de style ; à droite le texte complet, surligné par couleur (copie, reformulation, traduction, citation, indice IA, style), avec numéros de page. Un clic sur un passage amène au bon endroit du texte ; un clic dans le texte ouvre la source. Chaque couche peut être masquée, et une source peut être surlignée seule.
- **Rapport PDF** (`GET /api/analyses/{id}/rapport.pdf`) : résumé, tableau des sources, passages signalés avec l'extrait de la source, indices IA, ruptures de style, méthode et limites. Le texte complet n'est pas recopié.
- **Base de comparaison** : ajout de documents (cours, anciens mémoires), liste, suppression.
- Page **Méthode et limites** pour les étudiants ; thème clair ou sombre selon le système ; utilisable sur téléphone.
- Une analyse en cours ou terminée est retrouvée après un rechargement de la page.
- Aucune dépendance côté navigateur, aucun outil de construction : les mêmes fichiers serviront dans la version PC.

Mesure : texte de 500 pages avec 6 300 passages surlignés : affichage en 0,1 s (les parties hors écran ne sont pas mises en page tant qu'on n'y arrive pas).

### Étape 6 : version PC

Le même moteur et la même interface, dans une fenêtre d'application : rien ne quitte l'ordinateur (sauf les extraits de 9 mots envoyés aux archives ouvertes si la recherche en ligne est cochée).

- **Windows 10/11** : installateur `VeriTexte-…-Windows-installation.exe`, sans droits d'administrateur. La fenêtre utilise WebView2 (déjà présent sur Windows 11 et sur les Windows 10 à jour). Les données vont dans `%LOCALAPPDATA%\VeriTexte`.
- **macOS** (processeurs Apple) : `VeriTexte.app` dans une archive zip. L'application n'est pas signée : au premier lancement, clic droit sur l'application > Ouvrir.
- **Linux** : archive `tar.gz` ; l'interface s'ouvre dans le navigateur, et l'application s'arrête d'elle-même 3 minutes après la fermeture de la page.
- Les modèles (environ 740 Mo) ne sont pas dans le paquet (environ 140 Mo compressé pour Linux ; l'installateur Windows devrait être du même ordre) : ils sont téléchargés une seule fois, à la première analyse qui en a besoin.
- Le serveur interne n'écoute que sur la machine (127.0.0.1, port libre) et exige un jeton aléatoire connu de la seule fenêtre ; les noms d'hôte autres que 127.0.0.1/localhost sont refusés. Une page web ouverte dans le navigateur ne peut donc pas s'en servir.
- Le PDF et le JSON s'enregistrent par la boîte de dialogue « Enregistrer sous » du système.

Construction : les paquets sont construits et testés par GitHub Actions (onglet *Actions* > *Version PC* > *Run workflow*, en indiquant une version comme `v0.6.0` pour publier les paquets dans *Releases*). En local :

```bash
pip install -e ".[pc,construction]"
python -m veritexte pc                    # lancer la version PC depuis les sources
python -m veritexte pc --verifier         # essai automatique (code 0 si tout va bien)
python -m veritexte pc --verifier --complet   # idem, avec téléchargement et essai des modèles
pyinstaller packaging/veritexte.spec --noconfirm   # → dist/VeriTexte/
iscc /DAppVersion=0.6.0 packaging/veritexte.iss    # Windows : installateur
```

Essais : construction Linux de 289 Mo (non compressée) ; essai complet de l'exécutable sur une machine sans Python, avec téléchargement des deux modèles : réussi en 20 s. La fenêtre a été testée sous Linux (moteur Qt) : analyse, rapport, enregistrement du PDF et du JSON.

## Installation

```bash
pip install -e ".[dev]"
python -m pytest            # 50 tests, sans accès réseau ni modèle
VERITEXTE_MODELES=~/.veritexte/modeles python -m pytest   # + les tests avec les vrais modèles
```

## Utilisation en ligne de commande

```bash
python -m veritexte base ajouter cours.pdf --titre "Cours de béton armé"
python -m veritexte base liste
python -m veritexte analyser memoire.pdf          # rapport lisible (base locale + sources en ligne)
python -m veritexte analyser memoire.pdf --hors-ligne
python -m veritexte analyser memoire.pdf --sans-reformulation   # plus rapide
python -m veritexte analyser memoire.pdf --ia-style-seul        # indices IA sans le modèle de langue
python -m veritexte analyser memoire.pdf --sans-ia
python -m veritexte base indexer                                # prépare toute la base pour les reformulations
python -m veritexte analyser memoire.pdf --sources hal,wikipedia
python -m veritexte analyser memoire.pdf --json   # rapport complet
```

## API

```bash
python -m veritexte serveur        # interface : http://127.0.0.1:8000 — documentation de l'API : /docs
```

| Méthode | Chemin | Rôle |
|---|---|---|
| `POST` | `/api/analyses?filename=memoire.pdf` | Corps = contenu brut du fichier. Renvoie `{id}` (202). `&en_ligne=false` pour rester hors ligne, `&reformulation=false` pour aller plus vite, `&ia=false` sans indices IA. |
| `GET` | `/api/analyses/{id}` | État, progression (0–1), puis rapport. |
| `GET` | `/api/analyses/{id}/texte` | Texte extrait et position des pages (pour le surlignage). |
| `GET` | `/api/analyses/{id}/rapport.pdf` | Rapport PDF. |
| `POST` | `/api/base?filename=…&title=…` | Ajoute un document de référence. |
| `GET` / `DELETE` | `/api/base`, `/api/base/{id}` | Liste / supprime. |

Variables d'environnement : `VERITEXTE_DATA_DIR` (par défaut `~/.veritexte`), `VERITEXTE_MAX_MB` (par défaut 70), `VERITEXTE_SOURCES` (par exemple `hal,wikipedia`), `OPENALEX_API_KEY`, `CORE_API_KEY`, `VERITEXTE_SEMANTIQUE=0` (désactive les reformulations), `VERITEXTE_IA_MODELE=0` (indices IA sans modèle de langue), `VERITEXTE_MODELES` (dossier des modèles), `VERITEXTE_THREADS` (processeurs utilisés par le modèle de langue).

## Limites connues (traitées dans les étapes suivantes)

- La recherche des reformulations est la partie la plus lente : environ 15 à 20 phrases par seconde sur le serveur de test (processeurs partagés), sans doute bien plus sur un PC récent. L'avancement affiche le temps restant ; `--sans-reformulation` la désactive.
- Les reformulations ne sont cherchées que dans les sources déjà repérées (copie exacte, recherche en ligne) et dans la base locale : une traduction d'un texte jamais vu par l'application ne peut pas être trouvée.
- Il n'existe pas de moteur de recherche web généraliste gratuit : un copier-coller depuis un blog ou un site de cours n'est trouvé que s'il est dans Wikipédia, les archives ouvertes ou la base locale.
- Wikipédia et Semantic Scholar limitent fortement les requêtes depuis les adresses IP partagées (serveurs) ; sur le PC d'un étudiant, ce n'est normalement pas un problème.
- Les analyses sont gardées en mémoire 6 h ; elles sont perdues au redémarrage du serveur.
- Pas encore de comptes ni de mot de passe : toute personne qui atteint le serveur peut analyser des fichiers et modifier la base de comparaison. Le serveur écoute donc seulement sur la machine elle-même (127.0.0.1) par défaut ; à ne pas exposer sur Internet en l'état.
