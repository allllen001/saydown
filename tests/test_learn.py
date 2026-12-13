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


def test_several_names_fixed_in_one_sentence():
    # 一句話改好幾個聽錯的產品名：加起來超過 12 字，但每處都只是一個詞，要算改字
    pasted = "我常用Cloud、Codecs跟Anti Gravity，Grog還沒用過，Mews也還沒用過。"
    edited = "我常用Claude、Codex跟Antigravity，Grok還沒用過，Muse也還沒用過。"
    assert learn.looks_like_correction(pasted, edited)


def test_big_insert_or_delete_is_not_a_correction():
    pasted = "明天下午三點在視聽教室開會，請準時出席。"
    assert not learn.looks_like_correction(pasted, pasted + "另外記得帶上學期的成績單和家長聯絡簿過來")
    assert not learn.looks_like_correction(pasted + "另外記得帶上學期的成績單和家長聯絡簿過來", pasted)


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


PASTED = "請通知王小明老師明天開會。"
EDITED = "請通知王曉明老師明天開會。"


def watch(monkeypatch, reads, here=(), sessions=(), pasted=PASTED, terms=None):
    """模擬 watch_edits。每次讀取依序拿 reads、焦點在不在原輸入框拿 here（用完都算在），
    每次 sleep 依序把口述段數換成 sessions 的值（第一次 sleep 是貼上後的等待）。"""
    import types

    import voice_input as vi

    reads, here, sessions = iter(reads), iter(here), iter(sessions)
    out = types.SimpleNamespace(learned=[], hints=[], logs=[], calls=0)
    me = types.SimpleNamespace(session=1, cfg={}, active_mode=None)

    def extract(a, b, cfg):
        out.calls += 1
        return terms(a, b) if terms else (["王曉明"] if "王曉明" in b else [], [])

    def tick(_):
        me.session = next(sessions, me.session)

    monkeypatch.setattr(vi, "foreground_exe", lambda: "claude.exe")
    monkeypatch.setattr(vi.time, "sleep", tick)
    monkeypatch.setattr(learn, "focused", lambda: ("box", pasted))
    monkeypatch.setattr(learn, "focused_element", lambda: "box" if next(here, True) else "other")
    monkeypatch.setattr(learn, "same_element", lambda a, b: a == b)
    monkeypatch.setattr(learn, "read", lambda el: next(reads, None))
    monkeypatch.setattr(learn, "extract_terms", extract)
    monkeypatch.setattr(vi.history, "add_word", lambda w: True)
    monkeypatch.setattr(vi.history, "add_replacement", lambda a, b: True)
    monkeypatch.setattr(vi.log, "info", lambda msg, *a: out.logs.append(msg % a))
    me.settle_edit = types.MethodType(vi.VoiceInput.settle_edit, me)
    me.learn_hint = out.hints.append
    me.announce_learned = lambda words, pairs=(): out.learned.extend([*words, *pairs])
    vi.VoiceInput.watch_edits(me, pasted, 1)
    return out


def test_learns_edit_made_before_sending_chat(monkeypatch):
    # 貼上 → 把名字改對 → 按 Enter 送出，輸入框變空白
    out = watch(monkeypatch, [PASTED, EDITED, ""])
    assert out.learned == ["王曉明"]
    assert "送出訊息" in out.logs[-1]


def test_sending_without_edit_learns_nothing(monkeypatch):
    out = watch(monkeypatch, [PASTED, ""])
    assert out.learned == [] and out.hints == []
    assert "送出訊息" in out.logs[-1] and "沒有改" in out.logs[-1]


def test_leave_then_come_back_and_fix(monkeypatch):
    # 貼上後切到別的視窗，回來才改字：以前一離開就停止觀察，這種修改全部漏掉
    out = watch(monkeypatch, [PASTED, PASTED, PASTED, EDITED, EDITED, ""], here=[True, False, False, True, True])
    assert out.learned == ["王曉明"]


