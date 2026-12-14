"""Client HTTP commun aux sources en ligne : délai minimal entre deux requêtes
vers un même site, nouvelle tentative sur « trop de requêtes », taille de
téléchargement plafonnée."""

from __future__ import annotations

import threading
import time
from typing import Any
from urllib.parse import urlsplit

import httpx

USER_AGENT = "VeriTexte/0.2 (outil libre d'auto-verification anti-plagiat pour etudiants)"
MAX_DOWNLOAD_BYTES = 30 * 1024 * 1024
MAX_RETRY_WAIT_S = 10.0


class SourceError(Exception):
    """Erreur d'une source en ligne (réseau, réponse invalide…)."""


class RateLimited(SourceError):
    """La source refuse temporairement nos requêtes (HTTP 429/503)."""


class TooLarge(SourceError):
    pass


class Http:
    def __init__(
        self,
        *,
        transport: httpx.BaseTransport | None = None,
        timeout: httpx.Timeout | float = httpx.Timeout(15.0, connect=5.0),
        min_interval: dict[str, float] | None = None,
        default_interval: float = 0.5,
        retries: int = 2,
        sleep=time.sleep,
    ) -> None:
        self.client = httpx.Client(
            headers={"User-Agent": USER_AGENT},
            timeout=timeout,
            follow_redirects=True,
            transport=transport,
        )
        self.min_interval = min_interval or {}
        self.default_interval = default_interval
        self.retries = retries
        self._sleep = sleep
        self._next_slot: dict[str, float] = {}
        self._locks: dict[str, threading.Lock] = {}
        self._global = threading.Lock()

    def close(self) -> None:
        self.client.close()

    def _wait_turn(self, host: str) -> None:
        with self._global:
            lock = self._locks.setdefault(host, threading.Lock())
        with lock:
            now = time.monotonic()
            slot = self._next_slot.get(host, 0.0)
            if slot > now:
                self._sleep(slot - now)
            self._next_slot[host] = time.monotonic() + self.min_interval.get(host, self.default_interval)

    def _request(self, method: str, url: str, **kwargs) -> httpx.Response:
        host = urlsplit(url).hostname or ""
        for attempt in range(self.retries + 1):
            self._wait_turn(host)
            try:
                response = self.client.request(method, url, **kwargs)
            except httpx.TimeoutException as exc:
                # Un site qui ne répond pas : inutile d'insister.
                raise SourceError(f"{host} ne répond pas (délai dépassé)") from exc
            except httpx.HTTPError as exc:
                if attempt < self.retries:
                    continue
                raise SourceError(f"{host} injoignable ({type(exc).__name__})") from exc
            if response.status_code in (429, 503):
                if attempt < self.retries:
                    wait = _retry_after(response) or 2.0 * (attempt + 1)
                    self._sleep(min(wait, MAX_RETRY_WAIT_S))
                    continue
                raise RateLimited(f"{host} : trop de requêtes, réessayez plus tard")
            if response.status_code >= 400:
                raise SourceError(f"{host} : erreur HTTP {response.status_code}")
            return response
        raise SourceError(f"{host} : échec")  # pragma: no cover

    def get_json(self, url: str, **kwargs) -> Any:
        response = self._request("GET", url, **kwargs)
        try:
            return response.json()
        except ValueError as exc:
            raise SourceError(f"{urlsplit(url).hostname} : réponse illisible") from exc

    def get_text(self, url: str, **kwargs) -> str:
        return self._request("GET", url, **kwargs).text

    def download(self, url: str, max_bytes: int = MAX_DOWNLOAD_BYTES, **kwargs) -> tuple[bytes, str]:
        """Télécharge en flux, en s'arrêtant si le fichier dépasse `max_bytes`."""
        host = urlsplit(url).hostname or ""
        self._wait_turn(host)
        try:
            with self.client.stream("GET", url, **kwargs) as response:
                if response.status_code in (429, 503):
                    raise RateLimited(f"{host} : trop de requêtes, réessayez plus tard")
                if response.status_code >= 400:
                    raise SourceError(f"{host} : erreur HTTP {response.status_code}")
                declared = response.headers.get("content-length", "")
                if declared.isdigit() and int(declared) > max_bytes:
                    raise TooLarge(f"{host} : document trop lourd")
                data = bytearray()
                for chunk in response.iter_bytes():
                    data += chunk
                    if len(data) > max_bytes:
                        raise TooLarge(f"{host} : document trop lourd")
                return bytes(data), response.headers.get("content-type", "")
        except httpx.HTTPError as exc:
            raise SourceError(f"{host} injoignable ({type(exc).__name__})") from exc


def _retry_after(response: httpx.Response) -> float | None:
    value = response.headers.get("retry-after", "")
    try:
        return float(value)
    except ValueError:
        return None
