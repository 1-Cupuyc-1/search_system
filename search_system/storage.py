"""Локальная история запросов в базе данных SQLite (стандартный модуль sqlite3).

Схема в третьей нормальной форме: запросы, их формулировки и подтемы; публикации,
авторы и базы-источники хранятся один раз и связываются с запросами таблицей result.
Сохранение выполняется одной транзакцией: при сбое запись не создаётся частично.
"""
from __future__ import annotations

import os
import sqlite3
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path

from .models import Record, Result
from .pipeline import make_variant
from .processing import _norm_doi, _norm_title
from .ranking import analyze
from .textutil import has_cyrillic

SCHEMA = """
CREATE TABLE IF NOT EXISTS query (
    id               INTEGER PRIMARY KEY AUTOINCREMENT,
    text             TEXT    NOT NULL,
    created_at       TEXT    NOT NULL,
    year_from        INTEGER,
    year_to          INTEGER,
    per_source_limit INTEGER NOT NULL,
    expand           INTEGER NOT NULL CHECK (expand    IN (0, 1)),
    semantic         INTEGER NOT NULL CHECK (semantic  IN (0, 1)),
    strict           INTEGER NOT NULL CHECK (strict    IN (0, 1)),
    translate        INTEGER NOT NULL CHECK (translate IN (0, 1)),
    expansion_terms  TEXT
);
CREATE TABLE IF NOT EXISTS formulation (
    id       INTEGER PRIMARY KEY AUTOINCREMENT,
    query_id INTEGER NOT NULL REFERENCES query(id) ON DELETE CASCADE,
    phrase   TEXT    NOT NULL,
    language TEXT    NOT NULL CHECK (language IN ('ru', 'en')),
    origin   TEXT    NOT NULL CHECK (origin IN ('main', 'manual', 'translation'))
);
CREATE TABLE IF NOT EXISTS publication (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    fingerprint TEXT    NOT NULL UNIQUE,
    title       TEXT    NOT NULL,
    abstract    TEXT    NOT NULL,
    year        INTEGER,
    doi         TEXT,
    url         TEXT,
    citations   INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS author (
    id   INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL UNIQUE
);
CREATE TABLE IF NOT EXISTS publication_author (
    publication_id INTEGER NOT NULL REFERENCES publication(id) ON DELETE CASCADE,
    author_id      INTEGER NOT NULL REFERENCES author(id)      ON DELETE CASCADE,
    author_order   INTEGER NOT NULL,
    PRIMARY KEY (publication_id, author_id)
);
CREATE TABLE IF NOT EXISTS source (
    id   INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL UNIQUE
);
CREATE TABLE IF NOT EXISTS publication_source (
    publication_id INTEGER NOT NULL REFERENCES publication(id) ON DELETE CASCADE,
    source_id      INTEGER NOT NULL REFERENCES source(id)      ON DELETE CASCADE,
    PRIMARY KEY (publication_id, source_id)
);
CREATE TABLE IF NOT EXISTS subtopic (
    id       INTEGER PRIMARY KEY AUTOINCREMENT,
    query_id INTEGER NOT NULL REFERENCES query(id) ON DELETE CASCADE,
    number   INTEGER NOT NULL,
    label    TEXT    NOT NULL,
    UNIQUE (query_id, number)
);
CREATE TABLE IF NOT EXISTS result (
    query_id       INTEGER NOT NULL REFERENCES query(id)       ON DELETE CASCADE,
    publication_id INTEGER NOT NULL REFERENCES publication(id) ON DELETE CASCADE,
    subtopic_id    INTEGER REFERENCES subtopic(id) ON DELETE SET NULL,
    rank_no        INTEGER NOT NULL,
    score          REAL    NOT NULL,
    coverage       REAL    NOT NULL,
    phrase_hit     INTEGER NOT NULL CHECK (phrase_hit IN (0, 1)),
    keywords       TEXT,
    PRIMARY KEY (query_id, publication_id)
);
CREATE INDEX IF NOT EXISTS idx_result_query ON result(query_id, rank_no);
"""


