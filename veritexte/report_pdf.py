"""Rapport PDF d'une analyse (PyMuPDF, de HTML vers PDF, sans dépendance de plus).

Le rapport reprend le résumé, les sources, chaque passage signalé (texte de
l'étudiant et extrait de la source côte à côte), les indices IA et les limites
de la méthode. Le texte complet n'est pas recopié : pour un mémoire de 500
pages, le rapport resterait illisible.
"""

from __future__ import annotations

import datetime as dt
import html
import io

from . import __version__

MAX_PASSAGES = 300
EXCERPT = 600

KIND_LABEL = {"copie": "Copie exacte", "reformulation": "Reformulation", "traduction": "Traduction"}
SOURCE_LABEL = {
    "local": "Base locale",
    "wikipedia": "Wikipédia",
    "hal": "HAL",
    "openalex": "OpenAlex",
    "core": "CORE",
    "arxiv": "arXiv",
}

CSS = """
* { font-family: sans-serif; }
body { font-size: 9.5pt; color: #1f2328; line-height: 1.35; }
h1 { font-size: 17pt; margin: 0 0 2pt 0; color: #0b3d63; }
h2 { font-size: 12.5pt; margin: 14pt 0 5pt 0; color: #0b3d63; border-bottom: 1px solid #c8d1da; }
h3 { font-size: 10.5pt; margin: 9pt 0 3pt 0; }
.muted { color: #59636e; font-size: 8.5pt; }
table { border-collapse: collapse; width: 100%; }
td, th { border: 1px solid #d0d7de; padding: 3pt 4pt; vertical-align: top; text-align: left; }
th { background-color: #eef2f6; font-size: 8.5pt; }
.big { font-size: 20pt; font-weight: bold; color: #0b3d63; }
.copie { background-color: #ffd9d6; }
.reformulation { background-color: #ffe7b8; }
.traduction { background-color: #e6dcff; }
.cite { background-color: #e7eaee; }
.ia { background-color: #f2e6f9; }
.warn { color: #8a4b00; }
.note { background-color: #f3f6f9; padding: 5pt; border: 1px solid #d0d7de; font-size: 8.5pt; }
"""


def _e(text) -> str:
    return html.escape(str(text), quote=False)


def _pct(value) -> str:
    return f"{float(value):.1f}".replace(".", ",") + " %"


def _excerpt(text: str, start: int, end: int, size: int = EXCERPT) -> str:
    piece = " ".join(text[start:end].split())
    return piece if len(piece) <= size else piece[: size - 1].rstrip() + "…"


def _ai_level_text(ai: dict) -> str:
    how = "signes de style et modèle de langue" if ai.get("model_used") else "signes de style seulement"
    return (
        f"<b>{_e(ai['level'])}</b> ({how}) : {_pct(ai['share_high'])} du texte rédigé au niveau élevé, "
        f"{_pct(ai['share_moderate'])} au niveau modéré, sur {ai['words_analyzed']} mots examinés."
    )


