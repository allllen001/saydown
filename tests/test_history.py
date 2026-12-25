"""歷史紀錄刪除後可以復原。"""

import history


def make_db(tmp_path, monkeypatch):
    monkeypatch.setattr(history, "DB_PATH", tmp_path / "h.db")
    return history.connect()


def add(db, text, when):
    db.execute("INSERT INTO history (created_at, mode, app, raw_text, result_text, audio_seconds)"
               " VALUES (?, 'cleanup', 'notepad.exe', ?, ?, 2.5)", (when, text, text))
    db.commit()


def test_delete_then_restore_keeps_everything(tmp_path, monkeypatch):
    db = make_db(tmp_path, monkeypatch)
    add(db, "第一筆", 100.0)
    add(db, "第二筆", 200.0)
    row = history.delete_row(db, 1)
    assert db.execute("SELECT COUNT(*) FROM history").fetchone()[0] == 1
    assert history.restore_row(db, row) == 1
    back = dict(db.execute("SELECT * FROM history WHERE id = 1").fetchone())
    assert back == row


def test_restore_when_id_was_reused(tmp_path, monkeypatch):
    db = make_db(tmp_path, monkeypatch)
    add(db, "第一筆", 100.0)
    add(db, "最新一筆", 200.0)
    row = history.delete_row(db, 2)
    add(db, "刪除後新說的", 300.0)  # SQLite 會把編號 2 給這筆新的
    new_id = history.restore_row(db, row)
    assert new_id != 2
    texts = [r[0] for r in db.execute("SELECT result_text FROM history ORDER BY created_at")]
    assert texts == ["第一筆", "最新一筆", "刪除後新說的"]


def test_delete_missing_row(tmp_path, monkeypatch):
    db = make_db(tmp_path, monkeypatch)
    assert history.delete_row(db, 99) is None


# ---------- 刪掉的內容要真的消失（12/25 審查第 5 項） ----------

NAME = "王小虛".encode()


def say(text, keep_days=30):
    history.add("cleanup", "notepad.exe", text, "", text, 1, 1, 1, keep_days)


def test_deleted_text_is_gone_from_file(tmp_path, monkeypatch):
    db = make_db(tmp_path, monkeypatch)
    add(db, "請通知王小虛的家長" * 300, 100.0)  # 長到要用好幾頁
    add(db, "王小虛請假", 200.0)
    assert NAME in history.DB_PATH.read_bytes()
    history.delete_row(db, 1)
    history.delete_row(db, 2)
    db.close()
    assert NAME not in history.DB_PATH.read_bytes()


def test_expired_text_is_gone_from_file(tmp_path, monkeypatch):
    db = make_db(tmp_path, monkeypatch)
    add(db, "王小虛請假", 100.0)
    db.close()
    say("今天的")
    assert NAME not in history.DB_PATH.read_bytes()


def test_tidy_removes_only_expired(tmp_path, monkeypatch):
    # 關掉「歷史紀錄」後不會再寫新紀錄，舊的也要照天數清
    db = make_db(tmp_path, monkeypatch)
    add(db, "過期的", history.time.time() - 31 * 86400)
    add(db, "還沒過期", history.time.time() - 29 * 86400)
    history.tidy(30)
    assert [r[0] for r in db.execute("SELECT result_text FROM history")] == ["還沒過期"]
    add(db, "很久以前", 100.0)
    history.tidy(0)  # 0＝不限天數
    assert db.execute("SELECT COUNT(*) FROM history").fetchone()[0] == 2


def test_tidy_cleans_leftovers_of_old_version_once(tmp_path, monkeypatch):
    db = make_db(tmp_path, monkeypatch)
    say("留著的")
    db.execute("PRAGMA secure_delete = OFF")  # 舊版的刪法：文字還留在檔案裡
    add(db, "王小虛請假", 200.0)
    db.execute("DELETE FROM history WHERE created_at = 200.0")
    db.commit()
    stats = db.execute("SELECT * FROM daily_stats").fetchall()
    db.close()
    assert NAME in history.DB_PATH.read_bytes()
    history.tidy(30)
    assert NAME not in history.DB_PATH.read_bytes()
    db = history.connect()
    assert [r[0] for r in db.execute("SELECT result_text FROM history")] == ["留著的"]
    assert db.execute("SELECT * FROM daily_stats").fetchall() == stats
    assert db.execute("PRAGMA user_version").fetchone()[0] == history.CLEANED
    assert db.execute("PRAGMA integrity_check").fetchone()[0] == "ok"


def test_tidy_without_history_file(tmp_path, monkeypatch):
    monkeypatch.setattr(history, "DB_PATH", tmp_path / "none.db")
    history.tidy(30)
    assert not history.DB_PATH.exists()
