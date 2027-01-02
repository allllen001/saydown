import json
import random

import pytest

import configfile
import history
import paths
import settings
import wordsync


class Crash(BaseException):
    pass


class PC:
    """一台虛構電腦：自己的資料夾、自己的共用檔名；on() 把全域路徑換成這台的。"""

    def __init__(self, mp, root, name, share, words=(), pairs=(), sounds=()):
        self.mp, self.name, self.share = mp, name, share
        self.data = root / name
        self.data.mkdir()
        self.cfg_path = self.data / "config.json"
        self.write({"beep": True, "dictionary": list(words), "sound_words": list(sounds),
                    "replacements": [{"from": a, "to": b} for a, b in pairs], "sync_dir": str(share)})
        self.on()
        self.syncer = wordsync.Syncer(lambda title, text: self.notes.append(title))
        self.notes = []

    def on(self):
        self.mp.setattr(paths, "DATA", self.data)
        self.mp.setattr(paths, "CONFIG_PATH", self.cfg_path)
        self.mp.setattr(paths, "RESTORED", self.data / "words_sync.restored")
        self.mp.setattr(wordsync, "STATE", self.data / "words_sync.json")
        self.mp.setattr(wordsync, "STATUS", self.data / "words_sync_status.json")
        self.mp.setattr(wordsync, "computer", lambda: self.name)
        return self

    def write(self, cfg):
        self.cfg_path.write_text(json.dumps(cfg, ensure_ascii=False), encoding="utf-8")

    def cfg(self):
        return json.loads(self.cfg_path.read_text(encoding="utf-8"))

    def edit(self, **fields):
        self.on()
        configfile.change(lambda c: c.update(fields))
        return self

    def add(self, *words):
        return self.edit(dictionary=self.cfg()["dictionary"] + list(words))

    def drop(self, *words):
        return self.edit(dictionary=[w for w in self.cfg()["dictionary"] if w not in words])

    def sync(self, times=1):
        self.on()
        for _ in range(times):
            self.syncer.looked = self.syncer.full = -1e9
            self.syncer.tick()
        return self

    def words(self):
        return set(self.cfg()["dictionary"])

    def all(self):
        return wordsync.items(self.cfg())


@pytest.fixture
def lab(tmp_path, monkeypatch):
    share = tmp_path / "共用"
    share.mkdir()
    return lambda name, *a, **k: PC(monkeypatch, tmp_path, name, share, *a, **k)


def both(a, b, rounds=2):
    for _ in range(rounds):
        a.sync()
        b.sync()


def test_join_add_delete_rename(lab):
    a = lab("home", ["巡堂", "Padlet"], [("怕的", "Padlet")], ["巡堂"])
    b = lab("school", ["巡堂", "課務組"], [("怕的", "Paddle"), ("cloud", "Claude")])
    both(a, b)
    assert a.all() == b.all()
    assert a.words() == {"巡堂", "Padlet", "課務組"}
    assert b.cfg()["dictionary"][:2] == ["巡堂", "課務組"]  # 原本的順序不動
    assert wordsync.items(b.cfg())["p:怕的"] == ["怕的", "Padlet"]  # 後加入的以共用的為準
    assert b.cfg()["beep"] is True and b.cfg()["sound_words"] == ["巡堂"]
    assert list(b.data.glob("config.before-sync-*.json"))
    a.drop("巡堂").edit(sound_words=[], replacements=[{"from": "Cloud", "to": "Claude"}])
    both(a, b)
    assert b.words() == {"Padlet", "課務組"} and not b.cfg()["sound_words"]
    assert b.cfg()["replacements"] == [{"from": "Cloud", "to": "Claude"}]
    b.add("巡堂")  # 刪掉又加回來
    both(b, a)
    assert "巡堂" in a.words() and a.all() == b.all()


def test_late_joiner_respects_deletions(lab):
    a = lab("home", ["甲詞", "乙詞"]).sync()
    a.drop("甲詞").sync()
    b = lab("school", ["甲詞", "丙詞"])
    both(b, a)
    assert a.words() == b.words() == {"乙詞", "丙詞"}


