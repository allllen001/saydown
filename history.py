"""Saydown的本機歷史紀錄：SQLite 存在資料夾（原始碼執行時是程式資料夾，安裝版是 %APPDATA% 的 Saydown 資料夾），不上傳。

直接執行這個檔案會開啟歷史紀錄視窗（由系統匣選單以獨立程序開啟）。
"""

import os
import sqlite3
import sys
import threading
import time
from datetime import datetime, timedelta

import configfile
import paths

paths.ensure_data()
BASE = paths.DATA
DB_PATH = BASE / "history.db"
CONFIG_PATH = paths.CONFIG_PATH

MODE_LABELS = {
    "cleanup": "修稿",
    "formal": "正式語氣",
    "english": "翻成英文",
    "ask": "Ask",
    "chat": "聊天語氣",
    "edit": "改寫",
}


LANGUAGE_NAMES = {"en": "英文", "ja": "日文", "ko": "韓文", "vi": "越南文", "id": "印尼文", "th": "泰文",
                  "es": "西班牙文", "fr": "法文", "de": "德文"}


def mode_label(mode):
    if mode.startswith("translate:"):
        return "翻成" + LANGUAGE_NAMES.get(mode.split(":", 1)[1], "外文")
    return MODE_LABELS.get(mode, mode)


def connect():
    db = sqlite3.connect(DB_PATH, timeout=5)
    db.execute("PRAGMA secure_delete = ON")  # 刪掉的文字用 0 蓋掉，不會還留在檔案裡
    db.execute(
        """CREATE TABLE IF NOT EXISTS history (
            id INTEGER PRIMARY KEY,
            created_at REAL NOT NULL,
            mode TEXT NOT NULL,
            app TEXT NOT NULL DEFAULT '',
            raw_text TEXT NOT NULL,
            selected_text TEXT NOT NULL DEFAULT '',
            result_text TEXT NOT NULL,
            audio_seconds REAL NOT NULL DEFAULT 0,
            asr_seconds REAL NOT NULL DEFAULT 0,
            llm_seconds REAL NOT NULL DEFAULT 0
        )"""
    )
    db.execute("CREATE INDEX IF NOT EXISTS history_created ON history(created_at)")
    # 每日統計另外存：歷史紀錄只留 30 天，統計要能一直累計
    exists = db.execute("SELECT 1 FROM sqlite_master WHERE name = 'daily_stats'").fetchone()
    if not exists:
        db.execute(
            """CREATE TABLE daily_stats (
                day TEXT PRIMARY KEY,
                count INTEGER NOT NULL DEFAULT 0,
                words INTEGER NOT NULL DEFAULT 0,
                audio_seconds REAL NOT NULL DEFAULT 0
            )"""
        )
        db.execute(  # 第一次建立時，用還留著的歷史紀錄補上過去的資料
            "INSERT INTO daily_stats SELECT date(created_at, 'unixepoch', 'localtime'), COUNT(*),"
            " SUM(LENGTH(result_text)), SUM(audio_seconds) FROM history GROUP BY 1"
        )
        db.commit()
    return db


def add(mode, app, raw, selected, result, audio_s, asr_s, llm_s, keep_days=30):
    with connect() as db:
        db.execute(
            "INSERT INTO history (created_at, mode, app, raw_text, selected_text, result_text,"
            " audio_seconds, asr_seconds, llm_seconds) VALUES (?,?,?,?,?,?,?,?,?)",
            (time.time(), mode, app, raw, selected, result, audio_s, asr_s, llm_s),
        )
        db.execute(
            "INSERT INTO daily_stats VALUES (date('now', 'localtime'), 1, ?, ?) ON CONFLICT(day) DO UPDATE SET"
            " count = count + 1, words = words + excluded.words, audio_seconds = audio_seconds + excluded.audio_seconds",
            (len(result), audio_s),
        )
        delete_expired(db, keep_days)
    db.close()


def delete_expired(db, keep_days):
    if keep_days:  # 0＝不限天數
        db.execute("DELETE FROM history WHERE created_at < ?", (time.time() - keep_days * 86400,))


def count_expired(keep_days):
    """保留天數改成 keep_days 的話，會刪掉幾筆。"""
    if not keep_days or not DB_PATH.exists():
        return 0
    db = connect()
    try:
        return db.execute("SELECT COUNT(*) FROM history WHERE created_at < ?",
                          (time.time() - keep_days * 86400,)).fetchone()[0]
    finally:
        db.close()


CLEANED = 1  # 資料庫的 user_version：1＝已經把舊版刪除後殘留的文字整理掉


def tidy(keep_days):
    """清掉過期的紀錄；關掉「歷史紀錄」之後，以前存的也要照天數清。還沒有歷史紀錄檔就不建立。

    1.2.4 以前刪掉的文字還留在檔案的空白處，第一次執行時整理一次（VACUUM）。
    """
    if not DB_PATH.exists():
        return
    db = connect()
    try:
        with db:
            delete_expired(db, keep_days)
        if db.execute("PRAGMA user_version").fetchone()[0] < CLEANED:
            db.execute("VACUUM")
            db.execute(f"PRAGMA user_version = {CLEANED}")
    finally:
        db.close()


COLUMNS = ("created_at", "mode", "app", "raw_text", "selected_text", "result_text",
           "audio_seconds", "asr_seconds", "llm_seconds")


def delete_row(db, row_id):
    """刪掉一筆並回傳它的內容，按「復原」時用 restore_row 放回去。"""
    db.row_factory = sqlite3.Row
    row = db.execute("SELECT * FROM history WHERE id = ?", (row_id,)).fetchone()
    if row is None:
        return None
    db.execute("DELETE FROM history WHERE id = ?", (row_id,))
    db.commit()
    return dict(row)


def restore_row(db, row):
    """把刪掉的那筆放回去，時間、內容都和原本一樣。原本的編號被新紀錄用掉時改用新編號。回傳編號。"""
    values = [row[c] for c in COLUMNS]
    names = ", ".join(COLUMNS)
    marks = ", ".join("?" * len(COLUMNS))
    try:
        db.execute(f"INSERT INTO history (id, {names}) VALUES (?, {marks})", [row["id"], *values])
        new_id = row["id"]
    except sqlite3.IntegrityError:
        new_id = db.execute(f"INSERT INTO history ({names}) VALUES ({marks})", values).lastrowid
    db.commit()
    return new_id


TYPING_PER_MINUTE = 40  # 估算省下時間用：一般人打中文每分鐘約 40 字


