"""Pure synthetic concurrency tests. No UI, transport, files or credentials."""
import threading
import time
import unittest

from bridge import Blocked, SkipQuestion, WindowMinimized
from fallback_provider import ConfirmedQuotaExhausted
from parallel_scheduler import ParallelScheduler


def wait_until(predicate, scheduler, *, prepare=None, validate=lambda *_:None, timeout=3):
    end=time.monotonic()+timeout
    while time.monotonic()<end:
        if validate is not None:
            scheduler.service_gates(validate)
        if prepare is not None:
            scheduler.dispatch(prepare)
        if predicate():
            return
        scheduler.wait(.005)
    raise AssertionError("synthetic scheduler did not settle before timeout")


class SchedulerTests(unittest.TestCase):
    def new(self, **opts):
        scheduler=ParallelScheduler(threading.Event(),**opts)
        self.addCleanup(scheduler.close)
        return scheduler

    def take(self,scheduler,seq):
        wait_until(lambda:scheduler.peek_ready() is not None,scheduler)
        result=scheduler.peek_ready()
        self.assertEqual(result.task.sequence,seq)
        scheduler.finish(result.task)
        return result

    def test_two_independent_parallel_but_fifo_send_and_same_speaker_dependency(self):
        q=self.new()
        a=q.enqueue("a","A1","speaker-A")
        b=q.enqueue("b","A2","speaker-A")
        c=q.enqueue("c","B1","speaker-B")
        started={x.key:threading.Event() for x in (a,b,c)}
        allow={x.key:threading.Event() for x in (a,b,c)}
        self.addCleanup(lambda:[e.set() for e in allow.values()])
        owner=threading.get_ident()
        seen=[]
        def validate(task,route):
            self.assertEqual(threading.get_ident(),owner)
            seen.append(task.key)
        def prepare(task,route):
            self.assertEqual(threading.get_ident(),owner)
            def work(cancel,before):
                if threading.get_ident()==owner:
                    raise AssertionError("worker ran in UI owner")
                before()
                started[task.key].set()
                allow[task.key].wait(2)
                return task.payload+"-answer"
            return work
        self.assertEqual(q.dispatch(prepare),2)
        wait_until(lambda:started["a"].is_set() and started["c"].is_set(),q,validate=validate)
        self.assertFalse(started["b"].is_set())
        self.assertEqual(q.running_count,2)
        allow["c"].set()
        wait_until(lambda:q.running_count==1,q)
        self.assertIsNone(q.peek_ready())
        allow["a"].set()
        wait_until(lambda:q.peek_ready() is not None,q)
        self.assertEqual(q.dispatch(prepare),0)  # A1 not sent/acknowledged
        self.assertEqual(self.take(q,a.sequence).value,"A1-answer")
        self.assertEqual(q.dispatch(prepare),1)
        wait_until(lambda:started["b"].is_set(),q,validate=validate)
        allow["b"].set()
        self.assertEqual(self.take(q,b.sequence).value,"A2-answer")
        self.assertEqual(self.take(q,c.sequence).value,"B1-answer")
        self.assertEqual(sorted(seen),["a","b","c"])
        self.assertEqual(q.pending_count,0)

    def test_unknown_identity_is_global_barrier(self):
        q=self.new()
        first=q.enqueue("a","a","A")
        unknown=q.enqueue("u","u",None)
        last=q.enqueue("b","b","B")
        def prepare(task,route):
            def work(cancel,before):
                before()
                return task.payload
            return work
        self.assertEqual(q.dispatch(prepare),1)
        wait_until(lambda:q.peek_ready() is not None,q)
        self.assertEqual(q.dispatch(prepare),0)
        self.take(q,first.sequence)
        self.assertEqual(q.dispatch(prepare),1)
        wait_until(lambda:q.peek_ready() is not None,q)
        self.assertEqual(q.dispatch(prepare),0)
        self.take(q,unknown.sequence)
        self.assertEqual(q.dispatch(prepare),1)
        self.take(q,last.sequence)

    def test_bounded_capacity_includes_ready_and_inflight_and_recent_keys(self):
        q=self.new(max_pending=2)
        a=q.enqueue("a",1,"A")
        b=q.enqueue("b",2,"B")
        self.assertFalse(q.can_enqueue())
        self.assertIsNone(q.enqueue("c",3,"C"))
        q.complete_local(b,"B")
        self.assertEqual(q.pending_count,2)
        self.assertIsNone(q.peek_ready())
        q.complete_local(a,"A")
        with self.assertRaises(Blocked):
            q.finish(b)
        self.take(q,a.sequence)
        self.assertIsNone(q.enqueue("a",4,"A"))
        self.assertIsNotNone(q.enqueue("c",3,"C"))
        self.assertEqual(q.pending_count,2)
        self.take(q,b.sequence)

    def test_quota_during_owner_validation_blocks_second_primary_before_admission(self):
        q=self.new()
        a=q.enqueue("a","a","A")
        b=q.enqueue("b","b","B")
        a_admitted=threading.Event()
        release_quota=threading.Event()
        self.addCleanup(release_quota.set)
        attempts=[]
        prepares=[]
        lock=threading.Lock()
        def prepare(task,route):
            prepares.append((task.key,route))
            def work(cancel,before):
                if task is b and route=="primary":
                    if not a_admitted.wait(2):
                        raise AssertionError("expected A admitted first")
                before()
                with lock:
                    attempts.append((task.key,route))
                if task is a and route=="primary":
                    a_admitted.set()
                    if not release_quota.wait(2):
                        raise AssertionError("owner did not release quota")
                    raise ConfirmedQuotaExhausted("documented quota fixture")
                return task.payload+"-fallback"
            return work
        def validate(task,route):
            if task is b and route=="primary":
                release_quota.set()
                deadline=time.monotonic()+2
                while q.quota_error is None and time.monotonic()<deadline:
                    time.sleep(.001)
                self.assertIsNotNone(q.quota_error)
        q.dispatch(prepare)
        wait_until(lambda:q.peek_ready() is not None,q,prepare=prepare,validate=validate)
        self.assertEqual(self.take(q,a.sequence).value,"a-fallback")
        wait_until(lambda:q.peek_ready() is not None,q,prepare=prepare,validate=validate)
        self.assertEqual(self.take(q,b.sequence).value,"b-fallback")
        self.assertIn(("b","primary"),prepares)
        self.assertNotIn(("b","primary"),attempts)
        self.assertEqual(attempts.count(("a","primary")),1)
        self.assertEqual(attempts.count(("a","fallback")),1)
        self.assertEqual(attempts.count(("b","fallback")),1)
        self.assertIsInstance(q.quota_error,ConfirmedQuotaExhausted)

    def test_already_admitted_success_remains_primary_after_other_quota(self):
        q=self.new()
        a=q.enqueue("a","a","A")
        b=q.enqueue("b","b","B")
        release_quota=threading.Event()
        release_success=threading.Event()
        self.addCleanup(release_quota.set)
        self.addCleanup(release_success.set)
        started={k:threading.Event() for k in ("a","b")}
        attempted=[]
        def prepare(task,route):
            def work(cancel,before):
                before()
                attempted.append((task.key,route))
                if route=="fallback":
                    return "backup"
                started[task.key].set()
                if task is a:
                    release_quota.wait(2)
                    raise ConfirmedQuotaExhausted("quota")
                release_success.wait(2)
                return "already-inflight"
            return work
        q.dispatch(prepare)
        wait_until(lambda:all(e.is_set() for e in started.values()),q)
        release_quota.set()
        wait_until(lambda:q.quota_error is not None,q,prepare=prepare)
        release_success.set()
        wait_until(lambda:q.peek_ready() is not None,q,prepare=prepare)
        self.assertEqual(self.take(q,a.sequence).route,"fallback")
        self.assertEqual(self.take(q,b.sequence).route,"primary")
        self.assertEqual(attempted.count(("b","primary")),1)
        self.assertNotIn(("b","fallback"),attempted)
        c=q.enqueue("c","c","C")
        q.dispatch(prepare)
        self.assertEqual(self.take(q,c.sequence).route,"fallback")
        self.assertNotIn(("c","primary"),attempted)

    def test_worker_failure_without_admission_never_latches_quota(self):
        q=self.new()
        task=q.enqueue("a","a","A")
        def prepare(task,route):
            def work(cancel,before):
                raise ConfirmedQuotaExhausted("unadmitted")
            return work
        q.dispatch(prepare)
        wait_until(lambda:q.fatal_error() is not None,q)
        answer=self.take(q,task.sequence)
        self.assertIsNone(q.quota_error)
        self.assertEqual(answer.kind,"error")
        self.assertIs(type(answer.error),Blocked)
        self.assertTrue(q.halted)
        self.assertIsNone(q.enqueue("new","new","B"))

    def test_regular_hard_error_stops_pending_without_replay(self):
        q=self.new(max_workers=1)
        a=q.enqueue("a","a","A")
        b=q.enqueue("b","b","B")
        calls=[]
        def prepare(task,route):
            def work(cancel,before):
                before()
                calls.append(task.key)
                raise Blocked("普通错误")
            return work
        q.dispatch(prepare)
        wait_until(lambda:q.fatal_error() is not None,q)
        self.assertEqual(q.dispatch(prepare),0)
        self.assertEqual(self.take(q,a.sequence).kind,"error")
        self.assertEqual(self.take(q,b.sequence).kind,"cancelled")
        self.assertEqual(calls,["a"])
        self.assertIsNone(q.quota_error)

    def test_skip_is_recoverable_and_gate_error_never_invokes_transport(self):
        q=self.new()
        a=q.enqueue("a","a","A")
        b=q.enqueue("b","b","B")
        attempted=[]
        def prepare(task,route):
            def work(cancel,before):
                before()
                attempted.append(task.key)
                return "ok"
            return work
        def validate(task,route):
            if task is a:
                raise SkipQuestion("锚点已失效")
        q.dispatch(prepare)
        wait_until(lambda:q.peek_ready() is not None,q,validate=validate)
        self.assertEqual(self.take(q,a.sequence).kind,"error")
        self.assertEqual(self.take(q,b.sequence).value,"ok")
        self.assertEqual(attempted,["b"])
        self.assertIsNone(q.fatal_error())

    def test_invalidate_drops_ready_and_gates_and_keeps_physical_capacity(self):
        q=self.new(max_workers=1)
        a=q.enqueue("a","a","A")
        started=threading.Event()
        release=threading.Event()
        self.addCleanup(release.set)
        def prepare(task,route):
            def work(cancel,before):
                before()
                if task is a:
                    started.set()
                    release.wait(2)
                return "answer"
            return work
        q.dispatch(prepare)
        wait_until(started.is_set,q)
        q.invalidate()
        self.assertEqual(q.pending_count,0)
        self.assertEqual(q.running_count,1)
        self.assertIsNone(q.peek_ready())
        self.assertIsNone(q.enqueue("a","old","A"))
        fresh=q.enqueue("fresh","fresh","B")
        self.assertEqual(q.dispatch(prepare),0)
        release.set()
        wait_until(lambda:q.running_count==0,q)
        self.assertEqual(q.dispatch(prepare),1)
        self.assertEqual(self.take(q,fresh.sequence).value,"answer")

    def test_close_wakes_unserviced_gate_without_request_or_result(self):
        q=self.new()
        q.enqueue("a","a","A")
        waiting=threading.Event()
        attempted=[]
        def prepare(task,route):
            def work(cancel,before):
                waiting.set()
                before()
                attempted.append(task.key)
                return "answer"
            return work
        q.dispatch(prepare)
        self.assertTrue(waiting.wait(1))
        q.close()
        wait_until(lambda:q.running_count==0,q,validate=None)
        self.assertEqual(attempted,[])
        self.assertIsNone(q.peek_ready())
        self.assertFalse(q.can_enqueue())

    def test_expiry_discards_ready_response_before_send_and_gate_timeout_no_transport(self):
        now=[0.]
        q=self.new(clock=lambda:now[0],ttl=1)
        a=q.enqueue("a","a","A")
        q.complete_local(a,"answer")
        now[0]=2
        self.assertEqual(self.take(q,a.sequence).kind,"expired")
        timeout=self.new(gate_timeout=.08)
        timeout.enqueue("x","x","X")
        attempted=[]
        def prepare(task,route):
            def work(cancel,before):
                before()
                attempted.append(task.key)
                return "answer"
            return work
        timeout.dispatch(prepare)
        wait_until(lambda:timeout.fatal_error() is not None,timeout,validate=None)
        self.assertEqual(attempted,[])
        self.assertIn("超时",str(timeout.fatal_error()))

    def test_worker_cannot_call_owner_operations_or_transport_without_admission(self):
        q=self.new()
        task=q.enqueue("a","a","A")
        def prepare(t,route):
            return lambda cancel,before:"unadmitted result"
        q.dispatch(prepare)
        wait_until(lambda:q.fatal_error() is not None,q)
        outcome=self.take(q,task.sequence)
        self.assertEqual(outcome.kind,"error")
        self.assertIsNone(outcome.value)
