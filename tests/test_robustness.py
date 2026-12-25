"""出錯時不能讓說的話不見：剪貼簿被占用、放開按鍵的訊號遺失、設定檔打錯。"""

import ctypes
import types

import keyboard
import pytest

import clip
import voice_input as vi


class FakeUser32:
    """SetClipboardData 前幾次失敗（剪貼簿剛好被別的程式拿去用）。"""

    def __init__(self, fail_times):
        self.fail_times = fail_times
        self.calls = 0
        self.opened = 0

    def OpenClipboard(self, _):
        self.opened += 1
        return True

    def EmptyClipboard(self):
        return True

    def CloseClipboard(self):
        return True

    def SetClipboardData(self, fmt, handle):
        if fmt == clip.CF_UNICODETEXT:
            self.calls += 1
            if self.calls <= self.fail_times:
                return None
        return handle


def test_set_text_retries(monkeypatch):
    fake = FakeUser32(fail_times=1)
    monkeypatch.setattr(clip, "user32", fake)
    monkeypatch.setattr(clip.time, "sleep", lambda _: None)
    clip.set_text("你好")
    assert fake.calls == 2


def test_set_text_gives_up_with_oserror(monkeypatch):
    monkeypatch.setattr(clip, "user32", FakeUser32(fail_times=99))
    monkeypatch.setattr(clip.time, "sleep", lambda _: None)
    with pytest.raises(OSError):
        clip.set_text("你好")


def key_state(**kw):
    me = types.SimpleNamespace(
        cfg={"hotkeys": {"right alt": "cleanup"}}, keys_down=set(), key_seen={},
        active_mode=None, active_key=None, locked=False, press_time=0.0, events=[],
    )
    me.__dict__.update(kw)
    me.polishing = lambda: True
    me.start_recording = lambda mode, key: me.events.append(("start", mode))
    me.stop_recording = lambda cancel=False: me.events.append(("stop", cancel))
    me.refresh_label = lambda: None
    return me


def press(me, kind):
    return vi.VoiceInput.on_key(me, types.SimpleNamespace(name="right alt", event_type=kind))


def test_lost_key_up_next_press_sends(monkeypatch):
    # 按住說話時放開的訊號遺失（例如按著時鎖定螢幕）：再按一次要能送出，不能一直錄到 9 分鐘
    me = key_state(active_mode="cleanup", active_key="right alt", keys_down={"right alt"},
                   key_seen={"right alt": 100.0})
    monkeypatch.setattr(vi.time, "time", lambda: 105.0)
    press(me, keyboard.KEY_DOWN)
    assert me.events == [("stop", False)]


def test_key_repeat_is_ignored(monkeypatch):
    me = key_state(active_mode="cleanup", active_key="right alt", keys_down={"right alt"},
                   key_seen={"right alt": 100.0})
    monkeypatch.setattr(vi.time, "time", lambda: 100.03)
    press(me, keyboard.KEY_DOWN)
    assert me.events == []


def test_hands_free_second_press_sends(monkeypatch):
    me = key_state(active_mode="cleanup", active_key="right alt", locked=True)
    monkeypatch.setattr(vi.time, "time", lambda: 200.0)
    press(me, keyboard.KEY_DOWN)
    assert me.events == [("stop", False)]


def test_llm_notice_once_when_ollama_goes_away():
    me = types.SimpleNamespace(llm_ok=True, llm_notice=False)
    vi.VoiceInput.set_llm_ok(me, False)
    assert me.llm_notice is True  # 下一句要在浮動列說「未修稿」和原因
    me.llm_notice = False
    vi.VoiceInput.set_llm_ok(me, False)
    assert me.llm_notice is False  # 一直連不上就不再重複說
    vi.VoiceInput.set_llm_ok(me, True)
    assert me.llm_notice is False


def test_emf_round_trip_without_clipboard():
    # Office 圖形（增強型圖元檔）轉成位元組再轉回來，內容不變；不碰真的剪貼簿
    gdi32 = clip.gdi32
    gdi32.CreateEnhMetaFileW.restype = clip.wintypes.HDC
    gdi32.CloseEnhMetaFile.restype = clip.wintypes.HANDLE
    gdi32.CloseEnhMetaFile.argtypes = (clip.wintypes.HDC,)
    hdc = gdi32.CreateEnhMetaFileW(None, None, None, None)
    gdi32.Rectangle.argtypes = (clip.wintypes.HDC,) + (ctypes.c_int,) * 4
    gdi32.Rectangle(hdc, 0, 0, 40, 40)
    emf = gdi32.CloseEnhMetaFile(hdc)
    data = clip._emf_bytes(emf)
    assert data
    again = gdi32.SetEnhMetaFileBits(len(data), data)
    assert clip._emf_bytes(again) == data
    gdi32.DeleteEnhMetaFile(emf)
    gdi32.DeleteEnhMetaFile(again)


def test_wait_until_read(monkeypatch):
    calls = iter([1, 1, 0])  # 目標程式還開著剪貼簿兩次，第三次讀完
    monkeypatch.setattr(clip.user32, "GetOpenClipboardWindow", lambda: next(calls))
    monkeypatch.setattr(clip.time, "sleep", lambda s: None)
    clip.wait_until_read()
    assert next(calls, "done") == "done"


# ---------- 記錄檔不寫學到的詞（12/25 審查第 5 項） ----------

def test_clean_log_removes_learned_words(tmp_path):
    path = tmp_path / "x.log"
    keep = "2026-12-25 INFO 自動學詞（claude.exe，送出訊息）：新詞 1 個、對照 0 條\r\n"
    path.write_bytes((
        "2026-12-13 INFO 自動學詞（claude.exe，離開輸入框）：王小虛、怕的 → Padlet\r\n"
        "2026-12-13 INFO Ask 結果出現原話沒有的日期 下週三、今天，重寫一次\r\n"
        "2026-12-13 INFO 模式=cleanup 音訊=4.4s\r\n" + keep).encode())
    with open(path, "a", encoding="utf-8") as guard:  # 守護程式同時開著同一個檔案
        vi.clean_log(path)
        once = path.read_bytes()
        vi.clean_log(path)
        assert path.read_bytes() == once
        guard.write("守護寫的\n")
    text = path.read_bytes().decode()
    assert "王小虛" not in text and "Padlet" not in text and "下週三" not in text
    assert text.count("（內容已清除）") == 2
    assert "模式=cleanup 音訊=4.4s\r\n" + keep in text and text.rstrip().endswith("守護寫的")


def test_clean_log_keeps_recent_part(tmp_path):
    path = tmp_path / "x.log"
    path.write_text("".join(f"第{i}行的記錄\n" for i in range(80000)), encoding="utf-8")
    vi.clean_log(path)
    lines = path.read_text(encoding="utf-8").splitlines()
    assert path.stat().st_size <= vi.LOG_KEEP
    assert lines[-1] == "第79999行的記錄" and lines[0].startswith("第")
    vi.clean_log(tmp_path / "none.log")  # 沒有檔案也不會出錯
