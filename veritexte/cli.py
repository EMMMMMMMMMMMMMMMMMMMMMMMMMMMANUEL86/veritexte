"""Ligne de commande.

    python -m veritexte analyser memoire.pdf
    python -m veritexte base ajouter source.docx --titre "Cours de béton armé"
    python -m veritexte base liste
    python -m veritexte serveur
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

from .analysis import analyze_file
from .corpus import Corpus
from .extraction import ExtractionError, extract
from .paths import default_data_dir


def _data_dir(args) -> Path:
    return Path(args.donnees) if args.donnees else default_data_dir()


def _corpus(args) -> Corpus:
    return Corpus(_data_dir(args) / "base.sqlite3")


def _index(corpus: Corpus, args, quiet: bool = False) -> None:
    """Calcule les vecteurs de phrases des documents de la base qui n'en ont pas."""
    from .semantic import default_embedder, source_vectors

    embedder = default_embedder(_data_dir(args))
    if embedder is None:
        if not quiet:
            print("Recherche des reformulations indisponible (installez : pip install fastembed).")
        return
    done = set(corpus.ids_with_vectors(embedder.name))
    todo = [d for d in corpus.list() if d.id not in done]
    for n, d in enumerate(todo, 1):
        source_vectors(corpus, d.id, embedder)
        print(f"\rPréparation des reformulations : {n}/{len(todo)}", end="", file=sys.stderr, flush=True)
    if todo:
        print(file=sys.stderr)


def _print_report(report) -> None:
    print(f"\n{report.file_name} — {report.pages} page(s), {report.words} mots, langue : {report.language}")
    print(f"Similarité : {report.score} % (citations et bibliographie exclues)")
    print(f"             {report.score_with_citations} % en les comptant")
    if report.score_rephrased:
        print(f"             dont {report.score_copy} % de copie exacte et {report.score_rephrased} % de reformulation ou traduction")
    if report.online:
        o = report.online
        print(
            f"Sources en ligne : {o['queries']} extrait(s) recherché(s), {o['candidates']} document(s) trouvé(s), "
            f"{o['downloaded']} téléchargé(s), {o['already_known']} déjà en base"
        )
    for warning in report.warnings:
        print(f"  ! {warning}")
    for source in report.sources[:10]:
        print(f"\n  {source.score:5.1f} %  {source.title}  [{source.source}]")
        for p in source.passages[:3]:
            tag = " (cité)" if p.cited else ""
            kind = "" if p.kind == "copie" else f" {p.kind} ({p.similarity:.2f})"
            print(f"      p.{p.page}, {p.words} mots{kind}{tag} : « {p.source_excerpt[:120]} »")
    for b in report.style_breaks[:5]:
        print(f"\n  Rupture de style p.{b['page']} : {'; '.join(b['reasons'])}")
    if report.ai:
        ai = report.ai
        how = "signes de style + modèle de langue" if ai["model_used"] else "signes de style seulement"
        print(
            f"\nIndice d'écriture IA : {ai['level']} ({how}) — {ai['share_high']} % du texte au niveau élevé, "
            f"{ai['share_moderate']} % au niveau modéré, sur {ai['words_analyzed']} mots rédigés"
        )
        for seg in [s for s in ai["segments"] if s["level"] != "faible"][:8]:
            print(f"  p.{seg['page']} [{seg['level']}] {'; '.join(seg['reasons']) or 'mesures du modèle'}")
        print(f"  ({ai['disclaimer']})")
    print(f"\nDurée : {report.duration_s} s")


