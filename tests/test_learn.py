"""自動學詞：找出使用者改了貼上的哪一段、判斷算不算改字。"""

import learn


def test_edited_segment_finds_change():
    before = "前面的字。明天在視聽室開會。後面的字"
    after = "前面的字。明天在視聽教室開會。後面的字"
    assert learn.edited_segment(before, "明天在視聽室開會。", after) == "明天在視聽教室開會。"


def test_edited_segment_unchanged_or_missing():
    assert learn.edited_segment("abc明天開會", "明天開會", "abc明天開會") is None
    assert learn.edited_segment("abc", "不在裡面", "abc") is None


def test_edited_segment_ignores_text_typed_after():
    before = "明天開會"
    assert learn.edited_segment(before, "明天開會", "明天開會，記得帶筆") is None


def test_looks_like_correction():
    assert learn.looks_like_correction("請到視聽室集合", "請到視聽教室集合")
    assert not learn.looks_like_correction("請到視聽室集合", "請到視聽室集合。")  # 只改標點
    assert not learn.looks_like_correction("請到視聽室集合", "")
    assert not learn.looks_like_correction("今天天氣很好我們去公園", "完全不同的一段內容在這裡")


def test_norm_newlines():
    assert learn.norm("a\r\nb\rc") == "a\nb\nc"


def test_replaced_when_chat_box_cleared():
    before = "前面的字請通知王小明老師明天開會"
    pasted = "請通知王小明老師明天開會"
    assert learn.replaced(before, pasted, "")
    assert learn.replaced(before, pasted, "\r\n")
    assert learn.replaced(before, pasted, "好")
    # 還在改同一段：不算送出
    assert not learn.replaced(before, pasted, "前面的字請通知王曉明老師明天開會")
    assert not learn.replaced(before, pasted, before + "，記得帶筆")
    # 送出後又開始打完全不同的下一則
    assert learn.replaced(before, pasted, "Okay thanks, see you tomorrow morning")


def watch(monkeypatch, reads):
    """模擬 watch_edits：輸入框依序讀到 reads，回傳學到的詞與記錄。"""
    import types

    import voice_input as vi

    pasted = "請通知王小明老師明天開會。"
    reads = iter(reads)
    learned, logs = [], []
    monkeypatch.setattr(vi, "foreground_exe", lambda: "claude.exe")
    monkeypatch.setattr(vi.time, "sleep", lambda s: None)
    monkeypatch.setattr(learn, "focused", lambda: ("box", pasted))
    monkeypatch.setattr(learn, "focused_element", lambda: "box")
    monkeypatch.setattr(learn, "same_element", lambda a, b: True)
    monkeypatch.setattr(learn, "read", lambda el: next(reads, None))
    monkeypatch.setattr(learn, "extract_terms", lambda a, b, cfg: ["王曉明"] if "王曉明" in b else [])
    monkeypatch.setattr(vi.history, "add_word", lambda w: True)
    monkeypatch.setattr(vi.log, "info", lambda msg, *a: logs.append(msg % a))
    me = types.SimpleNamespace(session=1, cfg={}, announce_learned=learned.extend)
    vi.VoiceInput.watch_edits(me, pasted, 1)
    return learned, logs


def test_learns_edit_made_before_sending_chat(monkeypatch):
    # 貼上 → 把名字改對 → 按 Enter 送出，輸入框變空白
    learned, logs = watch(monkeypatch, ["請通知王小明老師明天開會。", "請通知王曉明老師明天開會。", ""])
    assert learned == ["王曉明"]
    assert "送出訊息" in logs[-1]


def test_sending_without_edit_learns_nothing(monkeypatch):
    learned, logs = watch(monkeypatch, ["請通知王小明老師明天開會。", ""])
    assert learned == []
    assert "送出訊息" in logs[-1] and "沒有改" in logs[-1]
