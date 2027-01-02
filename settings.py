"""Saydown的設定視窗：改了立即寫回 config.json，Saydown一秒內自動套用（含快捷鍵）。"""

import os
import sys
import threading
import time

import requests

import changelog
import configfile
import history
import paths
import update as updates
import wordsync

paths.ensure_data()
BASE = paths.DATA
CONFIG_PATH = paths.CONFIG_PATH

MAIN_KEYS = [
    ("right alt", "右 Alt"),
    ("right ctrl", "右 Ctrl"),
    ("f8", "F8"),
    ("f9", "F9"),
    ("mouse x2", "滑鼠側鍵（前）"),
    ("mouse x1", "滑鼠側鍵（後）"),
    ("mouse middle", "滑鼠中鍵"),
]
FORMAL_KEYS = [("", "不使用"), ("f10", "F10"), ("f9", "F9"), ("f8", "F8"), ("f11", "F11"), ("f12", "F12")]
# 錄音中按住說話鍵再按這個鍵，就切成正式語氣
FORMAL_COMBOS = [("", "不使用"), ("f", "說話鍵＋F"), ("tab", "說話鍵＋Tab"), ("enter", "說話鍵＋Enter")]
TRANSLATE_TO = [("", "不翻譯"), ("en", "英文"), ("ja", "日文"), ("ko", "韓文"), ("vi", "越南文"), ("id", "印尼文"),
                ("th", "泰文"), ("es", "西班牙文"), ("fr", "法文"), ("de", "德文")]
DEVICES = [("auto", "自動"), ("cuda", "顯示卡（GPU）"), ("cpu", "CPU（較慢，用小模型）")]
TONES = [("formal", "正式"), ("chat", "聊天"), ("cleanup", "一般")]
APP_NAMES = {
    "outlook.exe": "Outlook",
    "olk.exe": "Outlook（新版）",
    "thunderbird.exe": "Thunderbird",
    "line.exe": "LINE",
    "linelauncher.exe": "LINE（啟動器）",
    "ms-teams.exe": "Teams",
    "teams.exe": "Teams（舊版）",
    "discord.exe": "Discord",
    "slack.exe": "Slack",
    "telegram.exe": "Telegram",
    "whatsapp.exe": "WhatsApp",
    "messenger.exe": "Messenger",
    "winword.exe": "Word",
    "chrome.exe": "Chrome",
    "msedge.exe": "Edge",
    "notepad.exe": "記事本",
    "explorer.exe": "檔案總管",
}


def app_label(exe, desc=""):
    """清單上顯示的程式名稱：認得的用中文名，不認得用執行檔的「檔案描述」，再不行用檔名。"""
    return APP_NAMES.get(exe) or desc or exe.removesuffix(".exe")


def app_choices(found):
    """[(執行檔, 描述)] → {顯示名稱: 執行檔}；同名的程式加上檔名區分。"""
    labels = {}
    for exe, desc in sorted(found, key=lambda x: app_label(*x).lower()):
        label = app_label(exe, desc)
        if label in labels:
            label = f"{label}（{exe}）"
        labels[label] = exe
    return labels


def app_from_input(text, choices):
    """挑選的顯示名稱換回執行檔；自己打的照舊當成執行檔名稱（補上 .exe）。"""
    text = text.strip()
    if text in choices:
        return choices[text]
    app = text.lower()
    return app if not app or app.endswith(".exe") else app + ".exe"


def load():
    return configfile.read(CONFIG_PATH)


def update(**fields):
    """讀最新的設定檔、只改指定欄位再寫回，不會蓋掉Saydown或詞庫視窗剛存的其他欄位。"""
    configfile.change(lambda cfg: cfg.update(fields), CONFIG_PATH)


def is_cloud(model):
    """Ollama 的雲端模型：說的話會送到網路上，不列在清單裡。model＝/api/tags 的一筆。"""
    return bool(model.get("remote_host") or model.get("remote_model") or cloud_name(model["name"]))


def cloud_name(name):
    return name.endswith(("-cloud", ":cloud"))


def ollama_models(cfg):
    base = cfg.get("ollama_url", "http://127.0.0.1:11434/api/chat").rsplit("/api/", 1)[0]
    try:
        tags = requests.get(base + "/api/tags", timeout=2).json()
        return sorted(m["name"] for m in tags.get("models", []) if "embed" not in m["name"] and not is_cloud(m))
    except (requests.RequestException, ValueError):
        return []


