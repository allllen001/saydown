"""辨識結果的文字處理：去贅字、幻覺過濾、換行口令、日期比對、快捷鍵設定。"""

import types

import pytest

import voice_input as vi


@pytest.mark.parametrize("raw, expected", [
    ("嗯，明天開會", "明天開會"),
    ("呃那個我們", "那個我們"),
    ("開會,請大家準時", "開會，請大家準時"),
    ("下午 3 點開會", "下午3點開會"),
    ("我們。嗯，下週見", "我們。下週見"),
    ("version 3.5 很好用", "version 3.5很好用"),  # 數字和中文之間不留空白，小數點不動
    ("價格是1,200元", "價格是1,200元"),  # 數字裡的逗號不換成全形
    ("恩慈今天請假", "恩慈今天請假"),  # 恩、欸開頭的詞不能被當成語助詞刪掉第一個字
    ("謝謝恩師", "謝謝恩師"),
    ("好。恩，那就這樣", "好。那就這樣"),
    ("欸，你看", "你看"),
])
def test_strip_fillers(raw, expected):
    assert vi.strip_fillers(raw) == expected


def test_punct_fix():
    assert "好﹚謝謝﹐再見﹒".translate(vi.PUNCT_FIX) == "好，謝謝，再見。"


@pytest.mark.parametrize("text", [
    "字幕志願者 楊茜茜",
    "中文字幕由Amara.org社區提供",
    "字幕製作：貝爾",
    "請不吝點贊訂閱轉發打賞支持明鏡與點點欄目",
    "謝謝大家",
    "感謝觀看",
    "請訂閱我的頻道",
])
def test_hallucination_dropped(text):
    assert vi.is_hallucination(text)


@pytest.mark.parametrize("text", [
    "字幕的字太小了，要放大",
    "字幕製作要完成",
    "這部影片有中文字幕嗎？",
    "感謝大家觀看今天的表演，下週見",
    "記得請家長訂閱學校的 YouTube 頻道，有活動影片",
    "謝謝大家今天的配合",
])
def test_normal_sentence_kept(text):
    assert not vi.is_hallucination(text)


@pytest.mark.parametrize("text, expected", [
    ("會議在三樓。字幕志願者 楊茜茜", "會議在三樓。"),
    ("好的。中文字幕由Amara.org社區提供", "好的。"),
    ("今天天氣很好MING PAO", "今天天氣很好"),
    ("三樓。明報加西版", "三樓。"),
    ("會議結束，請不吝點贊訂閱轉發打賞支持明鏡與點點欄目", "會議結束"),
    # 正常句子不能被切
    ("記得開字幕，字幕製作要完成", "記得開字幕，字幕製作要完成"),
    ("我在看明報的新聞", "我在看明報的新聞"),
    ("這部影片有中文字幕嗎？", "這部影片有中文字幕嗎？"),
])
def test_hallucination_tail(text, expected):
    assert vi.HALLUCINATION_TAIL.sub("", text) == expected


def test_voice_breaks():
    assert vi.apply_voice_breaks("第一點，換行，第二點。新段落，結束") == "第一點\n第二點\n\n結束"
    assert vi.apply_voice_breaks("下一段明天見") == "明天見"


def test_date_words_normalized():
    assert vi.date_words("下禮拜三跟星期天還有今日") == {"下週三", "週日", "今天"}
    assert vi.date_words("這週五") == vi.date_words("本週五")


@pytest.mark.parametrize("text, code, ok", [
    ("Hello there", "en", True),
    ("你好", "en", False),
    ("こんにちは、明日", "ja", True),
    ("这是简体", "ja", False),
    ("안녕하세요", "ko", True),
    ("Hello", "ko", False),
])
def test_translation_ok(text, code, ok):
    assert vi.translation_ok(text, code) is ok


def test_translate_target():
    assert vi.translate_target({}) == ""
    assert vi.translate_target({"translate": True}) == "en"
    assert vi.translate_target({"translate_to": "ja"}) == "ja"
    assert vi.translate_target({"translate_to": "xx"}) == ""


