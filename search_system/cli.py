from __future__ import annotations

import argparse
import logging
import sys

from .pipeline import run
from .report import save
from .sources import SOURCES


def main(argv=None):
    p = argparse.ArgumentParser(
        prog="abstract_search",
        description="Интеллектуальный подбор публикаций из реферативных баз")
    p.add_argument("query", nargs="?",
                   help="тема целиком, например: 'конный спорт' или 'equestrian sport' "
                        "(без аргументов открывается графический интерфейс)")
    p.add_argument("--gui", action="store_true", help="открыть графический интерфейс")
    p.add_argument("-v", "--variant", action="append", default=[],
                   help="другая формулировка темы (можно несколько раз), напр. -v 'horse riding'")
    p.add_argument("--no-translate", action="store_true",
                   help="не переводить русскую тему на английский автоматически")
    p.add_argument("--loose", action="store_true",
                   help="не отбрасывать работы, где есть не все слова темы")
    p.add_argument("-s", "--sources", nargs="+", default=list(SOURCES), choices=list(SOURCES))
    p.add_argument("-n", "--limit", type=int, default=50, help="записей с каждой базы")
    p.add_argument("--from-year", type=int)
    p.add_argument("--to-year", type=int)
    p.add_argument("--top", type=int, default=20, help="сколько работ показать в отчёте")
    p.add_argument("--no-expand", action="store_true", help="не уточнять запрос")
    p.add_argument("--semantic", action="store_true",
                   help="семантическое ранжирование (нужен sentence-transformers)")
    p.add_argument("--clusters", type=int, default=4)
    p.add_argument("--email", help="e-mail для «вежливого» пула API (рекомендуется)")
    p.add_argument("--no-history", action="store_true", help="не сохранять запрос в историю (БД SQLite)")
    p.add_argument("-o", "--out", default="results/report", help="префикс выходных файлов")
    argv = sys.argv[1:] if argv is None else argv
    args = p.parse_args(argv)
    if args.gui or not args.query:
        try:
            from .gui import main as gui_main
        except ImportError as exc:
            sys.exit(f"tkinter недоступен ({exc}). В Ubuntu/Debian: sudo apt install python3-tk")
        return gui_main()

    logging.basicConfig(level=logging.INFO, format="%(message)s")
    res = run(args.query, args.sources, args.limit, args.from_year, args.to_year,
              not args.no_expand, args.semantic, args.clusters, args.email,
              extra_variants=args.variant, translate=not args.no_translate,
              strict=not args.loose)
    paths = save(res, args.out, args.top)
    if not args.no_history and res.records:
        from .storage import Storage
        print(f"Сохранено в историю: запрос №{Storage().save_result(res)}")

    print(f"\nФормулировки темы: {' | '.join(v.phrase for v in res.variants)}")
    print(f"Уникальных работ: {len(res.records)}  {res.note}")
    if res.expansion_terms:
        print("Уточнение внутри темы:", ", ".join(res.expansion_terms))
    for i, r in enumerate(res.records[:args.top], 1):
        total = len(r.matched) + len(r.missing)
        print(f"{i:>2}. [{r.score:.2f}] {r.title} ({r.year}, {r.source}) "
              f"слова {len(r.matched)}/{total}{' · фраза' if r.phrase_hit else ''}")
        if r.link:
            print(f"      {r.link}")
    print("\nСохранено:", *map(str, paths), sep="\n  ")


if __name__ == "__main__":
    main()
