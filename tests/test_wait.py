"""錄音救得回來、修稿等太久可以不等（12/25 審查第 3、4 項）。"""

import json
import threading
import time
import types
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import keyboard
import numpy as np
import pytest

import voice_input as vi

SR = vi.SAMPLE_RATE


# ---------- 修稿最多等多久 ----------

def test_polish_limit():
    assert vi.polish_limit("cleanup", 20) == 21
    assert vi.polish_limit("cleanup", 1000) == 70
    assert vi.polish_limit("ask", 20) == 60
    assert vi.polish_limit("english", 20) == 42
    assert vi.polish_limit("cleanup", 20, loading=True) == 61
    assert vi.polish_limit("cleanup", 20, cpu=True) >= 90  # 沒有顯示卡的電腦不能縮短
    assert vi.polish_limit("ask", 20, cpu=True) >= 180


# ---------- 和 Ollama 連線：假的伺服器 ----------

@pytest.fixture
def ollama():
    """每次請求照 script 送出：文字＝一段結果，數字＝停幾秒，dict＝原樣送出。"""
    state = types.SimpleNamespace(script=[], broken=threading.Event(), sent=[])

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            state.sent.append(body)
            if "think" in body and state.script == "no-think":
                self.send_response(400)
                self.end_headers()
                self.wfile.write(b'{"error":"model does not support think"}')
                return
            script = ["好"] if state.script == "no-think" else state.script
            self.send_response(200)
            self.end_headers()
            try:
                for item in script + ([] if script and script[-1] == "斷線" else [{"done": True, "message": {"content": ""}}]):
                    if isinstance(item, (int, float)):
                        time.sleep(item)
                    elif item != "斷線":
                        line = item if isinstance(item, dict) else {"message": {"content": item}}
                        self.wfile.write(json.dumps(line).encode() + b"\n")
                        self.wfile.flush()
            except OSError:
                state.broken.set()

        def log_message(self, *args):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    server.daemon_threads = True
    threading.Thread(target=server.serve_forever, daemon=True).start()
    me = types.SimpleNamespace(cfg={"ollama_url": f"http://127.0.0.1:{server.server_port}/api/chat"}, polish_box=None)
    me.chat = types.MethodType(vi.VoiceInput.chat, me)
    me.run_polish = types.MethodType(vi.VoiceInput.run_polish, me)
    state.me = me
    yield state
    server.shutdown()
    server.server_close()


def ask(state):
    return state.me.chat({"model": "m", "messages": [], "think": False})


def test_chat_joins_pieces(ollama):
    ollama.script = ["<think>想</think>明天", "開會。"]
    assert ask(ollama) == "明天開會。"
    assert ollama.sent[0]["stream"] is True


def test_chat_errors(ollama):
    ollama.script = [{"error": "out of memory"}]
    with pytest.raises(RuntimeError, match="out of memory"):
        ask(ollama)
    ollama.script = ["明天", "斷線"]  # 只收到一半不能當成完整結果貼上
    with pytest.raises(RuntimeError, match="斷線"):
        ask(ollama)


def test_chat_without_think_support(ollama):
    ollama.script = "no-think"
    assert ask(ollama) == "好"
    assert "think" not in ollama.sent[1]


def test_polish_timeout_disconnects(ollama):
    ollama.script = ["字", 0.05] * 200
    t = time.time()
    with pytest.raises(vi.PolishStopped, match="太久"):
        ollama.me.run_polish(lambda: ask(ollama), 0.3)
    assert time.time() - t < 1
    assert ollama.me.polish_box is None
    assert ollama.broken.wait(3)  # 真的斷線，Ollama 才會停手，不擋下一句


def test_polish_skip_before_first_word(ollama):
    ollama.script = [1.0, "字"]  # 還在載入，一個字都沒回
    threading.Timer(0.2, lambda: ollama.me.polish_box.put(("skip", None))).start()
    t = time.time()
    with pytest.raises(vi.PolishStopped, match="Esc"):
        ollama.me.run_polish(lambda: ask(ollama), 10)
    assert time.time() - t < 0.8


def test_polish_passes_result_and_error(ollama):
    ollama.script = ["好"]
    assert ollama.me.run_polish(lambda: ask(ollama), 5) == "好"
    with pytest.raises(ValueError):
        ollama.me.run_polish(lambda: int("x"), 5)


# ---------- Esc ----------

def esc_state(**kw):
    me = types.SimpleNamespace(active_mode=None, esc_held=False, polish_box=None, wait_since=0.0, stopped=[])
    me.stop_recording = lambda cancel=False: me.stopped.append(cancel)
    me.__dict__.update(kw)
    return me


def esc(me, kind=keyboard.KEY_DOWN):
    return vi.VoiceInput.on_esc(me, types.SimpleNamespace(event_type=kind))


def test_esc_skips_long_polish_only(monkeypatch):
    monkeypatch.setattr(vi.time, "time", lambda: 100.0)
    box = vi.queue.Queue()
    assert esc(esc_state(polish_box=box, wait_since=97.0)) is True  # 才 3 秒，浮動列還沒提示：照常給其他程式
    assert box.empty()
    me = esc_state(polish_box=box, wait_since=94.0)
    assert esc(me) is False
    assert box.get_nowait()[0] == "skip"
    me.polish_box = None
    assert esc(me) is False  # 按著不放的連發不能漏給其他程式
    assert esc(me, keyboard.KEY_UP) is False
    assert esc(me) is True


