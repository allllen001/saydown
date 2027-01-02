"""幾台電腦共用詞庫：透過雲端硬碟裡的一個資料夾，只同步詞、同音自動換的開關和改錯對照。

- 每台電腦只寫自己的那個檔，再讀大家的檔合起來，所以不會有兩台搶寫同一個檔。
- 每一項記「現在的值（null＝刪掉了）」和「什麼時候改的」，同一項以最後改的為準；刪除也會同步。
- 本機狀態 words_sync.json 記上次同步後的樣子，和現在的設定比對就知道這台改了什麼。
  先寫狀態（附上改之前的樣子 old）→ 再寫設定 → 最後拿掉 old：在哪一步當掉，都不會把收到的詞當成自己改的。
- 設定檔壞掉還原、或一次少掉一大半，不當成刪除，從紀錄補回來。
- 只有主程式會同步。雲端硬碟一律在設定檔的鎖外面讀寫，它卡住也不影響說話和存設定。
"""

import ctypes
import hashlib
import json
import logging
import os
import re
import shutil
import string
import time
import winreg
from pathlib import Path

import configfile
import learn
import paths

log = logging.getLogger("voice_input")

STATE = paths.DATA / "words_sync.json"
STATUS = paths.DATA / "words_sync_status.json"  # 給設定視窗看的：看到哪幾台、什麼時候同步過
FOLDER = "Saydown 詞庫"
LISTS = {"w": "dictionary", "s": "sound_words", "p": "replacements"}  # 鍵的開頭 → 設定檔的欄位
FORMAT = 1
MAX_BYTES, MAX_LEN = 5_000_000, 200
MAX_AT = 4_102_444_800_000  # 2100 年；超過的時間當成壞掉
LOOK_SECONDS, FULL_SECONDS = 20, 600


def _text(t):
    return isinstance(t, str) and 0 < len(t) <= MAX_LEN and t == t.strip() and "\n" not in t


def items(cfg):
    """設定檔裡要同步的每一項：{鍵: 值}。太長或頭尾有空白的不同步，留在原地。"""
    found = {}
    for kind in "ws":
        for word in cfg.get(LISTS[kind]) or []:
            if _text(word):
                found[f"{kind}:{word}"] = True
    for r in learn.replacements(cfg):
        if _text(r["from"]) and _text(r["to"]):
            found.setdefault(f"p:{r['from'].lower()}", [r["from"], r["to"]])  # 套用時不分大小寫，同一個只算一條
    return found


def clean(entries):
    """檔案裡讀到的紀錄：一項一項檢查，壞的那一項略過。"""
    good = {}
    for key, e in entries.items() if isinstance(entries, dict) else ():
        kind, _, name = key.partition(":")
        if kind not in LISTS or not _text(name) or not isinstance(e, dict):
            continue
        v, at = e.get("v"), e.get("at")
        if type(at) is not int or not 0 < at < MAX_AT:
            continue
        if v is not None:
            if kind != "p":
                if v is not True:
                    continue
            elif not (isinstance(v, list) and len(v) == 2 and all(_text(t) for t in v) and v[0].lower() == name):
                continue
        good[key] = {"v": v, "at": at}
    return good


def _rank(e):
    return e["at"], json.dumps(e["v"], ensure_ascii=False)  # 時間一樣時比內容，每台算出來才會一樣


def merge(*many):
    out = {}
    for entries in many:
        for key, e in entries.items():
            if key not in out or _rank(e) > _rank(out[key]):
                out[key] = e
    return out


def _live(entries):
    return {k: e["v"] for k, e in entries.items() if e["v"] is not None}


