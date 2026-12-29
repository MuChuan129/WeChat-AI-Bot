"""Fixtures use public placeholder data, no live calls or application launches."""
import datetime as dt, unittest, threading, tempfile, time
from pathlib import Path
from unittest.mock import patch
import research as r, desktop_jobs as pc, parallel_session as session, plan,studio
from session import Options
from test_feature_integration_review import SyntheticRoom, MembersFixture, A, B, complete, PAIR
from fallback_provider import DeepSeekFallback, ConfirmedQuotaExhausted
from types import SimpleNamespace
Q='用语音 总结一下昨天的AI热点新闻'
RESULT=r.Result((r.Hit('AI测试新闻','测试编辑部','2026-12-28','公开检索摘要','https://example.com/news'),),'2026-12-28',True)
class Tools(unittest.TestCase):
 def setUp(self):
    temp=tempfile.TemporaryDirectory()
    self.addCleanup(temp.cleanup)
    for mod,name,value in [(pc,'STATE',Path(temp.name)),(pc,'ROOT',Path(temp.name)/'root'),(r,'_cache',{})]:
        p=patch.object(mod,name,value);p.start();self.addCleanup(p.stop)
 def test_calendar(self):
    self.assertTrue(r.wanted(Q));self.assertEqual(r.keywords(Q),'AI')
    self.assertEqual(studio.output_kind(Q),'wav')
    self.assertFalse(r.wanted('不要联网，写一段新闻稿'))
    self.assertEqual(str(r.day_for(Q,dt.date(2027,1,1))),'2026-12-31')
    self.assertFalse(r.lookup('请搜索我的账号资料').hits)
    xml=b'<rss><channel><item><pubDate>Mon, 28 Dec 2026 17:00:00 GMT</pubDate><title>AI update</title><link>https://example.com</link></item></channel></rss>'
    self.assertEqual(r.parse(xml,'google')[0].date,'2026-12-29')
    with patch.object(r,'_feed',return_value=r.parse(xml,'google')+list(RESULT.hits)):
        self.assertEqual(r.lookup(Q,dt.datetime(2026,12,29)).hits,RESULT.hits)
 def test_permissions(self):
    job=SimpleNamespace(speaker_key=A,is_self=False)
    self.assertFalse(pc.authorized(job,[A,B]))
    (pc.STATE/'desktop-members.bin').write_bytes(plan.protect(PAIR.encode()))
    self.assertTrue(pc.authorized(job,[B,A]))
    self.assertFalse(pc.authorized(job,[A,A]))
    self.assertEqual(pc.parse('打开终端').verb,'unsupported')
    self.assertEqual(pc.parse('打开计算器 && whoami').verb,'unsupported')
    self.assertIsNone(pc.parse('新闻说打开浏览器'))
 def test_tools(self):
    with patch.object(pc.subprocess,'Popen') as app,patch.object(pc.webbrowser,'open_new_tab',return_value=True) as visit:
        pc.run(pc.parse('帮我在电脑上打开计算器'),A)
        self.assertTrue(str(app.call_args.args[0][0]).endswith('calc.exe'))
        pc.run(pc.parse('浏览器搜索Python教程'),A)
        self.assertTrue(visit.call_args.args[0].startswith('https://www.bing.com/search?'))
    pc.run(pc.parse('记笔记 下周测试'),A)
    self.assertEqual(len(list(pc.ROOT.rglob('*.txt'))),1)
    (pc.ROOT/'sample.xlsx').write_text('x')
    (pc.ROOT/'skip.exe').write_text('x')
    pc.run(pc.parse('整理工作台'),A)
    self.assertTrue((pc.ROOT/'表格'/'sample.xlsx').exists())
    self.assertTrue((pc.ROOT/'skip.exe').exists())
    pc.run(pc.parse('5分钟后提醒我喝水'),A)
    self.assertEqual(pc.due(),[])
    with patch.object(pc.time,'time',return_value=time.time()+302):
        self.assertEqual(pc.due(),['喝水']);self.assertFalse(pc.due())
 def test_online_primary_and_fallback(self):
    for backup in [False,True]:
        cancel=threading.Event()
        class Room(SyntheticRoom):
            def deliver(self,p,cancel,anchor,log):
                self.sent.append(p.kind);cancel.set();return True
        room=Room([(A,'/核验'),(B,'/核验'),(A,Q)])
        timeout=threading.Timer(6,cancel.set);timeout.start()
        fb=DeepSeekFallback(enabled=True,consent=True,pair_scope=PAIR,credential_provider=lambda:'sk-synthetic-fixture-only')
        try:
            with patch.object(plan,'credential',return_value='synthetic'),patch.object(plan,'request',side_effect=[ConfirmedQuotaExhausted('fixture') if backup else complete('合成播报')]) as primary,patch('fallback_provider._request',return_value='合成播报') as other,patch.object(r,'lookup',return_value=RESULT),patch.object(studio,'make',return_value=studio.Product('wav',b'fake','test')):
                session.run(room,plan.Plan('fixture'),Options('豆灵'),cancel,lambda line:None,members=MembersFixture(),fallback=fb,min_send_gap=0)
                self.assertEqual(room.sent,['wav'])
                self.assertIn('公开检索摘要',str(primary.call_args))
                if backup:
                    self.assertTrue(other.call_args.kwargs['spoken'])
                    self.assertEqual(other.call_args.args[1],Q)
                    self.assertIn('公开检索摘要',other.call_args.kwargs['public_context'])
                else:other.assert_not_called()
        finally:timeout.cancel()

