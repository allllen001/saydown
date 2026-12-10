"""錄音中分段辨識：邊說邊把已經說完的部分先辨識好，放開按鍵後只剩最後一小段要辨識。

原本放開按鍵才從頭辨識整段錄音，說 4 分鐘要等 10 秒以上。
Whisper 本來就把錄音切成最多 30 秒一段各自辨識（condition_on_previous_text=False，段與段之間不帶上下文），
所以只在說話的停頓處切開、提早辨識，結果和整段辨識差不多，只是在說話時就先做完了。
"""

import threading

import numpy as np

SAMPLE_RATE = 16000
# 這些字結尾的段落，接下一段時不用補逗號
END_PUNCT = tuple("。！？，、；：…」』）)\n.!?,;:")


def join_pieces(pieces):
    """把各段的辨識結果接起來：前一段沒有標點就補逗號，英文和英文之間補空白。"""
    out = ""
    for p in pieces:
        p = p.strip()
        if not p:
            continue
        if out and not out.endswith(END_PUNCT):
            if out[-1].isascii() and out[-1].isalnum() and p[0].isascii() and p[0].isalnum():
                out += " "
            else:
                out += "，"
        out += p
    return out


class Chunker:
    """一段錄音一個。錄音中在背景執行緒每秒看一次，累積夠長又找得到停頓就先辨識停頓之前的部分。

    frames：錄音的音訊區塊（on_audio 只會在尾端 append）
    recognize(audio) -> 文字：完整辨識（呼叫端自己處理鎖）
    find_cut(audio) -> (切點樣本數, 切點前有沒有說話)：找不到適合的停頓回傳 (None, True)
    """

    def __init__(self, frames, recognize, find_cut, min_seconds=10.0, interval=1.0):
        self.frames = frames
        self.recognize = recognize
        self.find_cut = find_cut
        self.min_samples = int(min_seconds * SAMPLE_RATE)
        self.interval = interval
        self.used = 0  # 已經取走的 frames 個數
        self.pending = np.zeros(0, np.float32)  # 還沒辨識的音訊
        self.pieces = []  # 已經辨識好的各段文字
        self.early = 0  # 錄音中先辨識掉幾段（記錄用）
        self.stopped = threading.Event()
        self.thread = None
        self.error = None

    def start(self):
        if self.min_samples <= 0:
            return
        self.thread = threading.Thread(target=self._run, daemon=True, name="chunker")
        self.thread.start()

    def stop(self):
        """不再有新的音訊（放開或取消）；正在辨識的那段會做完。"""
        self.stopped.set()

    def _pull(self):
        n = len(self.frames)
        if n > self.used:
            new = np.concatenate(self.frames[self.used:n]).reshape(-1).astype(np.float32, copy=False)
            self.pending = np.concatenate([self.pending, new])
            self.used = n

    def _run(self):
        while not self.stopped.wait(self.interval):
            try:
                self.step()
            except Exception as e:  # 分段失敗就不再分段，放開後照舊辨識剩下的全部
                self.error = e
                return

    def step(self):
        self._pull()
        if len(self.pending) < self.min_samples:
            return False
        cut, speech = self.find_cut(self.pending)
        if not cut:
            return False
        if speech:
            self.pieces.append(self.recognize(self.pending[:cut]))
        self.pending = self.pending[cut:]
        self.early += 1
        return True

    def finish(self):
        """放開按鍵後呼叫：等背景那段做完，辨識剩下的音訊，回傳整段文字。"""
        self.stop()
        if self.thread is not None:
            self.thread.join()
        self._pull()
        if len(self.pending) >= SAMPLE_RATE * 0.3:
            self.pieces.append(self.recognize(self.pending))
        self.pending = self.pending[:0]
        return join_pieces(self.pieces)


def pick_cut(speech, length, min_gap, tail_gap):
    """從 VAD 的說話區間（樣本數）挑切點：越晚越好，切在停頓的正中間。

    speech：[{"start": s, "end": e}, ...]，length：音訊總長。
    回傳 (切點, 切點前有沒有說話)；沒有適合的停頓回傳 (None, True)。
    """
    if not speech:
        # 整段都沒說話：留最後半秒（可能正要開口），前面直接丟掉
        return max(0, length - SAMPLE_RATE // 2) or None, False
    # 最後一段說完後已經安靜夠久：切在它結束後不遠處
    last_end = speech[-1]["end"]
    if length - last_end >= tail_gap:
        return last_end + min_gap // 2, True
    # 從後面往前找夠長的停頓
    for prev, nxt in zip(reversed(speech[:-1]), reversed(speech[1:])):
        if nxt["start"] - prev["end"] >= min_gap:
            return (prev["end"] + nxt["start"]) // 2, True
    return None, True