def local_changes(entries, old, local, broken, restored, now, deleted=()):
    """和上次的紀錄比，記下這台改了什麼。回傳（新的紀錄, 不合理而沒當成刪除的鍵）。

    old＝上次寫設定寫到一半時，寫之前的樣子；和它一樣代表還沒寫進去，不是使用者改的。
    deleted＝使用者從 Saydown 的視窗刻意刪的（configfile.change 記的），刪再多都算數。
    """
    known, entries, lost = _live(entries), dict(entries), []
    changed = [k for k in {**known, **local} if local.get(k) != known.get(k)
               and not (old is not None and local.get(k) == old.get(k))]
    wiped = set(broken)
    for kind in LISTS:
        before = sum(k[0] == kind for k in known)
        left = sum(k[0] == kind for k in local)
        gone = sum(k[0] == kind and k not in local and k not in deleted for k in changed)
        if (gone >= 10 and gone * 2 > before) or (gone >= 3 and not left):
            wiped.add(kind)
    for k in changed:
        if (restored and k in entries) or (k not in local and k not in deleted and k[0] in wiped):
            lost.append(k)
            continue
        at = entries[k]["at"] + 1 if k in entries else 1
        entries[k] = {"v": local.get(k), "at": max(now, at)}  # 時鐘不準也要蓋過看過的版本
    return entries, lost


def apply(cfg, target):
    """把設定改成 target 的樣子：原本的順序不動，新的接在後面。有改才回傳 True。"""
    local = items(cfg)
    if local == target:
        return False
    for kind, field in LISTS.items():
        want = {k: v for k, v in target.items() if k[0] == kind}
        have = {k for k in local if k[0] == kind}
        if want == {k: v for k, v in local.items() if k[0] == kind}:
            continue
        if kind != "p":
            kept = [w for w in cfg.get(field) or [] if not _text(w) or f"{kind}:{w}" in want]
            cfg[field] = kept + [k[2:] for k in want if k not in have]
            continue
        kept, done = [], set()
        for r in learn.replacements(cfg):
            k = f"p:{r['from'].lower()}"
            if not (_text(r["from"]) and _text(r["to"])):
                kept.append(r)
            elif k in want and k not in done:
                done.add(k)
                kept.append({**r, "from": want[k][0], "to": want[k][1]})
        cfg[field] = kept + [{"from": v[0], "to": v[1]} for k, v in want.items() if k not in done]
    return True


def compute(cfg, raw, state, remotes, restored, now):
    """純計算：這台的設定＋紀錄＋大家的檔 → （合併後的紀錄, 設定該有的樣子, 補回來的鍵）。"""
    local, lost = items(cfg), []
    shared = merge(*remotes)
    if state is None:  # 第一次加入：不知道這台的詞多舊，共用的已經有（或刪過）的以共用的為準
        entries = {k: {"v": v, "at": 1} for k, v in local.items() if k not in shared}
    else:
        broken = {kind for kind, field in LISTS.items() if not isinstance(raw.get(field), list)}
        entries, lost = local_changes(state["entries"], state.get("old"), local, broken, restored, now,
                                      set(cfg.get("sync_deleted") or []))
    merged = merge(entries, shared)
    live = _live(merged)
    target = {k: live[k] for k in sorted(live, key=lambda k: (merged[k]["at"], k))}
    return merged, target, [k for k in lost if k in target]


# ---- 檔案 ----

def _save(path, data, tmp=None):
    tmp = tmp or path.with_name(f"{path.stem}.{os.getpid()}.tmp")
    try:
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=1)
            f.flush()
            os.fsync(f.fileno())
        configfile._replace(tmp, path)
    except OSError:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def load_state():
    """沒有加入過（或檔案壞了）回傳 None；只是暫時讀不到會丟出 OSError，不能當成沒加入過。"""
    try:
        data = json.loads(STATE.read_text(encoding="utf-8"))
    except (FileNotFoundError, ValueError):
        return None
    if not isinstance(data, dict) or not isinstance(data.get("entries"), dict):
        return None
    state = {"entries": clean(data["entries"]), "dir": data.get("dir") or ""}
    if isinstance(data.get("old"), dict):
        state["old"] = data["old"]
    return state