def test_fix_then_leave_learns_right_away(monkeypatch):
    # 改好就切走：切走時馬上學到，之後內容沒再變就不再判斷，也不重複通知
    out = watch(monkeypatch, [EDITED, EDITED, EDITED, EDITED], here=[True, False, True, False])
    assert out.learned == ["王曉明"]
    assert out.calls == 1
    assert any("自動學詞" in m and "離開輸入框" in m for m in out.logs)
    assert "之後沒有再改" in out.logs[-1]


def test_next_dictation_keeps_watching_previous(monkeypatch):
    # 連續口述三段，最後才回頭改第一段
    second, third = PASTED + "第二段。", PASTED + "第二段。第三段。"
    reads = [PASTED, second, third, EDITED + "第二段。第三段。", ""]
    out = watch(monkeypatch, reads, sessions=[1, 1, 2, 3])
    assert out.learned == ["王曉明"]
    assert out.hints == []  # 中途結算時第一段還沒改：不提示
    assert any("開始下一段口述" in m and "沒有改" in m for m in out.logs)


def test_hint_when_rewritten_too_much(monkeypatch):
    # 中間補了一大段（超過 15 字）：不算改字，但要說明原因
    longer = "請通知王小明老師、其他三位科任老師、教務主任和輔導室的老師明天開會。"
    out = watch(monkeypatch, [longer])
    assert out.learned == []
    assert out.hints and "改動太大" in out.hints[0]


def test_no_hint_when_only_punctuation_changed(monkeypatch):
    out = watch(monkeypatch, ["請通知王小明老師，明天開會。"])
    assert out.learned == [] and out.hints == []


def test_hint_when_nothing_worth_learning(monkeypatch):
    out = watch(monkeypatch, ["請通知王小明老師明天下午開會。"])
    assert out.learned == []
    assert out.hints == ["有看到你改字，但沒有要記的詞"]


def test_known_word_becomes_replacement(monkeypatch):
    # 詞庫早就有的產品名又被聽成常見英文字：記成改錯對照
    pasted, edited = "我常用cloud寫教案。", "我常用Claude寫教案。"
    out = watch(monkeypatch, [edited, ""], pasted=pasted, terms=lambda a, b: ([], ["Claude"]))
    assert out.learned == ["cloud → Claude"]


def test_too_many_watches_ends_oldest(monkeypatch):
    import voice_input as vi

    old = [{"stop": False} for _ in range(vi.MAX_WATCHES)]
    monkeypatch.setattr(vi, "WATCHES", list(old))
    watch(monkeypatch, [PASTED, ""])
    assert old[0]["stop"] and not old[1]["stop"]
    assert len(vi.WATCHES) == vi.MAX_WATCHES - 1  # 自己結束後會移除


def test_replaced_ignores_growing_box():
    # 連續口述好幾段，輸入框越來越長：不能當成送出
    before = PASTED
    assert not learn.replaced(before, PASTED, PASTED + "第二段很長的內容。" * 20)
    assert not learn.replaced(before, PASTED, EDITED + "第二段很長的內容。" * 20)


def test_sort_terms_keeps_known_words():
    cfg = {"dictionary": ["Claude"]}
    new, known = learn.sort_terms(["Claude", "Padlet", "編造的詞"], "用cloud和怕的", "用Claude和Padlet", cfg)
    assert new == ["Padlet"] and known == ["Claude"]


def test_wrong_form_finds_what_was_heard():
    cfg = {"dictionary": ["Claude"]}
    assert learn.wrong_form("我常用cloud寫教案", "我常用Claude寫教案", "Claude", cfg) == "cloud"
    assert learn.wrong_form("用 Anti Gravity 做網頁", "用 Antigravity 做網頁", "Antigravity", cfg) == "Anti Gravity"
    assert learn.wrong_form("今天在視聽室開會", "今天在視聽教室開會", "視聽教室", cfg) == "視聽室"


def test_wrong_form_rejects_bad_pairs():
    cfg = {"dictionary": ["Claude", "王"], "replacements": [{"from": "cloud", "to": "Claude"}]}
    assert learn.wrong_form("用claude寫", "用Claude寫", "Claude", cfg) is None  # 只差大小寫
    assert learn.wrong_form("用cloud寫", "用Claude寫", "Claude", cfg) is None  # 已經有同一條
    assert learn.wrong_form("他來了", "Tom來了", "Tom", {}) is None  # 中文單字到處都是
    assert learn.wrong_form("用Claude寫", "用Claude Code寫", "Claude Code", {}) is None  # 只是補字，不是聽錯


