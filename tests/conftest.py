import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import tkinter as tk  # noqa: E402

_init = tk.Tk.__init__


def _retry(self, *args, **kw):
    """同一個測試程序反覆開關很多視窗時，Tk 偶爾讀不到自己的 .tcl 檔；再試就好。

    單獨開 100 次沒有失敗過，正式程式每個視窗都是獨立程序、只開一次，不需要這樣做。
    """
    for attempt in range(5):
        try:
            return _init(self, *args, **kw)
        except tk.TclError:
            if attempt == 4:
                raise


tk.Tk.__init__ = _retry
