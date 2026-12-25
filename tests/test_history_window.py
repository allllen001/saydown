"""歷史、詞庫視窗的操作（視窗藏起來跑）與設定檔壞欄位：12/26 第二輪審查第 26～29 項。"""

import json
import tkinter as tk

import pytest

import configfile
import glass
import history
import paths
import settings
import voice_input as vi


def walk(widget):
    yield widget
    for child in widget.winfo_children():
        yield from walk(child)


class Window:
    def __init__(self, root, buttons):
        self.root, self.buttons = root, buttons
        self.tree = next(w for w in walk(root) if w.winfo_class() == "Treeview")
        self.result = next(w for w in walk(root) if isinstance(w, tk.Text))

    def click(self, text):
        self.buttons[text][0]()
        self.root.update()

    def pick(self, row):
        self.tree.selection_set(self.tree.get_children()[row])
        self.root.update()

    def type(self, text):
        self.result.delete("1.0", "end")
        self.result.insert("1.0", text)

    def text(self):
        return self.result.get("1.0", "end-1c")

    def saved(self):
        with history.connect() as db:
            return [r[0] for r in db.execute("SELECT result_text FROM history ORDER BY created_at DESC, id DESC")]

    def can_undo(self):
        return self.buttons["復原"][1].winfo_manager() == "pack"


@pytest.fixture
def window(tmp_path, monkeypatch):
    """window(drive)：開歷史視窗，用 drive(Window) 操作。"""
    monkeypatch.setattr(history, "DB_PATH", tmp_path / "h.db")
    monkeypatch.setattr(history, "CONFIG_PATH", tmp_path / "config.json")
    (tmp_path / "config.json").write_text('{"dictionary": [], "auto_learn": false}', encoding="utf-8")
    for i in range(3):
        history.add("cleanup", "a.exe", f"原文{i}", "", f"第{i}句", 1, 1, 1)
    buttons, real = {}, glass.Button

    def button(parent, text, command=None, **kw):
        made = real(parent, text, command, **kw)
        buttons[text] = (command, made)
        return made

    monkeypatch.setattr(glass, "Button", button)

    def run(drive):
        ran = []

        def mainloop(root, *_):
            root.withdraw()
            root.update()
            drive(Window(root, buttons))
            ran.append(1)
            root.destroy()

        monkeypatch.setattr(tk.Tk, "mainloop", mainloop)
        history.run_window()
        assert ran

    return run


def test_ctrl_z_in_result(window):
    def drive(w):
        w.result.insert("end", "誤打")
        w.result.edit_undo()
        assert w.text() == "第2句"
        with pytest.raises(tk.TclError):  # 不會倒回空白或別筆
            w.result.edit_undo()
        w.pick(1)
        with pytest.raises(tk.TclError):
            w.result.edit_undo()

    window(drive)


def test_undo_after_autosave(window):
    def drive(w):
        assert not w.can_undo()
        w.type("改壞了")
        w.pick(1)  # 換一筆就自動存
        assert w.saved()[0] == "改壞了" and w.can_undo()
        w.click("復原")
        assert w.saved()[0] == "第2句" and w.text() == "第2句" and not w.can_undo()

    window(drive)


def test_edit_then_delete_then_undo_twice(window):
    def drive(w):
        w.type("改過")
        w.click("刪除")  # 還沒存就刪
        assert w.saved() == ["第1句", "第0句"]
        history.add("cleanup", "a.exe", "新", "", "新的一句", 1, 1, 1)  # 編號被新紀錄用掉
        w.click("復原")
        assert "改過" in w.saved() and w.text() == "改過" and w.can_undo()
        w.click("復原")
        assert "第2句" in w.saved() and "改過" not in w.saved() and "新的一句" in w.saved()
        assert not w.can_undo()

    window(drive)


def test_undo_unsaved_typing(window):
    def drive(w):
        w.click("刪除")
        w.type("打到一半")
        w.click("復原")  # 先倒回還沒存的修改
        assert w.text() == "第1句" and w.can_undo() and len(w.saved()) == 2
        w.click("復原")
        assert w.saved()[0] == "第2句"

    window(drive)


def test_blank_result_is_not_saved(window):
    def drive(w):
        w.type("  ")
        w.pick(1)
        assert w.saved()[0] == "第2句" and not w.can_undo()

    window(drive)


# ---------- 29 設定檔的欄位壞掉 ----------

DEFAULT = json.loads(paths.DEFAULT_CONFIG.read_text(encoding="utf-8"))


@pytest.mark.parametrize("bad", [None, "甲", 3, [None, "甲", 3], {"a": 1}])
@pytest.mark.parametrize("key", ["dictionary", "replacements", "hotkeys", "app_tones"])
def test_broken_field_uses_default(tmp_path, monkeypatch, key, bad):
    p = tmp_path / "config.json"
    p.write_text(json.dumps({"beep": False, key: bad}), encoding="utf-8")
    monkeypatch.setattr(vi, "CONFIG_PATH", p)
    cfg = vi.load_config()
    assert cfg["beep"] is False
    assert all(isinstance(w, str) for w in cfg["dictionary"])
    assert vi.learn.replacements(cfg) == []
    settings.split_hotkeys(cfg["hotkeys"])
    vi.formal_combo_key(cfg)
    vi.llm_terms(cfg)
    if key in ("hotkeys", "app_tones") and not isinstance(bad, dict):
        assert cfg[key] == DEFAULT[key]


def test_word_list_keeps_good_words(tmp_path):
    p = tmp_path / "config.json"
    p.write_text('{"dictionary": [null, "甲", 3, " ", "乙"]}', encoding="utf-8")
    assert configfile.read(p)["dictionary"] == ["甲", "乙"]
    p.write_text('{"dictionary": "甲"}', encoding="utf-8")
    assert configfile.read(p)["dictionary"] == ["甲"]
    p.write_text('{"beep": true}', encoding="utf-8")
    assert configfile.read(p) == {"beep": True}  # 沒有的欄位不會多出來