def test_idle_writes_nothing(lab):
    a, b = lab("home", ["甲詞"]), lab("school", ["乙詞"])
    both(a, b)
    files = [*a.share.iterdir(), a.cfg_path, b.cfg_path, a.data / "words_sync.json", b.data / "words_sync.json"]
    assert len(list(a.share.iterdir())) == 2
    before = [f.stat().st_mtime_ns for f in files]
    both(a, b, 4)
    assert before == [f.stat().st_mtime_ns for f in files]


@pytest.mark.parametrize("step", range(1, 4))
def test_crash_between_steps(lab, monkeypatch, step):
    """收到新詞、寫到一半當掉；這期間另一台又刪掉那個詞：不能復活。"""
    a, b = lab("home", ["甲詞"]), lab("school", ["甲詞"])
    both(a, b)
    b.add("新詞").drop("甲詞").sync()
    a.on()
    real, count = configfile._replace, [0]

    def crash(tmp, path):
        count[0] += 1
        if count[0] == step:
            raise Crash
        real(tmp, path)

    monkeypatch.setattr(configfile, "_replace", crash)
    with pytest.raises(Crash):
        a.sync()
    monkeypatch.setattr(configfile, "_replace", real)
    b.drop("新詞").add("甲詞").sync()
    both(a, b)
    assert a.words() == b.words() == {"甲詞"}


def test_state_cannot_be_written(lab, monkeypatch):
    a, b = lab("home", ["甲詞"]), lab("school", ["乙詞"])
    both(a, b)
    b.add("新詞").sync()
    real = wordsync._save

    def broken(path, data, tmp=None):
        if path == wordsync.STATE:
            raise OSError("磁碟滿了")
        real(path, data, tmp)

    monkeypatch.setattr(wordsync, "_save", broken)
    for _ in range(3):
        with pytest.raises(OSError):
            a.sync()
    assert "新詞" not in a.words()  # 記不下來就不動設定
    monkeypatch.setattr(wordsync, "_save", real)
    b.drop("新詞").sync()
    both(a, b)
    assert "新詞" not in a.words() | b.words()


@pytest.mark.parametrize("broken", [[], None, "x", 3, "missing"])
def test_wiped_list_is_restored(lab, broken):
    words = [f"詞語{i}" for i in range(10)]
    pairs = [(f"聽錯{i}", f"正確{i}") for i in range(30)]
    a, b = lab("home", words, pairs), lab("school")
    both(a, b)
    cfg = a.cfg()
    cfg["dictionary"] = broken
    if broken == "missing":
        del cfg["dictionary"]
    a.write(cfg)
    both(a, b)
    assert set(words) <= a.words() and a.all() == b.all() and a.notes


@pytest.mark.parametrize("backup", [True, False])
def test_repaired_config_is_not_a_deletion(lab, backup):
    a, b = lab("home", ["甲詞", "乙詞"]), lab("school")
    both(a, b)
    old = a.cfg()
    b.add("丙詞", "丁詞").sync()
    a.sync()
    bak = a.data / "config.bak.json"
    if backup:
        bak.write_text(json.dumps(old, ensure_ascii=False), encoding="utf-8")
    else:
        bak.unlink(missing_ok=True)
    a.cfg_path.write_text("壞掉{", encoding="utf-8")
    a.on()
    assert configfile.repair(paths.CONFIG_PATH) == ("backup" if backup else "default")
    both(a, b, 3)
    assert a.words() == b.words() == {"甲詞", "乙詞", "丙詞", "丁詞"}
    assert a.cfg()["sync_dir"] == str(a.share) and not paths.RESTORED.exists()


def test_config_file_deleted(lab):
    a, b = lab("home", ["甲詞", "乙詞"]), lab("school")
    both(a, b)
    a.cfg_path.unlink()
    (a.data / "config.bak.json").unlink(missing_ok=True)
    a.on()
    paths.ensure_data()
    both(a, b, 3)
    assert a.words() == b.words() == {"甲詞", "乙詞"}


def test_turn_off_and_on(lab):
    a, b = lab("home", [f"詞語{i}" for i in range(8)]), lab("school")
    both(a, b)
    a.edit(sync_dir="").sync()
    for i in range(5):
        a.drop(f"詞語{i}").sync()
    a.add("停用時加的").sync()
    both(a, b)
    assert len(b.words()) == 8  # 停用時不影響另一台
    a.edit(sync_dir=str(a.share))
    both(a, b)
    assert a.words() == b.words() == {"詞語5", "詞語6", "詞語7", "停用時加的"} and not a.notes


