"""Обработка текста: стоп-слова, стемминг (рус./англ.), регулярки слов и фраз."""
from __future__ import annotations

import re
from functools import lru_cache

from sklearn.feature_extraction.text import ENGLISH_STOP_WORDS

RU_STOP = frozenset("""и в во не что он на я с со как а то все она так его но да ты к у же вы за бы по
только ее мне было вот от меня еще нет о из ему теперь когда даже ну вдруг ли если уже или ни быть был
него до вас нибудь опять уж вам ведь там потом себя ничего ей может они тут где есть надо ней для мы
тебя их чем была сам чтоб без будто чего раз тоже себе под будет ж тогда кто этот того потому этого
какой совсем ним здесь этом один почти мой тем чтобы нее сейчас были куда зачем всех никогда можно при
наконец два об другой хоть после над больше тот через эти нас про всего них какая много разве три эту
моя впрочем хорошо свою этой перед иногда лучше чуть том нельзя такой им более всегда конечно всю между""".split())

STOP_WORDS = ENGLISH_STOP_WORDS | RU_STOP

_RU_ENDINGS = sorted(
    "ыми ими ами ями ого его ому ему ая яя ое ее ые ие ый ий ой ым им ом ем ую юю ых их ах ях ов ев ей ам ям "
    "а я о е ы и у ю ь й".split(), key=len, reverse=True)
_CYR = re.compile("[а-яё]", re.I)


def has_cyrillic(text: str) -> bool:
    return bool(_CYR.search(text))


def query_terms(phrase: str) -> list[str]:
    """Значимые слова темы (без стоп-слов и повторов, порядок сохраняется)."""
    out: list[str] = []
    for w in re.findall(r"[^\W\d_]{2,}", phrase.lower()):
        if w not in STOP_WORDS and w not in out:
            out.append(w)
    return out


def stem(word: str) -> str:
    """Лёгкий стеммер: конный/конного/конным → «конн»; networks → «network»."""
    w = word.lower().replace("ё", "е")
    if has_cyrillic(w):
        for end in _RU_ENDINGS:
            if w.endswith(end) and len(w) - len(end) >= 3:
                return w[: -len(end)]
        return w
    if len(w) > 6:
        return w[:-2]
    if len(w) > 4:
        return w[:-1]
    return w


def _pat(term: str) -> str:
    return re.escape(stem(term)).replace("е", "[её]") + r"\w*"


@lru_cache(maxsize=512)
def word_regex(term: str) -> "re.Pattern[str]":
    return re.compile(r"\b" + _pat(term), re.I)


@lru_cache(maxsize=512)
def phrase_regex(terms: tuple[str, ...]) -> "re.Pattern[str]":
    """Слова темы подряд (допускается одно слово между ними): «конный спорт»,
    «конным видом спорта», «equestrian sport»."""
    sep = r"[\s\-]+(?:\w+[\s\-]+)?"
    return re.compile(r"\b" + sep.join(_pat(t) for t in terms), re.I)
