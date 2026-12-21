"""Экспорт результатов: CSV, JSON, Markdown."""
from __future__ import annotations

import csv
import json
from dataclasses import asdict
from pathlib import Path

from .models import Result


def save(result: Result, prefix: str, top: int = 20) -> list[Path]:
    base = Path(prefix)
    base.parent.mkdir(parents=True, exist_ok=True)
    rows = result.records
    forms = [v.phrase for v in result.variants]

    p_csv = base.with_suffix(".csv")
    with p_csv.open("w", newline="", encoding="utf-8-sig") as f:
        w = csv.writer(f)
        w.writerow(["rank", "score", "title", "authors", "year", "link", "doi", "source",
                    "citations", "topic", "phrase_found", "matched_terms", "missing_terms",
                    "keywords"])
        for i, r in enumerate(rows, 1):
            w.writerow([i, f"{r.score:.3f}", r.title, "; ".join(r.authors), r.year, r.link,
                        r.doi, r.source, r.citations, r.cluster + 1, int(r.phrase_hit),
                        ", ".join(r.matched), ", ".join(r.missing), ", ".join(r.keywords)])

    p_json = base.with_suffix(".json")
    p_json.write_text(json.dumps(
        {"query": result.query, "formulations": forms, "expansion": result.expansion_terms,
         "topics": result.cluster_labels,
         "records": [{**asdict(r), "link": r.link} for r in rows]},
        ensure_ascii=False, indent=2), encoding="utf-8")

    p_md = base.with_suffix(".md")
    lines = [f"# Подбор литературы: {result.query}", "",
             "Формулировки темы: " + " | ".join(forms), ""]
    if result.expansion_terms:
        lines += [f"Уточнение внутри темы: {', '.join(result.expansion_terms)}", ""]
    if result.note:
        lines += [result.note, ""]
    lines += [f"Найдено уникальных работ: {len(rows)}", "", "## Подтемы", ""]
    for c, label in sorted(result.cluster_labels.items()):
        n = sum(1 for r in rows if r.cluster == c)
        lines.append(f"- **{c + 1}.** {label} ({n})")
    lines += ["", f"## Топ-{min(top, len(rows))}", ""]
    for i, r in enumerate(rows[:top], 1):
        title = f"[{r.title}]({r.link})" if r.link else r.title
        snippet = r.abstract[:300].rsplit(" ", 1)[0] + "…" if len(r.abstract) > 300 else r.abstract
        total = len(r.matched) + len(r.missing)
        lines += [f"{i}. {title}",
                  f"   {', '.join(r.authors[:3])} · {r.year or 'н/д'} · {r.source} · "
                  f"цит.: {r.citations} · оценка {r.score:.2f}",
                  f"   Тема: фраза {'найдена' if r.phrase_hit else 'не найдена'}, "
                  f"слова {len(r.matched)}/{total}",
                  f"   _{snippet}_", ""]
    p_md.write_text("\n".join(lines), encoding="utf-8")
    return [p_md, p_csv, p_json]
