"""12/26 第二輪審查第 20～25 項。"""

import json

import pytest

import configfile
import learn
import paths
import voice_input as vi


# ---------- 20 換人、換地點不是聽錯 ----------

@pytest.mark.parametrize("wrong, right", [
    ("林雅亭", "林雅婷"), ("零雅婷", "林雅婷"), ("晨怡君", "陳怡君"), ("王小名", "王曉明"), ("黎捷隆", "黎傑隆"),
    ("均衣", "均一"), ("詩雨", "思羽"), ("怕的", "Padlet"),
])
def test_misheard_is_learned(wrong, right):
    assert learn.same_sound_guess(wrong, right)


@pytest.mark.parametrize("wrong, right", [
    ("陳怡君", "林雅婷"), ("王大明", "張書豪"), ("視聽教室", "電腦教室"), ("音樂教室", "自然教室"), ("李主任", "王主任"),
    ("林雅婷", "劉雅婷"), ("一年級", "七年級"), ("禮拜二", "禮拜四"), ("公開", "公假"), ("視聽室", "視聽教室"),
])
def test_replaced_is_not_learned(wrong, right):
    assert not learn.same_sound_guess(wrong, right)


def test_changing_person_in_sentence(monkeypatch):
    monkeypatch.setattr(learn, "extract_terms", lambda *a: ([], []))
    monkeypatch.setattr(learn, "common_words", lambda *a: set())
    cfg = {"dictionary": ["林雅婷"], "replacements": []}
    assert learn.study("下週三請陳怡君負責", "下週三請林雅婷負責", cfg)[1] == []
    assert learn.study("下週三請林雅亭負責", "下週三請林雅婷負責", cfg)[1] == [("林雅亭", "林雅婷")]


# ---------- 23 設定檔不見 ----------

@pytest.fixture
def lost(tmp_path, monkeypatch):
    p = tmp_path / "config.json"
    monkeypatch.setattr(paths, "DATA", tmp_path)
    monkeypatch.setattr(paths, "CONFIG_PATH", p)
    return p


def test_missing_config_comes_back_from_backup(lost):
    configfile._write(lost, {"dictionary": ["甲", "乙"]})
    assert configfile.repair() is None
    lost.unlink()
    paths.ensure_data()  # 守護程式先跑
    paths.ensure_data()  # 主程式再跑
    assert configfile.repair() == "missing"
    assert configfile.repair() is None  # 只通知一次
    assert configfile.read()["dictionary"] == ["甲", "乙"]
    assert configfile.read(configfile.backup_path(lost))["dictionary"] == ["甲", "乙"]


@pytest.mark.parametrize("backup", [None, "壞掉", "[1]"])
def test_first_run_uses_defaults(lost, backup):
    if backup:
        configfile.backup_path(lost).write_text(backup, encoding="utf-8")
    paths.ensure_data()
    assert configfile.repair() is None and "hotkeys" in json.loads(lost.read_text(encoding="utf-8"))


# ---------- 24 改口「不是是」、25「恩恩」 ----------

@pytest.mark.parametrize("said, sent", [
    ("明天帶水彩喔不是是彩色筆", "明天帶水彩喔，不是，是彩色筆"),
    ("下午三點開會，不是是四點", "下午三點開會，不是，是四點"),
    ("這題是不是是非題", "這題是不是是非題"),
    ("這題不是是非題", "這題不是是非題"),
    ("你是不是是新來的", "你是不是是新來的"),
    ("他不是是因為懶惰", "他不是是因為懶惰"),
    ("是禮拜五不是禮拜四", "是禮拜五不是禮拜四"),
    ("不是是四點", "不是是四點"),
])
def test_split_correction(said, sent):
    assert vi.split_correction(said) == sent


@pytest.mark.parametrize("said, kept", [
    ("恩恩，你先把聯絡簿交給老師", "恩恩，你先把聯絡簿交給老師"),
    ("今天請假的有小宇、恩恩、阿哲", "今天請假的有小宇、恩恩、阿哲"),
    ("恩，我知道了", "我知道了"),
    ("嗯嗯，我知道了", "我知道了"),
])
def test_nickname_is_not_filler(said, kept):
    assert vi.strip_fillers(said) == kept