def split_hotkeys(hotkeys):
    main = next((k for k, m in hotkeys.items() if m == "cleanup"), "right alt")
    formal = next((k for k, m in hotkeys.items() if m == "formal"), "")
    return main, formal


def parse_days(text, old):
    """保留天數欄位的內容 → 天數（0＝不限，最多 3650）；負數或不是數字就用原本的。"""
    try:
        value = int(text)
    except ValueError:
        return old
    return min(3650, value) if value >= 0 else old


def days_question(value, old, count):
    """改保留天數會刪掉紀錄時要問的話，不必問就回傳空字串。count＝會刪掉幾筆，None＝算不出來。"""
    longer = value == 0 or (isinstance(old, (int, float)) and 0 < old <= value)
    if longer or count == 0:
        return ""
    lost = f" {count} 筆" if count else "一些"
    before = f"維持原本的 {old} 天" if old else "維持不限天數"
    return (f"保留天數改成 {value} 天，會永久刪除 {value} 天以前的{lost}歷史紀錄，刪掉就找不回來。\n\n"
            f"確定要改嗎？按「否」會{before}。")


def sync_question(folder, more, less, computers, unread=0):
    """開始共用前要問的話：會發生什麼事、詞會放到哪裡。"""
    found = f"資料夾裡已經有：{'、'.join(computers)}。\n" if computers else (
        "資料夾裡還沒有別台電腦的詞庫。如果另一台已經開始共用，請先按「否」，等雲端硬碟同步完再試。\n")
    if unread:
        found += f"有 {unread} 個檔現在讀不到，之後讀到會再合併。\n"
    change = (f"這台的詞庫會多 {more} 項、少 {less} 項。" if more or less else "這台的詞庫不會變。")
    return (f"詞庫、同音自動換和改錯對照會放到：\n{folder}\n\n{found}{change}\n\n"
            "詞庫裡如果有學生姓名，也會一起放進雲端硬碟，請不要把這個資料夾分享給別人。\n"
            "歷史紀錄和其他設定不會放上去。\n\n要開始共用嗎？")


def sync_text(folder, state):
    """設定視窗顯示的共用狀態。"""
    if not folder:
        return "沒有共用，詞庫只在這台電腦"
    if state.get("error"):
        return f"{state['error']}，連上後會自動繼續"
    names, at = state.get("computers") or [], state.get("at")
    if not names or not at:
        return "準備中…"
    when = time.strftime("%m/%d %H:%M", time.localtime(at))
    only = "；還沒看到另一台" if len(names) < 2 else ""
    return f"{when} 已同步：{'、'.join(names)}{only}"


