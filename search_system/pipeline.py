"""Конвейер: формулировки темы → поиск → дедупликация → расширение → ранжирование."""
from __future__ import annotations

import logging
import re
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from typing import Callable, Iterable

from .models import Record, Result, Variant
from .processing import deduplicate
from .ranking import cluster, expansion_terms, rank
from .sources import SOURCES
from .textutil import has_cyrillic, query_terms
from .translate import translate_ru_en

log = logging.getLogger(__name__)


def make_variant(phrase: str) -> Variant:
    phrase = re.sub(r'["()]', " ", phrase)
    phrase = re.sub(r"\s+", " ", phrase).strip()
    terms = query_terms(phrase) or re.findall(r"\w+", phrase.lower())
    return Variant(phrase=phrase, terms=terms)


def build_variants(query: str, extra: Iterable[str], translate: bool, email: str | None,
                   say: Callable[[str], None]) -> tuple[list[Variant], str | None]:
    variants = [make_variant(query)]
    translation = None
    extra = [e for e in extra if e and e.strip()]
    has_latin_variant = any(not has_cyrillic(e) for e in extra)
    if translate and has_cyrillic(query) and not has_latin_variant:
        translation = translate_ru_en(query, email)
        if translation:
            say(f"Перевод темы: {translation}")
            extra.append(translation)
        else:
            say("Перевод недоступен: ищу по исходной формулировке "
                "(можно задать английскую вручную).")
    seen = {variants[0].phrase.lower()}
    for e in extra:
        v = make_variant(e)
        if v.terms and v.phrase.lower() not in seen:
            variants.append(v)
            seen.add(v.phrase.lower())
    return variants, translation


def _collect(sources, variants, limit, year_from, year_to, say) -> list[Record]:
    tasks = [(s, v) for s in sources for v in variants]

    def one(task):
        src, v = task
        try:
            found = src.search(v, limit, year_from, year_to)
            say(f"{src.name} [{v.phrase}]: найдено {len(found)}")
            return found
        except Exception as exc:  # одна база не должна ронять весь поиск
            say(f"{src.name}: сбой ({exc})")
            return []

    with ThreadPoolExecutor(max_workers=max(1, len(tasks))) as pool:
        return [r for chunk in pool.map(one, tasks) for r in chunk]


def run(query: str, sources=("openalex", "crossref", "arxiv", "pubmed"),
        limit: int = 50, year_from: int | None = None, year_to: int | None = None,
        expand: bool = True, semantic: bool = False, n_clusters: int = 4,
        email: str | None = None, progress: Callable[[str], None] | None = None,
        extra_variants: Iterable[str] = (), translate: bool = True, strict: bool = True,
        _prefetched: list[Record] | None = None) -> Result:
    """Полный цикл подбора литературы по теме.

    extra_variants — свои формулировки темы (например, английские синонимы);
    translate — автоматически переводить русскую тему на английский;
    strict — оставлять только работы, где есть ВСЕ слова темы (или фраза целиком).
    """
    def say(msg: str) -> None:
        log.info(msg)
        if progress:
            progress(msg)

    variants, translation = build_variants(query, extra_variants, translate, email, say)
    srcs = [SOURCES[s](email=email) for s in sources]
    say("Поиск по базам: " + " | ".join(v.phrase for v in variants))
    records = deduplicate(_prefetched if _prefetched is not None
                          else _collect(srcs, variants, limit, year_from, year_to, say))
    extras: list[str] = []

    if expand and len(records) >= 5:
        rank(records, variants)  # предварительные оценки (нужны для отбора примеров)
        extras = expansion_terms(records, variants)
        if extras and _prefetched is None:
            say("Уточнение внутри темы: " + ", ".join(extras))
            v2 = []
            for v in variants:  # слова расширения только того же алфавита, что и формулировка
                e = [x for x in extras if has_cyrillic(x) == has_cyrillic(v.phrase)]
                if e:
                    v2.append(replace(v, extras=e))
            if v2:
                records = deduplicate(records + _collect(srcs, v2, limit, year_from, year_to, say))

    say("Ранжирование и разбиение на подтемы…")
    ranked = rank(records, variants, semantic=semantic)
    note = ""
    if strict and ranked:
        kept = [r for r in ranked if r.coverage >= 1.0 or r.phrase_hit]
        if len(kept) >= 3:
            if len(kept) < len(ranked):
                note = f"Отброшено {len(ranked) - len(kept)} работ без полной темы."
            ranked = kept
        else:
            note = "Строгий отбор оставил слишком мало работ — показаны все найденные."
    labels = cluster(ranked, n_clusters)
    params = dict(year_from=year_from, year_to=year_to, limit=limit, expand=expand,
                  semantic=semantic, strict=strict, translate=translate)
    return Result(query, variants, extras, ranked, labels, translation, note, params)
