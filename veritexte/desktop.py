"""Version PC : le serveur VériTexte tourne sur la machine et l'interface s'ouvre
dans une fenêtre d'application (pywebview : WebView2 sous Windows, WebKit sous
macOS, GTK ou Qt sous Linux). Rien ne quitte l'ordinateur, sauf les courts
extraits envoyés aux moteurs de recherche des archives ouvertes si l'option
« sources en ligne » est cochée.

Le serveur n'écoute que sur 127.0.0.1, sur un port libre, et exige un jeton
aléatoire connu de la seule fenêtre : une page web ouverte dans le navigateur ne
peut donc pas s'en servir.

    python -m veritexte pc              # fenêtre d'application
    python -m veritexte pc --navigateur # dans le navigateur par défaut
    python -m veritexte pc --verifier   # essai automatique (installation, CI)
"""

from __future__ import annotations

import argparse
import json
import secrets
import socket
import sys
import threading
import time
import webbrowser
from pathlib import Path

from .paths import default_data_dir

LOOPBACK = ["127.0.0.1", "localhost"]
IDLE_EXIT_S = 180


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


class LocalServer:
    def __init__(self, data_dir: Path | None, **app_options):
        import uvicorn

        from .api import create_app

        self.token = secrets.token_urlsafe(24)
        self.port = _free_port()
        self.app = app = create_app(data_dir, allowed_hosts=LOOPBACK, token=self.token, **app_options)
        config = uvicorn.Config(app, host="127.0.0.1", port=self.port, log_level="warning", access_log=False)
        self.server = uvicorn.Server(config)
        self.thread = threading.Thread(target=self.server.run, name="serveur", daemon=True)

    @property
    def base(self) -> str:
        return f"http://127.0.0.1:{self.port}"

    @property
    def url(self) -> str:
        return f"{self.base}/?jeton={self.token}"

    def start(self, timeout: float = 30.0) -> None:
        self.thread.start()
        deadline = time.monotonic() + timeout
        while not self.server.started:
            if not self.thread.is_alive() or time.monotonic() > deadline:
                raise RuntimeError("Le serveur local n'a pas démarré.")
            time.sleep(0.05)

    def idle_for(self) -> float:
        """Secondes depuis la dernière requête, ou 0 si une analyse est en cours."""
        if any(job.status in ("en_attente", "en_cours") for job in list(self.app.state.jobs.values())):
            return 0.0
        return time.monotonic() - self.app.state.last_request

    def stop(self) -> None:
        self.server.should_exit = True
        self.thread.join(timeout=5)

    def client(self):
        import httpx

        return httpx.Client(base_url=self.base, headers={"X-VeriTexte-Jeton": self.token}, timeout=120)


class DesktopApi:
    """Fonctions appelables depuis la page (window.pywebview.api)."""

    def __init__(self, server: LocalServer):
        self._server = server
        self._window = None

    def enregistrer(self, job_id: str, kind: str, file_name: str) -> str | None:
        import webview

        stem = Path(file_name).stem or "rapport"
        suffix, path = (".pdf", f"/api/analyses/{job_id}/rapport.pdf") if kind == "pdf" else (".json", f"/api/analyses/{job_id}")
        dialog = getattr(getattr(webview, "FileDialog", None), "SAVE", None) or webview.SAVE_DIALOG
        chosen = self._window.create_file_dialog(
            dialog, save_filename=f"{stem} - rapport VeriTexte{suffix}",
            file_types=("Rapport PDF (*.pdf)",) if suffix == ".pdf" else ("Données JSON (*.json)",),
        )
        if not chosen:
            return None
        target = Path(chosen if isinstance(chosen, str) else chosen[0])
        if target.suffix.lower() != suffix:
            target = target.with_name(target.name + suffix)
        with self._server.client() as http:
            response = http.get(path)
            response.raise_for_status()
            if suffix == ".pdf":
                target.write_bytes(response.content)
            else:
                target.write_text(json.dumps(response.json()["report"], ensure_ascii=False, indent=2), encoding="utf-8")
        return str(target)


def open_window(server: LocalServer, *, debug: bool = False, check: bool = False) -> bool:
    """Ouvre la fenêtre (bloquant jusqu'à sa fermeture). Avec check, la ferme dès
    que l'interface a répondu, et renvoie True si elle a bien démarré."""
    import webview

    webview.settings["ALLOW_DOWNLOADS"] = True
    webview.settings["OPEN_EXTERNAL_LINKS_IN_BROWSER"] = True
    api = DesktopApi(server)
    window = api._window = webview.create_window(
        "VériTexte", server.url, js_api=api, width=1320, height=880, min_size=(900, 600),
    )
    result = {"ok": False}

    def probe():
        for _ in range(120):
            try:
                if window.evaluate_js("typeof state !== 'undefined' && !!(state.health && state.health.ok)"):
                    result["ok"] = True
                    break
            except Exception:
                pass
            time.sleep(0.5)
        window.destroy()

    # Sous Windows, WebView2 seulement : l'ancien moteur d'Internet Explorer n'affiche pas l'interface.
    gui = "edgechromium" if sys.platform == "win32" else None
    if check:
        webview.start(probe, gui=gui, private_mode=True)
    else:
        webview.start(debug=debug, gui=gui, private_mode=True)
    return result["ok"]


