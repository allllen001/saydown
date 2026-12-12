"""使用者 12/12 決定的修稿規則：中英文不加空格、句首口頭禪要刪、明確列舉分行編號。"""

import pytest

import voice_input as vi


@pytest.mark.parametrize("raw, expected", [
    ("學生可以用均一教育平台和 PaGamO 練習數學。", "學生可以用均一教育平台和PaGamO練習數學。"),
    ("我們用 Google Classroom 派作業", "我們用Google Classroom派作業"),
    ("下午 3 點在 3 樓開 IEP 會議", "下午3點在3樓開IEP會議"),
    ("ComfyUI 跑圖", "ComfyUI跑圖"),
    ("達成率 80% 以上", "達成率80%以上"),
    ("請上 Moodle，再交作業", "請上Moodle，再交作業"),
])
def test_no_space_between_chinese_and_latin(raw, expected):
    assert vi.strip_fillers(raw) == expected


def test_spaces_kept_when_rewriting_selection():
    assert vi.strip_fillers("和 PaGamO 練習", spaces=False) == "和 PaGamO 練習"


@pytest.mark.parametrize("raw, expected", [
    ("嗯，那個，就是我想說一下，這個禮拜的作業，呃，先不用交。", "我想說一下，這個禮拜的作業，先不用交。"),
    ("那個，明天要交作業。", "明天要交作業。"),
    ("那個，那個，明天要交作業。", "明天要交作業。"),
    ("好。就是，我覺得可以。", "好。我覺得可以。"),
    ("就是說，大家要準時。", "大家要準時。"),
    ("那個學生今天請假。", "那個學生今天請假。"),
    ("就是這本書。", "就是這本書。"),
    ("我要那個，不要這個。", "我要那個，不要這個。"),
    ("那個就是我的書。", "那個就是我的書。"),
])
def test_spoken_fillers(raw, expected):
    assert vi.strip_fillers(raw) == expected


@pytest.mark.parametrize("text, expected", [
    ("第一點，準備課本；第二點，帶水壺；第三點，穿運動服。", "1. 準備課本。\n2. 帶水壺。\n3. 穿運動服。"),
    ("明天要帶三樣東西：第一，課本。第二，水壺。", "明天要帶三樣東西：\n1. 課本。\n2. 水壺。"),
    ("1. 準備課本。2. 帶水壺。3. 穿運動服。", "1. 準備課本。\n2. 帶水壺。\n3. 穿運動服。"),
    ("1. 準備課本\n2. 帶水壺", "1. 準備課本\n2. 帶水壺"),
])
def test_number_lists(text, expected):
    assert vi.number_lists(text) == expected


@pytest.mark.parametrize("text", [
    "今天的作業有兩項。\n第一項是國語習作。",
    "我們班這次段考的國語平均是87.5分。",
    "第一點，準備課本。",
    "第二點，帶水壺；第三點，穿運動服。",
])
def test_number_lists_leaves_other_text(text):
    assert vi.number_lists(text) == text