def main(argv: list[str] | None = None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    if argv[:1] == ["pc"]:  # options propres à la version PC
        from .desktop import main as desktop_main

        return desktop_main(argv[1:])
    parser = argparse.ArgumentParser(prog="veritexte", description="Auto-vérification anti-plagiat")
    parser.add_argument("--donnees", help="dossier des données (par défaut ~/.veritexte)")
    sub = parser.add_subparsers(dest="commande", required=True)

    p_an = sub.add_parser("analyser", help="analyser un fichier")
    p_an.add_argument("fichier")
    p_an.add_argument("--json", action="store_true", help="afficher le rapport complet en JSON")
    p_an.add_argument("--sans-ocr", action="store_true")
    p_an.add_argument("--hors-ligne", action="store_true", help="ne pas chercher dans les sources en ligne")
    p_an.add_argument("--sans-reformulation", action="store_true", help="ne pas chercher les reformulations")
    p_an.add_argument("--sans-ia", action="store_true", help="ne pas donner d'indices d'écriture par IA")
    p_an.add_argument(
        "--ia-style-seul", action="store_true", help="indices IA sans le modèle de langue (plus rapide, pas de téléchargement)"
    )
    p_an.add_argument(
        "--sources",
        help="sources en ligne à utiliser, séparées par des virgules (wikipedia,hal,openalex,core,arxiv)",
    )

    p_base = sub.add_parser("base", help="gérer la base de comparaison")
    base_sub = p_base.add_subparsers(dest="action", required=True)
    p_add = base_sub.add_parser("ajouter")
    p_add.add_argument("fichiers", nargs="+")
    p_add.add_argument("--titre")
    base_sub.add_parser("liste")
    base_sub.add_parser("indexer", help="préparer la recherche des reformulations pour toute la base")
    p_rm = base_sub.add_parser("supprimer")
    p_rm.add_argument("id", type=int)

    sub.add_parser("pc", help="version PC (fenêtre d'application) ; voir « pc --help »")
    p_srv = sub.add_parser("serveur", help="lancer l'API web")
    p_srv.add_argument("--hote", default="127.0.0.1")
    p_srv.add_argument("--port", type=int, default=8000)

    args = parser.parse_args(argv)

    if args.commande == "serveur":
        import uvicorn

        from .api import create_app

        loopback = args.hote in ("127.0.0.1", "localhost", "::1")
        hosts = ["127.0.0.1", "localhost", "::1"] if loopback else None
        uvicorn.run(create_app(args.donnees, allowed_hosts=hosts), host=args.hote, port=args.port)
        return 0

    corpus = _corpus(args)
    try:
        if args.commande == "analyser":
            def progress(value: float, message: str) -> None:
                print(f"\r[{value * 100:5.1f} %] {message:<40}", end="", file=sys.stderr, flush=True)

            search = None
            if not args.hors_ligne:
                from .online import OnlineSearch
                from .sources import default_http, default_providers

                providers = default_providers(args.sources.split(",") if args.sources else None)
                search = OnlineSearch(providers, default_http())
            semantic = None
            if not args.sans_reformulation:
                from .semantic import SemanticSearch, default_embedder

                embedder = default_embedder(_data_dir(args))
                semantic = SemanticSearch(embedder) if embedder else None
            lm = None
            if not args.sans_ia and not args.ia_style_seul:
                from .ai import default_lm

                lm = default_lm(_data_dir(args))
            try:
                report, _ = analyze_file(
                    args.fichier, corpus, ocr=not args.sans_ocr, online=search, semantic=semantic,
                    ai=not args.sans_ia, lm=lm, progress=progress,
                )
            finally:
                if search:
                    search.http.close()
            print(file=sys.stderr)
            if args.json:
                print(json.dumps(report.to_dict(), ensure_ascii=False, indent=2))
            else:
                _print_report(report)
        elif args.action == "ajouter":
            for fichier in args.fichiers:
                document = extract(fichier)
                title = args.titre if args.titre and len(args.fichiers) == 1 else Path(fichier).stem
                doc_id = corpus.add(title, document.text)
                print(f"Ajouté : n°{doc_id} {title}")
            _index(corpus, args, quiet=True)
        elif args.action == "indexer":
            _index(corpus, args)
        elif args.action == "liste":
            for d in corpus.list():
                print(f"{d.id:5d}  {d.word_count:8d} mots  {d.language or '?':7s}  {d.title}")
        elif args.action == "supprimer":
            print("Supprimé." if corpus.remove(args.id) else "Introuvable.")
    except ExtractionError as exc:
        print(f"Erreur : {exc}", file=sys.stderr)
        return 1
    finally:
        corpus.close()
    return 0
