"""Synthetic identities, storage, queue and model payload tests."""
import io
import json
from pathlib import Path
import tempfile
import threading
import unittest
from unittest.mock import Mock, patch

from bridge import Blocked, Tail
from members import Members, manual_key, fingerprint, UNKNOWN
from preferences import Preferences
import plan
import session


class MemberTests(unittest.TestCase):
    def setUp(self):
        temp=tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.path=Path(temp.name)/"members.bin"
        self.bot=fingerprint("GroupRelay/WeChat/v1\nrobot_01")
        self.path.with_name("wechat-account.bin").write_bytes(plan.protect(self.bot.encode()))
        self.people=Members(self.path)
        self.a=dict(speaker=manual_key(self.bot,"person_01"),display="PrivateDisplay")
        self.b=dict(speaker=manual_key(self.bot,"person_02"),display="PrivateDisplay")
        self.fields=[("person_01","小白",False),("person_02","小橙",False)]

    def test_discovery_restart_and_rename(self):
        self.assertEqual(self.people.resolve(self.a),"成员甲")
        self.assertEqual(self.people.resolve(self.b),"成员乙")
        self.people.apply(self.people.snapshot(),[("",a,c) for _,a,c in self.fields])
        reopened=Members(self.path)
        self.assertEqual(reopened.resolve(dict(self.b,display="Different")),"小橙")
        self.assertEqual(reopened.resolve(self.a),"小白")
        for value in ["小白","PrivateDisplay","person_01",self.a["speaker"]]:
            self.assertNotIn(value.encode(),self.path.read_bytes())
        self.assertEqual(reopened.resolve(dict(speaker="unfamiliar")),UNKNOWN)
        self.assertEqual(reopened.resolve({}),UNKNOWN)

    def test_reject_duplicate_names_keys_and_stale_edits(self):
        old=self.people.snapshot()
        for entry in [("person_01","同一位",False),("person_02","小白",False),
                      ("robot_01","自己",False),("person_02","@全体",False)]:
            with self.assertRaises(Blocked):
                self.people.apply(old,[self.fields[0],entry])
        self.people.resolve(self.a)
        with self.assertRaises(Blocked):
            self.people.apply(old,self.fields)

    def test_dedup_is_per_sender(self):
        group=Mock()
        rows=[dict(key=str(i),question="@豆灵 我是谁") for i in range(5)]
        group.rows.side_effect=[rows[:1],rows,rows,rows]
        group.speaker.side_effect=[self.a,self.a,dict(self.b,self=True),self.b]
        tail=Tail(group,"豆灵")
        tail.identify=True
        self.assertEqual(tail.next(),"我是谁")
        self.assertEqual(tail.identity,self.a)
        self.assertEqual(tail.next(),"我是谁")
        self.assertEqual(tail.identity,self.b)
        self.assertEqual(tail.anchor,"4")
        self.assertFalse(tail.next())

    def test_only_aliases_in_history_no_cross_talk_for_unknown(self):
        self.people.apply(self.people.snapshot(),self.fields)
        group=Mock()
        stop=threading.Event()
        group.speaker.side_effect=[self.a,self.b,{},self.a]
        rows=[dict(key=str(i),question="@豆灵 "+q) for i,q in enumerate(
            ["旧消息","我喜欢苹果","我喜欢梨","我是谁","我喜欢什么"])]
        group.rows.side_effect=[rows[:i] for i in range(1,6)]
        def stream(*args,**kwargs):
            return io.BytesIO(b'data: {"type":"response.output_text.delta","delta":"ok"}\ndata: {"type":"response.completed"}\n')
        with patch.object(plan,"credential",return_value="test"),patch.object(plan,"request",side_effect=stream) as req,patch.object(stop,"wait",side_effect=lambda _:stop.set() if group.send.call_count==4 else None):
            session.run(group,plan.Plan("test"),session.Options("豆灵"),stop,lambda _:None,
                        members=self.people,preferences=Preferences(self.path.with_name("prefs.bin")))
        calls=[r.kwargs["payload"] for r in req.call_args_list]
        def labels(i):
            return [json.loads(m["content"])["发言人"] for m in calls[i]["input"] if m["role"]=="user"]
        self.assertEqual(labels(1),["小白","小橙"])
        self.assertEqual(labels(2),[UNKNOWN])
        self.assertEqual(labels(3),["小白","小橙","小白"])
        for value in ("PrivateDisplay","person_01","person_02",self.a["speaker"],self.b["speaker"]):
            self.assertNotIn(value,json.dumps(calls,ensure_ascii=False))
