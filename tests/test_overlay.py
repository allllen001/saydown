"""浮動列出現在前景視窗所在的螢幕。"""

import overlay


def test_bottom_center_on_primary():
    x, y = overlay.bottom_center((0, 0, 1920, 1080), 656, 134, 18, 1.0)
    assert x == (1920 - 656) // 2
    assert y == 1080 - 90 - (134 - 18)


def test_bottom_center_on_second_monitor_left_of_primary():
    # 副螢幕在主螢幕左邊：座標是負的
    x, y = overlay.bottom_center((-1366, 312, 0, 1080), 656, 134, 18, 1.0)
    assert -1366 <= x and x + 656 <= 0
    assert y == 1080 - 90 - (134 - 18)


def test_foreground_monitor_returns_a_rectangle():
    left, top, right, bottom = overlay.foreground_monitor()
    assert right > left and bottom > top