def run_window():
    import tkinter as tk
    from tkinter import messagebox, ttk

    import glass

    glass.dpi_aware()
    root = tk.Tk()
    root.withdraw()
    if history.config_problem(root):
        root.destroy()
        return
    root.deiconify()
    cfg = load()
    root.title("Saydown・設定")
    sc = glass.scale(root)
    w, tall = glass.fit(root, 560 * sc, 900 * sc)  # 筆電螢幕矮、縮放大時縮小，不要超出畫面
    root.minsize(min(int(520 * sc), w), min(int(760 * sc), tall))
    glass.apply(root)
    glass.style(root)
    BG, PANEL, INK, MUTED, ACCENT, FONT = glass.KEY, glass.CARD, glass.INK, glass.MUTED, glass.ACCENT, glass.FONT

    page = glass.scroll_page(root)  # 視窗太矮時可以捲動，下面的設定才不會被切掉
    head = tk.Frame(page, bg=BG)
    head.pack(fill="x", padx=22, pady=(16, 2))
    tk.Label(head, text="設定", bg=BG, fg=INK, font=glass.TITLE).pack(side="left")
    # 版本放最上面：1080 高的螢幕上最下面要捲動才看得到
    glass.Button(head, "更新紀錄", lambda: changelog.open_window(root), bg=BG).pack(side="right", padx=(10, 0))
    tk.Label(head, text=changelog.summary(), bg=BG, fg=MUTED, font=FONT).pack(side="right", pady=(4, 0))
    status = tk.Label(head, bg=BG, fg=ACCENT, font=glass.FONT_BOLD)
    status.pack(side="left", padx=(12, 0), pady=(8, 0))

    def saved(**fields):
        try:
            update(**fields)
            status.config(text="已儲存", fg=ACCENT)
        except OSError:
            status.config(text="儲存失敗，請再試一次", fg=glass.DANGER)
        root.after(1500, lambda: status.config(text=""))

    def card(title, expand=False):
        glass.section(page, title).pack(fill="x", padx=24, pady=(12, 4))
        c = glass.Card(page, expand=expand)
        c.pack(fill="both" if expand else "x", expand=expand, padx=14)
        return c.body

    def row(parent, label):
        line = tk.Frame(parent, bg=PANEL)
        line.pack(fill="x", pady=5)
        tk.Label(line, text=label, bg=PANEL, fg=INK, font=FONT, width=12, anchor="w").pack(side="left")
        return line

    # ---- 快捷鍵 ----
    keys = card("快捷鍵")
    main, formal = split_hotkeys(cfg.get("hotkeys", {}))
    main_var = tk.StringVar(value=dict(MAIN_KEYS).get(main, main))
    formal_var = tk.StringVar(value=dict(FORMAL_KEYS).get(formal, formal or "不使用"))

    def save_hotkeys(*_):
        main_key = {v: k for k, v in MAIN_KEYS}.get(main_var.get(), main_var.get())
        formal_key = {v: k for k, v in FORMAL_KEYS}.get(formal_var.get(), "")
        # 手動加在設定檔的其他快捷鍵（例如翻英文鍵）原樣保留，只換這兩個
        hotkeys = {k: m for k, m in load().get("hotkeys", {}).items() if m not in ("cleanup", "formal")}
        hotkeys.pop(main_key, None)
        hotkeys[main_key] = "cleanup"
        if formal_key and formal_key != main_key:
            hotkeys.pop(formal_key, None)
            hotkeys[formal_key] = "formal"
        elif formal_key:  # 和說話鍵同一個鍵不能用：畫面改回「不使用」，不要看起來設好了其實沒有
            formal_var.set("不使用")
        saved(hotkeys=hotkeys)

    line = row(keys, "說話鍵")
    field, box = glass.combo(line, main_var, [v for _, v in MAIN_KEYS])
    field.pack(side="left")
    box.bind("<<ComboboxSelected>>", save_hotkeys)
    line = row(keys, "正式語氣鍵")
    field, box = glass.combo(line, formal_var, [v for _, v in FORMAL_KEYS])
    field.pack(side="left")
    box.bind("<<ComboboxSelected>>", save_hotkeys)
    combo = cfg.get("formal_combo", "f")
    combo_var = tk.StringVar(value=dict(FORMAL_COMBOS).get(combo, f"說話鍵＋{combo.upper()}" if combo else "不使用"))
    line = row(keys, "正式語氣組合")
    field, box = glass.combo(line, combo_var, [v for _, v in FORMAL_COMBOS])
    field.pack(side="left")
    box.bind("<<ComboboxSelected>>",
             lambda e: saved(formal_combo={v: k for k, v in FORMAL_COMBOS}.get(combo_var.get(), combo)))

    # ---- 辨識與修稿 ----
    engine = card("辨識與修稿")
    device_var = tk.StringVar(value=dict(DEVICES).get(cfg.get("whisper_device", "auto"), "自動"))
    line = row(engine, "語音辨識")
    if paths.CPU_ONLY:  # CPU 版沒有 NVIDIA 函式庫，選不了顯示卡
        device_var.set("CPU（CPU 版安裝檔）")
    field, box = glass.combo(line, device_var, [v for _, v in DEVICES], width=22,
                             state="disabled" if paths.CPU_ONLY else "readonly")
    field.pack(side="left")
    box.bind("<<ComboboxSelected>>",
             lambda e: saved(whisper_device={v: k for k, v in DEVICES}[device_var.get()]))

    polish = tk.BooleanVar(value=cfg.get("polish", True))
    models = ollama_models(cfg)
    model_var = tk.StringVar(value=cfg.get("ollama_model", ""))
    line = row(engine, "修稿")
    glass.Toggle(line, polish, lambda: (saved(polish=polish.get()), refresh_polish())).pack(side="left")
    polish_hint = tk.Label(line, bg=PANEL, fg=MUTED, font=FONT)
    polish_hint.pack(side="left", padx=(12, 0))
    line = row(engine, "修稿模型")
    field, model_box = glass.combo(line, model_var, models, width=26)
    field.pack(side="left")
    model_box.bind("<<ComboboxSelected>>", lambda e: (saved(ollama_model=model_var.get()), refresh_polish()))

    def refresh_polish():
        on = polish.get()
        model_box.config(state="readonly" if on and models else "disabled")
        if not on:
            polish_hint.config(text="直接貼上辨識結果，不需要 Ollama")
        elif not models:
            polish_hint.config(text="找不到 Ollama 或修稿模型")
        elif cloud_name(model_var.get()):
            polish_hint.config(text="雲端模型：說的話會送到網路上")
        else:
            polish_hint.config(text="")

    refresh_polish()

    # ---- 輸出 ----
    out = card("輸出")
    current = cfg.get("translate_to")
    if current is None:  # 舊設定只有 translate: true（＝英文）
        current = "en" if cfg.get("translate", False) else ""
    translate = tk.StringVar(value=dict(TRANSLATE_TO).get(current, "不翻譯"))
    beep = tk.BooleanVar(value=cfg.get("beep", True))
    keep_clip = tk.BooleanVar(value=cfg.get("keep_clipboard", True))
    keep = tk.BooleanVar(value=cfg.get("history", True))
    live = tk.BooleanVar(value=cfg.get("live_preview", True))
    learn = tk.BooleanVar(value=cfg.get("auto_learn", True))
    days = tk.StringVar(value=str(cfg.get("history_keep_days", 30)))

    line = row(out, "翻譯")
    field, box = glass.combo(line, translate, [v for _, v in TRANSLATE_TO], width=10)
    field.pack(side="left")
    box.bind("<<ComboboxSelected>>",
             lambda e: saved(translate_to={v: k for k, v in TRANSLATE_TO}[translate.get()]))
    line = row(out, "留在剪貼簿")
    glass.Toggle(line, keep_clip, lambda: saved(keep_clipboard=keep_clip.get())).pack(side="left")
    tk.Label(line, text="說完的文字可到別處按 Ctrl+V 再貼", bg=PANEL, fg=MUTED, font=FONT).pack(side="left", padx=(12, 0))
    line = row(out, "提示音")
    glass.Toggle(line, beep, lambda: saved(beep=beep.get())).pack(side="left")
    line = row(out, "即時預覽")
    glass.Toggle(line, live, lambda: saved(live_preview=live.get())).pack(side="left")
    line = row(out, "自動學詞")
    glass.Toggle(line, learn, lambda: saved(auto_learn=learn.get())).pack(side="left")
    line = row(out, "歷史紀錄")
    glass.Toggle(line, keep, lambda: saved(history=keep.get())).pack(side="left")
    tk.Label(line, text="保留", bg=PANEL, fg=MUTED, font=FONT).pack(side="left", padx=(18, 6))

    asking = []  # 確認視窗開著時欄位會失去焦點，不要再問一次

    def save_days(*_):
        old = load().get("history_keep_days", 30)
        if asking or days.get().strip() == str(old):  # 沒改就不寫入
            return
        value = parse_days(days.get(), old)
        if value != old:
            try:
                count = history.count_expired(value)
            except Exception:
                count = None  # 算不出來也要問，不能直接刪
            question = days_question(value, old, count)
            if question:
                asking.append(1)
                try:
                    if not messagebox.askyesno("Saydown", question, default="no", icon="warning", parent=root):
                        value = old
                finally:
                    asking.clear()
        days.set(str(value))  # 超出範圍時顯示實際存下的天數
        if value != old:
            saved(history_keep_days=value)

    field, spin = glass.entry(line, days, width=5)
    field.pack(side="left")
    spin.bind("<FocusOut>", save_days)
    spin.bind("<Return>", save_days)
    tk.Label(line, text="天（0＝不限）", bg=PANEL, fg=MUTED, font=FONT).pack(side="left", padx=6)

    # ---- 共用詞庫 ----
    share = card("幾台電腦共用詞庫")
    line = row(share, "共用詞庫")
    sync_hint = tk.Label(share, bg=PANEL, fg=MUTED, font=FONT, anchor="w", justify="left", wraplength=int(470 * sc))
    sync_hint.pack(fill="x", pady=(0, 4))

    placed, busy = [None], []

    def background(work, done):
        """雲端硬碟可能很慢：在背景做，做完回到畫面的執行緒呼叫 done(結果)；失敗時結果是那個錯誤。"""
        result = []

        def run():
            try:
                result.append(work())
            except Exception as e:  # 一定要有結果，不然畫面會一直停在「讀取中…」
                result.append(e)

        def wait():
            done(result[0]) if result else root.after(150, wait)

        threading.Thread(target=run, daemon=True).start()
        wait()

    def show_sync():
        if busy:
            return
        folder = load().get("sync_dir") or ""
        sync_hint.config(text=sync_text(folder, wordsync.status()) + (f"\n{folder}" if folder else ""))
        if placed[0] == bool(folder):  # 沒變就不重排，免得閃爍或剛好按不到
            return
        placed[0] = bool(folder)
        for button in (start_button, pick_button, stop_button):
            button.pack_forget()
        for button in ((stop_button,) if folder else (start_button, pick_button)):
            button.pack(side="left", padx=(0, 8))

    def poll_sync():
        try:
            show_sync()
        except (OSError, ValueError):
            pass
        root.after(3000, poll_sync)

    def start_sync(find, create=False):
        """find()＝找出要用的資料夾，在背景執行；找不到回傳 None。"""
        if busy:
            return
        cfg = load()
        busy.append(1)
        sync_hint.config(text="讀取中…")

        def work():
            folder = find()
            return folder and (str(folder), wordsync.preview(cfg, folder))

        def ask(found):
            busy.clear()
            if isinstance(found, Exception):
                return failed()
            if not found:
                messagebox.showinfo("Saydown", "找不到 Google 雲端硬碟。\n\n請先安裝「Google 雲端硬碟電腦版」並登入"
                                    "（兩台電腦要用同一個帳號），或按「選資料夾」改用別的雲端硬碟。", parent=root)
            elif messagebox.askyesno("Saydown", sync_question(found[0], *found[1]), parent=root):
                busy.append(1)
                background(lambda: create and os.makedirs(found[0], exist_ok=True), lambda e: finish(found[0], e))
                return
            show_sync()

        def finish(folder, error):
            busy.clear()
            if isinstance(error, Exception):
                return failed()
            saved(sync_dir=folder)
            show_sync()

        def failed():
            show_sync()
            messagebox.showerror("Saydown", "這個資料夾現在不能用，請確認雲端硬碟已經打開，再試一次。", parent=root)

        background(work, ask)

    def start_google():
        def find():
            drive = wordsync.google_drive()
            return drive and drive / wordsync.FOLDER

        start_sync(find, create=True)

    def pick_folder():
        from tkinter import filedialog

        folder = filedialog.askdirectory(parent=root, title="選一個每台電腦都會同步的資料夾", mustexist=True)
        if folder:
            start_sync(lambda: os.path.normpath(folder))

    def stop_sync():
        saved(sync_dir="")
        show_sync()

    start_button = glass.Button(line, "用 Google 雲端硬碟共用", start_google, kind="accent")
    pick_button = glass.Button(line, "選資料夾", pick_folder)
    stop_button = glass.Button(line, "停止共用", stop_sync)
    poll_sync()

    # ---- 新版 ----
    news = card("新版")
    remind = tk.BooleanVar(value=cfg.get("update_check", True))
    line = row(news, "新版提醒")
    glass.Toggle(line, remind, lambda: (saved(update_check=remind.get()), show_news())).pack(side="left")
    news_hint = tk.Label(line, bg=PANEL, fg=MUTED, font=FONT)
    news_button = glass.Button(line, "檢查新版", lambda: check_news())
    news_button.pack(side="right")
    news_hint.pack(side="left", padx=(12, 0))

    def show_news(text=""):
        version = updates.available()
        news_button.set_text("下載新版" if version else "檢查新版")
        news_hint.config(text=f"有新版 {version}" if version else text or (
            "每天看一次，有新版會通知" if remind.get() else "已關閉，可以自己按右邊檢查"))

    def check_news():
        version = updates.available()
        if version:
            os.startfile(updates.link(version))
            return
        news_hint.config(text="檢查中…")

        background(updates.check, lambda found: show_news(
            "已經是最新版" if isinstance(found, str) else
            "現在查不到，請稍後再試" if isinstance(found, ValueError) else "連不上網路，請稍後再試"))

    show_news()

    # ---- 依程式切換語氣 ----
    tones = card("依程式切換語氣")  # 不伸展：整頁可以捲動，高度跟著內容
    tone_names = dict(TONES)
    tree = ttk.Treeview(tones, columns=("app", "tone"), show="headings", height=4, selectmode="browse")
    tree.heading("app", text="程式", anchor="w")
    tree.heading("tone", text="語氣", anchor="w")
    tree.column("app", width=int(260 * sc), anchor="w")
    tree.column("tone", width=int(100 * sc), anchor="w")

    def refresh_tones():
        tree.delete(*tree.get_children())
        table = load().get("app_tones", {})
        for app, tone in sorted(table.items(), key=lambda kv: APP_NAMES.get(kv[0], kv[0]).lower()):
            name = app_label(app)
            tree.insert("", "end", iid=app, values=(name, tone_names.get(tone, tone)))

    add = tk.Frame(tones, bg=PANEL)
    add.pack(fill="x", side="bottom", pady=(10, 0))
    scroll = glass.Scrollbar(tones, command=tree.yview)
    tree.configure(yscrollcommand=scroll.set)
    scroll.pack(side="right", fill="y")
    tree.pack(fill="both", expand=True)
    app_var = tk.StringVar()
    tone_var = tk.StringVar(value="正式")
    choices = {}

    def list_apps():  # 每次打開下拉選單都重抓：剛開的程式也會出現
        import apps

        try:
            choices.clear()
            choices.update(app_choices(apps.open_apps()))
        except OSError:
            pass
        entry.configure(values=list(choices))

    # 從開著的程式挑；不在清單上的也可以直接打執行檔名稱
    field, entry = glass.combo(add, app_var, [], width=20, state="normal")
    entry.configure(postcommand=list_apps)
    field.pack(side="left")
    field, _ = glass.combo(add, tone_var, [v for _, v in TONES], width=6)
    field.pack(side="left", padx=8)

    def add_tone(*_):
        app = app_from_input(app_var.get(), choices)
        if not app:
            return
        table = load().get("app_tones", {})
        table[app] = {v: k for k, v in TONES}[tone_var.get()]
        saved(app_tones=table)
        app_var.set("")
        refresh_tones()

    def remove_tone():
        picked = tree.selection()
        if not picked:
            return
        table = load().get("app_tones", {})
        table.pop(picked[0], None)
        saved(app_tones=table)
        refresh_tones()

    glass.Button(add, "新增", add_tone, kind="accent").pack(side="left")
    glass.Button(add, "刪除", remove_tone, kind="danger").pack(side="right")
    entry.bind("<Return>", add_tone)
    refresh_tones()

    tk.Frame(page, bg=BG, height=int(14 * sc)).pack(fill="x")
    def close(*_):
        save_days()  # 改了保留天數直接關視窗或按 Esc，也要存起來
        root.destroy()

    # 視窗高度配合內容：螢幕放得下就全部顯示不必捲動，放不下（筆電、縮放大）才出現捲軸
    root.update_idletasks()
    w, tall = glass.fit(root, 560 * sc, page.winfo_reqheight())
    root.minsize(min(int(520 * sc), w), min(int(600 * sc), tall))

    def refit():  # 清單和卡片要等視窗出現後才排到最終高度，再量一次，最下面才不會被切掉一截
        need, room = page.winfo_reqheight(), page.master.winfo_height()  # page 放在可捲動的畫布裡
        if need > room:
            glass.fit(root, root.winfo_width(), root.winfo_height() + need - room, root.winfo_x(), root.winfo_y())

    root.after(150, refit)
    root.protocol("WM_DELETE_WINDOW", close)
    root.bind("<Escape>", close)
    root.mainloop()


if __name__ == "__main__":
    if sys.stdout is None:  # pythonw
        sys.stdout = sys.stderr = open(os.devnull, "w")
    run_window()