def test_invalid_hotkeys():
    assert vi.invalid_hotkeys({"right alt": "cleanup", "f10": "formal"}) == []
    assert vi.invalid_hotkeys({"esc": "cleanup"}) == ["esc"]
    assert vi.invalid_hotkeys({"f9": "nope"}) == ["f9"]
    assert vi.invalid_hotkeys({"mouse x3": "cleanup"}) == ["mouse x3"]
    assert vi.invalid_hotkeys({}) == ["hotkeys"]


def test_formal_combo_key():
    assert vi.formal_combo_key({"hotkeys": {"right alt": "cleanup"}}) == "f"
    assert vi.formal_combo_key({"formal_combo": "", "hotkeys": {}}) == ""
    assert vi.formal_combo_key({"formal_combo": "space", "hotkeys": {}}) == ""
    assert vi.formal_combo_key({"formal_combo": "f", "hotkeys": {"f": "cleanup"}}) == ""


# ---------- 整條辨識後處理（假的 Whisper） ----------

class FakeTokenizer:
    def encode(self, text, add_special_tokens=False):
        return types.SimpleNamespace(ids=list(text))


class FakeModel:
    hf_tokenizer = FakeTokenizer()

    def __init__(self, segments):
        self.segments = segments

    def transcribe(self, audio, **kwargs):
        return iter(self.segments), None


def seg(text, no_speech=0.0, logprob=-0.2):
    return types.SimpleNamespace(text=text, no_speech_prob=no_speech, avg_logprob=logprob)


def recognize(segments, dictionary=()):
    from opencc import OpenCC

    me = types.SimpleNamespace(model=FakeModel(segments), cfg={"dictionary": list(dictionary)}, cc=OpenCC("s2twp"))
    me.whisper_prompt = types.MethodType(vi.VoiceInput.whisper_prompt, me)
    me.to_traditional = types.MethodType(vi.VoiceInput.to_traditional, me)
    return vi.VoiceInput.recognize(me, vi.np.zeros(16000, vi.np.float32))


def test_recognize_pipeline():
    # 簡轉繁、去贅字、丟掉整段幻覺、切掉句尾署名
    out = recognize([seg("嗯，明天下午三点在视听教室开会。"), seg("字幕志愿者 杨茜茜"), seg("请大家准时。字幕志愿者 李明")])
    assert out == "明天下午三點在視聽教室開會。請大家準時。"


def test_recognize_drops_noise_segments():
    assert recognize([seg("谢谢大家", no_speech=0.9, logprob=-1.5)]) == ""
    assert recognize([seg("感謝觀看")]) == ""


def test_whisper_prompt_keeps_newest_words():
    me = types.SimpleNamespace(model=FakeModel([]), cfg={"dictionary": [f"詞{i:03d}" for i in range(200)]})
    prompt = vi.VoiceInput.whisper_prompt(me)
    assert "詞199" in prompt and "詞000" not in prompt
    assert len(prompt) <= vi.WHISPER_PROMPT_TOKENS

def test_recognize_keeps_dictionary_spelling():
    # OpenCC 會把「平台」改成「平臺」，詞庫裡的寫法要保留
    out = recognize([seg("学生可以用均一教育平台练习")], dictionary=["均一教育平台"])
    assert out == "學生可以用均一教育平台練習"
    assert recognize([seg("这个平台很好用")]) == "這個平臺很好用"  # 不在詞庫的照 OpenCC


def test_keep_dictionary_words_longest_first():
    from opencc import OpenCC

    cc = OpenCC("s2twp")
    text = cc.convert("均一教育平台和平台")
    assert vi.keep_dictionary_words(text, cc, ["平台", "均一教育平台"]) == "均一教育平台和平台"


@pytest.mark.parametrize("value, expected", [(5, 5.0), ("7", 7.0), ("abc", 540), (None, 540), (-3, 540), ("nan", 540)])
def test_number_setting(value, expected):
    assert vi.number({"max_seconds": value}, "max_seconds", 540) == expected


def test_load_config_rejects_non_object(tmp_path, monkeypatch):
    bad = tmp_path / "config.json"
    bad.write_text("[1, 2]", encoding="utf-8")
    monkeypatch.setattr(vi, "CONFIG_PATH", bad)
    with pytest.raises(ValueError):
        vi.load_config()