def self_check(server: LocalServer, with_models: bool = False) -> list[str]:
    """Essai de bout en bout, sans réseau (sauf téléchargement des modèles si
    with_models) : renvoie la liste des problèmes."""
    problems: list[str] = []
    with server.client() as http:
        health = http.get("/api/sante").json()
        if not health.get("ok"):
            problems.append("santé")
        if "VériTexte" not in http.get("/").text:
            problems.append("interface web absente")
        import httpx

        if httpx.get(f"{server.base}/api/sante").status_code != 401:
            problems.append("le jeton n'est pas exigé")
        text = (
            "Le réseau d'eau potable de la commune date des années soixante. Les fuites représentent près d'un "
            "tiers du volume produit, surtout sur les conduites en fonte grise du centre. Nous avons posé douze "
            "compteurs de sectorisation pendant trois semaines afin de localiser les pertes de nuit. "
        ) * 15
        text = text.encode("utf-8")
        if with_models:  # un document de référence : calcule ses vecteurs, donc charge le modèle de sens
            ref = "Le béton armé combine du béton et des armatures en acier qui reprennent les efforts de traction. " * 5
            added = http.post("/api/base", params={"filename": "reference.txt"}, content=ref.encode("utf-8"))
            if added.status_code != 201:
                problems.append(f"ajout à la base : {added.text}")
        job = http.post(
            "/api/analyses", params={"filename": "essai.txt", "en_ligne": "false", "reformulation": str(with_models).lower(), "ia": "true"},
            content=text,
        ).json()
        for _ in range(36000):
            state = http.get(f"/api/analyses/{job['id']}").json()
            if state["status"] in ("termine", "erreur"):
                break
            time.sleep(0.1)
        if state["status"] != "termine":
            problems.append(f"analyse : {state.get('error') or state['status']}")
        else:
            report = state["report"]
            if with_models and not (report["ai"]["model_used"] and report["semantic"] and report["semantic"]["sources_compared"]):
                problems.append("modèles non utilisés : " + "; ".join(report["warnings"]))
            pdf = http.get(f"/api/analyses/{job['id']}/rapport.pdf")
            if pdf.status_code != 200 or not pdf.content.startswith(b"%PDF"):
                problems.append("rapport PDF")
    for module in ("onnxruntime", "tokenizers", "fastembed", "pymupdf", "docx"):
        try:
            __import__(module)
        except Exception as exc:  # module absent du paquet
            problems.append(f"module {module} : {exc}")
    return problems


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="veritexte-pc", description="VériTexte, version PC")
    parser.add_argument("--donnees", help="dossier des données")
    parser.add_argument("--navigateur", action="store_true", help="ouvrir dans le navigateur au lieu d'une fenêtre")
    parser.add_argument("--verifier", action="store_true", help="essai automatique puis sortie (code 0 si tout va bien)")
    parser.add_argument("--fenetre", action="store_true", help="avec --verifier : ouvrir et refermer la fenêtre")
    parser.add_argument("--complet", action="store_true", help="avec --verifier : essayer aussi les modèles (~800 Mo)")
    parser.add_argument("--debug", action="store_true")
    args = parser.parse_args(argv)
    data_dir = Path(args.donnees) if args.donnees else default_data_dir()
    data_dir.mkdir(parents=True, exist_ok=True)
    if sys.stdout is None or sys.stderr is None:
        # Exécutable fenêtré (sans console) : les messages vont dans un journal.
        log = open(data_dir / "veritexte.log", "a", encoding="utf-8", buffering=1)  # noqa: SIM115
        sys.stdout = sys.stdout or log
        sys.stderr = sys.stderr or log

    if args.verifier:
        models = {} if args.complet else {"embedder": False, "lm": False}
        server = LocalServer(data_dir, providers=[], **models)
        server.start()
        try:
            problems = self_check(server, with_models=args.complet)
            if args.fenetre and not open_window(server, check=True):
                problems.append("la fenêtre n'a pas affiché l'interface")
        finally:
            server.stop()
        print("VériTexte : tout fonctionne." if not problems else "Problèmes : " + " ; ".join(problems))
        return 1 if problems else 0

    server = LocalServer(data_dir)
    server.start()
    try:
        if not args.navigateur:
            try:
                open_window(server, debug=args.debug)
                return 0
            except Exception as exc:  # pas de moteur web disponible : on se rabat sur le navigateur
                print(f"Fenêtre d'application indisponible ({exc}) : ouverture dans le navigateur.", file=sys.stderr)
        webbrowser.open(server.url)
        print(f"VériTexte est ouvert dans votre navigateur ({server.base}).")
        # Sans fenêtre à fermer, l'application s'arrête quand la page ne donne plus signe de vie
        # (elle interroge le serveur toutes les 30 s) et qu'aucune analyse n'est en cours.
        try:
            while server.thread.is_alive():
                time.sleep(2)
                if server.idle_for() > IDLE_EXIT_S:
                    break
        except KeyboardInterrupt:
            pass
        return 0
    finally:
        server.stop()


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
