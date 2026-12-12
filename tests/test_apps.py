"""設定：依程式切換語氣用挑的。"""

import apps
import settings


def test_app_choices_names_and_duplicates():
    found = [("line.exe", "LINE"), ("winword.exe", "Microsoft Word"), ("foo.exe", ""), ("a.exe", "Tool"), ("b.exe", "Tool")]
    choices = settings.app_choices(found)
    assert choices["LINE"] == "line.exe"
    assert choices["Word"] == "winword.exe"  # 認得的用中文介面習慣的名稱
    assert choices["foo"] == "foo.exe"  # 沒有描述就用檔名
    assert sorted(v for k, v in choices.items() if k.startswith("Tool")) == ["a.exe", "b.exe"]  # 同名的加檔名區分


def test_app_from_input():
    choices = {"LINE": "line.exe"}
    assert settings.app_from_input("LINE", choices) == "line.exe"
    assert settings.app_from_input("Notepad", choices) == "notepad.exe"  # 自己打的照舊
    assert settings.app_from_input("olk.exe", choices) == "olk.exe"
    assert settings.app_from_input("  ", choices) == ""


def test_open_apps_lists_running_programs():
    found = apps.open_apps()
    assert all(exe.endswith(".exe") and exe not in apps.SKIP for exe, _ in found)