def status():
    try:
        data = json.loads(STATUS.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def own_name():
    """這台電腦的檔名。由電腦本身算出來，不存檔：整個資料夾複製到另一台時才不會兩台同名。"""
    try:
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\Microsoft\Cryptography", 0,
                            winreg.KEY_READ | winreg.KEY_WOW64_64KEY) as key:
            machine = winreg.QueryValueEx(key, "MachineGuid")[0]
    except OSError:
        machine = ""
    mark = hashlib.sha256(f"{machine}|{computer()}|{os.environ.get('USERNAME', '')}".encode()).hexdigest()[:8]
    return f"Saydown-{re.sub(r'[^0-9A-Za-z一-鿿-]', '_', computer())}-{mark}.json"


def computer():
    return os.environ.get("COMPUTERNAME", "電腦")


def listing(folder):
    """資料夾裡每台電腦的檔（含雲端硬碟產生的「(1)」重複檔）。資料夾不在會丟出 OSError，不自動重建。"""
    return sorted((e.name, e.stat().st_mtime_ns, e.stat().st_size) for e in os.scandir(folder)
                  if e.name.startswith("Saydown-") and e.name.endswith(".json"))


def read_shared(folder, files=None):
    """{檔名: (電腦名稱, 紀錄)}；下載到一半、看不懂的檔先略過，下次再讀。"""
    found = {}
    for name, _, size in files if files is not None else listing(folder):
        try:
            if size > MAX_BYTES:
                continue
            data = json.loads((Path(folder) / name).read_text(encoding="utf-8"))
            if data["format"] == FORMAT and isinstance(data["entries"], dict):
                found[name] = (str(data.get("computer", ""))[:40], clean(data["entries"]))
        except (OSError, ValueError, KeyError, TypeError):
            log.info("共用詞庫有一個檔讀不懂，先略過")
    return found


def publish(folder, entries, shared):
    """和自己那個檔的內容不一樣才寫。"""
    name = own_name()
    if name in shared and shared[name][1] == entries:
        return False
    _save(Path(folder) / name, {"format": FORMAT, "computer": computer(), "entries": entries},
          Path(folder) / f"{name}.tmp")
    return True


def sync_config(remotes, now=None):
    """改這台的設定和狀態，不碰共用資料夾。remotes＝大家的紀錄；資料夾連不上或停用時給空的，
    照樣記下本機改動：再打開時才不會把刪掉的詞加回來。

    回傳（合併後的紀錄, 補回幾項, 多了幾項, 少了幾項）。
    """
    path = paths.CONFIG_PATH
    now = now or int(time.time() * 1000)
    out = {}

    def edit(cfg):
        state, restored = load_state(), paths.RESTORED.exists()
        with open(path, encoding="utf-8-sig") as f:
            raw = json.load(f)
        merged, target, lost = compute(cfg, raw, state, remotes, restored, now)
        before = items(cfg)
        if state is None:
            shutil.copyfile(path, path.with_name(f"config.before-sync-{time.strftime('%Y%m%d-%H%M%S')}.json"))
        folder = cfg.get("sync_dir") or ""
        write = cfg.pop("sync_deleted", None) is not None
        if restored and not folder and state and state["dir"]:
            folder = cfg["sync_dir"] = state["dir"]  # 設定檔還原成預設值，不是使用者關掉的
            write = True
        out.update(merged=merged, lost=len(lost), more=len(target.keys() - before.keys()),
                   less=len(before.keys() - target.keys()))
        clean_state = {"dir": folder, "entries": merged}
        if apply(cfg, target):
            _save(STATE, {**clean_state, "old": before})  # 寫不進去就停在這裡，設定不動
            out["after"] = clean_state
            return True
        if state != clean_state:
            _save(STATE, clean_state)
        return write

    configfile.change(edit, path, syncing=True)
    if "after" in out:
        _save(STATE, out["after"])
    paths.RESTORED.unlink(missing_ok=True)
    return out["merged"], out["lost"], out["more"], out["less"]


def preview(cfg, folder):
    """打開前先算：這台會多幾項、少幾項，已經有哪幾台、幾個檔讀不到。"""
    files = listing(folder) if os.path.isdir(folder) else []
    shared = read_shared(folder, files)
    _, target, _ = compute(cfg, cfg, load_state(), [e for _, e in shared.values()], paths.RESTORED.exists(),
                           int(time.time() * 1000))
    before, mine = items(cfg), own_name()
    return (len(target.keys() - before.keys()), len(before.keys() - target.keys()),
            sorted({c for name, (c, _) in shared.items() if name != mine}), len(files) - len(shared))


