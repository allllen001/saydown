"""自動學詞：貼上後觀察使用者有沒有改字，改了就把正確寫法加入詞庫。

做法和 Typeless 一樣：貼上後用 UI Automation 讀目前輸入框的文字，
之後每 0.5 秒再讀一次，直到送出訊息、輸入框不見了或超過時限。
離開輸入框、開始下一段口述時先判斷一次，再繼續觀察（回來再改照樣學得到）。
比對貼上的那一段前後差異，每一處分開看：小幅修改（像把「視聽室」改成「視聽教室」）才算改字，
補寫或刪掉的長句子略過，不影響其他地方改對的詞。
改對的詞早就在詞庫裡時由程式直接比對，其他交給修稿模型挑，再檢查一次。
新詞加入詞庫；聽錯的寫法另外記成「聽錯的寫法 → 正確寫法」，之後辨識結果直接取代。
日常用詞（規劃、已經…）不自動收：會占掉專有名詞的位置，記成對照還會改壞別的句子。
"""

import difflib
import json
import logging
import re
import threading

import requests

MAX_TEXT = 20000  # 讀不到游標位置、只能讀整個輸入框時，太長就不觀察，避免每次讀取都很慢
NEAR = 3000  # 讀游標前後各幾個字：長文件（論文、Word）也只讀這一小段，貼上的那段一定在裡面
WATCH_SECONDS = 300
MAX_CHANGE = 15  # 一處改動最多幾個字還算「改一個詞」（長的專有名詞、英文產品名放得下）
POLL_SECONDS = 0.5  # 改完字馬上按 Enter 送出也要讀得到送出前的內容

_local = threading.local()
log = logging.getLogger("voice_input")


def _uia():
    """每條執行緒各自初始化 COM 和 UI Automation。"""
    if getattr(_local, "uia", None) is None:
        logging.getLogger("comtypes").setLevel(logging.WARNING)  # 要在 import 前設，載入訊息才不會寫進記錄檔
        import comtypes
        import comtypes.client

        comtypes.CoInitialize()
        comtypes.client.GetModule("UIAutomationCore.dll")
        from comtypes.gen import UIAutomationClient as UIA

        _local.mod = UIA
        _local.uia = comtypes.client.CreateObject(UIA.CUIAutomation, interface=UIA.IUIAutomation)
    return _local.uia, _local.mod


def focused():
    """目前有鍵盤焦點的元件與它的文字；讀不到就回傳 (None, None)。"""
    el = focused_element()
    return (None, None) if el is None else (el, read(el))


def focused_element():
    """切換視窗的瞬間 Windows 可能回報錯誤，當成暫時讀不到，不要整段不觀察。"""
    uia, _ = _uia()
    try:
        return uia.GetFocusedElement()
    except Exception as e:
        log.debug("讀不到游標所在的元件：%r", e)
        return None


# 確定不能打字的元件：按鈕、清單（桌面圖示、檔案總管）、選單、樹狀、分頁、整個視窗、沒有文字的文件
NOT_TYPING = {50000, 50007, 50008, 50011, 50019, 50023, 50024, 50030, 50032}


def focus_is_editable():
    """游標是不是在可以打字的地方；看不出來時當作可以（照常貼上、還原剪貼簿）。

    ValuePattern 最準：一般輸入框可寫入，Chrome、Edge 的網頁本體是唯讀。
    沒有的話，有 TextPattern 的編輯區或文件（Word、記事本）算可以打字。
    兩個都沒有時，只有確定不能打字的元件才回傳 False：
    Chromium 系的程式剛開始被查詢時，焦點只回報成空白的 Pane，不能當成沒有輸入框。
    """
    uia, UIA = _uia()
    el = uia.GetFocusedElement()
    if el is None:
        return False
    try:
        pat = el.GetCurrentPattern(10002)  # ValuePattern
        if pat:
            return not pat.QueryInterface(UIA.IUIAutomationValuePattern).CurrentIsReadOnly
        if el.GetCurrentPattern(10014):  # TextPattern
            return True
        return el.CurrentControlType not in NOT_TYPING
    except Exception:
        return True