@pytest.mark.parametrize("off", [False, True])
def test_deleting_many_in_the_dictionary_window_is_real(lab, monkeypatch, off):
    """從詞庫視窗刪的，刪再多、再快都算數；之後檔案壞掉仍然補得回來。"""
    a, b = lab("home", [f"詞語{i}" for i in range(18)], [(f"聽錯{i}", "正確") for i in range(3)]), lab("school")
    both(a, b)
    if off:
        a.edit(sync_dir="").sync()
    a.on()
    monkeypatch.setattr(history, "CONFIG_PATH", paths.CONFIG_PATH)
    for i in range(12):
        history.remove_item("dictionary", f"詞語{i}")
    for r in list(history.load_replacements()):
        history.remove_item("replacements", r)
    history.restore_item("dictionary", "詞語0", 0)
    history.rename_word("詞語17", "改名")
    a.sync()
    a.edit(sync_dir=str(a.share))
    both(a, b)
    assert a.words() == b.words() == {"詞語0", "詞語12", "詞語13", "詞語14", "詞語15", "詞語16", "改名"}
    assert not b.cfg()["replacements"] and not a.notes and "sync_deleted" not in a.cfg()
    a.write({**a.cfg(), "dictionary": []})
    both(a, b)
    assert len(b.words()) == len(a.words()) == 7 and a.notes


def test_crash_then_turned_off(lab, monkeypatch):
    """寫完設定、還沒收尾就當掉，接著停用：停用期間的改動照樣算數。"""
    a, b = lab("home", ["甲詞"]), lab("school", ["甲詞"])
    both(a, b)
    b.add("新詞").sync()
    a.on()
    real, count = configfile._replace, [0]

    def crash(tmp, path):
        count[0] += 1
        if count[0] == 4:  # 狀態、設定、備份都寫了，收尾那次
            raise Crash
        real(tmp, path)

    monkeypatch.setattr(configfile, "_replace", crash)
    with pytest.raises(Crash):
        a.sync()
    monkeypatch.setattr(configfile, "_replace", real)
    a.edit(sync_dir="").sync()
    a.drop("甲詞").sync()
    a.add("甲詞").sync()
    a.drop("新詞").sync()
    a.edit(sync_dir=str(a.share))
    both(a, b)
    assert a.words() == b.words() == {"甲詞"}


def test_repaired_while_off(lab):
    a, b = lab("home", ["甲詞", "乙詞"]), lab("school")
    both(a, b)
    a.edit(sync_dir="").sync()
    a.cfg_path.write_text("壞", encoding="utf-8")
    a.on()
    configfile.repair(paths.CONFIG_PATH)
    a.sync(2)
    assert a.words() == {"甲詞", "乙詞"} and not paths.RESTORED.exists() and not a.cfg()["sync_dir"]
    a.drop("甲詞").sync()
    a.edit(sync_dir=str(a.share))
    both(a, b)
    assert a.words() == b.words() == {"乙詞"}


def test_folder_offline_then_back(lab):
    a, b = lab("home", ["甲詞", "乙詞"]), lab("school")
    both(a, b)
    away = a.share.with_name("離線")
    a.share.rename(away)
    a.drop("甲詞").sync()
    assert not a.share.exists() and wordsync.status()["error"]
    away.rename(a.share)
    both(a, b)
    assert a.words() == b.words() == {"乙詞"} and not wordsync.status()["error"]


def test_first_join_waits_for_folder(lab):
    a = lab("home", ["甲詞"])
    a.share.rmdir()
    a.sync(2)
    assert not (a.data / "words_sync.json").exists() and not a.share.exists() and a.words() == {"甲詞"}


def test_change_folder_keeps_deletions(lab, tmp_path):
    a, b = lab("home", ["甲詞", "乙詞"]), lab("school")
    both(a, b)
    a.drop("甲詞").sync()
    other = tmp_path / "新的"
    other.mkdir()
    a.edit(sync_dir=str(other))
    b.edit(sync_dir=str(other))
    both(b, a)
    both(b, a)
    assert a.words() == b.words() == {"乙詞"}


