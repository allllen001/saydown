"""同音換回、擋掉吐出來的提示詞、學詞與圖示的小修正（2027-01-02）。句子都是虛構的。"""

import json
import tkinter as tk
import types

import pytest

import configfile
import glass
import history
import learn
import soundfix
import voice_input as vi

WORDS = ["代課", "調代課", "巡堂", "學扶", "學力檢測", "期中評量", "康軒", "南一", "結合韻", "注音", "授課節數", "學習扶助",
         "領域會議", "學年會議", "閩南語", "條碼號", "同意書"]


@pytest.mark.parametrize("text, want", [
    ("明天的待課老師是誰", "明天的代課老師是誰"),
    ("今天有誰去尋堂？", "今天有誰去巡堂？"),
    ("參加學服的學生", "參加學扶的學生"),
    ("家長同一書收齊了", "家長同意書收齊了"),
    ("學習撫助的名單", "學習扶助的名單"),
    ("這一課的結合運", "這一課的結合韻"),
])
def test_changes_same_sound(text, want):
    assert soundfix.fix(text, WORDS)[0] == want


@pytest.mark.parametrize("text", [
    "明天的代課老師是誰",
    "今天一定要等到下課",
    "等待課程開始",  # 切開「等待」「課程」
    "要帶課本回家",
    "健康宣導活動",
    "先做結合運動",
    "那一班還沒到",
    "這題比較難一點",
    "上課時做筆記",
    "先熟悉再開始做作業",
    "老師做給學生看",
    "事情已經做完了",
    # 2027-01-02 獨立審查找到的
    "上午授課結束後請到辦公室開會",
    "善用學習輔助軟體",
    "各領域會依課綱調整",
    "這學年會移到新大樓",
    "閩南與客家文化都要介紹",
    "這個條碼好模糊",
    "誰要帶課",
    "老師帶科展很辛苦",
    "代客泊車",
    "請學輔主任上台報告",
    "康萱今天請假",
    "請你帶顆籃球過來",
    "我今天第三節要代科任課",
    "暑假我們要去學浮潛",
    "戴克老師今天請假",
    "我要帶克寧奶粉",
    "學府路上有一家店",
    "Padlet 和 Canva",
    "",
])
def test_leaves_normal_sentences_alone(text):
    assert soundfix.fix(text, WORDS) == (text, [])


def test_longest_word_wins_and_reports_changes():
    got, changes = soundfix.fix("調待課跟待課，還有尋堂", WORDS)
    assert got == "調代課跟代課，還有巡堂"
    assert changes == [("調待課", "調代課"), ("待課", "代課"), ("尋堂", "巡堂")]
    assert soundfix.fix(got, WORDS) == (got, [])  # 再跑一次不會又改


def test_dictionary_words_are_kept():
    """詞庫裡本來就有另一個同音的寫法（兩個人、兩家店），不能換掉。"""
    assert soundfix.fix("請待課聯絡", ["代課"], ["代課", "待課"])[1] == []


def test_only_allowed_words_still_in_dictionary():
    cfg = {"dictionary": ["代課", "巡堂"], "sound_words": ["代課", "學扶"]}
    assert vi.fix_same_sound("待課、尋堂、學服", cfg)[0] == "代課、尋堂、學服"
    assert vi.fix_same_sound("待課", {"dictionary": ["代課"]}) == ("待課", [])  # 預設不換


def test_failure_keeps_original(monkeypatch):
    monkeypatch.setattr(soundfix, "fix", lambda *a: 1 / 0)
    assert vi.fix_same_sound("待課", {"dictionary": ["代課"], "sound_words": ["代課"]}) == ("待課", [])


def test_own_replacements_win():
    cfg = {"dictionary": ["代課"], "sound_words": ["代課"], "replacements": [{"from": "某某", "to": "待課"}]}
    assert vi.fix_same_sound("請待課", cfg) == ("請待課", [])


@pytest.mark.parametrize("cfg", [
    {"dictionary": ["代課"], "sound_words": None}, {"dictionary": None, "sound_words": ["代課"]},
    {"dictionary": ["代課", 3, None], "sound_words": ["代課", 3, None]},
])
def test_broken_lists_never_lose_the_sentence(cfg):
    assert vi.fix_same_sound("今天天氣很好", cfg)[0] == "今天天氣很好"


PROMPT = "說明。" + vi.PROMPT_WORDS + "康軒、南一、本土語、國圖、總課表、Claude、寵物模組、D1、ISBN。"