def read(el):
    uia, UIA = _uia()
    try:
        pat = el.GetCurrentPattern(10014)  # TextPattern：Word、Chrome、記事本等多數編輯區
        if pat:
            tp = pat.QueryInterface(UIA.IUIAutomationTextPattern)
            try:
                sel = tp.GetSelection()
                if sel and sel.Length:
                    near = sel.GetElement(0).Clone()
                    near.MoveEndpointByUnit(0, 0, -NEAR)  # 起點往前（0＝Start、單位 0＝字元）
                    near.MoveEndpointByUnit(1, 0, NEAR)  # 終點往後
                    return near.GetText(-1)
            except Exception:
                pass  # 有些程式不提供游標位置，改讀整個輸入框
            return tp.DocumentRange.GetText(MAX_TEXT + 1)
    except Exception:
        pass
    try:
        pat = el.GetCurrentPattern(10002)  # ValuePattern：單行輸入框
        if pat:
            return pat.QueryInterface(UIA.IUIAutomationValuePattern).CurrentValue
    except Exception:
        pass
    return None


def same_element(a, b):
    try:
        uia, _ = _uia()
        return bool(uia.CompareElements(a, b))
    except Exception:
        return False


def norm(text):
    """各程式回報的換行不一樣（\r\n、\r、\n），統一成 \n 再比較。"""
    return text.replace("\r\n", "\n").replace("\r", "\n")


def edited_segment(before, pasted, after):
    """在 before 裡找到貼上的那段，回傳它在 after 裡被改成什麼；找不到或沒改回傳 None。"""
    pasted, before, after = norm(pasted), norm(before), norm(after)
    start = before.rfind(pasted)
    if start < 0:
        return None
    end = start + len(pasted)
    matcher = difflib.SequenceMatcher(None, before, after, autojunk=False)
    lo = hi = None
    for tag, i1, i2, j1, j2 in matcher.get_opcodes():
        if tag == "equal":
            # 原文落在貼上範圍內的相同片段，換算到 after 的位置
            a, b = max(i1, start), min(i2, end)
            if a < b:
                lo = j1 + (a - i1) if lo is None else lo
                hi = j1 + (b - i1)
        elif start <= i1 and i2 <= end and not (tag == "insert" and i1 in (start, end)):
            lo = j1 if lo is None else lo
            hi = max(hi or j2, j2)
    if lo is None or hi is None:
        return None
    segment = after[lo:hi]
    return segment if segment != pasted else None


def replaced(before, pasted, after):
    """輸入框被清空，或貼上的那段已經不在裡面：聊天程式（Claude、LINE）按 Enter 送出訊息後就是這樣。

    只看貼上的那段還在不在，不看整個輸入框：接著口述好幾段後輸入框變長，也不會被當成送出。
    """
    p, a = norm(pasted).strip(), norm(after).strip()
    if len(a) < len(p) / 2:
        return True
    if p in a:
        return False  # 最常見的情形（還沒改），不必逐字比對
    # 貼上的那段有一半以上的字還按順序留在輸入框裡，就是還在改同一段
    kept = sum(m.size for m in difflib.SequenceMatcher(None, p, a, autojunk=False).get_matching_blocks())
    return kept < len(p) / 2


def strip_punct(text):
    return re.sub(r"[\s，。、！？；：,.!?;:「」『』（）()]", "", text)


TOKENS = re.compile(r"[A-Za-z0-9]+|\s+|.", re.S)
CLAUSE_END = re.compile(r"[，。！？；,!?;\n]")


def focus(original, edited):
    """只留下小幅修改的地方：補寫、刪掉或重寫的長段落兩邊都拿掉，其他地方改對的詞才不會跟著被放棄。

    英文整個單字一起比，「Cloud」改成「Claude」是一處，不會拆成幾個字母。
    """
    a, b = TOKENS.findall(original), TOKENS.findall(edited)
    left, right = [], []
    for tag, i1, i2, j1, j2 in difflib.SequenceMatcher(None, a, b, autojunk=False).get_opcodes():
        old, new = "".join(a[i1:i2]), "".join(b[j1:j2])
        if tag == "replace" and max(len(old), len(new)) > MAX_CHANGE:
            # 改了一個詞又緊接著補一句（「Cloud」→「Claude，另外請…」）：各取第一個標點前的部分
            old, new = CLAUSE_END.split(old)[0], CLAUSE_END.split(new)[0]
        # 沒改到的部分再長也要留著：後面的字被丟掉的話，「李佳穎」改成「李嘉穎」只看得到「李佳」
        if tag == "equal" or max(len(old), len(new)) <= MAX_CHANGE:
            left.append(old)
            right.append(new)
    return "".join(left), "".join(right)


