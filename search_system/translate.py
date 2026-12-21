"""Перевод русской темы на английский (базы в основном англоязычные).

Используется бесплатный API MyMemory (ключ не нужен). Если перевод недоступен,
поиск идёт по исходной формулировке; свои формулировки можно задать вручную
(поле «Другие формулировки» в GUI или --variant в консоли).
"""
from __future__ import annotations

import requests

from .textutil import has_cyrillic

URL = "https://api.mymemory.translated.net/get"


def translate_ru_en(text: str, email: str | None = None, timeout: int = 15) -> str | None:
    params = {"q": text, "langpair": "ru|en"}
    if email:
        params["de"] = email
    try:
        r = requests.get(URL, params=params, timeout=timeout)
        r.raise_for_status()
        data = r.json()
    except (requests.RequestException, ValueError):
        return None
    if str(data.get("responseStatus")) != "200":
        return None
    out = ((data.get("responseData") or {}).get("translatedText") or "").strip()
    if not out or has_cyrillic(out) or "MYMEMORY" in out.upper():
        return None
    return out