def test_esc_cancels_recording_first(monkeypatch):
    monkeypatch.setattr(vi.time, "time", lambda: 100.0)
    box = vi.queue.Queue()  # 上一段還在修稿、下一段正在錄：取消的是正在錄的這段
    me = esc_state(active_mode="cleanup", polish_box=box)
    assert esc(me) is False
    assert me.stopped == [True] and box.empty()
    assert esc(esc_state()) is True


# ---------- 整段流程 ----------

def flow(monkeypatch, heard="改短一點", soft="", stop=None, seconds=6.0, **kw):
    out = types.SimpleNamespace(pasted=[], copied=[], flashes=[], notes=[], soft=0, limit=0, saved=0)
    overlay = types.SimpleNamespace(processing=lambda *a: None, hide=lambda: None,
                                    flash=lambda text, *a: out.flashes.append(text))
    me = types.SimpleNamespace(
        cfg={"auto_learn": False}, device="cuda", transcribe_job=lambda audio, chunk: (heard, 0),
        job_overlay=lambda: overlay, job_state=lambda *a: None, polishing=lambda: True, llm_loading=lambda: False,
        to_traditional=lambda s: s, focus_is_editable=lambda app: True, ask_llm=lambda mode, raw: raw + "。",
        ask_llm_edit=lambda *a: "改好了", paste=lambda text, keep=False: out.pasted.append(text),
        notify=lambda title, text: out.notes.append(title),
    )

    def transcribe(audio, soft_=False, **k):
        out.soft += 1
        return soft

    def run_polish(work, limit):
        if stop:
            raise vi.PolishStopped(stop)
        return work()

    me.transcribe, me.run_polish = transcribe, run_polish
    monkeypatch.setattr(vi.clip, "set_text", out.copied.append)
    monkeypatch.setattr(vi.history, "add", lambda *a: setattr(out, "saved", out.saved + 1))
    out.result = vi.VoiceInput.process(me, "cleanup", np.zeros(int(seconds * SR), np.float32), **kw)
    return out


def test_skip_pastes_raw(monkeypatch):
    out = flow(monkeypatch, "明天開會", stop="已按 Esc")
    assert out.pasted == ["明天開會"] and out.flashes == ["未修稿：已按 Esc"] and out.result


def test_skip_keeps_selected_text(monkeypatch):
    out = flow(monkeypatch, stop="等太久了", selected="原本選取的一段文字")
    assert out.pasted == []  # 不能用「改短一點」蓋掉原文
    assert len(out.copied) == 1 and out.saved == 1 and out.result  # 說的話也不能不見
    assert len(out.flashes) == 1 and "沒有動" in out.flashes[0] and "已複製" in out.flashes[0]


def test_long_silence_tries_again_then_notifies(monkeypatch):
    out = flow(monkeypatch, "", soft="很小聲的話")
    assert out.soft == 1 and out.pasted == ["很小聲的話。"] and not out.notes
    out = flow(monkeypatch, "")
    assert out.soft == 1 and out.pasted == [] and len(out.notes) == 1 and not out.result


def test_short_silence_stays_quiet(monkeypatch):
    out = flow(monkeypatch, "", seconds=2.0)  # 多半是誤觸
    assert out.soft == 0 and not out.notes and out.flashes == ["沒有聽到說話聲"]


def test_retry_only_copies(monkeypatch):
    out = flow(monkeypatch, "明天開會", retry=True)
    assert out.copied == ["明天開會。"] and out.pasted == [] and out.saved == 1
    assert "Ctrl+V" in out.flashes[-1]


def test_remember_ignores_accidental_press():
    updates = []
    me = types.SimpleNamespace(last=None, icon=types.SimpleNamespace(update_menu=lambda: updates.append(1)))
    long, short = np.zeros(40 * SR, np.float32), np.zeros(1 * SR, np.float32)
    vi.VoiceInput.remember(me, "cleanup", long, "s", False)
    vi.VoiceInput.remember(me, "cleanup", short, "s", False)  # 誤觸不能蓋掉前面 40 秒
    assert me.last[1] is long
    vi.VoiceInput.remember(me, "cleanup", short, "s", True)
    assert me.last[1] is short and updates == [1]


def test_worker_keeps_audio_when_processing_fails():
    audio, notes = np.zeros(SR, np.float32), []
    overlay = types.SimpleNamespace(flash=lambda *a: None)
    me = types.SimpleNamespace(jobs=vi.queue.Queue(), last=None, active_mode="cleanup", reload_config=lambda: None,
                               job_state=lambda *a: None, job_overlay=lambda: overlay,
                               notify=lambda title, text: notes.append(text),
                               icon=types.SimpleNamespace(update_menu=lambda: None))
    me.remember = types.MethodType(vi.VoiceInput.remember, me)
    me.process = lambda *a: 1 / 0
    me.jobs.put(("cleanup", audio, types.SimpleNamespace(get=lambda: None, text="", app=""), None, False))
    threading.Thread(target=vi.VoiceInput.worker, args=(me,), daemon=True).start()
    for _ in range(100):
        if notes:
            break
        time.sleep(0.02)
    assert me.last[1] is audio and "重新辨識上一段" in notes[0]


def test_boost():
    quiet = np.full(SR, 0.0005, np.float32)
    assert abs(vi.rms(vi.boost(quiet)) - 0.05) < 0.001
    loud = np.full(SR, 0.2, np.float32)
    assert np.allclose(vi.boost(loud), loud)  # 夠大聲就不動
    assert vi.rms(vi.np.zeros(0)) == 0.0
