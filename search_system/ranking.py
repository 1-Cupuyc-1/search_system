"""Ранжирование с сохранением смысла темы, расширение запроса, кластеры."""
from __future__ import annotations

import math
import re
from functools import lru_cache

import numpy as np
from sklearn.cluster import KMeans
from sklearn.feature_extraction.text import TfidfVectorizer
from sklearn.metrics.pairwise import cosine_similarity

from .models import Record, Variant
from .textutil import STOP_WORDS, phrase_regex, stem, word_regex

_VEC_STOP = [w for w in STOP_WORDS if re.fullmatch(r"[^\W\d_]{3,}", w)]
GENERIC = frozenset("study using based results analysis paper approach method methods review use used "
                    "new model data case effect effects".split())


def _vectorizer(min_len: int = 3, ngram=(1, 2), **kw) -> TfidfVectorizer:
    return TfidfVectorizer(stop_words=_VEC_STOP, ngram_range=ngram, sublinear_tf=True,
                           token_pattern=rf"(?u)\b[^\W\d_]{{{min_len},}}\b", **kw)


def _stem_analyzer(ngram_max: int = 2):
    """Токены → основы слов (+ биграммы): «конным спортом» ≈ «конный спорт»."""
    def analyzer(doc: str) -> list[str]:
        toks = [stem(w) for w in re.findall(r"[^\W\d_]{3,}", doc.lower()) if w not in STOP_WORDS]
        grams = list(toks)
        if ngram_max >= 2:
            grams += [a + " " + b for a, b in zip(toks, toks[1:])]
        return grams
    return analyzer


def topic_text(variants: list[Variant]) -> str:
    return " ".join(v.phrase for v in variants)


# ------------------------------------------------- смысл темы как целое
def analyze(text: str, variants: list[Variant]) -> tuple[list[str], list[str], float, bool]:
    """Возвращает (найденные слова, ненайденные слова, покрытие, найдена ли фраза).

    Считается по лучшей из формулировок: работа на английском не наказывается
    за отсутствие русских слов темы и наоборот.
    """
    best: tuple[list[str], list[str], float] | None = None
    phrase = False
    for v in variants:
        if not v.terms:
            continue
        matched = [t for t in v.terms if word_regex(t).search(text)]
        cov = len(matched) / len(v.terms)
        if best is None or (cov, len(matched)) > (best[2], len(best[0])):
            best = (matched, [t for t in v.terms if t not in matched], cov)
        if phrase_regex(tuple(v.terms)).search(text):
            phrase = True
    if best is None:
        return [], [], 0.0, False
    return best[0], best[1], best[2], phrase


# ------------------------------------------------- релевантность
@lru_cache(maxsize=1)
def _model():
    try:
        from sentence_transformers import SentenceTransformer
    except ImportError as exc:  # pragma: no cover
        raise RuntimeError("Для --semantic установите: pip install sentence-transformers") from exc
    return SentenceTransformer("paraphrase-multilingual-MiniLM-L12-v2")


def _semantic_sims(docs: list[str], phrases: list[str]) -> np.ndarray:
    """Смысловая близость к теме целиком (фраза кодируется как единое предложение)."""
    m = _model()
    d = m.encode(docs, normalize_embeddings=True)
    q = m.encode(phrases, normalize_embeddings=True)
    return (d @ q.T).max(axis=1)


def _minmax(x: np.ndarray) -> np.ndarray:
    rng = x.max() - x.min()
    return (x - x.min()) / rng if rng > 0 else np.zeros_like(x)


def relevance(records: list[Record], variants: list[Variant], feedback_k: int = 5,
              semantic: bool = False):
    """TF-IDF (слова и биграммы) + обратная связь Rocchio (+ эмбеддинги)."""
    docs = [r.text for r in records]
    vec = TfidfVectorizer(analyzer=_stem_analyzer(), sublinear_tf=True)
    D = vec.fit_transform(docs)
    q = vec.transform([topic_text(variants)]).toarray()
    sims = cosine_similarity(q, D).ravel()
    if feedback_k and len(records) > feedback_k and sims.max() > 0:
        top = np.argsort(-sims)[:feedback_k]
        centroid = np.asarray(D[top].mean(axis=0))
        sims = cosine_similarity(q + 0.75 * centroid, D).ravel()
    if semantic:
        sims = 0.5 * _minmax(sims) + 0.5 * _minmax(
            _semantic_sims(docs, [v.phrase for v in variants]))
    return sims, vec, D


