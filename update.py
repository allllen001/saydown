"""新版提醒：到 GitHub 看有沒有比較新的版本。只查版本號，不送任何個人資料，也不會自己安裝。"""

import json
import logging
import os
import re
import time

import requests

import paths
from version import __version__

log = logging.getLogger("voice_input")

HOME = "https://github.com/allllen001/saydown/releases"
STATE = paths.DATA / "update.json"
EVERY = 24 * 3600  # 一天查一次
RETRY = 3600  # 沒網路時一小時後再試
AGAIN = 7 * 86400  # 同一版沒更新，隔這麼久再提醒一次


def number(version):
    """「1.10.0」→ (1, 10, 0)；不是版本號就回傳 None。用數字比，1.10 才會比 1.9 新。"""
    return tuple(int(n) for n in version.split(".")) if re.fullmatch(r"\d{1,4}(\.\d{1,4}){2}", version or "") else None


def newer(version):
    found = number(version)
    return bool(found) and found > number(__version__)


def fetch():
    """GitHub 上最新的版本號。用網頁的轉址，不用 API：學校很多電腦共用一個網路位址，API 容易超過次數。"""
    r = requests.get(f"{HOME}/latest", allow_redirects=False, timeout=15)
    m = re.fullmatch(re.escape(HOME) + r"/tag/v([\d.]+)", r.headers.get("Location", ""))
    if not m or not number(m[1]):
        raise ValueError(f"看不懂 GitHub 的回覆（{r.status_code}）")
    return m[1]


def link(version):
    """這台電腦適用的安裝檔。網址自己組，不用網路上讀來的。"""
    return f"{HOME}/download/v{version}/Saydown-Setup-{version}{'-CPU' if paths.CPU_ONLY else ''}.exe"


def page(version):
    return f"{HOME}/tag/v{version}"


def load():
    try:
        state = json.loads(STATE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        state = None
    return state if isinstance(state, dict) else {}


def save(**fields):
    tmp = STATE.with_name(f"update.{os.getpid()}.tmp")
    tmp.write_text(json.dumps({**load(), **fields}), encoding="utf-8")
    os.replace(tmp, STATE)


def _time(state, key):
    """上次的時間；沒有、壞掉、或電腦時鐘調回來變成未來，都當成沒做過。"""
    at = state.get(key)
    return at if isinstance(at, (int, float)) and 0 < at <= time.time() else 0


def check():
    """現在就查，回傳最新版本號；連不上會丟出錯誤。"""
    version = fetch()
    if newer(version) and requests.head(link(version), allow_redirects=False, timeout=15).status_code != 302:
        raise ValueError("新版的安裝檔還沒上傳好")
    save(latest=version, checked=time.time())
    return version


def available():
    """已經查到、比現在新的版本；沒有就回傳 None。"""
    latest = load().get("latest")
    return latest if isinstance(latest, str) and newer(latest) else None


def due():
    return time.time() - _time(load(), "checked") >= EVERY


def should_notify(version):
    """同一版提醒過就隔一週再提醒，不要每天吵。"""
    state = load()
    return state.get("notified") != version or time.time() - _time(state, "notified_at") >= AGAIN


def notified(version):
    save(notified=version, notified_at=time.time())