def thanks_seg(text):
    s = seg(text)
    s.start, s.end = 0.0, 1.0
    return s


def test_thanks_dropped_when_audio_is_silent():
    # 測試用的錄音全是 0：沒有清楚的人聲，「謝謝大家」當成雜訊幻覺
    assert recognize([thanks_seg("谢谢大家")]) == ""


def test_thanks_kept_when_clearly_spoken(monkeypatch):
    monkeypatch.setattr(vi, "clearly_spoken", lambda audio, start=0.0, end=None: True)
    assert recognize([thanks_seg("谢谢大家。")]) == "謝謝大家。"
    assert recognize([seg("今天辛苦了。"), thanks_seg("谢谢大家。")]) == "今天辛苦了。謝謝大家。"
    assert recognize([thanks_seg("感謝觀看")]) == ""  # 影片結尾客套話不管有沒有人聲都丟


def test_clearly_spoken_needs_real_speech():
    assert not vi.clearly_spoken(vi.np.zeros(32000, vi.np.float32))
    rng = vi.np.random.default_rng(0)
    assert not vi.clearly_spoken((rng.standard_normal(32000) * 0.01).astype(vi.np.float32))


# ---------- 12/25 審查：正常的句子不能被改字或刪掉 ----------

@pytest.mark.parametrize("text", [
    "請范老師把文件送到社區", "通過申訴程序的比賽項目", "余老師和于主任", "里長來學校", "不要干擾上課", "支持這個對象",
    "岳飛和郁先生", "平台上的影片", "群組裡的床和秘書", "請郁老師用迴圈計算函數",
])
def test_traditional_sentence_unchanged(text):
    assert recognize([seg(text)]) == text


@pytest.mark.parametrize("raw, expected", [
    ("计划书的内容", "計劃書的內容"),
    ("请大家准时到视听教室", "請大家準時到視聽教室"),
    ("请把视频传给我", "請把影片傳給我"),  # 整句簡體：照舊換成台灣用語
    ("請范老師把计划書送到社區", "請范老師把計劃書送到社區"),  # 繁體夾簡體：只換簡體字
    ("教室裏面為什麼這麼吵", "教室裡面為什麼這麼吵"),
])
def test_simplified_still_converted(raw, expected):
    assert recognize([seg(raw)]) == expected


@pytest.mark.parametrize("text", [
    "字幕組的同學請到三樓", "請把音樂和字幕組合在一起", "這支影片的字幕由五年甲班提供",
    "請幫我確認字幕：有沒有錯字", "請資訊小組和字幕組的同學放學後留下來", "字幕志願者請到三樓",
])
def test_talking_about_subtitles_is_kept(text):
    assert recognize([seg(text)]) == text


@pytest.mark.parametrize("text", ["感謝家長來觀看", "記得訂閱均一頻道", "字幕：放大一點"])
def test_ambiguous_phrase_kept_only_when_spoken(monkeypatch, text):
    assert recognize([thanks_seg(text)]) == ""  # 錄音全是 0：當成雜訊幻覺
    monkeypatch.setattr(vi, "clearly_spoken", lambda audio, start=0.0, end=None: True)
    assert recognize([thanks_seg(text)]) == text


@pytest.mark.parametrize("text", ["感謝您的觀看", "感謝大家觀看", "謝謝觀看", "訂閱我的頻道"])
def test_video_outro_always_dropped(text):
    assert vi.is_hallucination(text, True)


@pytest.mark.parametrize("text", ["請先轉換行程", "更換行李", "交換行事曆", "兌換行動電源", "換行政大樓", "請翻到下一段課文"])
def test_voice_breaks_leave_normal_words(text):
    assert vi.apply_voice_breaks(text) == text


def test_voice_breaks_without_punctuation():
    assert vi.apply_voice_breaks("課本換行水壺") == "課本\n水壺"
    assert vi.apply_voice_breaks("先到這裡。下一段，明天見") == "先到這裡\n\n明天見"


def test_only_filler_is_nothing():
    assert recognize([seg("嗯。")]) == ""


def test_enumeration_keeps_that():
    assert vi.strip_fillers("這個、那個、每個都要") == "這個、那個、每個都要"