def rank(records: list[Record], variants: list[Variant], *, semantic: bool = False,
         feedback_k: int = 5, w_rel: float = 0.55, w_phrase: float = 0.15,
         w_year: float = 0.1, w_cit: float = 0.2) -> list[Record]:
    """Оценка = релевантность × покрытие темы + бонус за фразу + новизна + цитируемость.

    Работа, где найдено лишь одно слово из темы («спорт» без «конный»),
    получает сильный штраф, а работа с фразой целиком — бонус.
    """
    if not records:
        return []
    sims, _vec, _D = relevance(records, variants, feedback_k, semantic)
    rel = _minmax(sims)

    cov = np.zeros(len(records))
    phr = np.zeros(len(records))
    for i, r in enumerate(records):
        r.matched, r.missing, r.coverage, r.phrase_hit = analyze(r.text, variants)
        cov[i], phr[i] = r.coverage, float(r.phrase_hit)

    years = [r.year for r in records if r.year]
    if years and max(years) > min(years):
        lo, hi = min(years), max(years)
        rec = np.array([((r.year or lo) - lo) / (hi - lo) for r in records])
    else:
        rec = np.zeros(len(records))

    cits = np.array([math.log1p(r.citations) for r in records])
    cit = cits / cits.max() if cits.max() > 0 else np.zeros(len(records))
    if cits.max() == 0:
        w_rel, w_cit = w_rel + w_cit, 0.0

    total = w_rel * rel * (0.25 + 0.75 * cov) + w_phrase * phr + w_year * rec + w_cit * cit
    kv = _vectorizer(min_len=4, ngram=(1, 1))  # ключевые слова — в читаемой (не стеммированной) форме
    K = kv.fit_transform([r.text for r in records])
    terms = np.array(kv.get_feature_names_out())
    for i, r in enumerate(records):
        r.score = float(total[i])
        row = K[i].toarray().ravel()
        r.keywords = [t for t in terms[np.argsort(-row)[:4]] if t not in GENERIC]
    return sorted(records, key=lambda r: r.score, reverse=True)


# ------------------------------------------------- расширение запроса
def expansion_terms(records: list[Record], variants: list[Variant], top_k: int = 5,
                    n_terms: int = 5) -> list[str]:
    """Термины расширения берутся только из работ, которые уже соответствуют теме целиком."""
    if len(records) < 5:
        return []
    pool = [r for r in records if r.coverage >= 1.0 or r.phrase_hit]
    if len(pool) < 3:
        pool = records
    top_k = min(len(pool), max(3, min(top_k, len(pool) // 4)))
    ordered = sorted(pool, key=lambda r: r.score, reverse=True)[:top_k]
    vec = _vectorizer(min_len=4, ngram=(1, 1))
    try:
        D = vec.fit_transform([r.text for r in ordered])
    except ValueError:
        return []
    weights = np.asarray(D.mean(axis=0)).ravel()
    terms = vec.get_feature_names_out()
    q_stems = {stem(t) for v in variants for t in v.terms}
    out: list[str] = []
    for i in np.argsort(-weights):
        t = str(terms[i])
        if t in GENERIC or stem(t) in q_stems or any(t.startswith(s) for s in q_stems if len(s) >= 4):
            continue
        out.append(t)
        if len(out) == n_terms:
            break
    return out


# ------------------------------------------------- подтемы
def cluster(records: list[Record], n_clusters: int = 4) -> dict[int, str]:
    """KMeans по TF-IDF; подпись кластера — топ-термы его центроида."""
    k = min(n_clusters, len(records) // 3)
    if k < 2:
        for r in records:
            r.cluster = 0
        return {0: "все результаты"} if records else {}
    vec = _vectorizer(min_len=4, ngram=(1, 1), max_df=0.8)
    D = vec.fit_transform([r.text for r in records])
    km = KMeans(n_clusters=k, n_init=10, random_state=42).fit(D)
    terms = vec.get_feature_names_out()
    labels = {c: ", ".join(terms[np.argsort(-km.cluster_centers_[c])[:3]]) for c in range(k)}
    for r, c in zip(records, km.labels_):
        r.cluster = int(c)
    return labels
