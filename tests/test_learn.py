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
