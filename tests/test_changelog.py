"""更新紀錄讀 README，標題列按鈕看得見（12/26 回報）。"""

import ctypes
import sys
import tkinter as tk

import changelog
import glass
from version import __version__


def test_latest_entry_is_this_version():
    version, date, items = changelog.entries()[0]
    assert version == __version__, "README 的版本紀錄忘了寫這一版"
    assert items and changelog.summary().endswith(f"{date} 更新")


def test_every_version_has_content():
    log = changelog.entries()
    assert log[-1][0] == "1.0.0" and all(items for _, _, items in log)
    assert len({v for v, _, _ in log}) == len(log)


def test_parse(tmp_path):
    p = tmp_path / "README.md"
    p.write_text("## 別段\n\n### 9.9.9（2020-01-01）\n- 不算\n\n## 版本紀錄\n\n### 1.1.0（2026-01-02）\n\n- 用 `甲` 做**乙**\n"
                 "- 丙\n\n### 1.0.0（2026-01-01）\n\n第一版\n\n## 授權\n- 不算\n", encoding="utf-8")
    assert changelog.entries(p) == [("1.1.0", "2026-01-02", ["用 甲 做乙", "丙"]), ("1.0.0", "2026-01-01", ["第一版"])]


def test_missing_readme(tmp_path, monkeypatch):
    monkeypatch.setattr(changelog, "README", tmp_path / "none.md")
    assert changelog.entries() == []
    assert __version__ in changelog.summary()


def test_title_bar_buttons_are_dark_on_light(monkeypatch):
    assert glass._colorref("#1d2433") == 0x33241D
    calls = {}
    real = ctypes.windll.dwmapi.DwmSetWindowAttribute

    def spy(hwnd, attr, value, size):
        calls[attr] = (value._obj.value, real(hwnd, attr, value, size))

    monkeypatch.setattr(ctypes.windll.dwmapi, "DwmSetWindowAttribute", spy)
    root = tk.Tk()
    try:
        glass.apply(root)
    finally:
        root.destroy()
    assert {a: v for a, (v, _) in calls.items()} == {20: 0, 35: 0xF3EEEC, 36: 0x33241D}
    if sys.getwindowsversion().build >= 22000:  # Windows 11：真的有套用
        assert all(result == 0 for _, result in calls.values())
