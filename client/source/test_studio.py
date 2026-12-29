import io, wave, tempfile, unittest, threading
from pathlib import Path
from unittest.mock import patch
import studio, plan, parallel_session, session
from test_feature_integration_review import SyntheticRoom, MembersFixture, A, complete

class StudioTests(unittest.TestCase):
    def test_route(self):
        for q,k in [('看图给我生成Excel','xlsx'),('用语音回答','wav'),('把上份改成PDF','pdf'),('做个PPT','pptx'),('分析这个文件',''),('做一张柱状图','png'),('把表格导出为Word','docx')]:
            self.assertEqual(studio.output_kind(q),k)
    def test_read(self):
        for ext in 'docx pdf pptx xlsx csv txt md'.split():
            data=studio.make(ext,'项目,数量\n示例项目,12').data
            self.assertIn('示例项目',studio.read_file('test.'+ext,data)[0])
        self.assertTrue(studio.read_file('demo.png',studio.make('png','结果\n项目|12').data)[1])
        with self.assertRaises(ValueError):studio.read_file('a.exe',b'X')
    def test_voice(self):
        with wave.open(io.BytesIO(studio.make('wav','你好，豆灵。').data)) as w:
            self.assertEqual(w.getframerate(),22050)
            self.assertGreater(w.getnframes(),9000)
    def test_cache(self):
        with tempfile.TemporaryDirectory() as root, patch.object(studio,'ROOT',Path(root)):
            studio.remember('a','docx','秘密资料')
            self.assertEqual(studio.recall('a','上一份'),('docx','秘密资料'))
            self.assertEqual(studio.recall('b','上一份'),('',''))
            self.assertNotIn('秘密资料'.encode(),studio._cache('a').read_bytes())
    def test_multiline(self):
        self.assertEqual(plan.consume(complete('a\nb'*350),threading.Event(),document=True),'a\nb'*350)
        self.assertTrue(studio.rows('=1+2,3')[0][0].startswith("'"))
    def test_pipeline(self):
        for q,media,kind in [('帮我做个PPT','file','pptx'),('用语音回答','', 'wav'),('听一下这段语音','voice','wav')]:
            stop=threading.Event()
            class Room(SyntheticRoom):
                def rows(self,nick):
                    items=super().rows(nick)
                    items[-1]['media']=media
                    return items
                def attachment(self,*args):return '测试资料',[]
                def deliver(self,p,cancel,anchor,log):
                    self.sent.append((p.kind,anchor))
                    stop.set()
                    return True
            room=Room([(A,q)])
            limit=threading.Timer(25,stop.set)
            limit.start()
            try:
                with patch.object(plan,'credential',return_value='fixture'),patch.object(plan,'request',return_value=complete('这是测试\n## 示例\n你好')) as req,patch.object(studio,'remember'):
                    parallel_session.run(room,plan.Plan('fixture'),session.Options('豆灵'),stop,lambda x:None,members=MembersFixture(),min_send_gap=0)
                    self.assertEqual(room.sent,[(kind,'1')])
                    if media:self.assertIn('测试资料',str(req.call_args))
            finally:limit.cancel()

