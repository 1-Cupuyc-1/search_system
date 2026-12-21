"""Коннекторы к открытым реферативным базам. Ключи API не нужны.

Тема не дробится на независимые слова: в каждую базу уходит запрос вида
«точная фраза ИЛИ все слова одновременно (AND)»; слова расширения только
сужают результат внутри темы.
"""
from __future__ import annotations

import html
import logging
import re
import time
import xml.etree.ElementTree as ET

import requests

from .models import Record, Variant

log = logging.getLogger(__name__)


def clean_text(text: str | None) -> str:
    """Убирает теги JATS/HTML и лишние пробелы."""
    if not text:
        return ""
    text = re.sub(r"<[^>]+>", " ", text)
    text = html.unescape(text)
    text = re.sub(r"\s+", " ", text).strip()
    return re.sub(r"^abstract[:.\s]+", "", text, flags=re.I)


def _q(s: str) -> str:
    return re.sub(r'["()]', " ", s).strip()


# ---------------------------------------------------------------- запросы
def openalex_query(v: Variant) -> str:
    ands = " AND ".join(v.terms)
    if v.extras:
        return f"({ands} AND ({' OR '.join(v.extras)}))"
    if len(v.terms) > 1:
        return f'"{_q(v.phrase)}" OR ({ands})'
    return ands


def crossref_query(v: Variant) -> str:
    return " ".join([_q(v.phrase), *v.extras])


def arxiv_query(v: Variant) -> str:
    ands = " AND ".join(f"all:{t}" for t in v.terms)
    if v.extras:
        return f"({ands} AND ({' OR '.join('all:' + e for e in v.extras)}))"
    if len(v.terms) > 1:
        return f'(all:"{_q(v.phrase)}" OR ({ands}))'
    return f"({ands})"


def _tiab(t: str) -> str:
    return f"{t}*[tiab]" if len(t) >= 4 else f"{t}[tiab]"


def pubmed_query(v: Variant) -> str:
    ands = " AND ".join(_tiab(t) for t in v.terms)
    if v.extras:
        return f"({ands} AND ({' OR '.join(_tiab(e) for e in v.extras)}))"
    if len(v.terms) > 1:
        return f'("{_q(v.phrase)}"[tiab] OR ({ands}))'
    return f"({ands})"


# ---------------------------------------------------------------- базы
class BaseSource:
    name = "base"

    def __init__(self, email: str | None = None, timeout: int = 30):
        self.timeout = timeout
        self.email = email
        self.session = requests.Session()
        ua = "abstract-search/1.2" + (f" (mailto:{email})" if email else "")
        self.session.headers["User-Agent"] = ua

    def _get(self, url: str, params: dict | None = None, retries: int = 3):
        for attempt in range(retries):
            try:
                r = self.session.get(url, params=params, timeout=self.timeout)
                if r.status_code == 429:
                    time.sleep(2 ** attempt)
                    continue
                r.raise_for_status()
                return r
            except requests.RequestException as exc:
                log.warning("%s: ошибка запроса (%s), попытка %d", self.name, exc, attempt + 1)
                time.sleep(1 + attempt)
        return None

    def search(self, v: Variant, limit: int = 50,
               year_from: int | None = None, year_to: int | None = None) -> list[Record]:
        raise NotImplementedError


class OpenAlex(BaseSource):
    name = "openalex"
    URL = "https://api.openalex.org/works"

    @staticmethod
    def _abstract(inv: dict | None) -> str:
        if not inv:
            return ""
        words: dict[int, str] = {}
        for word, positions in inv.items():
            for p in positions:
                words[p] = word
        return " ".join(words[i] for i in sorted(words))

    def search(self, v, limit=50, year_from=None, year_to=None):
        flt = ["has_abstract:true"]
        if year_from:
            flt.append(f"from_publication_date:{year_from}-01-01")
        if year_to:
            flt.append(f"to_publication_date:{year_to}-12-31")
        out: list[Record] = []
        page = 1
        while len(out) < limit:
            params = {"search": openalex_query(v), "filter": ",".join(flt),
                      "per-page": min(limit, 100), "page": page}
            if self.email:
                params["mailto"] = self.email
            r = self._get(self.URL, params)
            if r is None:
                break
            results = r.json().get("results", [])
            if not results:
                break
            for w in results:
                abstract = self._abstract(w.get("abstract_inverted_index"))
                if not abstract or not w.get("title"):
                    continue
                out.append(Record(
                    title=clean_text(w["title"]),
                    abstract=abstract,
                    authors=[a["author"]["display_name"] for a in w.get("authorships", [])[:8]],
                    year=w.get("publication_year"),
                    doi=(w.get("doi") or "").replace("https://doi.org/", "") or None,
                    url=w.get("doi") or w.get("id"),
                    source=self.name,
                    citations=w.get("cited_by_count") or 0,
                ))
            page += 1
        return out[:limit]


