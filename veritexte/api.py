"""API HTTP de VériTexte (utilisée par la version web et par la version PC).

Les fichiers sont envoyés « bruts » (corps de la requête = contenu du fichier,
nom dans le paramètre `filename`) et écrits sur disque au fil de l'eau par blocs
de 1 Mo : un fichier de 70 Mo n'est jamais chargé en mémoire, et l'envoi est
coupé dès que la limite est dépassée.

Lancement : uvicorn veritexte.api:app
"""

from __future__ import annotations

import hmac
import os
import shutil
import tempfile
import threading
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import quote

from fastapi import FastAPI, HTTPException, Query, Request, Response
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles

from . import __version__
from .analysis import analyze_file
from .corpus import Corpus
from .extraction import SUPPORTED_EXTENSIONS, ExtractionError, extract
from .online import OnlineSearch
from .paths import default_data_dir
from .report_pdf import build_pdf
from .ai import LanguageModel, default_lm
from .semantic import Embedder, SemanticSearch, default_embedder, source_vectors
from .sources import Http, Provider, default_http, default_providers

MB = 1024 * 1024
DEFAULT_MAX_MB = 70
CHUNK = 1 * MB
MAX_KEPT_JOBS = 200
JOB_TTL_S = 6 * 3600
WEB_DIR = Path(__file__).parent / "web"


@dataclass
class Job:
    id: str
    file_name: str
    status: str = "en_attente"  # en_attente, en_cours, termine, erreur
    progress: float = 0.0
    message: str = "En attente"
    created_at: float = field(default_factory=time.time)
    report: dict | None = None
    text: str | None = None
    pages: list[tuple[int, int]] | None = None
    error: str | None = None

    def public(self) -> dict:
        return {
            "id": self.id,
            "file_name": self.file_name,
            "status": self.status,
            "progress": round(self.progress, 3),
            "message": self.message,
            "report": self.report,
            "error": self.error,
        }


def _check_extension(filename: str) -> None:
    ext = Path(filename).suffix.lower()
    if ext not in SUPPORTED_EXTENSIONS:
        raise HTTPException(
            415, f"Format « {ext or 'inconnu'} » non pris en charge. Formats acceptés : PDF, DOCX, ODT, TXT."
        )


async def _save_upload(request: Request, dest: Path, max_bytes: int) -> int:
    """Écrit le corps de la requête dans `dest` par blocs, avec limite de taille."""
    declared = request.headers.get("content-length")
    if declared and declared.isdigit() and int(declared) > max_bytes:
        raise HTTPException(413, f"Fichier trop lourd : {max_bytes // MB} Mo au maximum.")
    size = 0
    try:
        with open(dest, "wb") as out:
            buffer = bytearray()
            async for chunk in request.stream():
                size += len(chunk)
                if size > max_bytes:
                    raise HTTPException(413, f"Fichier trop lourd : {max_bytes // MB} Mo au maximum.")
                buffer += chunk
                if len(buffer) >= CHUNK:
                    out.write(buffer)
                    buffer.clear()
            out.write(buffer)
    except BaseException:
        dest.unlink(missing_ok=True)
        raise
    if size == 0:
        dest.unlink(missing_ok=True)
        raise HTTPException(400, "Fichier vide.")
    return size


