"""Independent concurrency review. All jobs, clocks and transports are synthetic."""
import threading
import time
import unittest

from bridge import Blocked
from fallback_provider import ConfirmedQuotaExhausted
from parallel_scheduler import ParallelScheduler


class FakeClock:
    def __init__(self):
        self.now=0.0
    def __call__(self):
        return self.now


class ParallelSchedulerReview(unittest.TestCase):
    def make(self,**kwargs):
        self.stop=threading.Event()
        opts=dict(max_workers=2,max_pending=8,gate_timeout=2)
        opts.update(kwargs)
        self.s=ParallelScheduler(self.stop,**opts)
        self.addCleanup(self.s.close)
        self.owner=threading.get_ident()
        self.prepares=[]
        self.gates=[]
        self.started=[]
        self.completed=[]
        self.releases={}
        self.behaviors={}
        self.lock=threading.Lock()
        self.addCleanup(lambda:[v.set() for v in self.releases.values()])

    def released(self,key):
        self.releases[key]=threading.Event()
        return self.releases[key]

    def prepare(self,task,route):
        self.assertEqual(threading.get_ident(),self.owner)
        self.prepares.append((task.key,route))
        def work(cancel,before):
            self.assertNotEqual(threading.get_ident(),self.owner)
            # Optionally wait *before* the transport gate to exercise a quota
            # arriving while a second worker has not submitted any model call.
            behavior=self.behaviors.get((task.key,route),{})
            entered=behavior.get("entered")
            if entered:
                entered.set()
            before_release=behavior.get("before_release")
            if before_release and not before_release.wait(2):
                raise AssertionError("fixture transport gate timed out")
            before()
            with self.lock:
                self.started.append((task.key,route))
            release=self.releases.get(task.key)
            if release and not release.wait(2):
                raise AssertionError("fixture model timed out")
            error=behavior.get("error")
            if error:
                raise error
            with self.lock:
                self.completed.append((task.key,route))
            return "答"+str(task.key)
        return work

    def validate(self,task,route):
        self.assertEqual(threading.get_ident(),self.owner)
        self.gates.append((task.key,route))

    def tick(self):
        self.s.dispatch(self.prepare)
        self.s.service_gates(self.validate)

    def until(self,condition,timeout=2.0):
        end=time.perf_counter()+timeout
        while time.perf_counter()<end:
            self.tick()
            if condition():
                return
            time.sleep(.002)
        self.fail("synthetic scheduler condition was not reached")

    def consume(self):
        self.until(lambda:self.s.peek_ready() is not None)
        item=self.s.peek_ready()
        self.s.finish(item.task)
        return item

    def test_independent_workers_overlap_but_finished_answers_are_fifo(self):
        self.make()
        a=self.released("A")
        b=self.released("B")
        self.assertIsNotNone(self.s.enqueue("A","甲独立文字",dependency="甲"))
        self.assertIsNotNone(self.s.enqueue("B","乙独立文字",dependency="乙"))
        self.until(lambda:len(self.started)==2)
        self.assertEqual(self.s.running_count,2)
        b.set()
        self.until(lambda:("B","primary") in self.completed)
        self.assertIsNone(self.s.peek_ready(), "later completed reply must not overtake A")
        a.set()
        first=self.consume()
        second=self.consume()
        self.assertEqual([first.task.key,second.task.key],["A","B"])
        self.assertEqual([first.value,second.value],["答A","答B"])
        self.assertEqual([first.kind,second.kind],["success","success"])
        self.assertEqual(self.completed[:2],[("B","primary"),("A","primary")])

    def test_same_member_dependency_waits_for_owner_finish_not_just_generation(self):
        self.make()
        a1=self.released("A1")
        self.s.enqueue("A1","甲一",dependency="甲")
        self.s.enqueue("A2","甲二",dependency="甲")
        self.s.enqueue("B1","乙一",dependency="乙")
        self.until(lambda:("A1","primary") in self.started and ("B1","primary") in self.started)
        self.assertNotIn(("A2","primary"),self.started)
        a1.set()
        self.until(lambda:self.s.peek_ready() is not None)
        self.assertNotIn(("A2","primary"),self.started)
        self.assertEqual(self.consume().task.key,"A1")
        self.until(lambda:("A2","primary") in self.started)
        self.assertEqual(self.consume().task.key,"A2")
        self.assertEqual(self.consume().task.key,"B1")

    def test_global_barrier_blocks_later_independent_work_until_finished(self):
        self.make()
        release=self.released("A")
        barrier=self.released("X")
        self.s.enqueue("A","甲独立",dependency="甲")
        self.s.enqueue("X","继续解释刚才",dependency=None)
        self.s.enqueue("B","乙独立",dependency="乙")
        self.until(lambda:("A","primary") in self.started)
        self.assertEqual(self.started,[("A","primary")])
        release.set()
        self.assertEqual(self.consume().task.key,"A")
        self.until(lambda:("X","primary") in self.started)
        self.assertNotIn(("B","primary"),self.started)
        barrier.set()
        self.assertEqual(self.consume().task.key,"X")
        self.assertEqual(self.consume().task.key,"B")

    def test_capacity_includes_ready_unsent_and_duplicate_anchor_is_not_enqueued(self):
        self.make(max_pending=2)
        self.assertIsNotNone(self.s.enqueue("A","甲",dependency="甲"))
        self.assertIsNone(self.s.enqueue("A","重复底行",dependency="甲"))
        self.assertIsNotNone(self.s.enqueue("B","乙",dependency="乙"))
        self.assertIsNone(self.s.enqueue("C","超容量",dependency="丙"))
        self.until(lambda:self.s.peek_ready() is not None and len(self.completed)==2)
        # Completed network work still occupies queue capacity until the owner
        # confirms or discards the exact ordered answer.
        self.assertIsNone(self.s.enqueue("C","仍超容量",dependency="丙"))
        self.assertEqual(self.consume().task.key,"A")
        self.assertIsNotNone(self.s.enqueue("C","已释放容量",dependency="丙"))
        self.assertEqual(self.consume().task.key,"B")
        self.assertEqual(self.consume().task.key,"C")

    def test_expired_queued_tasks_never_prepare_or_start_transport(self):
        clock=FakeClock()
        self.make(ttl=5,clock=clock)
        self.s.enqueue("A","过期题",dependency="甲")
        self.s.enqueue("B","过期题二",dependency="乙")
        clock.now=6
        one=self.consume()
        two=self.consume()
        self.assertEqual([one.kind,two.kind],["expired","expired"])
        self.assertEqual(self.prepares,[])
        self.assertEqual(self.started,[])

    def test_invalidation_drops_old_results_after_worker_returns(self):
        self.make()
        old=self.released("A")
        self.s.enqueue("A","暂停前",dependency="甲")
        self.until(lambda:("A","primary") in self.started)
        self.s.invalidate()
        self.assertIsNone(self.s.peek_ready())
        old.set()
        self.until(lambda:self.s.running_count==0)
        self.assertIsNone(self.s.peek_ready())
        self.s.enqueue("B","恢复后新题",dependency="乙")
        self.assertEqual(self.consume().task.key,"B")

    def test_confirmed_quota_denies_unsubmitted_primary_gate_and_routes_new_tasks(self):
        self.make()
        entered=threading.Event()
        release_before=self.released("before-B")
        release_a=self.released("A")
        self.behaviors[("A","primary")]={"error":ConfirmedQuotaExhausted("fixture quota")}
        self.behaviors[("B","primary")]={"entered":entered,"before_release":release_before}
        self.s.enqueue("A","甲题",dependency="甲")
        self.s.enqueue("B","乙题",dependency="乙")
        self.until(lambda:("A","primary") in self.started and entered.is_set())
        release_a.set()
        self.until(lambda:self.s.quota_error is not None)
        release_before.set()
        self.s.enqueue("C","额度后新题",dependency="丙")
        self.until(lambda:("C","fallback") in self.started or
                   (self.s.peek_ready() is not None and self.s.peek_ready().task.key=="A"))
        # Drain owner outcomes while dispatching any legitimately rerouted jobs.
        results=[]
        for _ in range(3):
            outcome=self.consume()
            results.append(outcome)
        self.assertNotIn(("B","primary"),self.started)
        self.assertNotIn(("C","primary"),self.started)
        self.assertEqual([o.task.key for o in results],["A","B","C"])
        self.assertIn(("C","fallback"),self.started)

    def test_owner_gate_group_failure_prevents_transport(self):
        self.make()
        self.s.enqueue("A","合成题",dependency="甲")
        def deny(task,route):
            raise Blocked("synthetic wrong group")
        self.s.dispatch(self.prepare)
        deadline=time.perf_counter()+2
        while time.perf_counter()<deadline and self.s.fatal_error() is None:
            self.s.service_gates(deny)
            time.sleep(.002)
        self.assertIsInstance(self.s.fatal_error(),Blocked)
        self.assertEqual(self.started,[])

    def test_close_does_not_wait_for_inflight_model_or_publish_its_answer(self):
        self.make()
        release=self.released("A")
        self.s.enqueue("A","合成慢题",dependency="甲")
        self.until(lambda:("A","primary") in self.started)
        before=time.perf_counter()
        self.s.close()
        self.assertLess(time.perf_counter()-before,.2)
        release.set()
        deadline=time.perf_counter()+1
        while time.perf_counter()<deadline and self.s.running_count:
            time.sleep(.002)
        self.assertIsNone(self.s.peek_ready())


