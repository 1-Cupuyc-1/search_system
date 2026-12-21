"""Дедупликация записей, пришедших из разных баз."""
from __future__ import annotations

import re

from .models import Record


def _norm_title(title: str) -> str:
    return re.sub(r"[\W_]+", "", title.lower())


def _norm_doi(doi: str | None) -> str | None:
    if not doi:
        return None
    return re.sub(r"^https?://(dx\.)?doi\.org/", "", doi.strip().lower())


def deduplicate(records: list[Record]) -> list[Record]:
    """Объединяет дубли по DOI, затем по нормализованному заголовку.

    При слиянии сохраняется самый длинный реферат, максимум цитирований,
    а в поле source перечисляются все базы, где найдена работа.
    """
    by_key: dict[str, Record] = {}
    doi_to_key: dict[str, str] = {}
    for r in records:
        doi = _norm_doi(r.doi)
        title_key = "t:" + _norm_title(r.title)
        key = doi_to_key.get(doi) if doi else None
        key = key or (by_key and title_key in by_key and title_key) or None
        if key is None:
            key = title_key
            by_key[key] = r
        else:
            base = by_key[key]
            if len(r.abstract) > len(base.abstract):
                base.abstract = r.abstract
            base.citations = max(base.citations, r.citations)
            base.doi = base.doi or r.doi
            base.year = base.year or r.year
            base.url = base.url or r.url
            base.authors = base.authors or r.authors
            for s in r.source.split("+"):
                if s not in base.source.split("+"):
                    base.source += "+" + s
        if doi:
            doi_to_key[doi] = key
    return list(by_key.values())