def looks_like_correction(original, edited):
    """有小幅改字才學；整段重寫、只動標點空白、只補寫或刪掉一大段都不算。"""
    a, b = strip_punct(original), strip_punct(edited)
    if a == b or not b:
        return False
    # 整段重寫時，兩邊相同的部分連較短那邊的一半都不到
    kept = sum(m.size for m in difflib.SequenceMatcher(None, a, b, autojunk=False).get_matching_blocks())
    if kept < min(len(a), len(b)) / 2:
        return False
    old, new = focus(original, edited)
    return strip_punct(old) != strip_punct(new)


PROMPT = """使用者用語音輸入得到「原句」，再手動改成「改後」。請找出他改正的詞：
通常是語音辨識聽錯的專有名詞、人名、地名、術語或慣用寫法。
只輸出 JSON 陣列，元素是改後句子裡完整的正確詞（2～15 個字，要能單獨成詞，不要只輸出改動的那一個字）。
只是改語氣、刪字、補標點、增加新內容時，輸出 []。"""

EXAMPLES = [
    ("今天下午三點在視聽室開會", "今天下午三點在視聽教室開會", '["視聽教室"]'),
    ("請大家上傳到怕的", "請大家上傳到 Padlet", '["Padlet"]'),
    ("明天要交作業喔", "明天要交作業，謝謝", "[]"),
]


def extract_terms(original, edited, cfg):
    url = cfg["ollama_url"]
    messages = [{"role": "system", "content": PROMPT}]
    for a, b, out in EXAMPLES:
        messages += [{"role": "user", "content": f"原句：{a}\n改後：{b}"}, {"role": "assistant", "content": out}]
    messages.append({"role": "user", "content": f"原句：{original}\n改後：{edited}"})
    payload = {
        "model": cfg["ollama_model"], "messages": messages, "stream": False, "think": False,
        "keep_alive": "60m", "options": {"temperature": 0, "num_ctx": 8192, "presence_penalty": 0},
    }
    r = requests.post(url, json=payload, timeout=30)
    r.raise_for_status()
    text = r.json()["message"]["content"]
    match = re.search(r"\[.*?\]", text, re.S)
    try:
        terms = json.loads(match.group(0)) if match else []
    except ValueError:
        return []
    return sort_terms(terms, original, edited, cfg)


def sort_terms(terms, original, edited, cfg):
    """模型挑出的詞分成（新詞, 詞庫已有的詞）。詞庫已有卻又被改出來，代表加進詞庫也沒用，要改記改錯對照。"""
    known = set(cfg.get("dictionary", []))
    new, old = [], []
    for t in terms:
        t = str(t).strip()
        # 必須真的是改出來的寫法，模型不能自己編；用次數比，同一段本來就有一個寫對的也學得到
        if not (2 <= len(t) <= 30 and edited.count(t) > original.count(t)) or t in new or t in old:
            continue
        (old if t in known else new).append(t)
    return new, old


def known_terms(original, edited, cfg):
    """詞庫裡的詞有沒有被改出來：直接比次數，不必靠模型挑。"""
    return [w for w in cfg.get("dictionary", []) if len(w) >= 2 and edited.count(w) > original.count(w)]


def sentence_like(term):
    """模型有時把整句話當成一個詞（「我現在寫某某」）；收進詞庫會被辨識模型吐進別的句子。"""
    plain = re.sub("自我|吉他|其他", "", term)
    return bool(re.search("[我你您他她它]|現在", plain)) or len(re.findall(r"[一-鿿]", term)) > 12


