from __future__ import annotations

from dataclasses import dataclass, field


@dataclass
class Variant:
    """Одна формулировка темы (например, русская или английская).

    Тема всегда ищется как целое: фраза + ВСЕ её слова одновременно (AND).
    extras — слова расширения; они только сужают поиск внутри темы
    и никогда не заменяют слова самой темы.
    """
    phrase: str
    terms: list[str]
    extras: list[str] = field(default_factory=list)


@dataclass
class Record:
    """Одна публикация из реферативной базы."""
    title: str
    abstract: str
    authors: list[str] = field(default_factory=list)
    year: int | None = None
    doi: str | None = None
    url: str | None = None
    source: str = ""
    citations: int = 0
    keywords: list[str] = field(default_factory=list)
    matched: list[str] = field(default_factory=list)   # слова темы, найденные в тексте
    missing: list[str] = field(default_factory=list)   # слова темы, которых в тексте нет
    coverage: float = 0.0                              # доля слов темы (лучшая формулировка)
    phrase_hit: bool = False                           # тема найдена как фраза целиком
    score: float = 0.0
    cluster: int = -1

    @property
    def text(self) -> str:
        return f"{self.title}. {self.abstract}"

    @property
    def link(self) -> str | None:
        """Ссылка на работу: URL из базы или ссылка через DOI."""
        if self.url:
            return self.url
        if self.doi:
            return "https://doi.org/" + self.doi
        return None


@dataclass
class Result:
    query: str
    variants: list[Variant]
    expansion_terms: list[str]
    records: list[Record]
    cluster_labels: dict[int, str]
    translation: str | None = None
    note: str = ""
    params: dict = field(default_factory=dict)  # параметры запроса (для истории)