@pytest.mark.parametrize("text, want", [
    ("先規劃。本土語、國圖、總課表：本土語、Claude、寵物模組：本土語、Claude、寵物模組：然後再做", "先規劃。然後再做"),
    ("先規劃。康軒、南一、本土語、國圖、總課表、Claude、寵物模組、D1", "先規劃。"),  # 和提示的順序一樣
])
def test_drop_prompt_echo(text, want):
    assert vi.drop_prompt_echo(text, PROMPT)[0] == want


@pytest.mark.parametrize("text", [
    "週三的課是國圖、總課表、Claude、國圖、寵物模組、D1、ISBN、總課表，請確認",
    "一到五年級依序是康軒、南一、康軒、康軒、南一",
    "一到六年級上下學期是康軒、南一、康軒、康軒、南一、南一、康軒、康軒、南一",
    "今年完成國圖、總課表、Claude、寵物模組",
    "本土語的國圖和總課表，Claude 寵物模組",
    "康軒、南一、本土語、國圖、總課表、Claude、寵物模組、D1",  # 整句都是：可能真的在唸，留著
])
def test_keeps_spoken_lists(text):
    assert vi.drop_prompt_echo(text, PROMPT) == (text, 0)


def run(monkeypatch, heard, polished, selected="", mode="cleanup", polish=True, prompt="", run_polish=lambda work, seconds: work()):
    got = {"flash": [], "notify": []}
    overlay = types.SimpleNamespace(processing=lambda *a: None, hide=lambda: None, flash=lambda t, *a: got["flash"].append(t))
    me = types.SimpleNamespace(
        cfg={"dictionary": ["代課", "巡堂"], "sound_words": ["代課", "巡堂"], "auto_learn": False, "history": True},
        transcribe_job=lambda audio, chunk: (heard, 0), device="cuda", llm_loading=lambda: False, llm_notice=False, _prompt_cache=(None, prompt),
        run_polish=run_polish, job_overlay=lambda: overlay, notify=lambda title, text: got["notify"].append(text), job_state=lambda *a: None,
        polishing=lambda: polish, to_traditional=lambda s: s, focus_is_editable=lambda app: True,
        paste=lambda text, keep=False: got.__setitem__("pasted", text),
    )
    me.ask_llm = lambda m, raw: got.__setitem__("to_llm", raw) or polished
    me.edit_or_dictate = lambda m, sel, raw: (True, got.__setitem__("to_llm", raw) or polished)
    monkeypatch.setattr(vi.history, "add", lambda m, app, raw, *a: got.__setitem__("saved", raw))
    vi.VoiceInput.process(me, mode, vi.np.zeros(16000, vi.np.float32), selected=selected)
    return got


def test_process_fixes_before_and_after_polish(monkeypatch):
    got = run(monkeypatch, "找待課老師去尋堂", "找待課老師去巡堂。")
    assert got["to_llm"] == "找代課老師去巡堂"
    assert got["pasted"] == "找代課老師去巡堂。"
    assert got["saved"] == "找待課老師去尋堂"  # 原話留在歷史紀錄
    assert got["flash"] == ["同音換字：待課 → 代課 等 2 處"]


def test_process_fixes_without_polish(monkeypatch):
    got = run(monkeypatch, "找待課老師", "", polish=False)
    assert got["pasted"] == "找代課老師" and got["flash"] == ["同音換字：待課 → 代課"]


def test_process_echo_stays_in_history(monkeypatch):
    echo = "注音、代課、巡堂、學扶、代課、巡堂、學扶、注音、"
    got = run(monkeypatch, "先規劃，" + echo + "再開會", "", polish=False, prompt="說明。" + vi.PROMPT_WORDS + "代課、巡堂、學扶、注音。")
    assert got["pasted"] == "先規劃，再開會" and echo in got["saved"] and "歷史紀錄" in got["notify"][0]


def test_instructions_are_not_touched(monkeypatch):
    got = run(monkeypatch, "把代課改成待課", "待課名單", selected="代課名單")
    assert got["to_llm"] == "把代課改成待課"

    def timeout(work, seconds):
        raise vi.PolishStopped("等太久")

    got = run(monkeypatch, "把代課改成待課", "", mode="ask", run_polish=timeout)
    assert got["pasted"] == "把代課改成待課" and got["flash"] == ["未修稿：等太久"]


