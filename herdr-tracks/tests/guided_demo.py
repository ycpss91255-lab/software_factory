"""引導式設定的示範項目 guided-demo（#252）：只存在於測試，不在內建 init_items.PROVIDERS
（內建若有「需要使用者回答」的項目，#251 use 預檢會永遠擋下）。測試以 demo_item() 注入。"""
import os
import re
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "tools"))
import guided  # noqa: E402


def demo_label(v):
    v = v.strip()
    if not re.fullmatch(r"[a-z][a-z0-9-]{0,31}", v):
        raise ValueError("只能是小寫英數與 -，以字母開頭，最長 32 字")
    return v


def demo_item():
    return guided.question_item(
        "guided-demo", 1,
        [guided.Question("demo-label", "demo_label", "替這個工作區取一個短標籤",
                         "示範題：標籤只用小寫英數與 -，之後的設定可引用它；不需要時可跳過", demo_label, default="demo")],
        "要回答示範題嗎？（引導式設定示範；答案只能由使用者在 TTY 輸入）")


def demo_provider():
    return [demo_item()]