def period_stats(db):
    """今天、本週（週一起算）、本月、累計的次數、字數、錄音秒數與省下的分鐘數。"""
    today = datetime.now().date()
    starts = {
        "今天": today,
        "本週": today - timedelta(days=today.weekday()),
        "本月": today.replace(day=1),
        "累計": datetime(1970, 1, 1).date(),
    }
    out = {}
    for name, start in starts.items():
        count, words, audio = db.execute(
            "SELECT COALESCE(SUM(count),0), COALESCE(SUM(words),0), COALESCE(SUM(audio_seconds),0)"
            " FROM daily_stats WHERE day >= ?", (start.isoformat(),)
        ).fetchone()
        saved = max(0.0, words / TYPING_PER_MINUTE - audio / 60)
        out[name] = (count, words, audio, saved)
    return out


def daily_words(db, days=14):
    """最近幾天每天的字數（沒用的日子補 0），由舊到新。"""
    today = datetime.now().date()
    rows = dict(db.execute("SELECT day, words FROM daily_stats WHERE day >= ?",
                           ((today - timedelta(days=days - 1)).isoformat(),)).fetchall())
    return [(d, rows.get(d.isoformat(), 0)) for d in (today - timedelta(days=i) for i in range(days - 1, -1, -1))]


def fmt_minutes(minutes):
    minutes = int(round(minutes))
    if minutes < 60:
        return f"{minutes} 分鐘"
    return f"{minutes // 60} 小時 {minutes % 60} 分"


