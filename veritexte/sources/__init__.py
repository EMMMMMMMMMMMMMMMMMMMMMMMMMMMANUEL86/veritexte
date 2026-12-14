"""Recherche de sources en ligne (Wikipédia, HAL, OpenAlex, CORE, arXiv)."""

from .base import Candidate, Provider
from .http import Http, RateLimited, SourceError
from .providers import ALL_PROVIDERS, HOST_INTERVALS


def default_providers(names: list[str] | None = None) -> list[Provider]:
    names = names or list(ALL_PROVIDERS)
    unknown = [n for n in names if n not in ALL_PROVIDERS]
    if unknown:
        raise ValueError(f"Sources inconnues : {', '.join(unknown)}. Disponibles : {', '.join(ALL_PROVIDERS)}")
    return [ALL_PROVIDERS[n]() for n in names]


def default_http(**kwargs) -> Http:
    return Http(min_interval=HOST_INTERVALS, **kwargs)


__all__ = [
    "ALL_PROVIDERS", "Candidate", "Http", "Provider", "RateLimited", "SourceError",
    "default_http", "default_providers",
]