def test_apply_replacements():
    pairs = [{"from": "cloud", "to": "Claude"}, {"from": "視聽室", "to": "視聽教室"}]
    assert learn.apply_replacements("我用Cloud和cloud寫", pairs) == "我用Claude和Claude寫"
    assert learn.apply_replacements("Cloudflare 和 icloud 不換", pairs) == "Cloudflare 和 icloud 不換"
    assert learn.apply_replacements("在視聽室集合", pairs) == "在視聽教室集合"
    # 跑兩次不會重複換，正確寫法包含聽錯寫法時也一樣
    twice = [{"from": "Code", "to": "Claude Code"}]
    once = learn.apply_replacements("用Code寫", twice)
    assert once == "用Claude Code寫" and learn.apply_replacements(once, twice) == once


def test_replacements_skips_broken_entries():
    cfg = {"replacements": [{"from": "a1", "to": "A1"}, {"from": ""}, "壞掉", {"from": " ", "to": "x"}]}
    assert learn.replacements(cfg) == [{"from": "a1", "to": "A1"}]
    assert learn.replacements({}) == []


def test_replacement_storage_keeps_other_settings(tmp_path, monkeypatch):
    import json

    import history

    path = tmp_path / "config.json"
    path.write_text(json.dumps({"dictionary": ["Claude"], "beep": False}), encoding="utf-8")
    monkeypatch.setattr(history, "CONFIG_PATH", path)
    assert history.load_replacements() == []  # 舊設定檔沒有這欄
    assert history.add_replacement("cloud", "Claude")
    assert not history.add_replacement("cloud", "Claude")
    cfg = json.loads(path.read_text(encoding="utf-8"))
    assert cfg == {"dictionary": ["Claude"], "beep": False, "replacements": [{"from": "cloud", "to": "Claude"}]}


def run_process(monkeypatch, heard, polished, selected=""):
    """跑一次 process：辨識結果 heard、修稿模型回傳 polished，回傳（修稿收到的原文、貼上的文字、歷史紀錄存的原文）。"""
    import types

    import voice_input as vi

    got = {}
    overlay = types.SimpleNamespace(processing=lambda *a: None, hide=lambda: None, flash=lambda *a: None)
    me = types.SimpleNamespace(
        cfg={"replacements": [{"from": "cloud", "to": "Claude"}], "auto_learn": False, "history": True},
        transcribe_job=lambda audio, chunk: (heard, 0),
        job_overlay=lambda: overlay, job_state=lambda *a: None, polishing=lambda: True,
        to_traditional=lambda s: s, focus_is_editable=lambda app: True,
        paste=lambda text, keep=False: got.__setitem__("pasted", text),
    )
    me.ask_llm = lambda mode, raw: got.__setitem__("to_llm", raw) or polished
    me.ask_llm_edit = lambda mode, sel, raw: got.__setitem__("to_llm", raw) or polished
    monkeypatch.setattr(vi.history, "add", lambda mode, app, raw, *a: got.__setitem__("saved", raw))
    vi.VoiceInput.process(me, "cleanup", [0.0] * 16000, selected=selected)
    return got


def test_process_applies_replacements(monkeypatch):
    got = run_process(monkeypatch, "我用cloud寫教案", "我用cloud寫教案。")
    assert got["to_llm"] == "我用Claude寫教案"  # 修稿前就換好
    assert got["pasted"] == "我用Claude寫教案。"  # 模型又改回去也會再換一次
    assert got["saved"] == "我用cloud寫教案"  # 歷史紀錄照實存聽到的


def test_process_keeps_selected_text_untouched(monkeypatch):
    got = run_process(monkeypatch, "改成正式語氣", "cloud 服務說明", selected="cloud 服務說明")
    assert got["pasted"] == "cloud 服務說明"
