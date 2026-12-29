"""Synthetic receiver tests: no desktop, model, network, or real messages."""
from dataclasses import FrozenInstanceError
import unittest
from unittest.mock import Mock, patch

from bridge import Blocked, Tail


def row(i, text=None, *, picture=False):
    return {"key": str(i), "question": "@豆灵 "+(text or f"问题{i}"), "picture": picture}


class ParallelTailTests(unittest.TestCase):
    def test_frozen_snapshot_retains_identity_anchor_and_first_observation_time(self):
        base = [row(0)]
        rows = base+[row(1, picture=True), row(2)]
        group = Mock()
        group.rows.side_effect = [base, rows, rows, rows]
        one={"speaker":"key-a", "display":"local-a", "self":False}
        two={"speaker":"key-b", "display":"local-b", "self":False}
        group.speaker.side_effect=[one,two]
        tail=Tail(group,"豆灵")
        tail.identify=True
        self.assertIsNone(tail.snapshot())
        with patch("bridge.time.monotonic", side_effect=[10,22,23]):
            self.assertEqual(tail.next(),"问题1")
            a=tail.snapshot()
            self.assertEqual((a.anchor,a.received_at,a.picture,a.identity),("1",10,True,one))
            with self.assertRaises(FrozenInstanceError):
                a.anchor="other"
            a.identity["speaker"]="tampered"
            self.assertEqual(a.speaker,"key-a")
            self.assertEqual(tail.next(),"问题2")
            b=tail.snapshot()
            self.assertEqual((b.anchor,b.received_at,b.picture,b.identity),("2",10,False,two))
            self.assertEqual((a.anchor,a.speaker),("1","key-a"))
            self.assertEqual(tail.next(),"")
            self.assertIsNone(tail.snapshot())

    def test_overflow_drops_newest_and_never_replays_visible_dropped_rows(self):
        base=[row(0)]
        rows=base+[row(i) for i in range(1,21)]
        group=Mock()
        group.rows.side_effect=[base]+[rows]*18
        tail=Tail(group,"豆灵")
        with patch("bridge.time.monotonic", return_value=5):
            self.assertEqual([tail.next() for _ in range(16)], [f"问题{i}" for i in range(1,17)])
            self.assertEqual(tail.next(),"")
            self.assertEqual(tail.take_diagnostics(),{"overflow":4,"expired":0,"invisible":0})
            self.assertEqual(tail.take_diagnostics(),{"overflow":0,"expired":0,"invisible":0})
            self.assertEqual(tail.next(),"")
        self.assertTrue(all(str(i) in tail.known for i in range(17,21)))
        self.assertTrue(tail.anchor_visible("20"))
        group.speaker.assert_not_called()

    def test_offlist_and_expired_pending_are_counted_once_and_not_replayed(self):
        base=[row(0)]
        first=base+[row(1),row(2),row(3),row(4)]
        later=[base[0],row(1),row(3),row(4)]
        final=later+[row(5)]
        group=Mock()
        group.rows.side_effect=[base,first,later,final,final]
        tail=Tail(group,"豆灵")
        with patch("bridge.time.monotonic", side_effect=[10,11,310,311]):
            self.assertEqual(tail.next(),"问题1")
            self.assertTrue(tail.anchor_visible("2"))
            self.assertEqual(tail.next(),"问题3")
            self.assertFalse(tail.anchor_visible("2"))
            self.assertEqual(tail.take_diagnostics(),{"overflow":0,"expired":0,"invisible":1})
            self.assertEqual(tail.next(),"问题5")
            self.assertEqual(tail.take_diagnostics(),{"overflow":0,"expired":1,"invisible":0})
            self.assertEqual(tail.next(),"")
            self.assertEqual(tail.take_diagnostics(),{"overflow":0,"expired":0,"invisible":0})

    def test_prune_before_new_capacity_admission(self):
        base=[row(0)]
        first=base+[row(i) for i in range(1,17)]
        later=first+[row(i) for i in range(17,33)]
        group=Mock()
        group.rows.side_effect=[base,first]+[later]*17
        tail=Tail(group,"豆灵")
        with patch("bridge.time.monotonic", side_effect=[10]+[310]*17):
            self.assertEqual(tail.next(),"问题1")
            self.assertEqual([tail.next() for _ in range(16)],[f"问题{i}" for i in range(17,33)])
            self.assertEqual(tail.next(),"")
            self.assertEqual(tail.take_diagnostics(),{"overflow":0,"expired":15,"invisible":0})

    def test_repeated_local_verification_distinct_ordinary_same_sender_duplicate(self):
        base=[row(0)]
        rows=base+[row(1,"/核验"),row(2,"/核验"),row(3,"重复"),row(4,"重复")]
        group=Mock()
        group.rows.side_effect=[base]+[rows]*4
        group.speaker.return_value={"speaker":"key-a","self":False}
        tail=Tail(group,"豆灵")
        tail.identify=True
        with patch("bridge.time.monotonic", return_value=1):
            self.assertEqual([tail.next() for _ in range(4)],["/核验","/核验","重复",""])

    def test_continuity_loss_still_hard_stops_and_never_replays(self):
        group=Mock()
        group.rows.side_effect=[[row(0)],[row(1)]]
        tail=Tail(group,"豆灵")
        with self.assertRaises(Blocked):
            tail.next()
        self.assertIsNone(tail.snapshot())