def default_path() -> Path:
    env = os.environ.get("ABSTRACT_SEARCH_DB")
    return Path(env) if env else Path.home() / ".abstract_search" / "history.db"


def fingerprint(r: Record) -> str:
    """Ключ публикации: DOI, а при его отсутствии — нормализованное название."""
    doi = _norm_doi(r.doi)
    return "doi:" + doi if doi else "t:" + _norm_title(r.title)


class Storage:
    def __init__(self, path: str | Path | None = None):
        self.path = Path(path) if path else default_path()
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self._connect() as conn:
            conn.executescript(SCHEMA)

    @contextmanager
    def _connect(self):
        conn = sqlite3.connect(self.path)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON")
        try:
            with conn:  # транзакция: commit при успехе, rollback при исключении
                yield conn
        finally:
            conn.close()

    # ------------------------------------------------------------ запись
    def save_result(self, res: Result) -> int:
        p = res.params
        with self._connect() as c:
            qid = c.execute(
                "INSERT INTO query (text, created_at, year_from, year_to, per_source_limit,"
                " expand, semantic, strict, translate, expansion_terms)"
                " VALUES (?,?,?,?,?,?,?,?,?,?)",
                (res.query, datetime.now().isoformat(timespec="seconds"),
                 p.get("year_from"), p.get("year_to"), p.get("limit", 50),
                 int(p.get("expand", True)), int(p.get("semantic", False)),
                 int(p.get("strict", True)), int(p.get("translate", True)),
                 ", ".join(res.expansion_terms) or None)).lastrowid

            for i, v in enumerate(res.variants):
                origin = "main" if i == 0 else ("translation" if v.phrase == res.translation else "manual")
                c.execute("INSERT INTO formulation (query_id, phrase, language, origin) VALUES (?,?,?,?)",
                          (qid, v.phrase, "ru" if has_cyrillic(v.phrase) else "en", origin))

            sub_ids = {}
            for number, label in sorted(res.cluster_labels.items()):
                sub_ids[number] = c.execute(
                    "INSERT INTO subtopic (query_id, number, label) VALUES (?,?,?)",
                    (qid, number, label)).lastrowid

            for rank_no, r in enumerate(res.records, 1):
                pid = self._upsert_publication(c, r)
                c.execute(
                    "INSERT OR IGNORE INTO result (query_id, publication_id, subtopic_id, rank_no,"
                    " score, coverage, phrase_hit, keywords) VALUES (?,?,?,?,?,?,?,?)",
                    (qid, pid, sub_ids.get(r.cluster), rank_no, r.score, r.coverage,
                     int(r.phrase_hit), ", ".join(r.keywords) or None))
        return qid

    @staticmethod
    def _upsert_publication(c, r: Record) -> int:
        fp = fingerprint(r)
        row = c.execute("SELECT id, abstract FROM publication WHERE fingerprint=?", (fp,)).fetchone()
        if row:
            pid = row["id"]
            abstract = r.abstract if len(r.abstract) > len(row["abstract"]) else row["abstract"]
            c.execute("UPDATE publication SET citations=MAX(citations, ?), abstract=?,"
                      " year=COALESCE(year, ?), url=COALESCE(url, ?), doi=COALESCE(doi, ?) WHERE id=?",
                      (r.citations, abstract, r.year, r.url, r.doi, pid))
        else:
            pid = c.execute(
                "INSERT INTO publication (fingerprint, title, abstract, year, doi, url, citations)"
                " VALUES (?,?,?,?,?,?,?)",
                (fp, r.title, r.abstract, r.year, r.doi, r.url, r.citations)).lastrowid
        for order, name in enumerate(r.authors):
            c.execute("INSERT OR IGNORE INTO author (name) VALUES (?)", (name,))
            aid = c.execute("SELECT id FROM author WHERE name=?", (name,)).fetchone()["id"]
            c.execute("INSERT OR IGNORE INTO publication_author (publication_id, author_id, author_order)"
                      " VALUES (?,?,?)", (pid, aid, order))
        for src in filter(None, r.source.split("+")):
            c.execute("INSERT OR IGNORE INTO source (name) VALUES (?)", (src,))
            sid = c.execute("SELECT id FROM source WHERE name=?", (src,)).fetchone()["id"]
            c.execute("INSERT OR IGNORE INTO publication_source (publication_id, source_id) VALUES (?,?)",
                      (pid, sid))
        return pid

    # ------------------------------------------------------------ чтение
    def list_queries(self) -> list[dict]:
        with self._connect() as c:
            rows = c.execute(
                "SELECT q.id, q.text, q.created_at, COUNT(r.publication_id) AS n_results"
                " FROM query q LEFT JOIN result r ON r.query_id = q.id"
                " GROUP BY q.id ORDER BY q.created_at DESC, q.id DESC").fetchall()
        return [dict(r) for r in rows]

    def load_result(self, query_id: int) -> Result:
        with self._connect() as c:
            q = c.execute("SELECT * FROM query WHERE id=?", (query_id,)).fetchone()
            if q is None:
                raise KeyError(f"Запрос {query_id} не найден в истории")
            forms = c.execute("SELECT phrase, origin FROM formulation WHERE query_id=? ORDER BY id",
                              (query_id,)).fetchall()
            labels = {r["number"]: r["label"] for r in c.execute(
                "SELECT number, label FROM subtopic WHERE query_id=?", (query_id,))}
            rows = c.execute(
                "SELECT p.id, p.title, p.abstract, p.year, p.doi, p.url, p.citations,"
                " r.rank_no, r.score, r.coverage, r.phrase_hit, r.keywords, s.number AS sub"
                " FROM result r JOIN publication p ON p.id = r.publication_id"
                " LEFT JOIN subtopic s ON s.id = r.subtopic_id"
                " WHERE r.query_id=? ORDER BY r.rank_no", (query_id,)).fetchall()
            variants = [make_variant(f["phrase"]) for f in forms]
            records = []
            for row in rows:
                authors = [a["name"] for a in c.execute(
                    "SELECT a.name FROM publication_author pa JOIN author a ON a.id = pa.author_id"
                    " WHERE pa.publication_id=? ORDER BY pa.author_order", (row["id"],))]
                sources = [s["name"] for s in c.execute(
                    "SELECT s.name FROM publication_source ps JOIN source s ON s.id = ps.source_id"
                    " WHERE ps.publication_id=? ORDER BY s.id", (row["id"],))]
                rec = Record(
                    title=row["title"], abstract=row["abstract"], authors=authors, year=row["year"],
                    doi=row["doi"], url=row["url"], source="+".join(sources),
                    citations=row["citations"],
                    keywords=[k for k in (row["keywords"] or "").split(", ") if k],
                    score=row["score"], cluster=row["sub"] if row["sub"] is not None else -1,
                    phrase_hit=bool(row["phrase_hit"]), coverage=row["coverage"])
                rec.matched, rec.missing, _cov, _phr = analyze(rec.text, variants)
                records.append(rec)
        translation = next((f["phrase"] for f in forms if f["origin"] == "translation"), None)
        params = dict(year_from=q["year_from"], year_to=q["year_to"], limit=q["per_source_limit"],
                      expand=bool(q["expand"]), semantic=bool(q["semantic"]),
                      strict=bool(q["strict"]), translate=bool(q["translate"]))
        terms = [t for t in (q["expansion_terms"] or "").split(", ") if t]
        return Result(q["text"], variants, terms, records, labels, translation, "", params)

    # ------------------------------------------------------------ удаление
    def delete_query(self, query_id: int) -> None:
        """Удаляет запрос каскадно (формулировки, подтемы, оценки), затем «осиротевшие»
        публикации и авторов."""
        with self._connect() as c:
            c.execute("DELETE FROM query WHERE id=?", (query_id,))
            c.execute("DELETE FROM publication WHERE id NOT IN (SELECT publication_id FROM result)")
            c.execute("DELETE FROM author WHERE id NOT IN (SELECT author_id FROM publication_author)")