class CredentialConcurrencyReview(unittest.TestCase):
    def test_concurrent_primary_generation_refreshes_shared_token_only_once(self):
        import io
        from unittest.mock import patch
        import plan
        now=time.time()
        stored={"access":"fixture-expired-access","refresh":"fixture-refresh",
                "client_id":"fixture-client","expires":now-1,
                "scope":plan.SCOPE+" resource.invoke"}
        serial=threading.Lock()
        start=threading.Barrier(3)
        both_models=threading.Barrier(2)
        refreshes=[]
        writes=[]
        transport_tokens=[]
        results=[]
        errors=[]
        def load():
            with serial:
                return dict(stored)
        def save(record):
            with serial:
                stored.clear()
                stored.update(record)
                writes.append(True)
        def request(endpoint,**kwargs):
            if endpoint==plan.TOKEN:
                with serial:
                    refreshes.append(kwargs["form"]["refresh_token"])
                # Ensure the other inference thread has a chance to contend.
                time.sleep(.03)
                return {"access_token":"fixture-new-access","refresh_token":"fixture-new-refresh",
                        "expires_in":3600,"scope":plan.SCOPE+" resource.invoke"}
            self.assertEqual(endpoint,plan.API+"/responses")
            with serial:
                transport_tokens.append(kwargs["token"])
            both_models.wait(timeout=1)
            return io.BytesIO(b'data: {"type":"response.output_text.delta","delta":"synthetic"}\n'
                              b'data: {"type":"response.completed"}\n')
        def worker(text):
            try:
                start.wait(timeout=1)
                answer=plan.Plan("fixture").ask(text,threading.Event(),lambda:None,lambda _:None)
                with serial:
                    results.append(answer)
            except Exception as exc:
                with serial:
                    errors.append(type(exc).__name__)
        with patch.object(plan,"load",side_effect=load),patch.object(plan,"save",side_effect=save),\
             patch.object(plan,"request",side_effect=request):
            threads=[threading.Thread(target=worker,args=(text,),daemon=True) for text in ("A","B")]
            for t in threads:t.start()
            start.wait(timeout=1)
            for t in threads:t.join(timeout=2)
            self.assertFalse(any(t.is_alive() for t in threads))
        self.assertEqual(errors,[])
        self.assertEqual(refreshes,["fixture-refresh"])
        self.assertEqual(writes,[True])
        self.assertEqual(transport_tokens,["fixture-new-access","fixture-new-access"])
        self.assertEqual(results,["synthetic","synthetic"])


