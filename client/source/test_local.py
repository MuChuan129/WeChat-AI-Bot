"""All data synthetic. Tests never contact a provider or send to a real room."""
import base64
import copy
import datetime as dt
import json
import secrets
import tempfile
import threading
import time
import unittest
from unittest.mock import patch
from pathlib import Path
import urllib.request
from urllib.parse import urlsplit, parse_qs, urlencode
from cryptography.hazmat.primitives.asymmetric import rsa, padding
from cryptography.hazmat.primitives import hashes

import bridge
from bridge import Blocked, Group, Tail, question
from session import run, Options
from demo import demo
import plan


class RelayTests(unittest.TestCase):
    def setUp(self):
        self.g = Group("test","机器人示例群",3)
        self.ident = dict(channel="test",name="机器人示例群",count=3)

    def test_only_bound_group_can_connect(self):
        for diff in ({"name":"豆灵"},{"name":"其他群"},{"name":"豆灵2"},{"count":2},{"count":4},{"channel":""}):
            with patch.object(bridge.link,"call",return_value={**self.ident,**diff}) as req:
                with self.assertRaises(Blocked):
                    Group.connected()
                req.assert_called_once_with("group")

    def test_group_name_is_not_bot_nickname(self):
        self.assertEqual(question("@豆灵\u2005你好","豆灵"),"你好")
        self.assertFalse(question("@机器人示例群 你好","豆灵"))

    def test_bind_passes_only_fingerprint(self):
        import hashlib
        with patch.object(bridge.link,"call",return_value=self.ident) as req:
            self.assertEqual(Group.connected(bind_id="  Example_Bot  "),self.g)
            digest=hashlib.sha256(b"GroupRelay/WeChat/v1\nexample_bot").digest()
            req.assert_called_once_with("bind",binding=base64.b64encode(digest).decode())

    def test_no_binding_on_nickname_or_redacted_id(self):
        with patch.object(bridge.link,"call") as req:
            for value in ("豆灵","","abc***","some user","@name"):
                with self.assertRaises(Blocked):
                    Group.connected(bind_id=value)
            req.assert_not_called()

    def test_changed_window(self):
        for diff in ({"name":"Other"},{"count":4},{"channel":"another"}):
            with patch.object(bridge.link,"call",return_value={**self.ident,**diff}) as req:
                with self.assertRaises(Blocked):
                    self.g.send("test",threading.Event(),"key")
                req.assert_called_once_with("group",channel=self.g.gid)

    def test_tail(self):
        old=dict(key="a",question="@小光 历史")
        new=dict(key="b",question="@小光 新的")
        newer=dict(key="c",question="@小光 新的")
        fake=[[old],[old],[old,new],[new,newer],[dict(key="d",question="@小光 回放")]]
        with patch.object(Group,"rows",side_effect=fake):
            t=Tail(self.g,"小光")
            self.assertFalse(t.next())
            self.assertEqual(t.next(),"新的")
            self.assertEqual(t.anchor,"b")
            self.assertFalse(t.next())
            with self.assertRaises(Blocked):
                t.next()

    def test_query_filter(self):
        for q in ("@小光儿 测试", "你好@小光 测试", "@小光", "@小光 账号密码",
                  "@小光 https://example.invalid", "@小光 12345678901","@小光 @所有人",
                  "@小光 两行\n文字","@小光 "+"a"*351, "42"):
            self.assertFalse(question(q,"小光"))
        self.assertEqual(question("@小光\u2005早上好","小光"),"早上好")

    def test_send_guard(self):
        with patch.object(bridge.link,"call",side_effect=[self.ident,{"ready":True},
            {**self.ident,"name":"Other"}]) as req:
            with self.assertRaises(Blocked):
                self.g.send("test",threading.Event(),"key")
            self.assertEqual([c.args[0] for c in req.call_args_list],["group","prepare","group"])
        stop=threading.Event()
        stop.set()
        with patch.object(bridge.link,"call",return_value=self.ident) as req:
            self.assertFalse(self.g.send("test",stop,"key"))
            req.assert_called_once_with("group",channel=self.g.gid)

    def test_one_click_auto_reply(self):
        from unittest.mock import Mock
        from app import Panel
        panel=Mock()
        panel.group=self.g
        panel.nick.get.return_value="豆灵"
        panel.cancel=threading.Event()
        with patch("app.link.call") as native,patch("app.messagebox.askyesno",side_effect=AssertionError),patch("app.run_parallel") as worker,patch("app.ct.windll") as api:
            Panel.listen(panel)
            panel.launch.assert_called_once()
            panel.launch.call_args.args[1]()
            worker.assert_called_once()
            self.assertEqual([c.args[0] for c in native.call_args_list],["park","restore"])
            self.assertEqual(worker.call_args.args[:3],(self.g,panel.chosen.return_value,Options("豆灵")))
            self.assertEqual([a.args[0] for a in api.kernel32.SetThreadExecutionState.call_args_list],
                             [0x80000001,0x80000000])

    def test_automatic_reply_and_stop(self):
        from unittest.mock import Mock
        for stage in ("before","during","normal"):
            stop=threading.Event()
            feed=Mock(anchor="fixture")
            feed.next.return_value="你好"
            client=Mock()
            if stage=="before":
                stop.set()
            def answer(*args):
                if stage=="during":
                    stop.set()
                return "测试"
            client.ask.side_effect=answer
            def stub(action,**data):
                return {"group":self.ident,"prepare":{"ready":True},"commit":{"sent":True}}[action]
            with patch.object(bridge.link,"call",side_effect=stub) as req,patch.object(stop,"wait",side_effect=lambda _: stop.set()):
                run(self.g,client,Options("豆灵"),stop,lambda _:None,tail_factory=lambda *a:feed)
                sent=[c.args[0] for c in req.call_args_list if c.args[0]!="group"]
                self.assertEqual(sent,["prepare","commit"] if stage=="normal" else [])
                self.assertEqual(client.ask.call_count,int(stage!="before"))

    def test_mock_e2e(self):
        events=[]
        with patch.object(bridge.link,"call",side_effect=AssertionError),patch("plan.request",side_effect=AssertionError):
            demo(threading.Event(),events.append)
        self.assertTrue(any("95" in s for s in events))

    def test_stream(self):
        ev=threading.Event()
        first=b'data: {"type":"response.output_text.delta","delta":"answer"}'
        for end in [b"", b"data: [DONE]", b'data: {"type":"response.failed"}',
                    b'data: {"type":"response.incomplete"}',b'data: {"type":"error"}']:
            with self.assertRaises(Blocked):
                plan.consume([first,end],ev)
        self.assertEqual(plan.consume([first,b'data: {"type":"response.completed"}'],ev),"answer")
        ev.set()
        self.assertFalse(plan.consume([first],ev))

    def test_payload(self):
        from io import BytesIO
        data=BytesIO(b'data: {"type":"response.output_text.delta","delta":"ok"}\ndata: {"type":"response.completed"}\n')
        with patch("plan.request",return_value=data) as post,patch("plan.credential",return_value="synthetic"):
            result=plan.Plan("test-model").ask("sample",threading.Event(),lambda:None,print)
            self.assertEqual(result,"ok")
            body=post.call_args.kwargs["payload"]
            self.assertFalse(body["store"])
            self.assertTrue(body["stream"])
            self.assertNotIn("tools",body)
            self.assertEqual(body["input"],[{"role":"user","content":"sample"}])

    def test_loopback(self):
        def fake_browser(uri):
            args=parse_qs(urlsplit(uri).query)
            self.assertEqual(args["client_id"],["dynamic_agent_client"])
            def callback():
                route=args["redirect_uri"][0]
                direct=urllib.request.build_opener(urllib.request.ProxyHandler({}))
                for state in ("wrong",args["state"][0]):
                    try:
                        with direct.open(route+"?"+urlencode(dict(code="fixture",client_id="test-id",state=state)),timeout=3) as r:
                            r.read()
                    except urllib.error.HTTPError as e:
                        self.assertEqual(e.code,400)
            threading.Thread(target=callback,daemon=True).start()
            return True
        stop=threading.Event()
        timer=threading.Timer(6,stop.set)
        timer.start()
        try:
            form,nonce=plan.browser_code({"host":"test"},stop,fake_browser)
            self.assertEqual(form["client_id"],"test-id")
            self.assertTrue(nonce)
        finally:
            timer.cancel()

    def test_identity(self):
        def b64(data):
            return base64.urlsafe_b64encode(data).decode().rstrip("=")
        def num(i):
            return b64(i.to_bytes((i.bit_length()+7)//8,"big"))
        key=rsa.generate_private_key(public_exponent=65537,key_size=2048)
        pub=key.public_key().public_numbers()
        keys={"keys":[dict(kty="RSA",kid="fixture",n=num(pub.n),e=num(pub.e))]}
        head=b64(json.dumps({"alg":"RS256","kid":"fixture"}).encode())
        claims=dict(sub="sample",nonce="once",aud="app",iss=plan.ISSUER,exp=time.time()+60)
        payload=head+"."+b64(json.dumps(claims).encode())
        raw=payload+"."+b64(key.sign(payload.encode(),padding.PKCS1v15(),hashes.SHA256()))
        with patch("plan.request",return_value=keys):
            self.assertEqual(plan.verify(raw,"app","once")["sub"],"sample")
            with self.assertRaises(Blocked):
                plan.verify(raw,"app","other")

    def test_local_storage(self):
        import os
        if os.name!="nt":
            self.skipTest("Windows only")
        with tempfile.TemporaryDirectory() as folder,patch("plan.STORE",Path(folder)/"fixture"):
            item={"host":"sample","access":secrets.token_urlsafe(24)}
            plan.save(item)
            self.assertNotIn(item["access"].encode(),plan.STORE.read_bytes())
            self.assertEqual(plan.load(),item)

    def test_no_consent(self):
        with self.assertRaises(Blocked):
            plan.update({},dict(scope="openid profile email",access_token="fixture"))

if __name__=="__main__":
    unittest.main()
