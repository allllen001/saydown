"""說話中途改口：只有說了改口用語、又看得出新舊是同一類才切，其他一個字都不能動（12/27 審查第 30 題）。"""

import types

import pytest

import selfcorrect
import voice_input as vi


@pytest.mark.parametrize("text, answer, want", [
    ("報名費一百五，應該是一百八。", "報名費一百八", "報名費一百八。"),
    ("請李主任致詞，喔不對，王主任致詞。", "請王主任致詞", "請王主任致詞。"),
    ("通知家長星期五，不，星期六要補課", "通知家長星期六要補課", "通知家長星期六要補課"),
])
def test_cuts_the_old_saying(text, answer, want):
    got = selfcorrect.cut(text, answer)
    assert got[0] == want and got[1]


@pytest.mark.parametrize("text, answer", [
    ("他的答案不對，要改成正確的", "他的答案要改成正確的"),  # 「不對」不在小句開頭
    ("這題答案是三，不對，你再算一次", "這題答案是你再算一次"),  # 新舊不是同一類
    ("明天三點開會，不對，四點", "明天四點"),  # 會連「開會」一起不見
    ("請通知王小明，請通知王曉明", "請通知王曉明"),  # 沒說改口用語，可能兩個都要
    ("報名費一百五，應該是一百八", "報名費一百五"),  # 刪到句尾
    ("報名費一百五，應該是一百八", "報名費改為一百八"),  # 模型加字
    ("報名費一百五，應該是一百八", ""),
    # 12/27 程式審查找到的：模型刪錯了，程式要擋下來
    ("這次要帶的是雨衣 不要 帶雨傘", "這次要帶的是雨傘"),
    ("走廊上要用走的，不要，用跑的", "走廊上要用跑的"),
    ("王小美請病假，更正，王小明請事假，王小美請公假", "王小美請公假"),
    ("圖書館借書一次三本，不對，低年級一次兩本", "圖書館借書一次兩本"),
    ("便當訂二十五個，不對，老師的也要，訂二十六個", "便當訂二十六個"),
    ("明天帶美勞用具，等一下，明天還要帶圍裙", "明天還要帶圍裙"),
    ("明天要帶便當，等一下，明天還要帶餐具", "明天還要帶餐具"),
    ("請帶雨衣，不是，帶雨傘", "請帶雨傘"),
    ("不能帶手機 不是 不能帶平板喔", "不能帶平板喔"),
    ("明天帶美勞用具，等一下，明天要帶圍裙", "明天要帶圍裙"),
    ("下課要擦黑板，等一下，下課要倒垃圾", "下課要倒垃圾"),
    ("小明沒來，應該是小明生病了", "小明生病了"),
    ("先發通知單，算了，先打電話給家長", "先打電話給家長"),  # 「算了」要更像才切，留給修稿處理
    ("作業太多，算了，作業明天再交", "作業明天再交"),
    ("開會原本是三點，改成四點", "開會原本是四點"),
    ("請大家帶水彩，不對，帶雨衣跟帽子就好", "請大家帶水帶雨衣跟帽子就好"),
    ("帶水壺，帶帽子，不對，帶雨衣跟雨鞋跟襪子", "帶雨衣跟雨鞋跟襪子"),
    ("報名費一百五，應該是一百八", "報名費一百五，應該是一百八"),
])
def test_leaves_doubtful_sentences_alone(text, answer):
    assert selfcorrect.cut(text, answer) is None


@pytest.mark.parametrize("text, want", [
    ("下午兩點放學，不對不對，是三點放學", "下午三點放學"),
    ("訂二十本，喔不對啦，訂三十本", "訂三十本"),
    ("星期一值日的是陳大同，更正一下，是陳大文", "星期一值日的是陳大文"),
    ("請家長九點到，不對，應該是說九點半到", "請家長九點半到"),
    ("考第五課，啊不對，我是說考第六課", "考第六課"),
    ("明天三點，啊不是，四點開會", "明天四點開會"),
])
def test_common_ways_to_correct(text, want):
    assert selfcorrect.cut(text, want)[0] == want


def test_corrected_twice_keeps_the_last():
    text = "請陳老師負責，喔不是，林老師負責，喔更正，是黃老師負責"
    assert selfcorrect.cut(text, "請黃老師負責")[0] == "請黃老師負責"


def test_only_asks_about_sentences_with_a_cue():
    asked = []

    def ask(messages):
        asked.append(messages[-1]["content"])
        return "報名費一百八"

    text = "請通知王小明，請通知王曉明。報名費一百五，應該是一百八。不對，四點。"
    got, changes = selfcorrect.resolve(text, ask)
    assert got == "請通知王小明，請通知王曉明。報名費一百八。不對，四點。"
    assert len(asked) == 1 and changes == [("一百五", "一百八")]


def test_asks_at_most_twice():
    asked = []
    selfcorrect.resolve("一百五，應該是一百八。" * 4, lambda m: asked.append(1) or "")
    assert len(asked) == 2


def app(chat):
    me = types.SimpleNamespace(cfg={"ollama_model": "m"}, chat=chat, corrected=["舊的"])
    return me, lambda text: vi.VoiceInput.self_correct(me, text)


def test_model_failure_keeps_every_word():
    def chat(payload, timeout):
        assert timeout <= vi.CORRECT_SECONDS
        raise OSError("連不上")

    me, run = app(chat)
    assert run("報名費一百五，應該是一百八。") == "報名費一百五，應該是一百八。" and me.corrected == []


def test_esc_is_not_swallowed():
    def chat(payload, timeout):
        raise vi.PolishStopped("已按 Esc")

    with pytest.raises(vi.PolishStopped):
        app(chat)[1]("報名費一百五，應該是一百八。")


def test_plain_sentence_never_asks():
    me, run = app(None)
    assert run("這不是你的錯，是我的錯。") == "這不是你的錯，是我的錯。" and me.corrected == []