def open_stats(parent):
    import tkinter as tk

    import glass

    old = getattr(parent, "_stats_win", None)
    if old is not None and old.winfo_exists():  # 已經開著就叫到前面，不要開第二個
        old.lift()
        return
    db = connect()
    win = parent._stats_win = tk.Toplevel(parent)
    win.title("Saydown・統計")
    win.bind("<Destroy>", lambda e: db.close() if e.widget is win else None)
    sc = glass.scale(win)
    glass.fit(win, 560 * sc, 600 * sc, parent.winfo_rootx() + int(80 * sc), parent.winfo_rooty() + int(40 * sc), near=parent)
    win.transient(parent)
    glass.apply(win)
    BG, PANEL, INK, MUTED = glass.KEY, glass.CARD, glass.INK, glass.MUTED

    tk.Label(win, text="統計", bg=BG, fg=INK, font=glass.TITLE, anchor="w").pack(fill="x", padx=22, pady=(16, 8))

    # 期間 × 指標的小表：一列一個期間
    table = glass.Card(win)
    table.pack(fill="x", padx=14)
    grid = table.body
    heads = ("", "口述次數", "字數", "錄音時間", "省下時間")
    for c, h in enumerate(heads):
        tk.Label(grid, text=h, bg=PANEL, fg=MUTED, font=glass.SECTION, anchor="e" if c else "w").grid(
            row=0, column=c, sticky="ew", padx=(0, 6), pady=(0, 6))
    for r, (name, (count, words, audio, saved)) in enumerate(period_stats(db).items(), start=1):
        values = (name, f"{count:,}", f"{words:,}", fmt_minutes(audio / 60), fmt_minutes(saved))
        for c, v in enumerate(values):
            tk.Label(grid, text=v, bg=PANEL, fg=INK, anchor="e" if c else "w",
                     font=glass.FONT_BOLD if c == 4 else glass.FONT).grid(row=r, column=c, sticky="ew", padx=(0, 6),
                                                                         pady=3)
    for c in range(len(heads)):
        grid.columnconfigure(c, weight=1)

    glass.section(win, "最近 14 天的字數").pack(fill="x", padx=24, pady=(14, 4))
    chart_card = glass.Card(win, expand=True)
    chart_card.pack(fill="both", expand=True, padx=14)
    canvas = tk.Canvas(chart_card.body, bg=PANEL, highlightthickness=0, bd=0)
    canvas.pack(fill="both", expand=True)
    tip = tk.Label(chart_card.body, bg=PANEL, fg=INK, font=glass.FONT, anchor="w")
    tip.pack(fill="x", pady=(6, 0))
    tk.Label(win, text=f"省下時間以打字每分鐘 {TYPING_PER_MINUTE} 字估算", bg=BG, fg=MUTED, font=glass.FONT,
             anchor="w").pack(fill="x", padx=24, pady=(6, 12))

    data = daily_words(db)
    bars = []

    def draw(_=None):
        from PIL import Image, ImageDraw, ImageTk

        w, h = canvas.winfo_width(), canvas.winfo_height()
        if w < 50 or h < 50:
            return
        canvas.delete("all")
        bars.clear()
        bottom_pad, top_pad = int(22 * sc), int(18 * sc)
        plot_h = h - bottom_pad - top_pad
        peak = max([v for _, v in data] + [1])
        # 刻度：三格，每格取 1、2、5 乘 10 的次方，數字才好讀
        raw = peak / 3
        mag = 10 ** max(0, len(str(int(raw))) - 1)
        step = next(m * mag for m in (1, 2, 5, 10) if m * mag >= raw)
        top = step * 3
        for i in range(1, 4):
            y = top_pad + plot_h - plot_h * i / 3
            canvas.create_line(0, y, w, y, fill="#eef0f5")
            canvas.create_text(0, y - 2, text=f"{step * i:,}", anchor="sw", fill=MUTED,
                               font=(glass.FONT_NAME, 8))
        canvas.create_line(0, top_pad + plot_h, w, top_pad + plot_h, fill=glass.LINE)
        slot = w / len(data)
        bw = max(4, int(slot * 0.56))
        ss = 3
        img = Image.new("RGBA", (w * ss, h * ss), (0, 0, 0, 0))
        d = ImageDraw.Draw(img)
        r = int(4 * sc) * ss  # 長條頂端 4px 圓角、底部貼齊基線
        today = datetime.now().date()
        for i, (day, v) in enumerate(data):
            x0 = int(i * slot + (slot - bw) / 2)
            bh = int(plot_h * v / top) if v else 0
            y0 = top_pad + plot_h - bh
            bars.append((x0, x0 + bw, day, v))
            if bh:
                box = (x0 * ss, y0 * ss, (x0 + bw) * ss, (top_pad + plot_h) * ss)
                d.rounded_rectangle(box, min(r, bh * ss // 2), fill=glass.ACCENT)
                d.rectangle((box[0], max(box[1], box[3] - r), box[2], box[3]), fill=glass.ACCENT)
            if (len(data) - 1 - i) % 2 == 0:  # 日期標籤從今天往回隔一天一個
                label = "今天" if day == today else f"{day.month}/{day.day}"
                canvas.create_text(x0 + bw / 2, h - 4, text=label, anchor="s", fill=MUTED, font=(glass.FONT_NAME, 8))
        canvas.photo = ImageTk.PhotoImage(img.resize((w, h), Image.LANCZOS))
        canvas.tag_raise(canvas.create_image(0, 0, image=canvas.photo, anchor="nw"))  # 長條蓋在格線上，標籤不受影響

    def hover(e):
        for x0, x1, day, v in bars:
            if x0 - 4 <= e.x <= x1 + 4:  # 感應範圍比長條寬一點
                tip.config(text=f"{day.month}/{day.day}　{v:,} 字")
                return
        tip.config(text="")

    canvas.bind("<Configure>", draw)
    canvas.bind("<Motion>", hover)
    canvas.bind("<Leave>", lambda e: tip.config(text=""))
    win.bind("<Escape>", lambda e: win.destroy())


def load_dictionary():
    return configfile.read(CONFIG_PATH).get("dictionary", [])


def load_replacements():
    """改錯對照：[{"from": 聽錯的寫法, "to": 正確寫法}]；舊設定檔沒有這欄就是空的。"""
    import learn

    return learn.replacements(configfile.read(CONFIG_PATH))


def change_list(key, edit):
    """只改 config.json 的一個清單，其他設定原樣保留；Saydown 下次處理時會自動讀到。

    edit(目前的清單) 回傳新清單，回傳 None＝不用改。一定要從這裡拿到的清單改，
    不能把視窗裡的舊清單整份寫回去，不然會蓋掉別的程式剛加的詞。
    """
    import learn

    def apply(cfg):
        now = learn.replacements(cfg) if key == "replacements" else list(cfg.get(key, []))
        new = edit(now)
        if new is None:
            return False
        cfg[key] = new

    return configfile.change(apply, CONFIG_PATH)


def add_replacement(wrong, right):
    wrong, right = wrong.strip(), right.strip()
    if not wrong or not right:
        return False
    # 套用時不分大小寫，只差大小寫的算同一條
    return change_list("replacements", lambda pairs: None if any(r["from"].lower() == wrong.lower() for r in pairs)
                       else pairs + [{"from": wrong, "to": right}])


def set_replacement(wrong, right, old=None):
    """在詞庫視窗手動新增或修改改錯對照；old＝正在修改的那條的「聽成」。不能存時回傳原因，存好回傳 None。"""
    wrong, right = wrong.strip(), right.strip()
    if not wrong or not right:
        return "兩格都要填"
    if wrong == right:
        return "兩格一樣"
    if len(wrong) < 2:
        return "只有一個字，會改壞別的句子"
    item = {"from": wrong, "to": right}
    same = {wrong.lower(), (old or wrong).lower()}

    def edit(pairs):
        out, placed = [], False
        for r in pairs:
            if r["from"].lower() not in same:
                out.append(r)
            elif not placed:  # 原地取代；和另一條重複時合併成一條
                out.append(item)
                placed = True
        return out if placed else out + [item]

    change_list("replacements", edit)
    return None


def add_words(new):
    """一次加好幾個詞，已經有的略過。"""
    def edit(words):
        fresh = [w for w in dict.fromkeys(w.strip() for w in new) if w and w not in words]
        return words + fresh if fresh else None

    return change_list("dictionary", edit)


def add_word(word):
    return add_words([word])


def load_sound_words():
    return configfile.read(CONFIG_PATH).get("sound_words", [])


def can_sound(word):
    """能不能設定「同音自動換」：兩個字以上、全部是中文的詞。"""
    import soundfix

    return bool(soundfix.HAN_WORD.fullmatch(word))


def set_sound_word(word, on):
    """詞庫裡的一個詞要不要「讀音一樣就自動換」。"""
    def edit(words):
        if (word in words) == on:
            return None
        return words + [word] if on else [w for w in words if w != word]

    return change_list("sound_words", edit)


def rename_word(old, new):
    """改詞庫裡的一個詞，「同音自動換」的開關跟著走；改成已經有的詞等於合併，開關用那個詞自己的。"""
    def edit(cfg):
        words, sounds = cfg.get("dictionary", []), cfg.get("sound_words", [])
        merge = new != old and new in words
        cfg["dictionary"] = [w for w in words if w != old] if merge else [new if w == old else w for w in words]  # 保留順序
        if old in sounds and old in words:
            cfg["sound_words"] = [w for w in sounds if w not in (old, new)] + ([new] if not merge or new in sounds else [])

    return configfile.change(edit, CONFIG_PATH)


def remove_item(key, item):
    """刪掉一個詞或一條改錯對照，回傳它原本的位置；本來就不在回傳 None。"""
    at = []

    def edit(items):
        if item not in items:
            return None
        at.append(items.index(item))
        return [x for x in items if x != item]

    change_list(key, edit)
    return at[0] if at else None


def restore_item(key, item, index):
    """「復原」刪掉的詞或對照，放回原本的位置；這段時間又加回來的就不重複放。"""
    def edit(items):
        if key == "replacements":
            there = any(r["from"].lower() == item["from"].lower() for r in items)
        else:
            there = item in items
        return None if there else items[:index] + [item] + items[index:]

    return change_list(key, edit)


def word_counts(words):
    """每個詞在歷史紀錄的結果裡出現在幾筆，用來決定辨識時優先提示哪些詞。"""
    if not DB_PATH.exists():
        return {}
    db = connect()
    try:
        texts = [r[0] or "" for r in db.execute("SELECT result_text FROM history")]
    finally:
        db.close()
    return {w: sum(w in t for t in texts) for w in words}


def busy(error):
    """資料庫只是忙線（別的視窗正在寫），不是壞掉。"""
    return isinstance(error, sqlite3.OperationalError) and any(k in str(error) for k in ("locked", "busy"))


# ---------- 視窗 ----------


def open_import(parent, on_added):
    """選一份 Word／PDF／文字檔，挑出候選詞讓使用者勾選後加入詞庫。分析在背景執行緒跑。"""
    import queue
    import tkinter as tk
    from tkinter import filedialog, ttk

    import glass
    import importer

    path = filedialog.askopenfilename(
        parent=parent, title="選擇文件",
        filetypes=[("Word、PDF、文字檔", "*.docx *.pdf *.txt *.md"), ("所有檔案", "*.*")],
    )
    if not path:
        return
    win = tk.Toplevel(parent)
    win.title("Saydown・匯入詞庫")
    sc = glass.scale(win)
    glass.fit(win, 460 * sc, 620 * sc, parent.winfo_rootx() + int(30 * sc), parent.winfo_rooty(), near=parent)
    win.transient(parent)
    glass.apply(win)
    BG, PANEL = glass.KEY, glass.CARD

    head = tk.Frame(win, bg=BG)
    head.pack(fill="x", padx=22, pady=(16, 2))
    tk.Label(head, text="匯入詞庫", bg=BG, fg=glass.INK, font=glass.TITLE).pack(side="left")
    tk.Label(win, text=os.path.basename(path), bg=BG, fg=glass.MUTED, font=glass.FONT, anchor="w").pack(
        fill="x", padx=24, pady=(0, 8))
    card = glass.Card(win, expand=True)
    card.pack(fill="both", expand=True, padx=14)
    body = card.body
    tk.Frame(win, bg=BG, height=int(14 * sc)).pack(fill="x")

    status = tk.Label(body, bg=PANEL, fg=glass.MUTED, font=glass.FONT, anchor="w")
    status.pack(fill="x", pady=(0, 8))
    bottom = tk.Frame(body, bg=PANEL)
    bottom.pack(fill="x", side="bottom", pady=(10, 0))
    tree = ttk.Treeview(body, columns=("pick", "term", "count"), show="headings", selectmode="none")
    for col, title, width, stretch, anchor in (("pick", "", 36, False, "center"), ("term", "詞", 260, True, "w"),
                                               ("count", "出現次數", 80, False, "e")):
        tree.heading(col, text=title, anchor=anchor)
        tree.column(col, width=int(width * sc), stretch=stretch, anchor=anchor)
    scroll = glass.Scrollbar(body, command=tree.yview)
    tree.configure(yscrollcommand=scroll.set)
    scroll.pack(side="right", fill="y")
    tree.pack(fill="both", expand=True)

    picked = {}
    cancelled = {"value": False}
    events = queue.Queue()

    def mark(iid):
        tree.set(iid, "pick", "☑" if picked[iid] else "☐")

    def toggle(e):
        iid = tree.identify_row(e.y)
        if iid:
            picked[iid] = not picked[iid]
            mark(iid)
            update_count()

    def set_all(on):
        for iid in picked:
            picked[iid] = on
            mark(iid)
        update_count()

    def update_count():
        n = sum(picked.values())
        status.config(text=f"點一下要加入的詞：共 {len(picked)} 個，已勾選 {n} 個", fg=glass.MUTED)

    def add():
        words = [tree.set(iid, "term") for iid, on in picked.items() if on]
        if not words:  # 名單裡的名字多半只出現一次，不會預先勾選；直接關掉會以為加好了
            status.config(text="還沒有勾選：點一下要加入的詞，或按「全選」", fg=glass.DANGER)
            return
        add_words(reversed(words))  # 清單是出現最多次的在前；詞庫越後面越優先，所以倒過來加
        on_added()
        win.destroy()

    def work():
        try:
            cfg = configfile.read(CONFIG_PATH)
            text = importer.extract_text(path)
            if not text.strip():
                events.put(("error", "讀不到文字（掃描成圖片的 PDF 無法匯入）"))
                return
            result = importer.candidates(text, cfg, lambda i, n: events.put(("progress", (i, n))),
                                         lambda: cancelled["value"])
            events.put(("done", result))
        except Exception as exc:
            if isinstance(exc, importer.ModelUnavailable):
                why = str(exc)
            elif isinstance(exc, PermissionError):
                why = "檔案正被其他程式開著，請先關掉再試"
            elif isinstance(exc, OSError):
                why = "檔案打不開"
            else:
                why = "這份文件讀不出來"
            events.put(("error", "分析失敗：" + why))

    def poll():
        if not win.winfo_exists():
            return
        try:
            while True:
                kind, value = events.get_nowait()
                if kind == "progress":
                    status.config(text=f"分析中 {value[0]}／{value[1]}")
                elif kind == "error":
                    status.config(text=value, fg=glass.DANGER)
                    return
                else:
                    for term, count in value:
                        iid = tree.insert("", "end", values=("", term, count))
                        picked[iid] = count >= 3  # 出現三次以上的預設勾選
                        mark(iid)
                    update_count()
                    glass.Button(bottom, "加入詞庫", add, kind="accent").pack(side="right")
                    glass.Button(bottom, "全不選", lambda: set_all(False)).pack(side="left")
                    glass.Button(bottom, "全選", lambda: set_all(True)).pack(side="left", padx=8)
                    return
        except queue.Empty:
            pass
        win.after(200, poll)

    def close():
        cancelled["value"] = True
        win.destroy()

    tree.bind("<Button-1>", toggle)
    win.protocol("WM_DELETE_WINDOW", close)
    win.bind("<Escape>", lambda e: close())
    status.config(text="讀取文件中")
    threading.Thread(target=work, daemon=True).start()
    poll()


def config_problem(parent):
    """設定檔壞掉時說明怎麼救，回傳 True；不然視窗會直接打不開，看不出原因。"""
    from tkinter import messagebox

    try:
        configfile.read(CONFIG_PATH)
        return False
    except (OSError, ValueError):
        messagebox.showerror("Saydown", "設定檔讀不懂，可能是手動修改時少了符號。\n\n"
                             "把它改好，或是結束 Saydown 再重新啟動，會自動用上一份好的設定還原。\n\n"
                             f"設定檔：{CONFIG_PATH}", parent=parent)
        return True


def open_dictionary(parent, alone=False):
    """alone＝從系統匣直接開，沒有歷史紀錄視窗。"""
    import tkinter as tk

    import glass

    old = getattr(parent, "_dict_win", None)
    if old is not None and old[0].winfo_exists():  # 已經開著就叫到前面，不要開第二個
        old[0].lift()
        return old[1]
    if config_problem(None if alone else parent):
        return None
    win = tk.Toplevel(parent)
    win.title("Saydown・詞庫")
    sc = glass.scale(win)
    win.update_idletasks()
    if alone:
        glass.fit(win, 380 * sc, 500 * sc)
    else:
        x = parent.winfo_rootx() + parent.winfo_width() - int(400 * sc)
        y = parent.winfo_rooty() + int(60 * sc)
        glass.fit(win, 380 * sc, 500 * sc, x, y, near=parent)
        win.transient(parent)
    glass.apply(win)
    BG, PANEL = glass.KEY, glass.CARD
    font = (glass.FONT_NAME, 11)

    head = tk.Frame(win, bg=BG)
    head.pack(fill="x", padx=(22, 14), pady=(16, 8))
    tk.Label(head, text="詞庫", bg=BG, fg=glass.INK, font=glass.TITLE, anchor="w").pack(side="left")
    glass.Button(head, "從文件匯入", lambda: open_import(win, refresh), bg=BG).pack(side="right")
    card = glass.Card(win, expand=True)
    card.pack(fill="both", expand=True, padx=14)
    body = card.body

    row = tk.Frame(body, bg=PANEL)
    row.pack(fill="x", pady=(0, 10))
    word = tk.StringVar()
    tk.Label(row, text="新詞", bg=PANEL, fg=glass.MUTED, font=glass.FONT).pack(side="left", padx=(0, 6))
    field, entry = glass.entry(row, word)
    field.pack(side="left", fill="x", expand=True)

    # 改錯對照：聽成 A 就換成 B
    tk.Label(body, text="一直聽錯的詞：填聽成什麼、要改成什麼", bg=PANEL, fg=glass.MUTED, font=glass.FONT,
             anchor="w").pack(fill="x", pady=(0, 4))
    pair_row = tk.Frame(body, bg=PANEL)
    pair_row.pack(fill="x", pady=(0, 10))
    heard, correct = tk.StringVar(), tk.StringVar()
    tk.Label(pair_row, text="聽成", bg=PANEL, fg=glass.MUTED, font=glass.FONT).pack(side="left", padx=(0, 6))
    heard_field, heard_entry = glass.entry(pair_row, heard, width=6)
    pair_button = glass.Button(pair_row, "新增", lambda: add_pair(), kind="accent")
    pair_button.pack(side="right", padx=(8, 0))  # 先放按鈕，視窗窄時才不會被擠掉
    heard_field.pack(side="left", fill="x", expand=True)
    tk.Label(pair_row, text="改成", bg=PANEL, fg=glass.MUTED, font=glass.FONT).pack(side="left", padx=6)
    correct_field, correct_entry = glass.entry(pair_row, correct, width=6)
    correct_field.pack(side="left", fill="x", expand=True)

    bottom = tk.Frame(body, bg=PANEL)
    bottom.pack(fill="x", side="bottom", pady=(10, 0))
    # 選一個詞，設定讀音一樣時要不要自動換
    sound_row = tk.Frame(body, bg=PANEL)
    sound_row.pack(fill="x", side="bottom", pady=(8, 0))
    sound_button = glass.Button(sound_row, "打開", lambda: toggle_sound())
    sound_button.pack(side="right")
    sound_label = tk.Label(sound_row, bg=PANEL, fg=glass.MUTED, font=glass.FONT, anchor="w")
    sound_label.pack(side="left", fill="x", expand=True)
    # exportselection=False：在輸入框反白文字時，清單選的詞才不會被取消（不然「刪除這個詞」會沒反應）
    box = tk.Listbox(body, font=font, activestyle="none", relief="flat", bd=0, highlightthickness=0, exportselection=False,
                     bg=PANEL, fg=glass.INK, selectbackground=glass.ACCENT_SOFT, selectforeground=glass.INK)
    scroll = glass.Scrollbar(body, command=box.yview)
    box.configure(yscrollcommand=scroll.set)
    scroll.pack(side="right", fill="y")
    box.pack(fill="both", expand=True)
    empty = tk.Label(box, text="把學生、同事的名字加進來，\n比較不會聽錯", bg=PANEL, fg=glass.MUTED, font=glass.FONT)
    count = tk.Label(bottom, bg=PANEL, fg=glass.MUTED, font=glass.FONT)
    count.pack(side="left")
    tk.Frame(win, bg=BG, height=int(14 * sc)).pack(fill="x")

    def refresh():
        if not win.winfo_exists():
            return
        box.delete(0, "end")
        words = load_dictionary()
        pairs = load_replacements()
        for w in words:
            box.insert("end", w)
        # 改錯對照接在詞後面
        for r in pairs:
            box.insert("end", f"{r['from']} → {r['to']}")
            box.itemconfig("end", fg=glass.MUTED)
        shown["words"], shown["pairs"] = words, pairs
        if words or pairs:
            empty.place_forget()
        else:
            empty.place(relx=0.5, rely=0.4, anchor="center")
        show_count()
        show_sound()

    def show_count():
        if win.winfo_exists():
            words, pairs = shown["words"], shown["pairs"]
            count.config(text=f"{len(words)} 個詞、{len(pairs)} 條對照" if pairs else f"{len(words)} 個詞", fg=glass.MUTED)

    def picked_word():
        picked = box.curselection()
        return shown["words"][picked[0]] if picked and picked[0] < len(shown["words"]) else None

    def show_sound(*_):
        target = picked_word()
        if target is None or not can_sound(target):
            sound_button.pack_forget()
            sound_label.config(text="選一個中文詞，可設定同音自動換" if target is None else "這個詞不能設定同音自動換")
            return
        on = target in load_sound_words()
        sound_button.set_text("關掉" if on else "打開")
        sound_button.pack(side="right")
        sound_label.config(text="同音自動換：開" if on else "同音自動換：關（人名不建議開）")

    def toggle_sound():
        target = picked_word()
        if target is not None:
            set_sound_word(target, target not in load_sound_words())
            show_sound()

    shown = {"words": [], "pairs": []}  # 清單目前顯示的內容，用位置分辨是詞還是改錯對照

    def picked_pair():
        picked = box.curselection()
        if not picked or picked[0] < len(shown["words"]):
            return None
        i = picked[0] - len(shown["words"])
        return shown["pairs"][i] if i < len(shown["pairs"]) else None

    editing = {"word": None, "pair": None}  # 正在修改的詞、對照的「聽成」；None＝輸入框是新增

    def set_editing_pair(pair):
        editing["pair"] = pair["from"] if pair else None
        pair_button.set_text("儲存" if pair else "新增")
        heard.set(pair["from"] if pair else "")
        correct.set(pair["to"] if pair else "")
        if pair:
            correct_entry.focus_set()
            correct_entry.select_range(0, "end")

    def add_pair(*_):
        wrong = heard.get().strip()
        problem = set_replacement(wrong, correct.get(), editing["pair"])
        if problem:
            count.config(text=problem, fg=glass.INK)
            win.after(3000, show_count)
            (heard_entry if not wrong or len(wrong) < 2 else correct_entry).focus_set()
            return
        set_editing_pair(None)
        refresh()
        for i, r in enumerate(shown["pairs"]):
            if r["from"] == wrong:
                box.selection_clear(0, "end")
                box.selection_set(len(shown["words"]) + i)
                show_sound()
                box.see(len(shown["words"]) + i)
        heard_entry.focus_set()

    def set_editing(target):
        editing["word"] = target
        save_button.set_text("儲存" if target else "新增")
        word.set(target or "")
        if target:
            entry.focus_set()
            entry.select_range(0, "end")

    def add(*_):
        new = word.get().strip()
        old = editing["word"]
        if old is None:
            if add_word(new):
                word.set("")
                refresh()
                box.see("end")
            elif new:  # 已經有這個詞：清空輸入框，把清單捲到那個詞
                word.set("")
                words = list(box.get(0, "end"))
                if new in words:
                    i = words.index(new)
                    box.selection_clear(0, "end")
                    box.selection_set(i)
                    show_sound()
                    box.see(i)
            return
        if not new:
            return
        rename_word(old, new)
        set_editing(None)
        refresh()
        if new in shown["words"]:
            i = shown["words"].index(new)
            box.selection_set(i)
            show_sound()
            box.see(i)

    def edit(*_):
        picked = box.curselection()
        if not picked:
            return
        pair = picked_pair()
        if pair is not None:
            set_editing_pair(pair)
        else:
            set_editing(box.get(picked[0]))

    removed = []  # 這次開視窗後刪掉的 (清單, 內容, 原本位置)，「復原」從最後刪的開始

    def remove():
        picked = box.curselection()
        if not picked:
            return
        pair = picked_pair()
        key, item = ("replacements", pair) if pair is not None else ("dictionary", box.get(picked[0]))
        index = remove_item(key, item)
        if index is not None:
            removed.append((key, item, index))
            undo_button.pack(side="right", padx=(0, 8))
        if pair is not None and editing["pair"] == pair["from"]:
            set_editing_pair(None)
        if pair is None and editing["word"] == item:
            set_editing(None)
        refresh()
        if box.size():  # 選到原本的下一個，可以接著刪
            box.selection_set(min(picked[0], box.size() - 1))
            show_sound()

    def undo():
        if not removed:
            return
        key, item, index = removed[-1]
        restore_item(key, item, index)
        removed.pop()
        if not removed:
            undo_button.pack_forget()
        refresh()
        words, pairs = shown["words"], shown["pairs"]
        rows = words if key == "dictionary" else pairs
        if item in rows:
            i = rows.index(item) + (0 if key == "dictionary" else len(words))
            box.selection_clear(0, "end")
            box.selection_set(i)
            show_sound()
            box.see(i)

    def escape(_):
        if editing["word"] is not None or editing["pair"] is not None:
            set_editing(None)
            set_editing_pair(None)
        else:
            win.destroy()

    save_button = glass.Button(row, "新增", add, kind="accent")
    save_button.pack(side="left", padx=(8, 0))
    glass.Button(bottom, "刪除", remove, kind="danger").pack(side="right")
    glass.Button(bottom, "修改", edit).pack(side="right", padx=(0, 8))
    undo_button = glass.Button(bottom, "復原", undo)  # 刪除後才出現
    entry.bind("<Return>", add)
    heard_entry.bind("<Return>", lambda e: correct_entry.focus_set())
    correct_entry.bind("<Return>", add_pair)
    box.bind("<<ListboxSelect>>", show_sound)
    box.bind("<Double-1>", edit)
    box.bind("<Return>", edit)
    box.bind("<Delete>", lambda e: remove())
    win.bind("<Escape>", escape)
    refresh()
    entry.focus_set()
    parent._dict_win = (win, refresh)
    return refresh


def run_dictionary():
    """從系統匣直接開詞庫。"""
    import tkinter as tk

    import glass

    glass.dpi_aware()
    root = tk.Tk()
    root.withdraw()
    glass.style(root)
    if open_dictionary(root, alone=True) is None:
        root.destroy()
        return
    win = root._dict_win[0]
    win.bind("<Destroy>", lambda e: root.after_idle(root.destroy) if e.widget is win else None)
    win.lift()
    win.focus_force()
    root.mainloop()


def run_window():
    import tkinter as tk
    from tkinter import messagebox, ttk

    import glass

    glass.dpi_aware()
    try:
        db = connect()
    except sqlite3.Error as e:
        root = tk.Tk()
        root.withdraw()
        messagebox.showerror("Saydown", "歷史紀錄正在忙線，請稍後再開一次。" if busy(e) else
                             "歷史紀錄的檔案打不開，可能壞掉了。說話和貼上不受影響，但新的紀錄存不進去。\n\n"
                             f"檔案：{DB_PATH}\n把它改名或移走，Saydown 會重新建立一份空的。", parent=root)
        root.destroy()
        return
    root = tk.Tk()
    root.title("Saydown・歷史紀錄")
    sc = glass.scale(root)
    w, h = glass.fit(root, 1040 * sc, 640 * sc)
    root.minsize(min(int(800 * sc), w), min(int(480 * sc), h))
    glass.apply(root)
    glass.style(root)
    BG, PANEL, INK, MUTED, ACCENT, FONT = glass.KEY, glass.CARD, glass.INK, glass.MUTED, glass.ACCENT, glass.FONT

    # 上方：標題、搜尋與統計（直接放在玻璃上）
    top = tk.Frame(root, bg=BG)
    top.pack(fill="x", padx=22, pady=(16, 10))
    tk.Label(top, text="歷史紀錄", bg=BG, fg=INK, font=glass.TITLE).pack(side="left")
    query = tk.StringVar()
    search, entry = glass.entry(top, query, width=30, bg=BG, fill=PANEL)
    tk.Label(top, text="搜尋", bg=BG, fg=MUTED, font=FONT).pack(side="left", padx=(26, 8), pady=(4, 0))
    search.pack(side="left", pady=(4, 0))
    stats = tk.Label(top, bg=BG, fg=MUTED, font=FONT)
    dictionary = {"refresh": None}

    def show_dictionary():
        dictionary["refresh"] = open_dictionary(root)

    glass.Button(top, "詞庫", show_dictionary, bg=BG).pack(side="right", pady=(4, 0))
    glass.Button(top, "統計", lambda: open_stats(root), bg=BG).pack(side="right", padx=(0, 8), pady=(4, 0))
    stats.pack(side="right", padx=14, pady=(4, 0))

    body = tk.PanedWindow(root, orient="horizontal", bg=BG, sashwidth=int(10 * sc), bd=0, showhandle=False)
    body.pack(fill="both", expand=True, padx=14, pady=(0, 14))

    # 左：清單，一筆一列
    left_card = glass.Card(body, expand=True, pad=10)
    left = left_card.body
    tree = ttk.Treeview(left, columns=("time", "mode", "app", "text"), show="headings", selectmode="browse")
    for col, title, width, stretch in (
        ("time", "時間", 110, False),
        ("mode", "模式", 70, False),
        ("app", "程式", 90, False),
        ("text", "結果", 300, True),
    ):
        tree.heading(col, text=title, anchor="w")
        tree.column(col, width=int(width * sc), stretch=stretch, anchor="w")
    scroll = glass.Scrollbar(left, command=tree.yview)
    tree.configure(yscrollcommand=scroll.set)
    scroll.pack(side="right", fill="y")  # 先放捲軸，清單太寬時才不會被擠掉
    tree.pack(side="left", fill="both", expand=True)
    body.add(left_card, minsize=int(420 * sc), width=min(int(580 * sc), int(w * 0.56)))

    # 右：細節
    right_card = glass.Card(body, expand=True)
    right = right_card.body
    body.add(right_card, minsize=int(330 * sc))  # 下方三顆按鈕剛好放得下
    head = tk.Frame(right, bg=PANEL)
    head.pack(fill="x")
    meta = tk.Label(head, bg=PANEL, fg=MUTED, font=FONT, anchor="w", justify="left")
    meta.pack(side="left", fill="x", expand=True)

    def section(title):
        glass.section(right, title, bg=PANEL).pack(fill="x", pady=(12, 4))
        field, box = glass.text_box(right)
        field.pack(fill="both", expand=True)
        return field, box

    # 按鈕先放：視窗矮的時候（筆電、高縮放）被擠掉的是文字框，不是按鈕
    buttons = tk.Frame(right, bg=PANEL)
    buttons.pack(fill="x", side="bottom", pady=(8, 0))
    foot = tk.Frame(right, bg=PANEL)  # 狀態文字，右邊是「復原」：和三顆按鈕排同一列時，視窗一窄就被擠掉
    foot.pack(fill="x", side="bottom", pady=(8, 0))
    status = tk.Label(foot, bg=PANEL, fg=ACCENT, font=FONT, anchor="w")

    _, result_box = section("結果（可以直接改，會自動存）")
    raw_field, raw_box = section("原始辨識")
    sel_label = glass.section(right, "選取的原文", bg=PANEL)
    sel_field, sel_box = glass.text_box(right, height=3)

    rows = {}
    shown = {"id": None}

    def fmt_time(ts):
        dt = datetime.fromtimestamp(ts)
        today = datetime.now().date()
        if dt.date() == today:
            return dt.strftime("今天 %H:%M")
        if dt.date() == today - timedelta(days=1):
            return dt.strftime("昨天 %H:%M")
        return dt.strftime("%m/%d %H:%M")

    def select(iid):
        tree.selection_set(iid)
        tree.focus(iid)

    def load(*_, keep=False):
        """重新列出清單。keep＝有新紀錄時自動更新：選取和捲動位置都留在原本那筆，免得接著按刪除刪錯。"""
        before, picked = tree.get_children(), current()
        top = before[int(tree.yview()[0] * len(before) + 0.5)] if keep and tree.yview()[0] > 0 else None
        top_id = rows[top]["id"] if top else None
        tree.delete(*tree.get_children())
        rows.clear()
        q = query.get().strip()
        sql = "SELECT * FROM history"
        args = ()
        if q:
            sql += " WHERE raw_text LIKE ? OR result_text LIKE ? OR selected_text LIKE ?"
            # % 和 _ 在 LIKE 裡是萬用字元，搜尋「100%」時要當成一般文字
            q = q.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
            sql = sql.replace("LIKE ?", "LIKE ? ESCAPE '\\'")
            args = (f"%{q}%",) * 3
        sql += " ORDER BY created_at DESC LIMIT 500"
        db.row_factory = sqlite3.Row
        for r in db.execute(sql, args):
            mode = "edit" if r["selected_text"] else r["mode"]
            label = mode_label(mode)
            if r["selected_text"] and r["mode"] not in ("cleanup", "ask"):
                label += "・" + mode_label(r["mode"])
            app = r["app"].removesuffix(".exe")
            iid = tree.insert("", "end", values=(fmt_time(r["created_at"]), label, app,
                                                 r["result_text"].replace("\n", " ")))
            rows[iid] = r
        total, words, saved = db.execute(
            "SELECT COUNT(*), COALESCE(SUM(LENGTH(result_text)),0), COALESCE(SUM(audio_seconds),0) FROM history"
        ).fetchone()
        spoken = f"{saved / 60:.0f} 分鐘" if saved >= 60 else f"{saved:.0f} 秒"
        stats.config(text=f"共 {total} 筆　{words:,} 字　錄音 {spoken}")
        children = tree.get_children()
        if keep:
            by_id = {r["id"]: iid for iid, r in rows.items()}
            if top_id in by_id:
                tree.yview_moveto(tree.index(by_id[top_id]) / len(children))
            if picked is not None and picked["id"] in by_id:
                select(by_id[picked["id"]])
            else:  # 原本那筆已經不在清單裡：不改選別筆
                show(None)
        elif children:
            select(children[0])
        else:
            show(None)

    def put(box, text):
        box.config(state="normal")
        box.delete("1.0", "end")
        box.insert("1.0", text)
        box.edit_reset()  # Ctrl+Z 不能倒回別筆紀錄的內容
        if box is not result_box:  # 結果可以直接改，改完存回紀錄
            box.config(state="disabled")

    def show(r):
        if r is None:
            shown["id"] = None
            meta.config(text="")
            for box in (result_box, raw_box):
                put(box, "")
            sel_label.pack_forget()
            sel_field.pack_forget()
            return
        dt = datetime.fromtimestamp(r["created_at"]).strftime("%m/%d %H:%M")
        parts = [dt]
        if r["app"]:
            parts.append(r["app"].removesuffix(".exe"))
        parts.append(f"錄音 {r['audio_seconds']:.1f} 秒")
        parts.append(f"處理 {r['asr_seconds'] + r['llm_seconds']:.1f} 秒")
        meta.config(text="　".join(parts))
        put(result_box, r["result_text"])
        put(raw_box, r["raw_text"])
        shown["id"] = r["id"]
        if r["selected_text"]:
            sel_label.pack(fill="x", pady=(12, 4), after=raw_field)
            sel_field.pack(fill="both", expand=True, after=sel_label)
            put(sel_box, r["selected_text"])
        else:
            sel_label.pack_forget()
            sel_field.pack_forget()

    def current():
        sel = tree.selection()
        return rows.get(sel[0]) if sel else None

    def copy(field):
        save_edit()  # 剛改過結果、還沒離開文字框就按複製：先存，複製到的才是改好的
        r = current()
        if r is None:
            return
        root.clipboard_clear()
        root.clipboard_append(r[field])
        status.config(text="已複製")
        root.after(1500, lambda: status.config(text=""))

    # 這次開視窗後刪掉的 ("刪除", 整筆)、改過的 ("修改", id, 改之前的結果)，「復原」從最後一個動作開始倒回去
    done = []

    def remember(action):
        done.append(action)
        undo_button.pack(side="right", before=status)

    def delete():
        save_edit()  # 改到一半就按刪除：先存，復原回來才是改好的
        r = current()
        if r is None:
            return
        sel = tree.selection()
        index = tree.index(sel[0]) if sel else 0
        row = delete_row(db, r["id"])
        if row is not None:
            remember(("刪除", row))
        load()
        children = tree.get_children()
        if children:  # 選到原本下一筆，連續刪除時不會跳回最上面
            nxt = children[min(index, len(children) - 1)]
            select(nxt)
            tree.see(nxt)
        status.config(text="已刪除一筆" + (f"，還可以復原 {len(done)} 次" if len(done) > 1 else ""))

    def undo():
        r = current()
        if unsaved(r):  # 還沒存的修改就是最後一個動作
            show(r)
            flash("已復原")
            return
        if not done:
            return
        action = done[-1]
        if action[0] == "刪除":
            row_id = restore_row(db, action[1])
            # 放回去的紀錄換了新的 id，更早的修改要跟著換，才找得到同一筆
            done[:] = [("修改", row_id, a[2]) if a[0] == "修改" and a[1] == action[1]["id"] else a for a in done]
        else:
            row_id = action[1]
            db.execute("UPDATE history SET result_text = ? WHERE id = ?", (action[2], row_id))
            db.commit()
        done.pop()  # 成功才拿掉，資料庫忙線時還可以再按一次
        if not done:
            undo_button.pack_forget()
        shown["id"] = None  # 畫面上是改過的內容，不能再被當成修改存回去
        load()
        for iid, r in rows.items():
            if r["id"] == row_id:
                select(iid)
                tree.see(iid)
                show(r)
                break
        flash("已復原" + (f"，還可以復原 {len(done)} 次" if done else ""))

    glass.Button(buttons, "複製結果", lambda: copy("result_text"), kind="accent").pack(side="left")
    glass.Button(buttons, "複製原始辨識", lambda: copy("raw_text")).pack(side="left", padx=8)

    def add_selected_word():
        for box in (result_box, raw_box, sel_box):
            try:
                word = box.get("sel.first", "sel.last")
            except tk.TclError:
                continue
            if add_word(word):
                status.config(text=f"已加入詞庫：{word.strip()}")
            else:
                status.config(text="詞庫已有這個詞")
            root.after(2000, lambda: status.config(text=""))
            return
        status.config(text="沒有反白的文字")
        root.after(2000, lambda: status.config(text=""))

    glass.Button(buttons, "加入詞庫", add_selected_word).pack(side="left")
    undo_button = glass.Button(foot, "復原", undo)  # 刪除或改過結果才出現，關視窗前都可以按
    status.pack(side="left", fill="x", expand=True)
    glass.Button(head, "刪除", delete, kind="danger").pack(side="right", before=meta)

    def flash(text, ms=2500):
        status.config(text=text)
        root.after(ms, lambda: status.config(text="") if status.cget("text") == text else None)

    def unsaved(r):
        return r is not None and r["id"] == shown["id"] and result_box.get("1.0", "end-1c") != r["result_text"]

    def save_edit(_=None):
        """結果框改完（離開文字框或換一筆）就存回紀錄，並把改正的詞加入詞庫。"""
        old_row = next((r for r in rows.values() if r["id"] == shown["id"]), None)
        if old_row is None:
            return
        new = result_box.get("1.0", "end-1c")
        old = old_row["result_text"]
        if new == old or not new.strip():
            return
        db.execute("UPDATE history SET result_text = ? WHERE id = ?", (new, old_row["id"]))
        db.commit()
        remember(("修改", old_row["id"], old))
        refresh_row(old_row["id"])
        flash("已儲存修改")

        def learn_words():
            import learn

            try:
                cfg = configfile.read(CONFIG_PATH)
                if not cfg.get("auto_learn", True) or not learn.looks_like_correction(old, new):
                    return
                fresh, pairs, _ = learn.study(old, new, cfg)
                added = [t for t in fresh if add_word(t)]
                added += [f"{wrong} → {right}" for wrong, right in pairs if add_replacement(wrong, right)]
            except Exception:
                return
            if added:
                def done():
                    flash("已記住：" + "、".join(added), 4000)
                    if dictionary["refresh"]:
                        dictionary["refresh"]()

                pending.append(done)  # Tk 只能在主執行緒操作，交給 poll() 執行

        threading.Thread(target=learn_words, daemon=True).start()

    def refresh_row(row_id):
        db.row_factory = sqlite3.Row
        fresh = db.execute("SELECT * FROM history WHERE id = ?", (row_id,)).fetchone()
        for iid, r in list(rows.items()):
            if r["id"] == row_id and fresh is not None:
                rows[iid] = fresh
                values = list(tree.item(iid, "values"))
                values[3] = fresh["result_text"].replace("\n", " ")
                tree.item(iid, values=values)

    result_box.bind("<FocusOut>", save_edit, add="+")

    last_id = {"value": None}
    pending = []  # 背景學詞完成後要在主執行緒做的事

    def poll():
        """Saydown寫入新紀錄時自動更新清單，視窗開著也會看到最新一筆。"""
        while pending:
            pending.pop(0)()
        try:
            newest = db.execute("SELECT MAX(id) FROM history").fetchone()[0]
        except sqlite3.Error:
            newest = last_id["value"]
        if newest != last_id["value"] and root.focus_get() is not result_box:  # 正在改結果就先不重整
            if last_id["value"] is not None:
                load(keep=True)
            last_id["value"] = newest
        root.after(1500, poll)

    def on_select(_):
        save_edit()
        r = current()
        # 清單自動更新後還是同一筆：不重畫，不然右邊反白的字會不見
        if r is None or r["id"] != shown["id"]:
            show(r)

    tree.bind("<<TreeviewSelect>>", on_select)
    tree.bind("<Double-1>", lambda e: copy("result_text"))
    root.bind("<Control-c>", lambda e: copy("result_text") if root.focus_get() in (tree, None) else None)
    query.trace_add("write", load)
    def close(*_):
        save_edit()  # 改到一半按 Esc 或關閉視窗，改的內容不能不見
        root.destroy()

    def escape(_):
        """正在改結果時，第一下 Esc 只存檔（還能按「復原」），第二下才關視窗。"""
        r = current()
        if root.focus_get() is result_box and unsaved(r):
            save_edit()
            if not result_box.get("1.0", "end-1c").strip():  # 清成空白不會存，放回原本的
                show(r)
            tree.focus_set()
        else:
            close()

    root.protocol("WM_DELETE_WINDOW", close)
    root.bind("<Escape>", escape)
    load()
    poll()
    entry.focus_set()
    root.mainloop()


if __name__ == "__main__":
    if sys.stdout is None:  # pythonw
        import os

        sys.stdout = sys.stderr = open(os.devnull, "w")
    run_dictionary() if "--dictionary" in sys.argv else run_window()