class Crossref(BaseSource):
    name = "crossref"
    URL = "https://api.crossref.org/works"

    def search(self, v, limit=50, year_from=None, year_to=None):
        flt = ["has-abstract:true"]
        if year_from:
            flt.append(f"from-pub-date:{year_from}")
        if year_to:
            flt.append(f"until-pub-date:{year_to}")
        params = {"query": crossref_query(v), "rows": min(limit, 100), "filter": ",".join(flt),
                  "select": "title,abstract,author,issued,DOI,URL,is-referenced-by-count"}
        if self.email:
            params["mailto"] = self.email
        r = self._get(self.URL, params)
        if r is None:
            return []
        out = []
        for w in r.json().get("message", {}).get("items", []):
            title = clean_text((w.get("title") or [""])[0])
            abstract = clean_text(w.get("abstract"))
            if not title or not abstract:
                continue
            parts = (w.get("issued", {}).get("date-parts") or [[None]])[0]
            out.append(Record(
                title=title, abstract=abstract,
                authors=[f"{a.get('given', '')} {a.get('family', '')}".strip()
                         for a in w.get("author", [])[:8]],
                year=parts[0] if parts else None,
                doi=w.get("DOI"), url=w.get("URL"), source=self.name,
                citations=w.get("is-referenced-by-count") or 0,
            ))
        return out


class Arxiv(BaseSource):
    name = "arxiv"
    URL = "https://export.arxiv.org/api/query"
    NS = {"a": "http://www.w3.org/2005/Atom", "x": "http://arxiv.org/schemas/atom"}

    def search(self, v, limit=50, year_from=None, year_to=None):
        if not v.terms:
            return []
        q = arxiv_query(v)
        if year_from or year_to:
            q += f" AND submittedDate:[{year_from or 1990}01010000 TO {year_to or 2100}12312359]"
        r = self._get(self.URL, {"search_query": q, "max_results": limit,
                                 "sortBy": "relevance"})
        if r is None:
            return []
        out = []
        for e in ET.fromstring(r.content).findall("a:entry", self.NS):
            title = clean_text(e.findtext("a:title", "", self.NS))
            abstract = clean_text(e.findtext("a:summary", "", self.NS))
            if not title or not abstract:
                continue
            published = e.findtext("a:published", "", self.NS)
            out.append(Record(
                title=title, abstract=abstract,
                authors=[a.findtext("a:name", "", self.NS) for a in e.findall("a:author", self.NS)][:8],
                year=int(published[:4]) if published[:4].isdigit() else None,
                doi=e.findtext("x:doi", None, self.NS),
                url=e.findtext("a:id", None, self.NS), source=self.name,
            ))
        return out


class PubMed(BaseSource):
    name = "pubmed"
    BASE = "https://eutils.ncbi.nlm.nih.gov/entrez/eutils/"

    def search(self, v, limit=50, year_from=None, year_to=None):
        if not v.terms:
            return []
        term = pubmed_query(v)
        if year_from or year_to:
            term = f"({term}) AND ({year_from or 1900}:{year_to or 3000}[dp])"
        base = {"tool": "abstract-search"}
        if self.email:
            base["email"] = self.email
        r = self._get(self.BASE + "esearch.fcgi", {**base, "db": "pubmed", "term": term,
                      "retmax": limit, "retmode": "json", "sort": "relevance"})
        if r is None:
            return []
        ids = r.json().get("esearchresult", {}).get("idlist", [])
        if not ids:
            return []
        r = self._get(self.BASE + "efetch.fcgi", {**base, "db": "pubmed",
                      "id": ",".join(ids), "retmode": "xml"})
        if r is None:
            return []
        out = []
        for art in ET.fromstring(r.content).findall(".//PubmedArticle"):
            t = art.find(".//ArticleTitle")
            title = clean_text("".join(t.itertext())) if t is not None else ""
            abstract = clean_text(" ".join("".join(a.itertext())
                                           for a in art.findall(".//Abstract/AbstractText")))
            if not title or not abstract:
                continue
            year = art.findtext(".//JournalIssue/PubDate/Year")
            if not year:
                m = re.search(r"\d{4}", art.findtext(".//JournalIssue/PubDate/MedlineDate") or "")
                year = m.group(0) if m else None
            doi = next((i.text for i in art.findall(".//ArticleId") if i.get("IdType") == "doi"), None)
            pmid = art.findtext(".//PMID")
            out.append(Record(
                title=title, abstract=abstract,
                authors=[f"{a.findtext('ForeName', '')} {a.findtext('LastName', '')}".strip()
                         for a in art.findall(".//Author")][:8],
                year=int(year) if year else None, doi=doi,
                url=f"https://pubmed.ncbi.nlm.nih.gov/{pmid}/", source=self.name,
            ))
        return out


SOURCES = {c.name: c for c in (OpenAlex, Crossref, Arxiv, PubMed)}
