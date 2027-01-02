import time

import pytest

import update


@pytest.fixture(autouse=True)
def state(tmp_path, monkeypatch):
    monkeypatch.setattr(update, "STATE", tmp_path / "update.json")
    monkeypatch.setattr(update, "__version__", "1.9.0")


class Reply:
    status_code = 302

    def __init__(self, location):
        self.headers = {"Location": location} if location else {}


def github(monkeypatch, location):
    monkeypatch.setattr(update.requests, "get", lambda *a, **k: Reply(location))
    monkeypatch.setattr(update.requests, "head", lambda *a, **k: Reply(None))


def test_compare():
    assert update.newer("1.10.0") and update.newer("2.0.0")
    for same_or_bad in ("1.9.0", "1.8.9", "", None, "1.9", "新版", "1.10.0-beta"):
        assert not update.newer(same_or_bad)


def test_check_and_link(monkeypatch):
    github(monkeypatch, update.HOME + "/tag/v1.10.0")
    assert update.available() is None and update.due()
    assert update.check() == "1.10.0" == update.available()
    assert not update.due()
    monkeypatch.setattr(update.paths, "CPU_ONLY", False)
    assert update.link("1.10.0").endswith("/download/v1.10.0/Saydown-Setup-1.10.0.exe")
    monkeypatch.setattr(update.paths, "CPU_ONLY", True)
    assert update.link("1.10.0").endswith("/Saydown-Setup-1.10.0-CPU.exe")


@pytest.mark.parametrize("location", [None, "https://example.com/tag/v9.9.9", update.HOME + "/tag/v9.9.9/../x",
                                      update.HOME + "/tag/vabc", "https://github.com/login"])
def test_strange_reply_is_ignored(monkeypatch, location):
    github(monkeypatch, location)
    with pytest.raises(ValueError):
        update.check()
    assert update.available() is None and update.due()


def test_installer_not_uploaded_yet(monkeypatch):
    github(monkeypatch, update.HOME + "/tag/v1.10.0")
    missing = Reply(None)
    missing.status_code = 404
    monkeypatch.setattr(update.requests, "head", lambda *a, **k: missing)
    with pytest.raises(ValueError):
        update.check()
    assert update.available() is None and update.due()


def test_notify_once_a_week(monkeypatch):
    assert update.should_notify("1.10.0")
    update.notified("1.10.0")
    assert not update.should_notify("1.10.0")
    assert update.should_notify("1.11.0")
    update.save(notified_at=time.time() - update.AGAIN - 1)
    assert update.should_notify("1.10.0")


def test_clock_moved_back_and_broken_state():
    update.save(checked=time.time() + 9e6)
    assert update.due()
    update.STATE.write_text("壞掉", encoding="utf-8")
    assert update.due() and update.available() is None
    update.save(latest="1.10.0")
    assert update.available() == "1.10.0"
