import io
import json
from pathlib import Path
import tempfile
import threading
import unittest
from unittest.mock import patch,Mock

import plan
import session
from preferences import Style, Preferences, Conversation, command
from bridge import Blocked


class MemoryTests(unittest.TestCase):
    def setUp(self):
        folder=tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path=Path(folder.name)/"preferences.bin"
        self.prefs=Preferences(self.path)

    def test_defaults_and_finish(self):
        style=self.prefs.snapshot()[0]
        for raw,want in [("看到了。","看到了"),("测试 3.14。","测试 3.14"),
                         ("前句。第二句。","前句。第二句"),("嗯！","嗯！"),
                         ("真的吗？","真的吗？"),("等待…","等待…"),
                         ("OK.","OK"),("U.S.","U.S."),("Okay...","Okay...")]:
            self.assertEqual(style.finish(raw),want)
        self.assertEqual(Style(no_stop=False).finish("好的。"),"好的。")
        with self.assertRaises(Blocked):
            style.finish("。")

    def test_restart(self):
        saved=Style("先说结论","周六活动",False,4)
        self.prefs.save(saved)
        self.assertNotIn("周六活动".encode(),self.path.read_bytes())
        self.assertEqual(Preferences(self.path).snapshot()[0],saved)
        with self.assertRaises(Blocked):
            self.prefs.save(Style("x"*1201))
        self.assertEqual(Preferences(self.path).snapshot()[0],saved)

    def test_corrupt_store(self):
        self.path.write_bytes(b"unreadable")
        with self.assertRaises(Blocked):
            Preferences(self.path)
        self.assertEqual(self.path.read_bytes(),b"unreadable")

    def test_context_boundaries(self):
        d=Conversation(self.prefs)
        d.context()
        for i in range(8):
            d.remember(str(i),"答复")
        self.assertEqual([x[0] for x in d.context()[1]],list("234567"))
        self.assertFalse(Conversation(self.prefs).context()[1])
        self.prefs.clear_recent()
        d.remember("in progress","ignored")
        self.assertFalse(d.context()[1])
        self.prefs.save(Style(depth=0))
        d.context()
        d.remember("new","answer")
        self.assertFalse(d.context()[1])

    def test_proposals(self):
        self.assertEqual(command("/规则 少用表情"),("rules","少用表情"))
        self.assertEqual(command("/记住：周六聚会"),("notes","周六聚会"))
        self.assertIsNone(command("请永远记住我是谁"))
        self.assertIsNone(command("/规则说明"))

    def test_proposal_never_writes_or_calls_provider(self):
        for cmd,field in (("/规则","rules"),("/记住","notes")):
            cancel=threading.Event()
            provider=Mock()
            group=Mock()
            feed=Mock()
            feed.next.return_value=cmd+" 改变设置"
            original=self.path.read_bytes()
            proposals=[]
            def suggest(k,text):
                proposals.append((k,text))
                cancel.set()
            session.run(group,provider,session.Options("小光"),cancel,lambda s:None,
                        preferences=self.prefs,propose=suggest,
                        tail_factory=lambda *a:feed)
            self.assertEqual(proposals,[(field,"改变设置")])
            self.assertEqual(original,self.path.read_bytes())
            provider.ask.assert_not_called()
            group.send.assert_not_called()

    def test_saved_style_applied(self):
        self.prefs.save(Style("简洁","活动在周六"))
        cancel=threading.Event()
        feed=Mock()
        feed.next.side_effect=["哪天活动？","那天是周末吗？"]
        group=Mock()
        group.send.return_value=True
        def stream(s):
            data={"type":"response.output_text.delta","delta":s}
            return io.BytesIO(("data: "+json.dumps(data)+'\ndata: {"type":"response.completed"}\n').encode())
        with patch.object(plan,"credential",return_value="test"),patch.object(plan,"request",
            side_effect=[stream("周六。")]) as request,patch.object(cancel,"wait",side_effect=lambda _:cancel.set()):
            session.run(group,plan.Plan("test"),session.Options("小光"),
                cancel,lambda s:None,preferences=self.prefs,tail_factory=lambda *a:feed)
            self.assertEqual(group.send.call_args.args[0],"周六")
            first=request.call_args.kwargs["payload"]
            self.assertIn("简洁",first["instructions"])
            self.assertIn("活动在周六",first["instructions"])
            self.assertEqual(len(first["input"]),1)

    def test_memory_only_after_send(self):
        stop=threading.Event()
        feed=Mock()
        feed.next.side_effect=["第一问","第二问","追问"]
        client=Mock()
        client.ask.side_effect=["第一答。","第二答。","第三答？"]
        group=Mock()
        group.send.side_effect=[True,False,True]
        with patch.object(stop,"wait",side_effect=lambda _:stop.set() if client.ask.call_count==3 else None):
            session.run(group,client,session.Options("小光"),stop,lambda s:None,
                        tail_factory=lambda *a:feed,preferences=self.prefs)
        self.assertEqual(client.ask.call_args.kwargs["context"][1],(("第一问","第一答"),))
        self.assertEqual(group.send.call_args.args[0],"第三答？")

    def test_history_roles(self):
        out=io.BytesIO(b'data: {"type":"response.output_text.delta","delta":"yes"}\ndata: {"type":"response.completed"}\n')
        with patch.object(plan,"credential",return_value="test"),patch.object(plan,"request",return_value=out) as req:
            plan.Plan("test").ask("第三问",threading.Event(),lambda:None,None,context=(Style(),(("上一个问题","回答"),)))
            body=req.call_args.kwargs["payload"]
            self.assertEqual([m["role"] for m in body["input"]],["user","assistant","user"])
            self.assertFalse(body["store"])
            self.assertNotIn("tools",body)
