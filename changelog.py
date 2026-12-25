"""更新紀錄視窗：直接讀 README 的「版本紀錄」（打包時一起帶進去），不另外維護一份。"""

import os
import re
import sys

import paths
from version import __author__, __version__

README = paths.RES / "README.md"


def entries(path=None):
    """[(版本, 日期, [改了什麼, ...]), ...]，最新的在前；讀不到就空清單。"""
    try:
        text = (path or README).read_text(encoding="utf-8-sig")
    except (OSError, UnicodeDecodeError):
        return []
    found = []
    section = re.split(r"^## 版本紀錄\s*$", text, maxsplit=1, flags=re.M)
    for line in section[1].splitlines() if len(section) == 2 else []:
        if line.startswith("## "):  # 下一個大標題：版本紀錄結束
            break
        head = re.match(r"### (\S+?)（(\d{4}-\d{2}-\d{2})）", line)
        if head:
            found.append((head[1], head[2], []))
        elif line.strip() and found:
            found[-1][2].append(re.sub(r"\*\*|`", "", re.sub(r"^\s*- ", "", line)).strip())
    return found


def summary():
    """設定視窗最上面那行：「Saydown 1.2.9・2026-12-26 更新」；查不到日期就只寫版本。"""
    date = next((d for v, d, _ in entries() if v == __version__), None)
    name = f"Saydown {__version__}{' CPU 版' if paths.CPU_ONLY else ''}"
    return f"{name}・{date} 更新" if date else name


def fill(win):
    """把 Tk／Toplevel 視窗做成更新紀錄。"""
    import tkinter as tk

    import glass

    win.title("Saydown・更新紀錄")
    sc = glass.scale(win)
    w, h = glass.fit(win, 600 * sc, 640 * sc)
    win.minsize(min(int(420 * sc), w), min(int(320 * sc), h))
    glass.apply(win)
    head = tk.Frame(win, bg=glass.KEY)
    head.pack(fill="x", padx=22, pady=(16, 8))
    tk.Label(head, text="更新紀錄", bg=glass.KEY, fg=glass.INK, font=glass.TITLE).pack(side="left")
    tk.Label(head, text=f"{summary()}\n作者：{__author__}", justify="right", bg=glass.KEY, fg=glass.MUTED,
             font=glass.FONT).pack(side="right")
    card = glass.Card(win, expand=True)
    card.pack(fill="both", expand=True, padx=14, pady=(0, 14))
    text = tk.Text(card.body, wrap="word", font=glass.FONT, bg=glass.CARD, fg=glass.INK, relief="flat", bd=0,
                   highlightthickness=0, cursor="arrow", width=1, height=1, spacing3=int(4 * sc))
    bar = glass.Scrollbar(card.body, command=text.yview)
    text.configure(yscrollcommand=bar.set)
    bar.pack(side="right", fill="y")
    text.pack(side="left", fill="both", expand=True)
    text.tag_configure("version", font=(glass.FONT_NAME, 12, "bold"), spacing1=int(12 * sc))
    text.tag_configure("date", foreground=glass.MUTED)
    text.tag_configure("item", lmargin1=int(4 * sc), lmargin2=int(18 * sc))
    log = entries()
    for version, date, items in log:
        text.insert("end", version, "version", f"　{date}\n", "date")
        for item in items:
            text.insert("end", f"・{item}\n", "item")
    if not log:
        text.insert("end", "找不到更新紀錄。可以到 github.com/allllen001/saydown/releases 查看。")
    text.configure(state="disabled")
    win.bind("<Escape>", lambda e: win.destroy())
    return text


def open_window(parent):
    """從設定視窗開；已經開著就拉到前面。"""
    import tkinter as tk

    win = getattr(parent, "_changelog", None)
    if win is None or not win.winfo_exists():
        win = parent._changelog = tk.Toplevel(parent)
        fill(win)
    win.deiconify()
    win.lift()
    win.focus_force()


def run_window():
    """從系統匣開。"""
    import tkinter as tk

    import glass

    glass.dpi_aware()
    root = tk.Tk()
    glass.style(root)
    fill(root)
    root.lift()
    root.focus_force()
    root.mainloop()


if __name__ == "__main__":
    if sys.stdout is None:  # pythonw
        sys.stdout = sys.stderr = open(os.devnull, "w")
    run_window()