class ParallelSessionReview(unittest.TestCase):
    """Exercise the production listener entry, with a synthetic native bridge."""
    def fixture(self, questions, expected_sends):
        from test_feature_integration_review import A,B,C,PAIR,MembersFixture,PreferencesFixture
        self.owner=threading.get_ident()
        self.stop=threading.Event()
        self.logs=[]
        self.timed_out=False
        owner=self.owner; stop=self.stop
        class Room:
            def __init__(room):
                room.reads=0
                room.sent=[]
                room.sent_at=[]
                room.attempts=[]
                room.picture_calls=[]
                room.identity_calls=[]
                room.ui_threads=[]
                room.valid=True
                room.effects={}
            def touch(room):
                ident=threading.get_ident()
                room.ui_threads.append(ident)
                if ident!=owner:
                    raise AssertionError("native UI call from model worker")
            def check(room):
                room.touch()
                if not room.valid:
                    raise Blocked("fixture wrong group")
            def rows(room,nick):
                room.touch()
                room.reads+=1
                old={"key":"old","question":"@豆灵 旧题"}
                if room.reads==1:return [old]
                return [old]+[{"key":str(i+1),"question":"@豆灵 "+q[1],
                    "picture":len(q)>2 and q[2]} for i,q in enumerate(questions)]
            def speaker(room,nick,anchor):
                room.touch()
                room.identity_calls.append(anchor)
                return {"speaker":questions[int(anchor)-1][0]}
            def picture(room,nick,anchor):
                room.touch()
                room.picture_calls.append(anchor)
                return "fixture-image-"+anchor
            def send(room,answer,cancel,anchor):
                room.touch()
                room.attempts.append((answer,anchor))
                if anchor in room.effects:
                    effect=room.effects[anchor]
                    if isinstance(effect,list):
                        if effect:raise effect.pop(0)
                    else:
                        raise effect
                room.sent.append((answer,anchor))
                room.sent_at.append(time.perf_counter())
                if expected_sends and len(room.sent)>=expected_sends:
                    stop.set()
                return True
        self.room=Room()
        self.people=MembersFixture()
        self.preferences=PreferencesFixture()
        self.A,self.B,self.C,self.PAIR=A,B,C,PAIR
        return self.room

    def provider(self,behavior=None,before_behavior=None):
        import json
        room=self.room
        owner=self.owner
        class Provider:
            def __init__(provider):
                provider.invocations=[]
                provider.started=[]
                provider.completed=[]
                provider.contexts={}
                provider.pictures={}
                provider.thread_ids=[]
                provider.peak=0
                provider.active=0
                provider.lock=threading.Lock()
            def check(provider):
                if threading.get_ident()!=owner:
                    raise AssertionError("provider check not owner")
            def ask(provider,text,cancel,before,log,**kwargs):
                q=json.loads(text)["提问"] if text.startswith("{") else text
                tid=threading.get_ident()
                if tid==owner:
                    raise AssertionError("generation unexpectedly on UI owner")
                with provider.lock:
                    provider.invocations.append(q)
                    provider.thread_ids.append(tid)
                    provider.contexts[q]=kwargs.get("context")
                    provider.pictures[q]=kwargs.get("picture")
                if before_behavior:
                    before_behavior(q,provider)
                before()
                with provider.lock:
                    provider.started.append(q)
                    provider.active+=1
                    provider.peak=max(provider.peak,provider.active)
                try:
                    return behavior(q,provider) if behavior else "答"+q
                finally:
                    with provider.lock:
                        provider.active-=1
                        provider.completed.append(q)
        return Provider()

    def run_listener(self,provider,*,fallback=None,profiles=None,logger=None,send_gap=0):
        from unittest.mock import patch
        import parallel_session
        import session
        def timeout():
            self.timed_out=True
            self.stop.set()
        timer=threading.Timer(3,timeout)
        timer.daemon=True
        timer.start()
        def log(msg):
            self.logs.append(msg)
            if logger:logger(msg)
        try:
            with patch.multiple(parallel_session,POLL_INTERVAL=.015,BURST_INTERVAL=.005,
                                LOOP_WAIT=.005,BACKOFF=.01):
                cadence={} if send_gap is None else {"min_send_gap":send_gap}
                parallel_session.run(self.room,provider,session.Options("豆灵"),self.stop,log,
                    members=self.people,preferences=self.preferences,profiles=profiles,fallback=fallback,
                    **cadence)
        finally:
            timer.cancel()
            self.stop.set()
        self.assertFalse(self.timed_out,
            f"synthetic session timeout: reads={self.room.reads}, sent={len(self.room.sent)}, "
            f"attempts={len(self.room.attempts)}, started={getattr(provider,'started',[])}, "
            f"last fixture logs={self.logs[-12:]}")
        self.assertTrue(all(t==self.owner for t in self.room.ui_threads))

    def test_live_entry_overlaps_independent_questions_but_sends_arrival_order(self):
        from test_feature_integration_review import A,B
        self.fixture([(A,"37+58 等于几？"),(B,"123+58 等于几？")],2)
        a,b="37+58 等于几？","123+58 等于几？"
        b_started=threading.Event()
        def behavior(q,provider):
            if q==a:
                self.assertTrue(b_started.wait(1))
                # B must finish before A to test ordered group commit.
                deadline=time.perf_counter()+1
                while b not in provider.completed and time.perf_counter()<deadline:
                    time.sleep(.002)
                self.assertIn(b,provider.completed)
                return "95"
            b_started.set()
            return "181"
        provider=self.provider(behavior)
        self.run_listener(provider)
        self.assertEqual(provider.peak,2)
        self.assertEqual(provider.completed,[b,a])
        self.assertEqual(self.room.sent,[("95","1"),("181","2")])
        self.assertEqual(provider.contexts[a][1],())
        self.assertEqual(provider.contexts[b][1],())

    def test_same_author_and_explicit_cross_author_followup_wait_for_confirmed_history(self):
        from test_feature_integration_review import A,B
        for sender,second in ((A,"30+7 等于几？"),(B,"继续解释测试甲刚才的答案")):
            with self.subTest(sender=sender,second=second):
                first="20+3 等于几？"
                self.fixture([(A,first),(sender,second)],2)
                def behavior(q,provider):
                    if q==first:return "第一答"
                    self.assertEqual(self.room.sent,[("第一答","1")])
                    history=provider.contexts[q][1]
                    self.assertTrue(any(answer=="第一答" for _,answer in history))
                    return "第二答"
                provider=self.provider(behavior)
                self.run_listener(provider)
                self.assertEqual(provider.peak,1)
                self.assertEqual(self.room.sent,[("第一答","1"),("第二答","2")])

    def test_unknown_is_primary_only_serial_and_receives_no_recent_history(self):
        from test_feature_integration_review import A,C
        first="20+3 等于几？"; second="40+8 等于几？"
        self.fixture([(A,first),(C,second)],2)
        def behavior(q,provider):
            if q==first:return "先答"
            self.assertEqual(self.room.sent,[("先答","1")])
            self.assertEqual(provider.contexts[q][1],())
            return "未知答"
        provider=self.provider(behavior)
        self.run_listener(provider)
        self.assertEqual(provider.peak,1)
        self.assertEqual(self.room.sent,[("先答","1"),("未知答","2")])

    def test_quoted_picture_snapshots_are_exact_and_local_ui_owner_only(self):
        from test_feature_integration_review import A,B
        first="请解释图片一？"; second="请解释图片二？"
        self.fixture([(A,first,True),(B,second,True)],2)
        def behavior(q,provider):
            expected="fixture-image-1" if q==first else "fixture-image-2"
            self.assertEqual(provider.pictures[q],expected)
            return "图一答" if q==first else "图二答"
        provider=self.provider(behavior)
        self.run_listener(provider)
        self.assertEqual(provider.peak,1)
        self.assertEqual(self.room.picture_calls,["1","2"])
        self.assertEqual(self.room.sent,[("图一答","1"),("图二答","2")])

    def test_wrong_group_after_generation_never_sends(self):
        from test_feature_integration_review import A
        self.fixture([(A,"20+3 等于几？")],0)
        def behavior(q,provider):
            self.room.valid=False
            return "不应发送"
        provider=self.provider(behavior)
        with self.assertRaises(Blocked):
            self.run_listener(provider)
        self.assertEqual(self.room.attempts,[])
        self.assertFalse(self.timed_out)

    def test_ambiguous_head_send_stops_all_later_answers(self):
        from test_feature_integration_review import A,B
        self.fixture([(A,"20+3 等于几？"),(B,"40+8 等于几？")],0)
        self.room.effects["1"]=Blocked("fixture send ambiguous")
        b_done=threading.Event()
        def behavior(q,provider):
            if q.startswith("20"):
                self.assertTrue(b_done.wait(1))
            else:
                b_done.set()
            return "答"
        provider=self.provider(behavior)
        with self.assertRaises(Blocked):
            self.run_listener(provider)
        self.assertEqual(provider.peak,2)
        self.assertEqual([v[1] for v in self.room.attempts],["1"])
        self.assertEqual(self.room.sent,[])
        self.assertFalse(self.timed_out)

    def test_stop_during_two_inflight_requests_discards_both_results(self):
        from test_feature_integration_review import A,B
        self.fixture([(A,"20+3 等于几？"),(B,"40+8 等于几？")],0)
        entered=threading.Event()
        release=threading.Event()
        self.addCleanup(release.set)
        def behavior(q,provider):
            if q.startswith("20"):
                self.assertTrue(entered.wait(1))
            else:
                entered.set()
                self.stop.set()
            release.wait(1)
            return "不应发送"
        provider=self.provider(behavior)
        try:
            self.run_listener(provider)
            # An immediately restarted listener must not overlap the previous
            # physical transports that are still finishing.
            import parallel_session,session
            from unittest.mock import Mock
            new_room=Mock()
            new_provider=Mock()
            with self.assertRaisesRegex(Blocked,"上一轮"):
                parallel_session.run(new_room,new_provider,session.Options("豆灵"),
                                     threading.Event(),lambda _:None)
            new_room.check.assert_not_called()
            new_provider.check.assert_not_called()
        finally:
            release.set()
        end=time.perf_counter()+1
        while provider.active and time.perf_counter()<end:
            time.sleep(.002)
        self.assertEqual(self.room.attempts,[])
        self.assertFalse(self.timed_out)
        self.assertEqual(provider.peak,2)
        # After old physical workers exit, a new run can acquire the guard.
        end=time.perf_counter()+1
        while getattr(parallel_session,"_live_scheduler",None) is not None and \
                parallel_session._live_scheduler.running_count and time.perf_counter()<end:
            time.sleep(.002)
        cancelled=threading.Event()
        cancelled.set()
        parallel_session.run(new_room,new_provider,session.Options("豆灵"),cancelled,lambda _:None)
        new_room.check.assert_not_called()

    def test_production_default_send_gap_keeps_generation_active_while_ordered(self):
        from test_feature_integration_review import A,B
        self.fixture([(A,"20+3 等于几？"),(B,"40+8 等于几？")],2)
        finished_at={}
        def behavior(q,provider):
            finished_at[q]=time.perf_counter()
            return "答"
        provider=self.provider(behavior)
        self.run_listener(provider,send_gap=None)
        self.assertEqual([anchor for _,anchor in self.room.sent],["1","2"])
        self.assertGreaterEqual(self.room.sent_at[1]-self.room.sent_at[0],.43)
        self.assertLess(finished_at["40+8 等于几？"],self.room.sent_at[1]-.25)

    def test_receive_burst_is_bounded_no_old_or_overflow_replay(self):
        from test_feature_integration_review import A,B
        from bridge import Tail
        count=Tail.MAX_PENDING+8
        questions=[(A if i%2 else B,f"{i}+{i+1} 等于几？") for i in range(1,count+1)]
        self.fixture(questions,Tail.MAX_PENDING)
        provider=self.provider(lambda q,p:"合成答")
        self.run_listener(provider)
        self.assertEqual(len(provider.started),Tail.MAX_PENDING)
        self.assertEqual([anchor for _,anchor in self.room.sent],
                         [str(i) for i in range(1,Tail.MAX_PENDING+1)])
        self.assertEqual(len(set(provider.started)),Tail.MAX_PENDING)
        self.assertTrue(any("接收队列容量不足" in msg for msg in self.logs))

    def test_minimized_before_draft_restores_only_safe_head_and_drops_gap(self):
        from test_feature_integration_review import A,B
        import bridge
        questions=[(A,"20+3 等于几？"),(B,"40+8 等于几？"),
                   (B,"暂停间隙题"),(A,"90+7 等于几？")]
        room=self.fixture(questions,2)
        room.effects["1"]=[bridge.MinimizedBeforeDraft("fixture minimized")]
        room.recovered=False
        room.recovery_reads=0
        def rows(nick):
            room.touch()
            room.reads+=1
            old={"key":"old","question":"@豆灵 旧题"}
            if room.reads==1:return [old]
            limit=2
            if room.recovered:
                room.recovery_reads+=1
                limit=3 if room.recovery_reads==1 else 4
            return [old]+[{"key":str(i+1),"question":"@豆灵 "+q[1]} for i,q in enumerate(questions[:limit])]
        room.rows=rows
        second_done=threading.Event()
        def behavior(q,provider):
            if q.startswith("20"):
                self.assertTrue(second_done.wait(1))
            elif q.startswith("40"):
                second_done.set()
            return "答"+q
        def logger(msg):
            if "暂停接收" in msg:
                room.recovered=True
        provider=self.provider(behavior)
        self.run_listener(provider,logger=logger)
        self.assertEqual([anchor for _,anchor in room.attempts],["1","1","4"])
        self.assertEqual([anchor for _,anchor in room.sent],["1","4"])
        self.assertEqual(provider.started.count(questions[0][1]),1)
        self.assertNotIn(questions[2][1],provider.started)

    def test_quota_latch_between_workers_before_second_transport_and_safe_fallback(self):
        from test_feature_integration_review import A,B,PAIR
        a="30+20 等于几？"; b="55+11 等于几？"
        self.fixture([(A,"/核验"),(B,"/核验"),(A,a),(B,b)],2)
        b_entered=threading.Event()
        release_b=threading.Event()
        self.addCleanup(release_b.set)
        def before_behavior(q,provider):
            if q==b:
                b_entered.set()
                self.assertTrue(release_b.wait(1.5))
        def behavior(q,provider):
            self.assertEqual(q,a)
            self.assertTrue(b_entered.wait(1))
            raise ConfirmedQuotaExhausted("explicit fixture quota")
        provider=self.provider(behavior,before_behavior)
        class Backup:
            enabled=True
            consent=True
            pair_scope=PAIR
            def __init__(backup):backup.calls=[]
            def answer_after_quota(backup,error,text,cancel,before,log,*,picture=None,pair_scope=None):
                before()
                self.assertIsInstance(error,ConfirmedQuotaExhausted)
                self.assertEqual(pair_scope,PAIR)
                self.assertIsNone(picture)
                backup.calls.append(text)
                return "备用答"
        backup=Backup()
        def logger(msg):
            if "暂停新的 ChatGPT" in msg:release_b.set()
        self.run_listener(provider,fallback=backup,logger=logger)
        self.assertEqual(provider.started,[a])
        self.assertCountEqual(backup.calls,[a,b])
        self.assertEqual(self.room.sent,[("备用答","3"),("备用答","4")])


if __name__=="__main__":
    unittest.main()

