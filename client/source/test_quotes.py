"""Local-only fixtures. No real photo, model or group calls."""
import base64
import io
import json
from pathlib import Path
import tempfile
import threading
import unittest
from unittest.mock import Mock,patch

from PIL import Image
import plan
from image_input import normalize_jpeg_base64
from bridge import Group,question,link
from preferences import Preferences
from session import Options,run


def synthetic_jpeg(color='red'):
    with Image.new('RGB',(20,20),color) as im, io.BytesIO() as out:
        im.save(out,'JPEG')
        return base64.b64encode(out.getvalue()).decode('ascii')


class QuoteTests(unittest.TestCase):
    def test_mention_position(self):
        for message,want in [("这是她的照片@豆灵\u2005","这是她的照片"),
                             ("@豆灵\u2005这是照片，夸一夸","这是照片，夸一夸"),
                             ("普通对话",""),("你好@豆灵儿",""),
                             ("@豆灵 你好@其他",""),("提问@豆灵 还有内容",""),
                             ("@豆灵 你好\n普通群聊",""),("密码@豆灵","")]:
            self.assertEqual(question(message,"豆灵"),want)

    def test_picture_bound_to_exact_message(self):
        g=Group("channel","机器人示例群",3)
        data=synthetic_jpeg()
        for value in ("","bogus","eA==",data):
            with patch.object(link,"call",return_value={"jpeg":value,"status":"ok" if value else "reference_unavailable","cleanup":"not_needed"}) as call:
                self.assertEqual(g.picture("豆灵","row42"),data if value==data else None)
                call.assert_called_once_with("picture",channel="channel",nick="豆灵",anchor="row42")

    def test_three_queued_mentions_one_photo_each_no_resend(self):
        old=[dict(key="old",question="@豆灵 老消息",picture=True)]
        rows=old+[dict(key="1",question="这张图呢@豆灵",picture=True),
                  dict(key="2",question="@豆灵 这张图呢",picture=True),
                  dict(key="3",question="@豆灵 再说一句")]
        g=Mock()
        g.rows.side_effect=[old,rows,rows,rows]
        pictures=[synthetic_jpeg("red"),synthetic_jpeg("blue")]
        g.picture.side_effect=pictures
        cancel=threading.Event()
        def reply(*args,**kw):
            return io.BytesIO(b'data: {"type":"response.output_text.delta","delta":"ok"}\ndata: {"type":"response.completed"}\n')
        with tempfile.TemporaryDirectory() as folder,patch.object(plan,"credential",return_value="test"),\
                patch.object(plan,"request",side_effect=reply) as request,\
                patch.object(cancel,"wait",side_effect=lambda _:cancel.set() if g.send.call_count==3 else None):
            run(g,plan.Plan("fixture"),Options("豆灵"),cancel,lambda _:None,
                preferences=Preferences(Path(folder)/"prefs.bin"))
        self.assertEqual([a.args[-1] for a in g.picture.call_args_list],["1","2"])
        self.assertEqual([a.args[-1] for a in g.send.call_args_list],["1","2","3"])
        payloads=[a.kwargs["payload"] for a in request.call_args_list]
        for body,pic in zip(payloads,pictures):
            self.assertEqual(body["input"][-1]["content"][1],
                {"type":"input_image","image_url":"data:image/jpeg;base64,"+normalize_jpeg_base64(pic),"detail":"auto"})
            self.assertNotIn("input_image",json.dumps(body["input"][:-1]))
        self.assertNotIn("input_image",json.dumps(payloads[2]))

    def test_missing_picture_or_rejected_model_replies_and_continues(self):
        g=Mock()
        history=[dict(key="o",question="")]
        rows=history+[dict(key="p",question="图里是什么@豆灵",picture=True),
                      dict(key="q",question="另一张呢@豆灵",picture=True),
                      dict(key="r",question="@豆灵 你好")]
        g.rows.side_effect=[history,rows,rows,rows]
        g.picture.side_effect=[None,"fixture"]
        cancel=threading.Event()
        provider=Mock()
        provider.ask.side_effect=[plan.PictureRejected("不支持"),"你好"]
        with patch.object(cancel,"wait",side_effect=lambda _:cancel.set() if g.send.call_count==3 else None):
            run(g,provider,Options("豆灵"),cancel,lambda _:None)
        self.assertEqual(provider.ask.call_count,2)
        self.assertIn("没能读到",g.send.call_args_list[0].args[0])
        self.assertIn("图片请求没成功",g.send.call_args_list[1].args[0])
        self.assertEqual(g.send.call_args_list[2].args[0],"你好")
