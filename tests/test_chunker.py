"""錄音中分段辨識（chunker.py）。"""

import time

import numpy as np

import chunker as c

SR = c.SAMPLE_RATE


def test_join_pieces():
    assert c.join_pieces(["你好", "我是老師"]) == "你好，我是老師"
    assert c.join_pieces(["你好。", "我是老師"]) == "你好。我是老師"
    assert c.join_pieces(["open the", "door"]) == "open the door"
    assert c.join_pieces(["", "  ", "一"]) == "一"
    assert c.join_pieces([]) == ""


def test_pick_cut_no_speech():
    assert c.pick_cut([], 10 * SR, 4800, 12800) == (10 * SR - SR // 2, False)
    assert c.pick_cut([], 100, 4800, 12800) == (None, False)


def test_pick_cut_prefers_latest_gap():
    speech = [{"start": 0, "end": 5 * SR}, {"start": 5 * SR + 8000, "end": 9 * SR},
              {"start": 9 * SR + 1000, "end": 12 * SR}]
    # 9 秒處的停頓太短，切在 5 秒處的停頓中間
    assert c.pick_cut(speech, 12 * SR + 100, 4800, 12800) == ((5 * SR + 5 * SR + 8000) // 2, True)
    # 說完後已經安靜夠久：切在最後一段之後
    assert c.pick_cut(speech, 13 * SR, 4800, 12800) == (12 * SR + 2400, True)
    # 一直在說話：不切
    assert c.pick_cut([{"start": 0, "end": 12 * SR}], 12 * SR, 4800, 12800) == (None, True)


def fake_recognize(calls):
    def rec(audio):
        calls.append(len(audio))
        return f"[{len(audio) // SR}]"
    return rec


def test_chunker_covers_all_audio_once():
    calls, frames = [], []
    ch = c.Chunker(frames, fake_recognize(calls), lambda a: (len(a) - SR, True), min_seconds=10)
    for _ in range(25):
        frames.append(np.zeros((SR, 1), np.float32))
        ch.step()
    assert ch.finish() == "[9]，[9]，[7]"
    assert sum(calls) == 25 * SR and ch.early == 2


def test_chunker_skips_silence_without_recognizing():
    calls, frames = [], [np.zeros((12 * SR, 1), np.float32)]
    ch = c.Chunker(frames, fake_recognize(calls), lambda a: (len(a) - SR // 2, False), min_seconds=10)
    assert ch.step() and calls == []
    ch.finish()
    assert calls == [SR // 2]


def test_chunker_disabled():
    calls = []
    ch = c.Chunker([np.zeros((SR, 1), np.float32)] * 5, fake_recognize(calls), lambda a: (None, True), min_seconds=0)
    ch.start()
    assert ch.thread is None
    assert ch.finish() == "[5]" and calls == [5 * SR]


def test_chunker_thread_stops_on_finish():
    calls, frames = [], []
    ch = c.Chunker(frames, fake_recognize(calls), lambda a: (len(a) - SR, True), min_seconds=2, interval=0.02)
    ch.start()
    for _ in range(10):
        frames.append(np.zeros((SR, 1), np.float32))
        time.sleep(0.03)
    ch.finish()
    assert not ch.thread.is_alive() and ch.error is None
    assert sum(calls) == 10 * SR


def test_chunker_records_error():
    ch = c.Chunker([np.zeros((3 * SR, 1), np.float32)], fake_recognize([]), lambda a: 1 / 0,
                   min_seconds=1, interval=0.01)
    ch.start()
    ch.thread.join(1)
    assert isinstance(ch.error, ZeroDivisionError)
