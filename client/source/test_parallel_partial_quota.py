"""Synthetic partial quota scheduler tests. No UI, files, credentials or network."""
import json
import threading
import time
import unittest

from bridge import Blocked, NetworkIssue, SkipQuestion
from fallback_provider import ConfirmedQuotaExhausted
from parallel_scheduler import ParallelScheduler
from plan import ConfirmedQuotaAfterOutput, consume, PARTIAL_LIMIT


def partial():
    events = [
        {"type": "response.output_text.delta", "delta": "合成未完成片段"},
        {"type": "error", "error": {"code": "subscription_sharing_usage_limit_exceeded"}},
    ]
    data = [b"data: " + json.dumps(event).encode() for event in events]
    try:
        consume(data,threading.Event())
    except ConfirmedQuotaAfterOutput as exc:
        return exc
    raise AssertionError("synthetic precise partial quota not classified")


def wait_until(q, predicate, *, prepare=None, validate=lambda *_:None, timeout=4):
    deadline=time.monotonic()+timeout
    while time.monotonic()<deadline:
        q.service_gates(validate)
        if prepare is not None:
            q.dispatch(prepare)
        if predicate():
            return
        q.wait(.005)
    raise AssertionError("synthetic scheduler did not settle")


class PartialQuotaSchedulerTests(unittest.TestCase):
    def create(self):
        q=ParallelScheduler(threading.Event())
        self.addCleanup(q.close)
        return q

    def take(self,q,task):
        wait_until(q,lambda:q.peek_ready() is not None)
        outcome=q.peek_ready()
        self.assertIs(outcome.task,task)
        q.finish(task)
        return outcome

    def test_partial_head_skips_but_previously_completed_primary_is_fifo(self):
        q=self.create()
        a=q.enqueue("a","first","A")
        b=q.enqueue("b","second","B")
        started={k:threading.Event() for k in ("a","b")}
        released={k:threading.Event() for k in ("a","b")}
        self.addCleanup(lambda:[e.set() for e in released.values()])
        attempts=[]
        lock=threading.Lock()
        def prepare(task,route):
            def work(cancel,before):
                before()
                with lock:
                    attempts.append((task.key,route))
                if task is a or task is b:
                    started[task.key].set()
                    if not released[task.key].wait(3):
                        raise AssertionError("missing fixture release")
                if task is a:
                    raise partial()
                return task.payload+"-answer"
            return work
        q.dispatch(prepare)
        wait_until(q,lambda:all(e.is_set() for e in started.values()))
        released["b"].set()
        wait_until(q,lambda:q.running_count==1)
        self.assertIsNone(q.peek_ready()) # completed B cannot jump A
        released["a"].set()
        wait_until(q,lambda:q.running_count==0)
        head=self.take(q,a)
        self.assertEqual((head.kind,head.route),("error","primary"))
        self.assertIs(type(head.error),SkipQuestion)
        self.assertIsNone(head.error.__traceback__)
        self.assertIn(PARTIAL_LIMIT,str(head.error))
        self.assertFalse(q.halted)
        self.assertIsNone(q.fatal_error())
        self.assertIsInstance(q.quota_error,ConfirmedQuotaExhausted)
        self.assertEqual(str(q.quota_error),partial().quota_message)
        self.assertEqual(self.take(q,b).value,"second-answer")
        c=q.enqueue("c","new","A")
        wait_until(q,lambda:q.peek_ready() is not None,prepare=prepare)
        done=self.take(q,c)
        self.assertEqual((done.kind,done.route,done.value),("success","fallback","new-answer"))
        self.assertCountEqual(attempts,[("a","primary"),("b","primary"),("c","fallback")])

    def test_two_admitted_partial_results_each_skip_no_retry(self):
        q=self.create()
        a=q.enqueue("a","first","A")
        b=q.enqueue("b","second","B")
        started={k:threading.Event() for k in ("a","b")}
        release=threading.Event()
        self.addCleanup(release.set)
        attempts=[]
        lock=threading.Lock()
        def prepare(task,route):
            def work(cancel,before):
                before()
                with lock: attempts.append((task.key,route))
                started[task.key].set()
                if not release.wait(3): raise AssertionError("missing fixture release")
                raise partial()
            return work
        q.dispatch(prepare)
        wait_until(q,lambda:all(e.is_set() for e in started.values()))
        release.set()
        wait_until(q,lambda:q.running_count==0)
        for t in (a,b):
            outcome=self.take(q,t)
            self.assertIs(type(outcome.error),SkipQuestion)
            self.assertEqual(outcome.route,"primary")
        self.assertFalse(q.halted)
        self.assertIsInstance(q.quota_error,ConfirmedQuotaExhausted)
        self.assertCountEqual(attempts,[("a","primary"),("b","primary")])
        self.assertEqual(q.dispatch(prepare),0)

    def test_unadmitted_partial_error_does_not_latch(self):
        for source in ("prepare","worker","owner_gate"):
            with self.subTest(source=source):
                q=self.create()
                q.enqueue("forged","x","A")
                def prepare(task,route):
                    if source=="prepare":
                        raise partial()
                    def work(cancel,before):
                        if source=="worker":
                            raise partial()
                        before()
                        raise AssertionError("must not obtain admission")
                    return work
                def validate(task,route):
                    if source=="owner_gate":
                        raise partial()
                q.dispatch(prepare)
                wait_until(q,lambda:q.halted,validate=validate)
                self.assertIsNone(q.quota_error)
                self.assertIs(type(q.fatal_error()),Blocked)

    def test_fallback_partial_cannot_change_primary_latch_and_is_fatal(self):
        q=self.create()
        a=q.enqueue("a","initial","A")
        def prepare(task,route):
            def work(cancel,before):
                before()
                raise partial()
            return work
        wait_until(q,lambda:q.peek_ready() is not None,prepare=prepare)
        self.assertIs(type(self.take(q,a).error),SkipQuestion)
        reason=str(q.quota_error)
        q.enqueue("b","unexpected fake fallback quota","B")
        wait_until(q,lambda:q.halted,prepare=prepare)
        self.assertEqual(str(q.quota_error),reason)
        self.assertIs(type(q.fatal_error()),Blocked)

    def test_ordinary_or_unknown_error_never_latches_quota(self):
        examples=[Blocked("ordinary rate limit"),Blocked(PARTIAL_LIMIT),
                  Blocked("conflicting terminal envelope"),Blocked("permission error"),
                  NetworkIssue("transient transport")]
        for error in examples:
            with self.subTest(error=str(error)):
                q=self.create()
                task=q.enqueue("only","x","A")
                def prepare(task,route):
                    def work(cancel,before):
                        before()
                        raise error
                    return work
                wait_until(q,lambda:q.peek_ready() is not None,prepare=prepare)
                result=self.take(q,task)
                self.assertEqual(result.kind,"error")
                self.assertIsNone(q.quota_error)
                self.assertEqual(q.halted,not isinstance(error,SkipQuestion))

    def test_cancel_after_admission_discards_late_partial(self):
        q=self.create()
        q.enqueue("a","x","A")
        admitted=threading.Event()
        release=threading.Event()
        self.addCleanup(release.set)
        def prepare(task,route):
            def work(cancel,before):
                before()
                admitted.set()
                if not release.wait(3): raise AssertionError("fixture release")
                raise partial()
            return work
        q.dispatch(prepare)
        wait_until(q,admitted.is_set)
        q.cancel.set()
        release.set()
        wait_until(q,lambda:q.running_count==0)
        self.assertEqual(q.peek_ready().kind,"cancelled")
        self.assertEqual(q.dispatch(prepare),0)
        self.assertIsNone(q.enqueue("b","next","B"))

    def test_ui_gap_invalidates_late_partial_without_replaying_old_question(self):
        q=self.create()
        q.enqueue("a","x","A")
        admitted=threading.Event()
        release=threading.Event()
        self.addCleanup(release.set)
        routes=[]
        def prepare(task,route):
            def work(cancel,before):
                before()
                routes.append((task.key,route))
                if task.key=="a":
                    admitted.set()
                    if not release.wait(3): raise AssertionError("fixture release")
                    raise partial()
                return "new answer"
            return work
        q.dispatch(prepare)
        wait_until(q,admitted.is_set)
        q.invalidate()
        self.assertEqual(q.pending_count,0)
        release.set()
        wait_until(q,lambda:q.running_count==0)
        self.assertIsNone(q.peek_ready())
        self.assertIsNone(q.enqueue("a","x","A"))
        self.assertIsInstance(q.quota_error,ConfirmedQuotaExhausted)
        new=q.enqueue("b","new","B")
        wait_until(q,lambda:q.peek_ready() is not None,prepare=prepare)
        self.assertEqual(self.take(q,new).route,"fallback")
        self.assertEqual(routes,[("a","primary"),("b","fallback")])

    def test_partial_latch_denies_unadmitted_primary_but_allows_other_verified_task(self):
        q=self.create()
        a=q.enqueue("a","first","A")
        b=q.enqueue("b","independent new","B")
        a_admitted=threading.Event()
        release=threading.Event()
        self.addCleanup(release.set)
        attempts=[]
        prepares=[]
        lock=threading.Lock()
        def prepare(task,route):
            prepares.append((task.key,route))
            def work(cancel,before):
                if task is b and route=="primary" and not a_admitted.wait(3):
                    raise AssertionError("first task was not admitted")
                before()
                with lock:
                    attempts.append((task.key,route))
                if task is a:
                    a_admitted.set()
                    if not release.wait(3):
                        raise AssertionError("fixture release")
                    raise partial()
                return "other answer"
            return work
        def validate(task,route):
            if task is b and route=="primary":
                release.set()
                deadline=time.monotonic()+3
                while q.quota_error is None and time.monotonic()<deadline:
                    time.sleep(.001)
                self.assertIsNotNone(q.quota_error)
        q.dispatch(prepare)
        wait_until(q,lambda:q.peek_ready() is not None,prepare=prepare,validate=validate)
        self.assertIs(type(self.take(q,a).error),SkipQuestion)
        wait_until(q,lambda:q.peek_ready() is not None,prepare=prepare,validate=validate)
        self.assertEqual(self.take(q,b).route,"fallback")
        self.assertIn(("b","primary"),prepares)
        self.assertCountEqual(attempts,[("a","primary"),("b","fallback")])