def google_drive():
    """Google 雲端硬碟電腦版的「我的雲端硬碟」；沒裝或沒登入回傳 None。"""
    mask = ctypes.windll.kernel32.GetLogicalDrives()
    roots = [Path(f"{c}:\\") for i, c in enumerate(string.ascii_uppercase)
             if mask >> i & 1 and ctypes.windll.kernel32.GetDriveTypeW(f"{c}:\\") == 3]  # 只看本機磁碟，網路磁碟斷線會卡很久
    for root in [*roots, Path.home(), Path.home() / "Google Drive"]:
        for name in ("我的雲端硬碟", "My Drive"):
            try:
                if (root / name).is_dir():
                    return root / name
            except OSError:
                pass
    return None


class Syncer:
    """主程式裡的背景工作。notify(標題, 內容)＝Windows 通知。"""

    def __init__(self, notify):
        self.notify = notify
        self.seen = None  # 上次處理時的（設定檔時間, 資料夾, 檔案清單）
        self.looked = self.full = 0.0
        self.error = None

    def run(self):
        time.sleep(10)  # 系統匣圖示出現前發的通知會直接不見
        while True:
            try:
                self.tick()
            except Exception as e:  # 忙線、磁碟滿：下次再試；同樣的錯誤只記一次
                if str(e) != self.error:
                    log.warning("同步詞庫失敗，稍後再試", exc_info=True)
                self.error = str(e)
            time.sleep(5)

    def tick(self):
        cfg = configfile.read()
        folder = cfg.get("sync_dir") or ""
        mtime = paths.CONFIG_PATH.stat().st_mtime_ns
        now = time.monotonic()
        if not isinstance(folder, str) or not folder:
            if self.seen != (mtime,):
                if load_state() is not None:  # 共用過、現在停用：只記這台的改動
                    self.told(sync_config([]))
                self.seen = (mtime,)
            return
        changed = self.seen is None or self.seen[:2] != (mtime, folder)
        if not changed and now - self.looked < LOOK_SECONDS:
            return
        self.looked = now
        try:
            files = listing(folder)
        except OSError:
            files = None
        if not changed and files == self.seen[2] and now - self.full < FULL_SECONDS:
            return
        if files is None and load_state() is None:
            self.report([], "連不上共用資料夾")
            return  # 第一次加入一定要先看到共用的內容
        shared = read_shared(folder, files) if files is not None else {}
        merged = self.told(sync_config([e for _, e in shared.values()]))
        if files is not None:
            try:
                publish(folder, merged, shared)
            except OSError:
                files = None
                log.info("寫不進共用資料夾，稍後再試")
        names = {c for name, (c, _) in shared.items()} | {computer()}
        self.report(sorted(names), "" if files is not None else "連不上共用資料夾")
        self.seen, self.full, self.error = (mtime, folder, files), now, None

    def told(self, result):
        """記錄和通知，回傳合併後的紀錄。"""
        merged, lost, more, less = result
        if more or less:
            log.info("同步詞庫：這台多了 %d 項、少了 %d 項", more, less)
        if lost:
            log.warning("詞庫一次少了很多，已補回 %d 項", lost)
            self.notify("詞庫少掉的詞已經補回來", f"設定檔可能壞過或被清空，已補回 {lost} 項。真的要刪的話，請在詞庫視窗刪。")
        return merged

    def report(self, computers, error):
        """存給設定視窗看；只存在這台，不放進共用資料夾，不然兩台會一直互相上傳。"""
        last = status()
        new = {"computers": computers or last.get("computers", []), "error": error,
               "at": last.get("at") if error else int(time.time())}
        if {**new, "at": 0} != {**last, "at": 0} or (new["at"] or 0) - (last.get("at") or 0) > 60:
            _save(STATUS, new)
