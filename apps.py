"""列出目前開著視窗的程式，讓設定的「依程式切換語氣」用挑的，不必知道 line.exe 這種名稱。"""

import ctypes
import os
from ctypes import wintypes

user32 = ctypes.windll.user32
kernel32 = ctypes.windll.kernel32
version = ctypes.windll.version
dwmapi = ctypes.windll.dwmapi

PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
GW_OWNER = 4
GWL_EXSTYLE = -20
WS_EX_TOOLWINDOW = 0x80
DWMWA_CLOAKED = 14
# 系統自己的視窗或 Saydown 本身，不必列出來
SKIP = {"saydown.exe", "applicationframehost.exe", "textinputhost.exe", "shellexperiencehost.exe",
        "searchhost.exe", "startmenuexperiencehost.exe", "systemsettings.exe", "lockapp.exe",
        "python.exe", "pythonw.exe"}

user32.GetWindowLongW.restype = ctypes.c_long
kernel32.OpenProcess.restype = wintypes.HANDLE
WNDENUMPROC = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)


def exe_path(pid):
    handle = kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
    if not handle:
        return ""
    try:
        buf = ctypes.create_unicode_buffer(1024)
        size = wintypes.DWORD(len(buf))
        ok = kernel32.QueryFullProcessImageNameW(handle, 0, buf, ctypes.byref(size))
        return buf.value if ok else ""
    finally:
        kernel32.CloseHandle(handle)


def description(path):
    """執行檔「檔案描述」，例如 Microsoft Word、LINE；沒有就回傳空字串。"""
    try:
        size = version.GetFileVersionInfoSizeW(path, None)
        if not size:
            return ""
        data = ctypes.create_string_buffer(size)
        if not version.GetFileVersionInfoW(path, 0, size, data):
            return ""
        ptr, length = ctypes.c_void_p(), wintypes.UINT()
        if not version.VerQueryValueW(data, "\\VarFileInfo\\Translation", ctypes.byref(ptr), ctypes.byref(length)):
            return ""
        langs = ctypes.cast(ptr, ctypes.POINTER(wintypes.WORD * 2)).contents if length.value >= 4 else (0x0409, 0x04B0)
        key = f"\\StringFileInfo\\{langs[0]:04x}{langs[1]:04x}\\FileDescription"
        if not version.VerQueryValueW(data, key, ctypes.byref(ptr), ctypes.byref(length)) or not length.value:
            return ""
        return ctypes.wstring_at(ptr, length.value).rstrip("\x00").strip()
    except OSError:
        return ""


def _is_app_window(hwnd):
    if not user32.IsWindowVisible(hwnd) or user32.GetWindow(hwnd, GW_OWNER):
        return False
    if user32.GetWindowLongW(hwnd, GWL_EXSTYLE) & WS_EX_TOOLWINDOW or not user32.GetWindowTextLengthW(hwnd):
        return False
    cloaked = wintypes.DWORD()
    dwmapi.DwmGetWindowAttribute(hwnd, DWMWA_CLOAKED, ctypes.byref(cloaked), ctypes.sizeof(cloaked))
    return not cloaked.value  # 隱藏在背景的市集 App 視窗不算


def open_apps():
    """[(執行檔名稱小寫, 檔案描述)]，同一個程式只列一次。"""
    found = {}

    def visit(hwnd, _):
        if _is_app_window(hwnd):
            pid = wintypes.DWORD()
            user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
            path = exe_path(pid.value)
            exe = os.path.basename(path).lower()
            if exe and exe not in SKIP and exe not in found:
                found[exe] = description(path)
        return True

    user32.EnumWindows(WNDENUMPROC(visit), 0)
    return list(found.items())
