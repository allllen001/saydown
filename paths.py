r"""程式資源與使用者資料的位置。

直接用原始碼執行時，一切都在程式資料夾（和以前一樣）；
打包成 exe 後程式裝在唯讀的 Program Files，設定、詞庫、歷史、記錄檔改放 %APPDATA%\Saydown。
"""

import json
import os
import shutil
import sys
from pathlib import Path

FROZEN = getattr(sys, "frozen", False)
SRC = Path(__file__).resolve().parent
RES = Path(getattr(sys, "_MEIPASS", SRC))  # 唯讀資源：圖示、預設設定、CUDA DLL
# SAYDOWN_DATA：測試時把資料放到別的資料夾，不碰平常用的設定、詞庫和歷史紀錄
DATA = (Path(os.environ["SAYDOWN_DATA"]) if os.environ.get("SAYDOWN_DATA")
        else Path(os.environ["APPDATA"]) / "Saydown" if FROZEN else SRC)
CONFIG_PATH = DATA / "config.json"
DEFAULT_CONFIG = RES / "config.example.json"
# 設定檔剛從備份或預設值還原：共用詞庫（wordsync.py）看到它，就不會把少掉的詞當成使用者刪的
RESTORED = DATA / "words_sync.restored"
ICO_PATH = RES / "saydown.ico"
# CPU 版安裝檔不含 NVIDIA 函式庫，打包時放一個標記檔，程式就一律用 CPU 辨識
CPU_ONLY = (RES / "cpu-only").exists()


def ensure_data():
    """第一次執行時建立資料夾，並產生 config.json：有備份（設定檔被誤刪）就用備份，沒有才用預設設定。"""
    DATA.mkdir(parents=True, exist_ok=True)
    if CONFIG_PATH.exists():
        return
    backup = CONFIG_PATH.with_name("config.bak.json")
    try:
        usable = isinstance(json.loads(backup.read_text(encoding="utf-8-sig")), dict)
    except (OSError, ValueError):
        usable = False
    if usable:
        # 守護程式、設定視窗也可能先跑到這裡；留個記號，主程式啟動時才知道要通知（configfile.repair）
        CONFIG_PATH.with_name("config.restored").touch()
    RESTORED.touch()
    shutil.copyfile(backup if usable else DEFAULT_CONFIG, CONFIG_PATH)


def command(role):
    """啟動 Saydown 某個部分（main／guard／history／dictionary／settings／changelog）的命令列。"""
    if FROZEN:
        return [sys.executable, f"--{role}"]
    script = {"main": "voice_input.py", "guard": "saydown_guard.py", "dictionary": "history.py"}.get(role, f"{role}.py")
    pythonw = SRC / ".venv" / "Scripts" / "pythonw.exe"
    if not pythonw.exists():
        pythonw = Path(sys.executable).with_name("pythonw.exe")
    return [str(pythonw), str(SRC / script)] + (["--dictionary"] if role == "dictionary" else [])
