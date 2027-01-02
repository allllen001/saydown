"""啟動順序：心跳要在載入模型之前就開始，第一次下載模型很久時守護程式才不會誤判卡住。"""

import types

import voice_input as vi


def test_heartbeat_starts_before_model_loading(monkeypatch):
    started = []

    class FakeThread:
        def __init__(self, target=None, daemon=None, **kwargs):
            self.target = target

        def start(self):
            started.append(self.target.__name__)

    monkeypatch.setattr(vi.threading, "Thread", FakeThread)
    def watch_config():
        pass

    def load_models():
        pass

    me = types.SimpleNamespace(icon=types.SimpleNamespace(run=lambda: None),
                               watch_config=watch_config, load_models=load_models, tidy_history=lambda: None,
                               notify=lambda *a: None)
    vi.VoiceInput.run(me)
    assert started.index("watch_config") < started.index("load_models")