def test_translation_shows_what_was_changed(monkeypatch):
    got = run(monkeypatch, "找待課老師", "Find the substitute", mode="english")
    assert got["pasted"] == "Find the substitute" and got["flash"] == ["同音換字：待課 → 代課"]


def test_rename_carries_the_switch(tmp_path, monkeypatch):
    path = tmp_path / "config.json"
    monkeypatch.setattr(history, "CONFIG_PATH", path)
    path.write_text(json.dumps({"dictionary": ["代課", "巡堂"], "sound_words": ["代課"]}), encoding="utf-8")
    history.rename_word("代課", "調代課")
    cfg = configfile.read(path)
    assert cfg["dictionary"] == ["調代課", "巡堂"] and cfg["sound_words"] == ["調代課"]
    history.rename_word("調代課", "巡堂")  # 合併：用「巡堂」自己的設定（關）
    cfg = configfile.read(path)
    assert cfg["dictionary"] == ["巡堂"] and cfg["sound_words"] == []


def test_process_leaves_selected_and_translation(monkeypatch):
    assert run(monkeypatch, "改短一點", "待課名單", selected="待課名單")["pasted"] == "待課名單"
    assert run(monkeypatch, "找待課老師", "待課", mode="english")["pasted"] == "待課"


def test_icon_error_does_not_break_the_job(monkeypatch):
    class Icon:
        @property
        def icon(self):
            return None

        @icon.setter
        def icon(self, value):
            raise OSError("無效的游標控制代碼")

    monkeypatch.setattr(vi, "make_icon", lambda state: None)
    vi.VoiceInput.set_state(types.SimpleNamespace(icon=Icon()), "idle", "待命中")


def test_focus_error_counts_as_unreadable(monkeypatch):
    def broken():
        raise OSError("事件無法啟動任何訂閱者")

    monkeypatch.setattr(learn, "_uia", lambda: (types.SimpleNamespace(GetFocusedElement=broken), None))
    assert learn.focused_element() is None and learn.focused() == (None, None)


def test_sentences_are_not_learned(monkeypatch):
    monkeypatch.setattr(learn, "extract_terms", lambda *a: (["我現在寫會議稿", "視聽教室", "吉他社"], []))
    monkeypatch.setattr(learn, "common_words", lambda words, cfg: set())
    new, _, _ = learn.study("在視聽室寫", "在視聽教室寫", {"dictionary": []})
    assert new == ["視聽教室", "吉他社"]


# ---------- 設定檔與詞庫視窗 ----------

def test_broken_sound_words(tmp_path):
    path = tmp_path / "config.json"
    path.write_text('{"sound_words": null}', encoding="utf-8")
    assert configfile.read(path)["sound_words"] == []
    path.write_text('{"sound_words": ["代課", 3]}', encoding="utf-8")
    assert configfile.read(path)["sound_words"] == ["代課"]


def walk(widget):
    yield widget
    for child in widget.winfo_children():
        yield from walk(child)


def test_dictionary_window_switch(tmp_path, monkeypatch):
    path = tmp_path / "config.json"
    path.write_text(json.dumps({"dictionary": ["代課", "Padlet"], "replacements": [{"from": "怕的", "to": "Padlet"}]}), encoding="utf-8")
    monkeypatch.setattr(history, "CONFIG_PATH", path)
    buttons, real = {}, glass.Button

    def button(parent, text, command=None, **kw):
        made = real(parent, text, command, **kw)
        buttons[text] = (command, made)
        return made

    monkeypatch.setattr(glass, "Button", button)
    root = tk.Tk()
    try:
        root.withdraw()
        glass.style(root)
        history.open_dictionary(root, alone=True)
        win = root._dict_win[0]
        box = next(w for w in walk(win) if isinstance(w, tk.Listbox))
        toggle, made = buttons["打開"]

        def pick(i):
            box.selection_clear(0, "end")
            box.selection_set(i)
            box.event_generate("<<ListboxSelect>>")
            root.update()

        def saved():
            return json.loads(path.read_text(encoding="utf-8")).get("sound_words", [])

        root.update()
        assert made.winfo_manager() == ""  # 沒選詞
        pick(1)
        assert made.winfo_manager() == ""  # 英文
        pick(2)
        assert made.winfo_manager() == ""  # 改錯對照
        pick(0)
        assert made.winfo_manager() == "pack"
        toggle()
        assert saved() == ["代課"]
        toggle()
        assert saved() == []
        assert json.loads(path.read_text(encoding="utf-8"))["dictionary"] == ["代課", "Padlet"]
    finally:
        root.destroy()
