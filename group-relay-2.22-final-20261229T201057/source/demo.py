"""A network-free fixture for the same session, filters and stream parser."""
import json
import datetime as dt
import time

from bridge import question
from session import Options, run
from plan import consume


def demo(cancel, log):
    class DemoFinished(Exception):
        pass

    class Room:
        path = None

        def check(self):
            pass

        def send(self, text, stopped, anchor):
            if not stopped.is_set():
                log("模拟回群  ·  " + text)
            raise DemoFinished

    class Events:
        def __init__(self, path, name):
            self.name = name
            self.anchor = 'demo'

        def next(self):
            cancel.wait(.4)
            log("模拟提问  ·  @小光  37 + 58 等于几？")
            now = time.time()
            row = {"kind": "text", "text": "@小光\u200537 + 58 等于几？",
                   "captured_at": dt.datetime.now().isoformat()}
            return question(row["text"], self.name)

    class Offline:
        def check(self):
            pass

        def ask(self, text, cancel, before, log):
            before()
            if cancel.wait(.65):
                return ""
            events = [{"type": "response.output_text.delta", "delta": "37 + 58 = 95"},
                      {"type": "response.completed"}]
            return consume([b"data: " + json.dumps(e).encode() for e in events], cancel)

    def trace(s):
        if not s.startswith(("正在核对", "自动回复已开启")):
            log(s)
    try:
        run(Room(), Offline(), Options("小光"), cancel, trace, tail_factory=Events)
    except DemoFinished:
        pass
    if not cancel.is_set():
        log("演示结束，未调用模型，未发送消息。")
