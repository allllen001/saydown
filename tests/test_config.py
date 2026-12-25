"""設定檔不漏存、壞了救得回來，詞庫的復原與優先順序（12/25 審查第 8、9、11～14、18 項）。"""

import json
import os
import subprocess
import sys
import types
from pathlib import Path

import pytest

import configfile
import history
import settings
import voice_input as vi

ROOT = Path(__file__).resolve().parent.parent


@pytest.fixture
def path(tmp_path, monkeypatch):
    p = tmp_path / "config.json"
    p.write_text(json.dumps({"dictionary": ["甲", "乙", "丙"], "beep": False}), encoding="utf-8")
    for module in (history, settings, vi):
        monkeypatch.setattr(module, "CONFIG_PATH", p)
    return p


def load(p):
    return json.loads(p.read_text(encoding="utf-8"))


# ---------- 設定檔 ----------

def test_two_programs_adding_words_lose_nothing(path):
    code = ("import sys, history\n"
            "from pathlib import Path\n"
            "history.CONFIG_PATH = Path(sys.argv[1])\n"
            "for i in range(60): assert history.add_word(sys.argv[2] + str(i))\n")
    env = {**os.environ, "SAYDOWN_DATA": str(path.parent)}
    both = [subprocess.Popen([sys.executable, "-c", code, str(path), name], cwd=ROOT, env=env) for name in ("a", "b")]
    assert [p.wait(60) for p in both] == [0, 0]
    assert set(load(path)["dictionary"]) == {"甲", "乙", "丙"} | {f"{n}{i}" for n in "ab" for i in range(60)}
    assert load(path)["beep"] is False


def test_change_updates_backup(path):
    vi.update_config("beep", True)
    settings.update(live_preview=False)
    assert load(path)["beep"] is True and load(path)["live_preview"] is False
    assert load(path.with_name("config.bak.json")) == load(path)


def test_broken_file_is_never_overwritten(path):
    path.write_text('{"dictionary": ["甲",', encoding="utf-8")
    with pytest.raises(OSError):
        vi.update_config("beep", True)
    with pytest.raises(ValueError):
        history.add_word("丁")
    assert path.read_text(encoding="utf-8") == '{"dictionary": ["甲",'


@pytest.mark.parametrize("bad", ['{"dictionary": ["甲",', "", "[1, 2]", "\x00\x00\x00"])
def test_repair_from_backup(path, bad):
    good = load(path)
    assert configfile.repair(path) is None  # 正常：順便備份（含手動改的）
    path.write_text(bad, encoding="utf-8")
    assert configfile.repair(path) == "backup"
    assert load(path) == good
    assert path.with_name("config.broken.json").read_text(encoding="utf-8") == bad


def test_repair_without_backup(path):
    path.write_text("壞掉", encoding="utf-8")
    path.with_name("config.bak.json").write_text("也壞掉", encoding="utf-8")
    assert configfile.repair(path) == "default"
    assert "hotkeys" in load(path)


def test_notepad_bom_is_fine(path):
    path.write_text(json.dumps({"dictionary": ["甲"]}), encoding="utf-8-sig")
    assert configfile.repair(path) is None
    assert history.add_word("乙") and load(path)["dictionary"] == ["甲", "乙"]


def test_lock_timeout_is_oserror(path, monkeypatch):
    import threading

    monkeypatch.setattr(configfile, "LOCK_SECONDS", 0.05)
    held, release = threading.Event(), threading.Event()

    def hold():
        with configfile.lock():
            held.set()
            release.wait(5)

    t = threading.Thread(target=hold)
    t.start()
    held.wait(5)
    try:
        with pytest.raises(OSError):
            settings.update(beep=True)
    finally:
        release.set()
        t.join()
    settings.update(beep=True)  # 放開後就能存


# ---------- 詞庫 ----------

def test_remove_and_restore(path):
    assert history.remove_item("dictionary", "乙") == 1
    assert history.remove_item("dictionary", "乙") is None
    history.add_word("丁")  # 刪掉之後別的程式又加了詞，不能被復原蓋掉
    history.restore_item("dictionary", "乙", 1)
    assert load(path)["dictionary"] == ["甲", "乙", "丙", "丁"]
    history.restore_item("dictionary", "乙", 1)
    assert load(path)["dictionary"].count("乙") == 1
    history.add_replacement("Cloud", "Claude")
    pair = history.load_replacements()[0]
    assert history.remove_item("replacements", pair) == 0 and history.load_replacements() == []
    history.restore_item("replacements", pair, 0)
    assert history.load_replacements() == [pair]


