"""Графический интерфейс (tkinter, входит в стандартную библиотеку Python).

Сначала показывается компактное окно: поле темы, кнопка «Поиск» и параметры.
После поиска окно разворачивается: слева подтемы, справа список работ,
внизу карточка работы с подсветкой слов запроса и кликабельной ссылкой.
"""
from __future__ import annotations

import queue
import re
import threading
import tkinter as tk
import webbrowser
from pathlib import Path
from tkinter import filedialog, messagebox, ttk

from .pipeline import run
from .textutil import has_cyrillic, phrase_regex, word_regex
from .report import save
from .sources import SOURCES
from .storage import Storage

START_SIZE = "720x400"
FULL_SIZE = "1220x800"

COLUMNS = {  # id: (заголовок, ширина, растягивается)
    "rank": ("№", 40, False), "score": ("Оценка", 60, False),
    "title": ("Название", 460, True), "year": ("Год", 50, False),
    "source": ("База", 110, False), "cit": ("Цит.", 55, False),
    "phrase": ("Фраза", 55, False), "match": ("Слова темы", 85, False),
}


class App(tk.Tk):
    def __init__(self):
        super().__init__()
        self.title("Подбор литературы из реферативных баз")
        self.geometry(START_SIZE)
        self.minsize(680, 280)
        self.result = None
        self.current: int | None = None
        self.sort_key, self.sort_desc = "rank", False
        self.msgs: queue.Queue = queue.Queue()
        self._results_shown = False
        try:
            self.storage = Storage()
        except Exception:  # например, каталог недоступен для записи
            self.storage = None
        self._build_search_panel()
        self._build_results_panel()
        self.after(100, self._poll)

    # ---------------------------------------------------------------- UI
    def _build_search_panel(self):
        top = ttk.Frame(self, padding=14)
        top.pack(fill="x")
        ttk.Label(top, text="Тема исследования",
                  font=("TkDefaultFont", 13, "bold")).pack(anchor="w")
        row = ttk.Frame(top)
        row.pack(fill="x", pady=(6, 0))
        self.query_var = tk.StringVar()
        self.entry = ttk.Entry(row, textvariable=self.query_var, font=("TkDefaultFont", 12))
        self.entry.pack(side="left", fill="x", expand=True, ipady=4)
        self.entry.bind("<Return>", lambda _e: self.start_search())
        self.entry.focus_set()
        self.btn = ttk.Button(row, text="Поиск", command=self.start_search)
        self.btn.pack(side="left", padx=(8, 0))
        ttk.Button(row, text="История…", command=self.open_history).pack(side="left", padx=(6, 0))

        alt = ttk.Frame(top)
        alt.pack(fill="x", pady=(8, 0))
        ttk.Label(alt, text="Другие формулировки (через «;», необязательно):").pack(anchor="w")
        self.alt_var = tk.StringVar()
        ttk.Entry(alt, textvariable=self.alt_var).pack(fill="x")

        opt = ttk.LabelFrame(top, text="Параметры", padding=8)
        opt.pack(fill="x", pady=(10, 0))
        r1 = ttk.Frame(opt)
        r1.pack(fill="x")
        ttk.Label(r1, text="Базы:").pack(side="left")
        self.src_vars = {n: tk.BooleanVar(value=True) for n in SOURCES}
        for n, v in self.src_vars.items():
            ttk.Checkbutton(r1, text=n, variable=v).pack(side="left", padx=6)
        r2 = ttk.Frame(opt)
        r2.pack(fill="x", pady=(6, 0))
        self.limit_var = tk.StringVar(value="50")
        self.yf_var, self.yt_var = tk.StringVar(), tk.StringVar()
        ttk.Label(r2, text="Записей с базы:").pack(side="left")
        ttk.Spinbox(r2, from_=10, to=200, increment=10, width=5,
                    textvariable=self.limit_var).pack(side="left", padx=(4, 12))
        ttk.Label(r2, text="Годы:").pack(side="left")
        ttk.Entry(r2, width=6, textvariable=self.yf_var).pack(side="left", padx=4)
        ttk.Label(r2, text="—").pack(side="left")
        ttk.Entry(r2, width=6, textvariable=self.yt_var).pack(side="left", padx=4)
        self.expand_var = tk.BooleanVar(value=True)
        self.sem_var = tk.BooleanVar(value=False)
        ttk.Checkbutton(r2, text="Расширять запрос",
                        variable=self.expand_var).pack(side="left", padx=(12, 4))
        ttk.Checkbutton(r2, text="Семантический режим",
                        variable=self.sem_var).pack(side="left", padx=4)
        r3 = ttk.Frame(opt)
        r3.pack(fill="x", pady=(6, 0))
        self.strict_var = tk.BooleanVar(value=True)
        self.translate_var = tk.BooleanVar(value=True)
        ttk.Checkbutton(r3, text="Строго: все слова темы (тема не дробится)",
                        variable=self.strict_var).pack(side="left")
        ttk.Checkbutton(r3, text="Переводить русскую тему на английский",
                        variable=self.translate_var).pack(side="left", padx=12)

        self.status = tk.StringVar(value="Введите тему целиком (например, «конный спорт») и нажмите «Поиск».")
        ttk.Label(top, textvariable=self.status, foreground="#555").pack(anchor="w", pady=(10, 0))
        self.progress = ttk.Progressbar(top, mode="indeterminate")

    def _build_results_panel(self):
        self.results = ttk.Frame(self, padding=(14, 0, 14, 12))

        bar = ttk.Frame(self.results)
        bar.pack(fill="x", pady=(0, 6))
        ttk.Label(bar, text="Фильтр по слову:").pack(side="left")
        self.filter_var = tk.StringVar()
        self.filter_var.trace_add("write", lambda *_: self._refresh())
        ttk.Entry(bar, textvariable=self.filter_var, width=28).pack(side="left", padx=6)
        self.count_var = tk.StringVar()
        ttk.Label(bar, textvariable=self.count_var, foreground="#555").pack(side="left", padx=10)
        ttk.Button(bar, text="Сохранить отчёт…", command=self.save_report).pack(side="right")

        main = ttk.PanedWindow(self.results, orient="horizontal")
        main.pack(fill="both", expand=True)

        # левая колонка: подтемы
        left = ttk.Frame(main)
        ttk.Label(left, text="Подтемы", font=("TkDefaultFont", 10, "bold")).pack(anchor="w")
        self.topics = ttk.Treeview(left, columns=("n",), show="tree headings",
                                   selectmode="browse", height=10)
        self.topics.heading("#0", text="Тема")
        self.topics.heading("n", text="Работ")
        self.topics.column("#0", width=230)
        self.topics.column("n", width=50, anchor="e", stretch=False)
        self.topics.pack(fill="both", expand=True)
        self.topics.bind("<<TreeviewSelect>>", lambda _e: self._refresh())
        self.expansion_var = tk.StringVar()
        ttk.Label(left, textvariable=self.expansion_var, wraplength=270,
                  foreground="#555").pack(anchor="w", pady=(6, 0))
        main.add(left, weight=1)

        # правая колонка: список работ + карточка
        right = ttk.PanedWindow(main, orient="vertical")
        main.add(right, weight=4)

        lst = ttk.Frame(right)
        self.tree = ttk.Treeview(lst, columns=list(COLUMNS), show="headings",
                                 selectmode="browse")
        for cid, (head, width, stretch) in COLUMNS.items():
            self.tree.heading(cid, text=head, command=lambda c=cid: self._sort(c))
            self.tree.column(cid, width=width, stretch=stretch,
                             anchor="w" if cid in ("title", "source") else "center")
        sb = ttk.Scrollbar(lst, orient="vertical", command=self.tree.yview)
        self.tree.configure(yscrollcommand=sb.set)
        self.tree.pack(side="left", fill="both", expand=True)
        sb.pack(side="right", fill="y")
        self.tree.bind("<<TreeviewSelect>>", self._on_select)
        self.tree.bind("<Double-1>", lambda _e: self.open_link())
        right.add(lst, weight=3)

        card = ttk.Frame(right)
        self.details = tk.Text(card, wrap="word", height=12, padx=10, pady=8,
                               font=("TkDefaultFont", 10), state="disabled", relief="flat",
                               background="#fafafa")
        dsb = ttk.Scrollbar(card, orient="vertical", command=self.details.yview)
        self.details.configure(yscrollcommand=dsb.set)
        btns = ttk.Frame(card)
        btns.pack(side="bottom", fill="x", pady=(4, 0))
        ttk.Button(btns, text="Открыть ссылку", command=self.open_link).pack(side="left")
        ttk.Button(btns, text="Копировать ссылку", command=self.copy_link).pack(side="left", padx=6)
        dsb.pack(side="right", fill="y")
        self.details.pack(side="left", fill="both", expand=True)
        right.add(card, weight=2)

        t = self.details
        t.tag_configure("title", font=("TkDefaultFont", 12, "bold"), spacing3=4)
        t.tag_configure("meta", foreground="#555")
        t.tag_configure("bold", font=("TkDefaultFont", 10, "bold"))
        t.tag_configure("hl2", background="#cfeec6")    # термы уточнения
        t.tag_configure("hl", background="#ffe97a")     # отдельные слова темы
        t.tag_configure("hlp", background="#ffc46b")    # тема целиком (фраза)
        t.tag_configure("link", foreground="#0b57d0", underline=True)
        t.tag_bind("link", "<Button-1>", lambda _e: self.open_link())
        t.tag_bind("link", "<Enter>", lambda _e: t.configure(cursor="hand2"))
        t.tag_bind("link", "<Leave>", lambda _e: t.configure(cursor=""))

    # ------------------------------------------------------------ поиск
    def start_search(self):
        query = self.query_var.get().strip()
        if not query:
            self.status.set("Введите тему поиска.")
            return
        sources = [n for n, v in self.src_vars.items() if v.get()]
        if not sources:
            self.status.set("Выберите хотя бы одну базу.")
            return
        try:
            limit = int(self.limit_var.get())
            yf = int(self.yf_var.get()) if self.yf_var.get().strip() else None
            yt = int(self.yt_var.get()) if self.yt_var.get().strip() else None
        except ValueError:
            messagebox.showerror("Ошибка", "Число записей и годы должны быть целыми числами.")
            return
        self.status.set("Запуск поиска…")
        self.btn.state(["disabled"])
        self.progress.pack(fill="x", pady=(8, 0))
        self.progress.start(12)
        extra = [x.strip() for x in self.alt_var.get().split(";") if x.strip()]
        opts = dict(expand=self.expand_var.get(), semantic=self.sem_var.get(),
                    extra_variants=extra, translate=self.translate_var.get(),
                    strict=self.strict_var.get())
        threading.Thread(target=self._worker, args=(query, sources, limit, yf, yt, opts),
                         daemon=True).start()

    def _worker(self, query, sources, limit, yf, yt, opts):
        try:
            res = run(query, sources, limit, yf, yt,
                      progress=lambda m: self.msgs.put(("status", m)), **opts)
            self.msgs.put(("done", res))
            if self.storage and res.records:
                try:
                    self.msgs.put(("saved", self.storage.save_result(res)))
                except Exception as exc:  # сбой истории не должен ломать поиск
                    self.msgs.put(("status", f"История не сохранена: {exc}"))
        except Exception as exc:  # показываем пользователю, а не роняем окно
            self.msgs.put(("error", str(exc)))

    def _poll(self):
        try:
            while True:
                kind, payload = self.msgs.get_nowait()
                if kind == "status":
                    self.status.set(payload)
                elif kind == "done":
                    self._finish()
                    self._on_result(payload)
                elif kind == "saved":
                    self.status.set(f"{self.status.get()} Сохранено в историю (№{payload}).")
                elif kind == "error":
                    self._finish()
                    self.status.set("Ошибка поиска.")
                    messagebox.showerror("Ошибка поиска", payload)
        except queue.Empty:
            pass
        self.after(100, self._poll)

    def _finish(self):
        self.progress.stop()
        self.progress.pack_forget()
        self.btn.state(["!disabled"])

    def _on_result(self, res):
        self.result = res
        if not res.records:
            self.status.set("Ничего не найдено: попробуйте другой запрос или базы.")
            return
        self.status.set(f"Готово: {len(res.records)} работ по теме. {res.note}".strip())
        if not self._results_shown:
            self.results.pack(fill="both", expand=True)
            self.geometry(FULL_SIZE)
            self._results_shown = True
        self.topics.delete(*self.topics.get_children())
        self.topics.insert("", "end", iid="all", text="Все темы", values=(len(res.records),))
        for c, label in sorted(res.cluster_labels.items()):
            n = sum(1 for r in res.records if r.cluster == c)
            self.topics.insert("", "end", iid=str(c), text=f"{c + 1}. {label}", values=(n,))
        info = "Формулировки: " + " | ".join(v.phrase for v in res.variants)
        if res.expansion_terms:
            info += "\nУточнение внутри темы: " + ", ".join(res.expansion_terms)
        self.expansion_var.set(info)
        self.topics.selection_set("all")  # вызовет _refresh

    # --------------------------------------------------------- список
    def _visible(self) -> list[int]:
        recs = self.result.records
        sel = self.topics.selection()
        cid = sel[0] if sel else "all"
        words = self.filter_var.get().lower().split()
        out = []
        for i, r in enumerate(recs):
            if cid != "all" and r.cluster != int(cid):
                continue
            hay = " ".join([r.text, *r.keywords, *r.authors]).lower()
            if all(w in hay for w in words):
                out.append(i)
        keys = {
            "rank": lambda i: i, "score": lambda i: recs[i].score,
            "title": lambda i: recs[i].title.lower(), "year": lambda i: recs[i].year or 0,
            "source": lambda i: recs[i].source, "cit": lambda i: recs[i].citations,
            "match": lambda i: (recs[i].coverage, recs[i].score),
            "phrase": lambda i: (recs[i].phrase_hit, recs[i].coverage, recs[i].score),
        }
        out.sort(key=keys[self.sort_key], reverse=self.sort_desc)
        return out

    def _refresh(self):
        if not self.result:
            return
        self.tree.delete(*self.tree.get_children())
        idx = self._visible()
        for i in idx:
            r = self.result.records[i]
            total = len(r.matched) + len(r.missing)
            self.tree.insert("", "end", iid=str(i), values=(
                i + 1, f"{r.score:.2f}", r.title, r.year or "", r.source, r.citations,
                "✓" if r.phrase_hit else "", f"{len(r.matched)}/{total}"))
        self.count_var.set(f"Показано {len(idx)} из {len(self.result.records)}")
        if idx:
            self.tree.selection_set(str(idx[0]))
        else:
            self._clear_details()

    def _sort(self, col: str):
        if self.sort_key == col:
            self.sort_desc = not self.sort_desc
        else:
            self.sort_key = col
            self.sort_desc = col in ("score", "year", "cit", "match", "phrase")
        self._refresh()

    def _on_select(self, _e=None):
        sel = self.tree.selection()
        if sel:
            self.current = int(sel[0])
            self._show_details(self.current)

    # --------------------------------------------------------- карточка
    def _clear_details(self):
        self.current = None
        self.details.configure(state="normal")
        self.details.delete("1.0", "end")
        self.details.configure(state="disabled")

    def _show_details(self, idx: int):
        res, r, t = self.result, self.result.records[idx], self.details
        t.configure(state="normal")
        t.delete("1.0", "end")
        t.insert("end", r.title + "\n", "title")
        authors = ", ".join(r.authors[:6]) or "авторы не указаны"
        t.insert("end", f"{authors}\n{r.year or 'год н/д'} · {r.source} · "
                        f"цитирований: {r.citations} · оценка {r.score:.2f}\n", "meta")

        total = len(r.matched) + len(r.missing)
        t.insert("end", "\nТема целиком: ", "bold")
        t.insert("end", "фраза найдена в тексте" if r.phrase_hit
                 else "фраза как целое не найдена")
        t.insert("end", "\nСлова темы: ", "bold")
        t.insert("end", f"{len(r.matched)}/{total}")
        if r.matched:
            t.insert("end", " — " + ", ".join(r.matched))
        if r.missing:
            t.insert("end", f"  (нет: {', '.join(r.missing)})", "meta")
        t.insert("end", "\nКлючевые слова: ", "bold")
        t.insert("end", (", ".join(r.keywords) or "—") + "\n")
        t.insert("end", "Подтема: ", "bold")
        t.insert("end", res.cluster_labels.get(r.cluster, "—") + "\n")

        t.insert("end", "\nРеферат\n", "bold")
        base = t.index("end-1c")
        t.insert("end", r.abstract + "\n")
        for v in res.variants:
            self._highlight(base, r.abstract, [w for w in res.expansion_terms], "hl2")
            self._highlight(base, r.abstract, v.terms, "hl")
            if v.terms:
                self._highlight_phrase(base, r.abstract, v.terms)

        t.insert("end", "\nСсылка: ", "bold")
        t.insert("end", (r.link or "нет ссылки") + "\n", "link" if r.link else "meta")
        t.insert("end", "Подсветка: оранжевым — тема целиком, жёлтым — отдельные слова темы, "
                        "зелёным — термы уточнения.", "meta")
        t.configure(state="disabled")

    def _highlight(self, base: str, text: str, terms: list[str], tag: str):
        for term in terms:
            for m in word_regex(term).finditer(text):
                self.details.tag_add(tag, f"{base}+{m.start()}c", f"{base}+{m.end()}c")

    def _highlight_phrase(self, base: str, text: str, terms: list[str]):
        for m in phrase_regex(tuple(terms)).finditer(text):
            self.details.tag_add("hlp", f"{base}+{m.start()}c", f"{base}+{m.end()}c")

    # --------------------------------------------------------- действия
    def _current_link(self) -> str | None:
        return self.result.records[self.current].link if self.current is not None else None

    def open_link(self):
        link = self._current_link()
        if link:
            webbrowser.open(link)
        else:
            self.status.set("У этой работы нет ссылки.")

    def copy_link(self):
        link = self._current_link()
        if link:
            self.clipboard_clear()
            self.clipboard_append(link)
            self.status.set("Ссылка скопирована в буфер обмена.")

    def open_history(self):
        if not self.storage:
            messagebox.showwarning("История", "Хранилище истории недоступно.")
            return
        win = tk.Toplevel(self)
        win.title("История запросов")
        win.geometry("700x380")
        tree = ttk.Treeview(win, columns=("date", "topic", "n"), show="headings", selectmode="browse")
        for cid, head, width in (("date", "Дата", 140), ("topic", "Тема", 420), ("n", "Работ", 70)):
            tree.heading(cid, text=head)
            tree.column(cid, width=width, anchor="w" if cid == "topic" else "center")
        tree.pack(fill="both", expand=True, padx=10, pady=(10, 4))

        def fill():
            tree.delete(*tree.get_children())
            for q in self.storage.list_queries():
                tree.insert("", "end", iid=str(q["id"]),
                            values=(q["created_at"].replace("T", " ")[:16], q["text"], q["n_results"]))

        def open_selected(_e=None):
            sel = tree.selection()
            if not sel:
                return
            res = self.storage.load_result(int(sel[0]))  # без обращения к сети
            win.destroy()
            self.query_var.set(res.query)
            self._on_result(res)
            self.status.set(f"Открыт сохранённый результат «{res.query}»: {len(res.records)} работ.")

        def delete_selected():
            sel = tree.selection()
            if sel and messagebox.askyesno("Удаление", "Удалить запрос из истории?", parent=win):
                self.storage.delete_query(int(sel[0]))
                fill()

        btns = ttk.Frame(win)
        btns.pack(fill="x", padx=10, pady=(0, 10))
        ttk.Button(btns, text="Открыть", command=open_selected).pack(side="left")
        ttk.Button(btns, text="Удалить", command=delete_selected).pack(side="left", padx=6)
        ttk.Button(btns, text="Закрыть", command=win.destroy).pack(side="right")
        tree.bind("<Double-1>", open_selected)
        fill()

    def save_report(self):
        if not self.result:
            return
        path = filedialog.asksaveasfilename(
            defaultextension=".md", initialfile="report",
            filetypes=[("Отчёт Markdown", "*.md")])
        if not path:
            return
        files = save(self.result, str(Path(path).with_suffix("")), top=50)
        messagebox.showinfo("Готово", "Сохранено:\n" + "\n".join(map(str, files)))


def main():
    App().mainloop()


if __name__ == "__main__":
    main()