def build_html(report: dict, text: str) -> str:
    r = report
    now = dt.datetime.now().strftime("%d/%m/%Y %H:%M")
    out = [
        f"<h1>Rapport VériTexte</h1><p class='muted'>{_e(r['file_name'])} — {r['pages']} page(s), "
        f"{r['words']} mots, langue : {_e(r['language'])} — analysé le {now} (VériTexte {__version__})</p>",
        "<h2>Résumé</h2><table><tr>",
        f"<td width='34%'><span class='big'>{_pct(r['score'])}</span><br/>de similarité "
        "(citations et bibliographie exclues)</td>",
        f"<td>dont <b>{_pct(r['score_copy'])}</b> de copie exacte<br/>et <b>{_pct(r['score_rephrased'])}</b> de "
        f"reformulation ou traduction<br/><span class='muted'>{_pct(r['score_with_citations'])} en comptant les "
        "citations</span></td>",
    ]
    if r.get("ai"):
        out.append(f"<td width='33%'>Indice d'écriture IA : {_ai_level_text(r['ai'])}</td>")
    out.append("</tr></table>")
    if r.get("online"):
        o = r["online"]
        out.append(
            f"<p class='muted'>Recherche en ligne : {o['queries']} extrait(s) recherché(s), {o['candidates']} "
            f"document(s) trouvé(s), {o['downloaded']} téléchargé(s).</p>"
        )
    for w in r.get("warnings", []):
        out.append(f"<p class='warn'>⚠ {_e(w)}</p>")

    # --- Sources ----------------------------------------------------------- #
    out.append("<h2>Sources</h2>")
    if not r["sources"]:
        out.append("<p>Aucune source trouvée dans la base locale ni dans les sources en ligne consultées.</p>")
    else:
        out.append("<table><tr><th>#</th><th>Source</th><th>Origine</th><th>Similarité</th><th>Copie</th>"
                   "<th>Reformulation</th></tr>")
        for i, s in enumerate(r["sources"], 1):
            url = f"<br/><span class='muted'>{_e(s['url'])}</span>" if s.get("url") else ""
            out.append(
                f"<tr><td>{i}</td><td>{_e(s['title'])}{url}</td><td>{_e(SOURCE_LABEL.get(s['source'], s['source']))}"
                f"</td><td>{_pct(s['score'])}</td><td>{s['copied_words']} mots</td><td>{s['rephrased_words']} mots</td></tr>"
            )
        out.append("</table>")

        out.append("<h2>Passages signalés</h2>")
        out.append(
            "<p class='muted'>Couleurs : <span class='copie'> copie exacte </span> "
            "<span class='reformulation'> reformulation </span> <span class='traduction'> traduction </span> "
            "<span class='cite'> dans une citation ou la bibliographie (non comptée) </span></p>"
        )
        shown = 0
        for i, s in enumerate(r["sources"], 1):
            if shown >= MAX_PASSAGES:
                break
            out.append(f"<h3>{i}. {_e(s['title'])}</h3><table>"
                       "<tr><th width='50%'>Votre texte</th><th>Source</th></tr>")
            for p in s["passages"]:
                if shown >= MAX_PASSAGES:
                    break
                shown += 1
                cls = "cite" if p["cited"] else p["kind"]
                label = KIND_LABEL.get(p["kind"], p["kind"])
                if p["kind"] != "copie":
                    label += f", similarité {str(round(p['similarity'], 2)).replace('.', ',')}"
                if p["cited"]:
                    label += ", cité"
                out.append(
                    f"<tr><td><span class='muted'>p. {p['page']} — {label}</span><br/>"
                    f"<span class='{cls}'>{_e(_excerpt(text, p['start'], p['end']))}</span></td>"
                    f"<td>{_e(p['source_excerpt'])}</td></tr>"
                )
            out.append("</table>")
        total = sum(len(s["passages"]) for s in r["sources"])
        if total > shown:
            out.append(f"<p class='muted'>… et {total - shown} autre(s) passage(s), visibles dans l'application.</p>")

    # --- Indices IA --------------------------------------------------------- #
    ai = r.get("ai")
    if ai:
        out.append("<h2>Indices d'écriture par IA</h2>")
        out.append(f"<p>Indice global : {_ai_level_text(ai)}</p>")
        flagged = [s for s in ai["segments"] if s["level"] != "faible"]
        if flagged:
            out.append("<table><tr><th width='12%'>Page</th><th width='13%'>Indice</th><th>Passage et raisons</th></tr>")
            for seg in flagged[:100]:
                reasons = "; ".join(seg["reasons"]) or "Mesures du modèle de langue"
                out.append(
                    f"<tr><td>{seg['page']}</td><td>{_e(seg['level'])}</td><td><span class='ia'>"
                    f"{_e(_excerpt(text, seg['start'], seg['end'], 350))}</span><br/>"
                    f"<span class='muted'>{_e(reasons)}</span></td></tr>"
                )
            out.append("</table>")
        else:
            out.append("<p>Aucun passage au niveau modéré ou élevé.</p>")
        out.append(f"<div class='note'>{_e(ai['disclaimer'])}</div>")

    if r.get("style_breaks"):
        out.append("<h2>Ruptures de style</h2><p class='muted'>Passages dont le style tranche avec le reste du "
                   "document : à relire (texte d'un autre auteur, ou simplement partie plus technique).</p><table>")
        for b in r["style_breaks"]:
            out.append(
                f"<tr><td width='12%'>p. {b['page']}</td><td>{_e(_excerpt(text, b['start'], b['end'], 300))}<br/>"
                f"<span class='muted'>{_e('; '.join(b['reasons']))}</span></td></tr>"
            )
        out.append("</table>")

    out.append(
        "<h2>Méthode et limites</h2><div class='note'>La similarité compte les passages d'au moins 8 mots identiques "
        "(empreintes « winnowing ») et les phrases dont le sens est très proche d'une source, y compris traduites "
        "entre le français et l'anglais. Les citations entre guillemets et la bibliographie ne sont pas comptées. "
        "Seuls la base locale et les sources ouvertes consultées (Wikipédia, HAL, OpenAlex, CORE, arXiv) sont "
        "vérifiées : un texte copié ailleurs peut ne pas être trouvé. Un pourcentage n'est pas une preuve de "
        "plagiat : relisez chaque passage et citez vos sources.</div>"
    )
    return "".join(out)


def build_pdf(report: dict, text: str) -> bytes:
    import pymupdf

    story = pymupdf.Story(build_html(report, text), user_css=CSS)
    buffer = io.BytesIO()
    writer = pymupdf.DocumentWriter(buffer)
    mediabox = pymupdf.paper_rect("a4")
    where = mediabox + (40, 40, -40, -50)
    more = True
    while more:
        device = writer.begin_page(mediabox)
        more, _ = story.place(where)
        story.draw(device)
        writer.end_page()
    writer.close()

    doc = pymupdf.open("pdf", buffer.getvalue())
    total = doc.page_count
    for number, page in enumerate(doc, 1):
        footer = f"VériTexte — {report['file_name']} — page {number} / {total}"
        page.insert_text((40, page.rect.height - 25), footer, fontsize=7.5, color=(0.4, 0.43, 0.47))
    doc.set_metadata({"title": f"Rapport VériTexte — {report['file_name']}", "creator": f"VériTexte {__version__}"})
    data = doc.tobytes(garbage=3, deflate=True)
    doc.close()
    return data
