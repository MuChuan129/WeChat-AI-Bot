"""Long listening with a synthetic clock, group and model. No desktop or network."""
import io
import json
import threading
import unittest
from unittest.mock import Mock, patch

from bridge import Blocked, Link, NetworkIssue, SkipQuestion, StaleBeforeDraft, Tail, WindowMinimized
from session import Options, run


def row(i, text):
    return dict(key=str(i), question="@豆灵 "+text)


class ContinuousTests(unittest.TestCase):
    def setUp(self):
        self.group = Mock()
        self.client = Mock()
        self.stop = threading.Event()
        self.events = []

    def listen(self):
        run(self.group, self.client, Options("豆灵"), self.stop, self.events.append)

    def test_seven_days_with_10080_questions(self):
        # One new message per simulated minute, with the previous one still visible.
        now = 0
        answered = []
        class Room:
            def check(self):
                pass

            def rows(self, nick):
                i = now // 60
                return [row(i-1, "昨天的问题"), row(i, f"问题{i}")]

            def send(self, answer, cancel, anchor):
                answered.append((answer, anchor))
                return True

        class Client:
            def check(self):
                pass

            def ask(self, text, cancel, before, log):
                before()
                return "答"+text

        def advance(seconds):
            nonlocal now
            now += 60
            if now > 7*86400:
                self.stop.set()

        self.group = Room()
        self.client = Client()
        with patch("time.monotonic",side_effect=lambda:now),patch.object(self.stop,"wait",advance):
            self.listen()
        self.assertTrue(self.stop.is_set())
        self.assertEqual(answered,[("答问题"+str(i),str(i)) for i in range(1,10081)])

    def test_repeat_expires_and_caches_stay_bounded(self):
        self.group.rows.side_effect=[[row(i-1,"相同"),row(i,"相同")] for i in range(12)]
        with patch.object(Tail,"RECENT_KEYS",4),patch("time.monotonic",side_effect=range(0,110,10)):
            tail=Tail(self.group,"豆灵")
            self.assertEqual([tail.next() for _ in range(11)].count("相同"),2)
            self.assertEqual(len(tail.known),4)
            self.assertEqual(len(tail.seen),1)

    def test_minimized_and_connection_failures_do_not_replay(self):
        self.client.check.side_effect=[NetworkIssue("offline"),None]
        self.client.ask.side_effect=[NetworkIssue("offline"),SkipQuestion("incomplete"),"成功"]
        self.group.rows.side_effect=[
            [row(0,"旧消息")],WindowMinimized("暂停"),[row(1,"暂停中")],
            [row(1,"暂停中"),row(2,"断网")],[row(2,"断网"),row(3,"不完整")],
            [row(3,"不完整"),row(4,"新问题")]]
        with patch.object(self.stop,"wait",side_effect=lambda _:self.stop.set() if self.group.send.called else None):
            self.listen()
        self.assertEqual([c.args[0] for c in self.client.ask.call_args_list],["断网","不完整","新问题"])
        self.group.send.assert_called_once_with("成功",self.stop,"4")

    def test_ambiguous_send_stops_without_resend(self):
        self.group.rows.side_effect=[[row(0,"旧消息")],[row(0,"旧消息"),row(1,"问题")]]
        self.client.ask.return_value="答"
        self.group.send.side_effect=WindowMinimized("无法确认")
        with self.assertRaises(WindowMinimized):
            self.listen()
        self.group.send.assert_called_once()


    def test_native_classifies_stale_only_before_drafting(self):
        # Exercise the actual child-response decoder with an in-memory pipe.
        for action, marker, expected in (
            ("prepare", True, StaleBeforeDraft), ("prepare", "true", Blocked),
            ("speaker", True, SkipQuestion), ("picture", True, SkipQuestion),
            ("commit", True, Blocked), ("verify", True, Blocked),
        ):
            with self.subTest(action=action, marker=marker):
                adapter=Link()
                child=Mock()
                child.poll.return_value=None
                child.stdout=io.StringIO(json.dumps({"stale":marker, "error":"fixture"})+"\n")
                child.stdin=io.StringIO()
                adapter.process=child
                with self.assertRaises(Blocked) as caught:
                    adapter.call(action, anchor="fixture")
                self.assertIs(type(caught.exception),expected)

    def test_first_anchor_disappears_before_draft_second_reply_continues(self):
        # Model lag: first row has scrolled off before the native preflight.
        base=[row(0,"旧消息")]
        first,second=row(1,"第一题"),row(2,"第二题")
        self.group.rows.side_effect=[base,base+[first,second],[second]]
        self.client.ask.side_effect=["回答一","回答二"]
        self.group.send.side_effect=[StaleBeforeDraft("fixture"),True]
        with patch.object(self.stop,"wait",side_effect=lambda _:self.stop.set()):
            self.listen()
        self.assertEqual([(a.args[0],a.args[2]) for a in self.group.send.call_args_list],
                         [("回答一","1"),("回答二","2")])
        self.assertEqual(sum("未写入草稿" in e for e in self.events),1)

    def test_two_speakers_same_words_and_same_speaker_duplicate(self):
        base=[row(0,"过去")]
        rows=base+[row(1,"一样"),row(2,"一样"),row(3,"一样")]
        self.group.rows.side_effect=[base,rows,rows,rows]
        self.group.speaker.side_effect=[{"speaker":"A"},{"speaker":"B"},{"speaker":"A"}]
        t=Tail(self.group,"豆灵")
        t.identify=True
        self.assertEqual((t.next(),t.anchor,t.identity),("一样","1",{"speaker":"A"}))
        self.assertEqual((t.next(),t.anchor,t.identity),("一样","2",{"speaker":"B"}))
        self.assertEqual(t.next(),"")

    def test_expired_pending_anchor_is_not_replayed_and_new_mention_survives(self):
        base=[row(0,"旧消息")]
        earlier=base+[row(1,"第一题"),row(2,"过期问题")]
        later=earlier+[row(3,"新的问题")]
        self.group.rows.side_effect=[base,earlier,later]
        with patch("time.monotonic",side_effect=[10,311]):
            t=Tail(self.group,"豆灵")
            self.assertEqual((t.next(),t.anchor),("第一题","1"))
            self.assertEqual((t.next(),t.anchor),("新的问题","3"))

    def test_unclassified_post_prepare_failure_stops_queue(self):
        base=[row(0,"旧消息")]
        self.group.rows.side_effect=[base,base+[row(1,"第一题"),row(2,"第二题")]]
        self.client.ask.return_value="回答"
        self.group.send.side_effect=SkipQuestion("simulate non-preflight failure")
        with self.assertRaises(SkipQuestion):
            self.listen()
        self.group.send.assert_called_once_with("回答",self.stop,"1")
        self.client.ask.assert_called_once()

    def test_auth_or_group_failure_is_not_retried(self):
        self.group.check.side_effect=Blocked("wrong group")
        with self.assertRaises(Blocked):
            self.listen()
        self.group.rows.assert_not_called()
        self.client.ask.assert_not_called()
        self.group.send.assert_not_called()