def test_bad_shared_files(lab):
    a, b = lab("home", ["甲詞"]), lab("school", ["乙詞"])
    both(a, b)
    good = next(f for f in a.share.iterdir() if "school" in f.name)
    (a.share / "Saydown-x.json").write_text('{"format": 1, "entr', encoding="utf-8")
    (a.share / "Saydown-y.json").write_text("[]", encoding="utf-8")
    (a.share / "Saydown-z.json").write_text(json.dumps({"format": 99, "entries": {"w:未來": {"v": True, "at": 5}}}), "utf-8")
    (a.share / "Saydown-w (1).json").write_text(json.dumps({"format": 1, "entries": {
        "w:好的": {"v": True, "at": 5}, "w:壞一": {"v": True, "at": True}, "w:壞二": {"v": "x", "at": 5},
        "w:壞三": {"v": True, "at": 10**18}, "p:甲": {"v": ["乙", "丙"], "at": 5}, "x:壞": {"v": True, "at": 5},
        "w: 空白": {"v": True, "at": 5}, "w:壞四": None}}), "utf-8")
    good.write_text("", encoding="utf-8")  # 雲端硬碟只下載到一半
    a.sync()
    assert a.words() == {"甲詞", "乙詞", "好的"}


def test_wrong_clock(lab, monkeypatch):
    a, b = lab("home", ["甲詞"]), lab("school")
    both(a, b)
    real = wordsync.time.time
    monkeypatch.setattr(wordsync.time, "time", lambda: real() + 9e8)  # 時鐘快了很多年
    a.add("未來詞").sync()
    monkeypatch.setattr(wordsync.time, "time", real)
    b.sync()
    b.drop("未來詞").sync()
    both(a, b)
    assert a.words() == b.words() == {"甲詞"}


def test_unusual_items_stay(lab):
    a, b = lab("home", ["甲詞", " 前面空白", "長" * 300]), lab("school")
    both(a, b)
    assert len(a.words()) == 3 and b.words() == {"甲詞"}


@pytest.mark.parametrize("seed", range(12))
def test_random_edits_converge(lab, monkeypatch, seed):
    """三台亂改、亂序同步、隨時當掉，最後一定一樣，而且沒有人動過的詞都還在。"""
    rnd = random.Random(seed)
    pool = [f"詞{i}號" for i in range(12)]
    pcs = [lab(n, ["固定詞", *rnd.sample(pool, 4)], [("聽錯甲", "正確甲")]) for n in ("home", "school", "laptop")]
    clock = [1_800_000_000.0]
    monkeypatch.setattr(wordsync.time, "time", lambda: clock[0])
    real = configfile._replace
    for _ in range(60):
        clock[0] += rnd.random()
        pc, w = rnd.choice(pcs), rnd.choice(pool)
        pc.on()
        what = rnd.random()
        if what < 0.35:
            pc.drop(w) if w in pc.words() else pc.add(w)
        elif what < 0.45:
            pc.edit(replacements=[{"from": "聽錯甲", "to": f"正確{rnd.randrange(3)}"}] if rnd.random() < 0.7 else [])
        elif what < 0.6:
            left = [rnd.randrange(1, 5)]

            def crash(tmp, path):
                left[0] -= 1
                if left[0] == 0:
                    raise Crash
                real(tmp, path)

            monkeypatch.setattr(configfile, "_replace", crash)
            try:
                pc.sync()
            except Crash:
                pass
            monkeypatch.setattr(configfile, "_replace", real)
        else:
            pc.sync()
    for _ in range(3):
        for pc in pcs:
            pc.sync()
    assert pcs[0].all() == pcs[1].all() == pcs[2].all()
    assert "固定詞" in pcs[0].words()


def test_preview_and_texts(lab):
    a = lab("home", ["甲詞", "乙詞"]).sync()
    a.drop("甲詞").sync()
    b = lab("school", ["甲詞", "丙詞"])
    before = b.cfg_path.read_bytes()
    assert wordsync.preview(b.cfg(), b.share) == (1, 1, ["home"], 0)
    assert b.cfg_path.read_bytes() == before and not (b.data / "words_sync.json").exists()
    text = settings.sync_question("G:/x", 1, 1, ["home"])
    assert "home" in text and "多 1 項、少 1 項" in text and "學生姓名" in text
    assert "只在這台" in settings.sync_text("", {})
    assert "還沒看到另一台" in settings.sync_text("x", {"computers": ["home"], "at": 1})
    assert "連不上" in settings.sync_text("x", {"error": "連不上共用資料夾"})
