"""同音換回：聽寫結果裡讀音和詞庫的詞一樣、字卻不對的地方，換成詞庫的寫法（「待課」→「代課」）。

只把詞加進 Whisper 的提示幾乎沒有用（2027-01-02 用合成語音測過），所以聽寫完再用讀音比對一次。
會自動改掉說過的話，寧可漏掉也不要改錯，下面任何一項不符合就不換：
- 只換使用者允許的詞（設定檔 sound_words，而且還在詞庫裡）。人名不放進來：王小明、王曉明讀音一樣。
- 每個字的讀音都要一樣；捲舌、ㄣㄥ、ㄋㄌ 混淆或聲調不同各算一處差異，最多一處，四個字以上最多兩處。
- 原本的寫法不能是一個真的詞，也不能在詞庫裡。
- 三個字以上的，不能是兩個以上的真詞接起來（「授課結束」不是「授課節數」），也不能夾著虛字（「領域會依」）。
- PROTECT 裡的寫法和「改錯對照」改出來的寫法不動。
- 不能切開旁邊的詞（「放到私人」的「到私」不是「導師」）。
"""

import functools
import logging
import re

log = logging.getLogger("voice_input")

HAN_WORD = re.compile(r"[一-鿿]{2,8}")
HAN_RUN = re.compile(r"[一-鿿]{2,}")
# 兩個字的詞裡有這些虛字時，多半是剛好湊在一起（「是做」「到私」）
FILLER = set("是不到的我你他她它有在就也都了會要說這那跟把被讓沒很再還又之與及只時師事帶戴")
# 三個字以上的詞裡單獨成一截的虛字：多半是一句話剛好湊出來的（「這個條碼好模糊」）
LOOSE = set("一好以依宜移已與於也是不的了有在要會就都到過又還很")
# 詞典裡沒有、但學校裡真的會說的寫法
PROTECT = {"代客", "代科", "學浮", "助印", "朱茵", "竹音", "尋趟", "待刻", "學輔", "實做", "代處理", "同意數", "縱課表", "朱音", "康萱", "康瑄"}


@functools.lru_cache(1)
def _tools():
    """讀音和詞典第一次用到才載入，不拖慢啟動。"""
    import jieba
    from opencc import OpenCC

    jieba.setLogLevel(logging.WARNING)
    cut = jieba.Tokenizer()
    # 不用 initialize()：它會在共用的暫存資料夾寫快取檔
    cut.FREQ, cut.total = cut.gen_pfdict(cut.get_dict_file())
    cut.initialized = True
    return cut, OpenCC("t2s").convert


def warm_up():
    """先載入讀音和詞典（約半秒），第一次說話才不用等。"""
    try:
        _sound("代課")
        _tools()
    except Exception:
        log.exception("載入同音換字的詞典失敗")


@functools.lru_cache(4096)
def _sound(word):
    """每個字的（讀音, 聲調, 常混的音當成一樣之後的讀音）。"""
    from pypinyin import Style, lazy_pinyin

    out = []
    for s in lazy_pinyin(word, style=Style.TONE3, neutral_tone_with_five=True):
        base, tone = s[:-1], s[-1]
        loose = re.sub(r"^([zcs])h", r"\1", base)
        loose = re.sub(r"^n(?=.)", "l", loose)
        out.append((base, tone, re.sub(r"(?<=[aeiou])ng$", "n", loose)))
    return out


def _same_sound(a, b):
    x, y = _sound(a), _sound(b)
    if len(x) != len(y) or any(p[2] != q[2] for p, q in zip(x, y)):
        return False
    return sum((p[0] != q[0]) + (p[1] != q[1]) for p, q in zip(x, y)) <= (2 if len(a) >= 4 else 1)


def real_word(text):
    """是不是一個真的詞（詞典是簡體，先轉換再查）。"""
    cut, simplify = _tools()
    return cut.FREQ.get(simplify(text), 0) > 0


def _edges(run):
    """一串中文斷詞後，每個詞的起點和終點。"""
    cut, simplify = _tools()
    simple = simplify(run)
    if len(simple) != len(run):
        return set()
    edges, at = {0}, 0
    for w in cut.cut(simple, HMM=False):
        at += len(w)
        edges.add(at)
    return edges


def _pieces(edges, start, end):
    cuts = sorted(e for e in edges if start <= e <= end)
    return list(zip(cuts, cuts[1:]))


def _phrase(run, edges, start, word):
    """三個字以上：這一段是不是本來就通順的一句話，而不是聽錯的詞。"""
    parts = [run[a:b] for a, b in _pieces(edges, start, start + len(word))]
    return all(len(p) >= 2 for p in parts) or any(p in LOOSE and p not in word for p in parts)


def fix(text, words, dictionary=()):
    """回傳（換好的文字, [(原本, 換成)]）。words＝允許自動換的詞；dictionary＝整份詞庫，裡面的詞都不動。"""
    words = sorted({w for w in words if HAN_WORD.fullmatch(w)}, key=lambda w: (-len(w), w))  # 一樣長時也要有固定順序
    if not words:
        return text, []
    known = {w for w in (*words, *dictionary, *PROTECT) if len(w) >= 2}
    out, last, changes = [], 0, []
    for m in HAN_RUN.finditer(text):
        run, edges = m.group(), None
        taken = [False] * len(run)
        for w in known:  # 已經寫對的地方不動
            p = run.find(w)
            while p >= 0:
                taken[p:p + len(w)] = [True] * len(w)
                p = run.find(w, p + 1)
        found = []
        for w in words:
            n = len(w)
            for k in range(len(run) - n + 1):
                old = run[k:k + n]
                if any(taken[k:k + n]) or not _same_sound(old, w):
                    continue
                if (n == 2 and set(old) & FILLER) or real_word(old):
                    continue
                edges = _edges(run) if edges is None else edges
                if k not in edges or k + n not in edges or (n > 2 and _phrase(run, edges, k, w)):
                    continue
                taken[k:k + n] = [True] * n
                found.append((k, old, w))
        for k, old, w in sorted(found):
            out += [text[last:m.start() + k], w]
            last = m.start() + k + len(old)
            changes.append((old, w))
    return "".join(out) + text[last:], changes
