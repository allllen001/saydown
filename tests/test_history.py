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