COMMON_PROMPT = """判斷每個詞是不是一般人日常說話、寫文章就會用到的普通詞（例如：已經、公開、規劃、入口、可以、上課、比對、不改變）。
人名、地名、校名、產品名、系統或模組名稱、專業術語、不成詞的錯字都不是普通詞。
只輸出 JSON 陣列，列出其中的普通詞；都不是就輸出 []。"""
COMMON_EXAMPLES = [
    (["已經", "王曉明", "視聽教室", "規劃"], ["已經", "規劃"]),
    (["黎傑隆", "索書號", "排課系統"], []),
    (["加油", "進步", "怕的", "閩南語"], ["加油", "進步", "怕的"]),
]


def common_words(words, cfg):
    """words 裡哪些是日常用詞。問不到模型時全部當成日常用詞：寧可少記，不要改壞別的句子。"""
    words = list(dict.fromkeys(words))
    if not words:
        return set()
    messages = [{"role": "system", "content": COMMON_PROMPT}]
    for asked, answer in COMMON_EXAMPLES:
        messages += [{"role": "user", "content": json.dumps(asked, ensure_ascii=False)},
                     {"role": "assistant", "content": json.dumps(answer, ensure_ascii=False)}]
    messages.append({"role": "user", "content": json.dumps(words, ensure_ascii=False)})
    try:
        r = requests.post(cfg["ollama_url"], timeout=30, json={
            "model": cfg["ollama_model"], "messages": messages, "stream": False, "think": False,
            "keep_alive": "60m", "options": {"temperature": 0, "num_ctx": 8192, "presence_penalty": 0},
        })
        r.raise_for_status()
        found = json.loads(re.search(r"\[.*?\]", r.json()["message"]["content"], re.S).group(0))
        return {w for w in words if w in found}
    except Exception:
        log.exception("判斷日常用詞失敗，這次先不記")
        _local.failed = True
        return set(words)


def _sounds(ch):
    """一個字的所有讀音；捲舌、ㄣㄥ、ㄌㄋ 這些常混的當成一樣。"""
    from pypinyin import Style, pinyin  # 只有記中文對照時才用到，不拖慢啟動

    out = set()
    for s in pinyin(ch, style=Style.NORMAL, heteronym=True)[0]:
        s = re.sub(r"^([zcs])h", r"\1", s)
        s = re.sub(r"^n(?=.)", "l", s)
        out.add(re.sub(r"(?<=[aeiou])ng$", "n", s))
    return out


def sounds_alike(a, b):
    """兩個中文詞是不是每個字讀音都一樣。「陳怡君」改成「林雅婷」是換人，不是聽錯。"""
    if len(a) != len(b):
        return False
    try:
        return all(x == y or _sounds(x) & _sounds(y) for x, y in zip(a, b))
    except Exception:
        log.exception("比對讀音失敗，這次先不記")
        return False


def same_sound_guess(wrong, right):
    """自動記對照前的檢查：像不像「聽錯」，而不是改寫成別的詞或把詞補完整。"""
    if LATIN.search(wrong):
        # 英文聽錯通常長得像（Cloud／Claude、Codecs／Codex）；換成別的字或中文多半是改寫
        a, b = wrong.lower(), right.lower()
        return len(wrong) >= 3 and difflib.SequenceMatcher(None, a, b, autojunk=False).ratio() >= 0.5
    if LATIN.search(right):
        return True  # 中文聽錯英文（「怕的」→「Padlet」）沒辦法比讀音
    return sounds_alike(wrong, right)


def study_failed():
    """這條執行緒上一次 study 有沒有問不到模型（之後要再判斷一次，不能當成看過了）。"""
    return getattr(_local, "failed", False)


def study(original, edited, cfg):
    """從一次改字學東西，回傳（要加入詞庫的新詞, [(聽錯, 正確)], 因為是日常用詞而沒記的 [(聽錯, 正確)]）。"""
    _local.failed = False
    original, edited = focus(original, edited)
    known = known_terms(original, edited, cfg)
    try:
        new, old = extract_terms(original, edited, cfg)
        new = [w for w in new if not sentence_like(w)]
    except Exception:
        log.exception("挑出改正的詞失敗，只記詞庫已有的詞")
        _local.failed = True
        new, old = [], []
    pairs = []
    # 中文新詞第一次只加詞庫，加了還聽錯才記對照：「王小明」和「王曉明」可能是兩個人
    for right in dict.fromkeys([*known, *old, *(w for w in new if LATIN.search(w))]):
        pairs += [(wrong, right) for wrong in wrong_forms(original, edited, right, cfg) if same_sound_guess(wrong, right)]
    chinese = [w for w in [*new, *(a for a, _ in pairs)] if not LATIN.search(w)]
    common = common_words(chinese, cfg)
    return ([w for w in new if w not in common],
            [p for p in pairs if p[0] not in common], [p for p in pairs if p[0] in common])


