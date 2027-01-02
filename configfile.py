"""讀寫 config.json。主程式、設定視窗、歷史與詞庫視窗是不同的程序，都要經過這裡才不會互相蓋掉。

- 改設定：鎖住「讀最新的 → 改 → 寫回」整段，兩邊同時加詞也不會漏掉。
- 每次寫好（和啟動時）留一份備份 config.bak.json；啟動時設定檔壞了就用它還原。
"""

import ctypes
import json
import os
import time
from contextlib import contextmanager
from ctypes import wintypes

import paths

LOCK_SECONDS = 5

k32 = ctypes.WinDLL("kernel32", use_last_error=True)
k32.CreateMutexW.restype = wintypes.HANDLE
k32.CreateMutexW.argtypes = (ctypes.c_void_p, wintypes.BOOL, wintypes.LPCWSTR)
k32.WaitForSingleObject.argtypes = (wintypes.HANDLE, wintypes.DWORD)
k32.WaitForSingleObject.restype = wintypes.DWORD
k32.ReleaseMutex.argtypes = k32.CloseHandle.argtypes = (wintypes.HANDLE,)


@contextmanager
def lock():
    """跨程序的鎖；等太久就丟出 OSError，和寫不進檔案一樣處理。"""
    handle = k32.CreateMutexW(None, False, "Local\\SaydownConfig")
    if not handle:
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        # 0＝拿到了；0x80＝上一個程式拿著鎖就結束了，一樣算拿到（檔案是整份換上的，不會寫到一半）
        if k32.WaitForSingleObject(handle, int(LOCK_SECONDS * 1000)) not in (0, 0x80):
            raise OSError("設定檔忙線中")
        try:
            yield
        finally:
            k32.ReleaseMutex(handle)
    finally:
        k32.CloseHandle(handle)


def read(path=None):
    """讀設定檔；內容不對就丟出 ValueError。utf-8-sig：記事本存成有 BOM 的 UTF-8 也讀得懂。"""
    with open(path or paths.CONFIG_PATH, encoding="utf-8-sig") as f:
        cfg = json.load(f)
    if not isinstance(cfg, dict):
        raise ValueError("設定檔的內容不是設定（最外層要是 { }）")
    return _tidy(cfg)


def _tidy(cfg):
    """清單和對照類的欄位手動改壞時（例如寫成 null）改用預設值，不要讓快捷鍵或辨識整個失敗。"""
    words = cfg.get("dictionary")
    if isinstance(words, str):
        words = [words]
    if "dictionary" in cfg:
        cfg["dictionary"] = [w for w in words if isinstance(w, str) and w.strip()] if isinstance(words, list) else []
    if "sound_words" in cfg:
        sounds = cfg["sound_words"]
        cfg["sound_words"] = [w for w in sounds if isinstance(w, str)] if isinstance(sounds, list) else []
    if "replacements" in cfg and not isinstance(cfg["replacements"], list):
        cfg["replacements"] = []
    for key in ("hotkeys", "app_tones"):
        if key in cfg and not isinstance(cfg[key], dict):
            with open(paths.DEFAULT_CONFIG, encoding="utf-8") as f:
                cfg[key] = json.load(f).get(key, {})
    return cfg


def _replace(tmp, path):
    for attempt in range(10):  # 檔案正被讀取時 Windows 會拒絕取代，稍後重試
        try:
            os.replace(tmp, path)
            return
        except PermissionError:
            if attempt == 9:
                raise
            time.sleep(0.05)


def _write(path, cfg):
    # 先寫暫存檔再換，寫到一半當掉也不會弄壞設定
    tmp = path.with_name(f"config.{os.getpid()}.tmp")
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(cfg, f, ensure_ascii=False, indent=2)
        f.flush()
        os.fsync(f.fileno())  # 突然斷電時，換上去的檔案不會是空的
    _replace(tmp, path)


def backup_path(path):
    return path.with_name("config.bak.json")


def _backup(path, cfg):
    try:
        _write(backup_path(path), cfg)
    except OSError:
        pass  # 備份失敗不影響存設定，下次再備份


def change(edit, path=None):
    """edit(cfg) 直接改 cfg；沒有東西要改就回傳 False，不寫檔。設定檔壞掉時丟出錯誤，不會蓋掉它。"""
    path = path or paths.CONFIG_PATH
    with lock():
        cfg = read(path)
        if edit(cfg) is False:
            return False
        _write(path, cfg)
        _backup(path, cfg)
    return True


def repair(path=None):
    """啟動時檢查設定檔。正常就更新備份、回傳 None；壞掉就把壞檔留成 config.broken.json，
    用備份還原（回傳 "backup"），沒有可用的備份才用預設值（回傳 "default"）。
    設定檔不見、已經由 paths.ensure_data() 用備份補回來時回傳 "missing"。"""
    path = path or paths.CONFIG_PATH
    with lock():
        try:
            cfg = read(path)
        except ValueError:
            pass
        else:
            try:
                same = read(backup_path(path)) == cfg
            except (OSError, ValueError):
                same = False
            if not same:
                _backup(path, cfg)
            mark = path.with_name("config.restored")
            if mark.exists():
                mark.unlink(missing_ok=True)
                return "missing"
            return None
        try:
            cfg, how = read(backup_path(path)), "backup"
        except (OSError, ValueError):
            cfg, how = read(paths.DEFAULT_CONFIG), "default"
        _replace(path, path.with_name("config.broken.json"))
        _write(path, cfg)
        return how