def test_rename_and_add_words(path):
    history.rename_word("乙", "乙二")
    assert load(path)["dictionary"] == ["甲", "乙二", "丙"]
    history.rename_word("乙二", "丙")  # 改成已經有的詞：合併
    assert load(path)["dictionary"] == ["甲", "丙"]
    assert history.add_words(["丁", " 丁 ", "甲", ""]) and load(path)["dictionary"] == ["甲", "丙", "丁"]
    assert not history.add_words(["甲"])


def test_used_words_come_first(tmp_path, monkeypatch):
    monkeypatch.setattr(history, "DB_PATH", tmp_path / "none.db")
    assert history.word_counts(["甲"]) == {}
    monkeypatch.setattr(history, "DB_PATH", tmp_path / "h.db")
    for text in ("詞001很好", "詞001又來了", "詞002"):
        history.add("cleanup", "a.exe", text, "", text, 1, 1, 1)
    words = [f"詞{i:03d}" for i in range(200)]
    tok = types.SimpleNamespace(encode=lambda text, add_special_tokens=False: types.SimpleNamespace(ids=list(text)))
    me = types.SimpleNamespace(model=types.SimpleNamespace(hf_tokenizer=tok), cfg={"dictionary": words},
                               word_use_key=None, word_use={})
    vi.VoiceInput.count_word_use(me)
    assert me.word_use["詞001"] == 2
    prompt = vi.VoiceInput.whisper_prompt(me)
    assert prompt.endswith("詞199、詞002、詞001。")  # 越後面越優先；沒用過的照舊新的優先
    assert "詞000" not in prompt


# ---------- 反白時說的是不是修改指示 ----------

@pytest.mark.parametrize("answer, edited", [("是", True), ("否", False), ("否。", False), ("不確定", True), ("", True)])
def test_edit_or_dictate(answer, edited):
    me = types.SimpleNamespace(cfg={"ollama_model": "m"}, chat=lambda payload: answer,
                               ask_llm_edit=lambda *a: "改好的", ask_llm=lambda mode, raw: raw + "。")
    me.wants_edit = types.MethodType(vi.VoiceInput.wants_edit, me)
    got = vi.VoiceInput.edit_or_dictate(me, "cleanup", "原文", "要不要報名費")
    assert got == ((True, "改好的") if edited else (False, "要不要報名費。"))


def test_dictation_over_selection_is_saved_as_dictation(monkeypatch):
    saved, pasted = [], []
    overlay = types.SimpleNamespace(processing=lambda *a: None, hide=lambda: None, flash=lambda *a: None)
    me = types.SimpleNamespace(
        cfg={"auto_learn": False}, device="cuda", transcribe_job=lambda audio, chunk: ("要不要報名費", 0),
        job_overlay=lambda: overlay, job_state=lambda *a: None, polishing=lambda: True, llm_loading=lambda: False,
        to_traditional=lambda s: s, focus_is_editable=lambda app: True, run_polish=lambda work, limit: work(),
        edit_or_dictate=lambda *a: (False, "要不要報名費？"), paste=lambda text, keep=False: pasted.append(text))
    monkeypatch.setattr(vi.history, "add", lambda *a: saved.append(a))
    vi.VoiceInput.process(me, "cleanup", vi.np.zeros(16000, vi.np.float32), selected="反白的文字")
    assert pasted == ["要不要報名費？"] and saved[0][3] == ""


# ---------- 歷史紀錄壞掉、雲端模型 ----------

def test_history_failure_notifies_once(tmp_path, monkeypatch):
    monkeypatch.setattr(history, "DB_PATH", tmp_path / "h.db")
    (tmp_path / "h.db").write_text("garbage" * 20)
    notes = []
    me = types.SimpleNamespace(cfg={}, history_warned=False, notify=lambda title, text: notes.append(title))
    me.history_failed = types.MethodType(vi.VoiceInput.history_failed, me)
    vi.VoiceInput.tidy_history(me)
    vi.VoiceInput.tidy_history(me)
    assert len(notes) == 1
    me.history_warned = False
    me.history_failed(history.sqlite3.OperationalError("database is locked"))  # 忙線不是壞掉
    assert len(notes) == 1
    assert (tmp_path / "h.db").read_text() == "garbage" * 20  # 壞檔留著


def test_cloud_models_are_not_listed(monkeypatch):
    models = [{"name": "qwen3.5:9b"}, {"name": "gpt-oss:120b-cloud"}, {"name": "big:cloud"},
              {"name": "x:1b", "remote_host": "https://ollama.com"}, {"name": "nomic-embed-text"}]
    monkeypatch.setattr(settings.requests, "get",
                        lambda *a, **k: types.SimpleNamespace(json=lambda: {"models": models}))
    assert settings.ollama_models({}) == ["qwen3.5:9b"]