def create_app(
    data_dir: str | Path | None = None,
    max_mb: int | None = None,
    workers: int = 2,
    *,
    providers: list[Provider] | None = None,
    http: Http | None = None,
    embedder: Embedder | None | bool = True,
    lm: LanguageModel | None | bool = True,
    allowed_hosts: list[str] | None = None,
    token: str | None = None,
) -> FastAPI:
    """allowed_hosts : noms acceptés dans l'en-tête Host (contre le « DNS rebinding »
    quand le serveur n'écoute que sur la machine) ; token : jeton exigé sur /api
    (version PC : seule la fenêtre de l'application le connaît)."""
    data_dir = Path(data_dir) if data_dir else default_data_dir()
    max_bytes = int(max_mb or os.environ.get("VERITEXTE_MAX_MB", DEFAULT_MAX_MB)) * MB
    uploads = data_dir / "envois"
    uploads.mkdir(parents=True, exist_ok=True)

    corpus = Corpus(data_dir / "base.sqlite3")
    if providers is None:
        names = os.environ.get("VERITEXTE_SOURCES")
        providers = default_providers(names.split(",") if names else None)
    http = http or default_http()
    if embedder is True:
        embedder = default_embedder(data_dir)
    elif embedder is False:
        embedder = None
    if lm is True:
        lm = default_lm(data_dir)
    elif lm is False:
        lm = None
    executor = ThreadPoolExecutor(max_workers=workers, thread_name_prefix="analyse")
    jobs: dict[str, Job] = {}
    jobs_lock = threading.Lock()

    @asynccontextmanager
    async def lifespan(_app: FastAPI):
        yield
        executor.shutdown(wait=False, cancel_futures=True)
        http.close()

    app = FastAPI(title="VériTexte", version=__version__, lifespan=lifespan)
    app.state.corpus = corpus
    app.state.last_request = time.monotonic()

    @app.middleware("http")
    async def protect(request: Request, call_next):
        app.state.last_request = time.monotonic()
        if allowed_hosts is not None:
            host = (request.headers.get("host") or "").rsplit(":", 1)[0].strip("[]").lower()
            if host not in allowed_hosts:
                return JSONResponse({"detail": "Hôte non autorisé."}, status_code=400)
        if token and request.url.path.startswith("/api/"):
            given = request.headers.get("x-veritexte-jeton") or request.query_params.get("jeton") or ""
            if not hmac.compare_digest(given.encode(), token.encode()):
                return JSONResponse({"detail": "Jeton manquant ou invalide."}, status_code=401)
        return await call_next(request)
    app.state.jobs = jobs

    def _forget_old_jobs() -> None:
        now = time.time()
        with jobs_lock:
            for job_id in [j.id for j in jobs.values() if now - j.created_at > JOB_TTL_S]:
                del jobs[job_id]
            while len(jobs) > MAX_KEPT_JOBS:
                del jobs[min(jobs.values(), key=lambda j: j.created_at).id]

    def _run(job: Job, path: Path, online: bool, rephrase: bool, ai: bool) -> None:
        def progress(value: float, message: str) -> None:
            job.progress, job.message = value, message

        job.status = "en_cours"
        try:
            search = OnlineSearch(providers, http) if online and providers else None
            semantic = SemanticSearch(embedder) if rephrase and embedder else None
            report, document = analyze_file(
                path, corpus, file_name=job.file_name, online=search, semantic=semantic,
                ai=ai, lm=lm, progress=progress,
            )
            job.report, job.text, job.pages = report.to_dict(), document.text, document.page_spans
            job.status, job.progress, job.message = "termine", 1.0, "Terminé"
        except ExtractionError as exc:
            job.status, job.error, job.message = "erreur", str(exc), "Erreur"
        except Exception as exc:  # erreur inattendue : on la remonte sans planter le serveur
            job.status, job.error, job.message = "erreur", f"Erreur interne : {exc}", "Erreur"
        finally:
            path.unlink(missing_ok=True)

    # ------------------------------------------------------------------ #

    @app.get("/api/sante")
    def health() -> dict:
        return {
            "ok": True,
            "version": __version__,
            "max_mb": max_bytes // MB,
            "documents_en_base": len(corpus),
            "sources_en_ligne": [p.label for p in providers],
            "reformulations": embedder is not None,
            "indices_ia": True,
            "modele_ia": lm is not None,
        }

    @app.post("/api/analyses", status_code=202)
    async def create_analysis(
        request: Request,
        filename: str = Query(..., min_length=1, max_length=255),
        en_ligne: bool = Query(True, description="chercher aussi dans les sources en ligne"),
        reformulation: bool = Query(True, description="chercher aussi les reformulations et traductions"),
        ia: bool = Query(True, description="donner des indices d'écriture par IA"),
    ) -> dict:
        _check_extension(filename)
        _forget_old_jobs()
        job = Job(id=uuid.uuid4().hex, file_name=Path(filename).name)
        dest = uploads / f"{job.id}{Path(filename).suffix.lower()}"
        size = await _save_upload(request, dest, max_bytes)
        with jobs_lock:
            jobs[job.id] = job
        executor.submit(_run, job, dest, en_ligne, reformulation, ia)
        return {"id": job.id, "taille_octets": size}

    @app.get("/api/analyses/{job_id}")
    def get_analysis(job_id: str) -> dict:
        job = jobs.get(job_id)
        if job is None:
            raise HTTPException(404, "Analyse introuvable (expirée ou inexistante).")
        return job.public()

    @app.get("/api/analyses/{job_id}/texte")
    def get_analysis_text(job_id: str) -> dict:
        job = jobs.get(job_id)
        if job is None:
            raise HTTPException(404, "Analyse introuvable (expirée ou inexistante).")
        if job.status != "termine":
            raise HTTPException(409, "L'analyse n'est pas terminée.")
        return {"text": job.text, "pages": job.pages}

    @app.get("/api/analyses/{job_id}/rapport.pdf")
    def get_analysis_pdf(job_id: str) -> Response:
        job = jobs.get(job_id)
        if job is None:
            raise HTTPException(404, "Analyse introuvable (expirée ou inexistante).")
        if job.status != "termine":
            raise HTTPException(409, "L'analyse n'est pas terminée.")
        data = build_pdf(job.report, job.text)
        name = Path(job.file_name).stem + " - rapport VeriTexte.pdf"
        return Response(
            data, media_type="application/pdf",
            headers={"Content-Disposition": f"attachment; filename*=UTF-8''{quote(name)}"},
        )

    @app.post("/api/base", status_code=201)
    async def add_to_corpus(
        request: Request,
        filename: str = Query(..., min_length=1, max_length=255),
        title: str | None = Query(None, max_length=500),
    ) -> dict:
        _check_extension(filename)
        tmp_dir = Path(tempfile.mkdtemp(dir=uploads))
        dest = tmp_dir / f"document{Path(filename).suffix.lower()}"
        try:
            await _save_upload(request, dest, max_bytes)
            try:
                document = await run_in_threadpool(extract, dest)
            except ExtractionError as exc:
                raise HTTPException(422, str(exc)) from exc
            if not document.text.strip():
                raise HTTPException(422, "Aucun texte lisible dans ce fichier.")
            doc_id = await run_in_threadpool(
                corpus.add, title or Path(filename).stem, document.text, source="local"
            )
            if embedder:
                try:  # prépare la recherche des reformulations dans ce document
                    await run_in_threadpool(source_vectors, corpus, doc_id, embedder)
                except Exception:
                    pass  # modèle indisponible : sera fait plus tard
        finally:
            shutil.rmtree(tmp_dir, ignore_errors=True)
        meta = corpus.get(doc_id)
        return {"id": doc_id, "title": meta.title, "words": meta.word_count, "language": meta.language}

    @app.get("/api/base")
    def list_corpus() -> list[dict]:
        return [
            {"id": d.id, "title": d.title, "source": d.source, "url": d.url,
             "language": d.language, "words": d.word_count, "added_at": d.added_at}
            for d in corpus.list()
        ]

    @app.delete("/api/base/{doc_id}", status_code=204)
    def delete_from_corpus(doc_id: int) -> None:
        if not corpus.remove(doc_id):
            raise HTTPException(404, "Document introuvable.")

    # Interface web : servie à la racine, après les routes /api.
    app.mount("/", StaticFiles(directory=WEB_DIR, html=True), name="web")
    return app


def __getattr__(name: str):
    # `uvicorn veritexte.api:app` : l'application n'est créée qu'à la demande,
    # pour que les tests puissent utiliser leur propre dossier de données.
    if name == "app":
        global app
        app = create_app()
        return app
    raise AttributeError(name)