LATIN = re.compile(r"[A-Za-z0-9]")
PUNCT = " \t\r\n，。、！？；：,.!?;:「」『』（）()\"'"


def wrong_form(original, edited, term, cfg):
    """term 原本被聽成什麼；找不到或不適合記就回傳 None。"""
    found = wrong_forms(original, edited, term, cfg)
    return found[0] if found else None


def wrong_forms(original, edited, term, cfg):
    """term 在改後的每個位置對回原句，找出原本被聽成哪些寫法（改錯對照的左邊）。"""
    found = []
    matcher = difflib.SequenceMatcher(None, original, edited, autojunk=False)
    ops = matcher.get_opcodes()
    p = edited.find(term)
    while p >= 0:
        lo = hi = None
        for tag, i1, i2, j1, j2 in ops:
            if lo is None and j1 <= p < j2:
                lo = i1 + (p - j1) if tag == "equal" else i1
            if hi is None and j1 < p + len(term) <= j2:
                hi = i1 + (p + len(term) - j1) if tag == "equal" else i2
        if lo is not None and hi is not None and lo < hi:
            # 英文要補成完整單字：「Cloud」改成「Claude」時，比對可能只對到中間幾個字母
            while lo > 0 and LATIN.match(original[lo - 1]) and LATIN.match(original[lo]):
                lo -= 1
            while hi < len(original) and LATIN.match(original[hi]) and LATIN.match(original[hi - 1]):
                hi += 1
            wrong = original[lo:hi].strip(PUNCT)
            if good_pair(wrong, term, cfg) and wrong.lower() not in [w.lower() for w in found]:
                found.append(wrong)
        p = edited.find(term, p + 1)
    return found


def good_pair(wrong, right, cfg):
    if not wrong or wrong.lower() in right.lower() or len(wrong) > 30:
        return False  # 只差大小寫，或只是在原本的字前後補字（「教室」→「視聽教室」），都不是聽錯
    if not LATIN.search(wrong) and len(wrong) < 2:
        return False  # 中文單一個字到處都是，換掉會改壞別的句子
    if wrong.lower() in {w.lower() for w in cfg.get("dictionary", [])}:  # 套用時不分大小寫
        return False
    return all(r["from"].lower() != wrong.lower() for r in replacements(cfg))  # 套用時不分大小寫


def replacements(cfg):
    """設定檔裡的改錯對照；手動改壞的條目略過。"""
    out = []
    for r in cfg.get("replacements", []) or []:
        if isinstance(r, dict) and isinstance(r.get("from"), str) and isinstance(r.get("to"), str) and r["from"].strip():
            out.append(r)
    return out


def apply_replacements(text, pairs, words=()):
    """把改錯對照套到文字上。英文只換整個單字、不分大小寫；已經是正確寫法的地方不動（跑兩次也不會重複換）。

    words＝詞庫：詞庫裡較長的詞包含聽錯的寫法時也不動，例如詞庫有「Google Cloud」就不會變成「Google Claude」。
    """
    for r in pairs:
        wrong, right = r["from"], r["to"]
        if LATIN.search(wrong):
            pattern = re.compile(r"(?<![A-Za-z0-9])" + re.escape(wrong) + r"(?![A-Za-z0-9])", re.I)
            fix = lambda s, pattern=pattern, right=right: pattern.sub(lambda m: right, s)
        else:
            fix = lambda s, wrong=wrong, right=right: s.replace(wrong, right)
        keep = [right] + [w for w in words if len(w) > len(wrong) and wrong.lower() in w.lower()]
        # 用括號分組切開：奇數位置是要保留的寫法
        parts = re.split("(" + "|".join(re.escape(w) for w in sorted(keep, key=len, reverse=True)) + ")", text)
        text = "".join(part if i % 2 else fix(part) for i, part in enumerate(parts))
    return text
