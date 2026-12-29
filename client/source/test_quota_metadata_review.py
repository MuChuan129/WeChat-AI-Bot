"""Independent metadata/partial-quota regression. No live chat, credentials or network."""
import io
import json
import threading
import unittest
from unittest.mock import Mock,patch

import plan
import fallback_provider as fb
from bridge import Blocked,SkipQuestion
from test_feature_integration_review import A,B,PAIR,MembersFixture

CODE="subscription_sharing_usage_limit_exceeded"
QUOTA={"type":"error","error":{"code":CODE}}
CONFIG={"effort":"medium","summary":None}


def stream(*events):
    return io.BytesIO(b"\n".join(("data: "+json.dumps(x)).encode() for x in events)+b"\n")


def consume(*events):
    return plan.consume(stream(*events),threading.Event())


def lifecycle(reasoning=CONFIG,**extra):
    response={"object":"response","status":"in_progress","output":[],
              "reasoning":reasoning,"text":{"format":{"type":"text"}},"tools":[]}
    response.update(extra)
    return {"type":"response.in_progress","response":response}


def failed(reasoning=CONFIG,**extra):
    response={"object":"response","status":"failed","output":[],
              "reasoning":reasoning,"error":{"code":CODE}}
    response.update(extra)
    return {"type":"response.failed","response":response}


class QuotaMetadataReview(unittest.TestCase):
    def assert_confirmed(self,fn):
        with self.assertRaises(fb.ConfirmedQuotaExhausted):
            fn()

    def assert_partial(self,fn):
        with self.assertRaises(plan.ConfirmedQuotaAfterOutput) as caught:
            fn()
        self.assertNotIsInstance(caught.exception,fb.ConfirmedQuotaExhausted)
        self.assertIn(CODE,caught.exception.quota_message)

    def assert_no_latch(self,fn):
        with self.assertRaises(Blocked) as caught:
            fn()
        self.assertNotIsInstance(caught.exception,(fb.ConfirmedQuotaExhausted,
                                                  plan.ConfirmedQuotaAfterOutput))

    def call_http(self,body,status=429):
        response=Mock(status_code=status,content=json.dumps(body).encode())
        response.__enter__=Mock(return_value=response)
        response.__exit__=Mock(return_value=False)
        with patch.object(plan.requests,"request",return_value=response):
            plan.request(plan.API+"/responses",payload={"model":"fixture"},token="fixture",stream=True)

    def test_zero_output_response_reasoning_options_are_not_generated_reasoning(self):
        for config in ({"effort":None,"summary":None},CONFIG,
                       {"effort":"high","summary":"auto"}):
            for kind in ("response.created","response.queued","response.in_progress"):
                with self.subTest(config=config,kind=kind):
                    event=lifecycle(config,usage={"input_tokens":20,"output_tokens":0,
                                                   "output_tokens_details":{"reasoning_tokens":0}})
                    event["type"]=kind
                    if kind=="response.queued":
                        event["response"]["status"]="queued"
                    self.assert_confirmed(lambda:consume(event,QUOTA))
            self.assert_confirmed(lambda:consume(failed(config)))
        body={"error":{"code":CODE},"response":failed(CONFIG)["response"]}
        self.assert_confirmed(lambda:self.call_http(body))

    def test_positive_output_or_reasoning_usage_is_partial_never_current_fallback(self):
        for usage in ({"input_tokens":20,"output_tokens":3},
                      {"output_tokens_details":{"reasoning_tokens":2}}):
            self.assert_partial(lambda:consume(lifecycle(CONFIG,usage=usage),QUOTA))
            self.assert_partial(lambda:consume(failed(CONFIG,usage=usage)))
            body={"error":{"code":CODE},"response":failed(CONFIG,usage=usage)["response"]}
            self.assert_partial(lambda:self.call_http(body))

    def test_semantic_reasoning_output_refusal_tools_and_ambiguous_progress_are_partial(self):
        cases=(
            lifecycle({"summary":[{"type":"summary_text","text":"fixture"}]}),
            lifecycle({"effort":"medium","unexpected":"fixture"}),
            lifecycle(CONFIG,output=[{"id":"fixture","type":"message","content":[]}]),
            {"type":"response.output_item.added","item":{}},
            {"type":"response.reasoning_text.delta","delta":"fixture"},
            {"type":"response.output_text.delta","delta":"fixture"},
            {"type":"response.refusal.delta","delta":"fixture"},
            {"type":"response.function_call_arguments.delta","delta":"{}"},
            {"type":"unrecognized.event"},
        )
        for event in cases:
            with self.subTest(event=event):
                self.assert_partial(lambda:consume(event,QUOTA))
        self.assert_partial(lambda:consume(failed(CONFIG,output=[{"type":"message","content":[]}])))

    def test_conflicting_error_or_access_status_never_latches_even_with_output(self):
        delta={"type":"response.output_text.delta","delta":"fixture"}
        # An exact code in a contradictory terminal envelope cannot establish
        # the separate future-quota latch.
        self.assert_no_latch(lambda:consume(delta,failed(CONFIG,status="completed")))
        wrong_lifecycle=lifecycle()
        wrong_lifecycle["type"]="response.queued"
        self.assert_no_latch(lambda:consume(wrong_lifecycle,QUOTA))
        first=lifecycle(id="synthetic-response-one")
        second=failed(CONFIG,id="synthetic-response-two")
        self.assert_no_latch(lambda:consume(first,second))
        conflicting=failed(CONFIG)
        conflicting["code"]="rate_limit_exceeded"
        self.assert_no_latch(lambda:consume(delta,conflicting))
        self.assert_no_latch(lambda:self.call_http({"error":{"code":CODE},"code":"rate_limit_exceeded",
                                                   "output_text":"fixture"}))
        self.assert_no_latch(lambda:self.call_http({"error":{"code":CODE},"output_text":"fixture"},status=403))
        self.assert_no_latch(lambda:self.call_http({"error":{"code":"rate_limit_exceeded"}}))
        self.assert_no_latch(lambda:consume({"type":"error","error":{"message":CODE}}))


class QuotaMetadataSessionReview(unittest.TestCase):
    def run_case(self,questions,request_behavior,*,initial_count=None,advance_on=None,
                 expected_sends=1,notify=None):
        import parallel_session
        import session
        stop=threading.Event()
        logs=[]; sent=[]; identities=[]
        visible={"n":len(questions) if initial_count is None else initial_count}
        class Room:
            def __init__(room):room.reads=0
            def check(room):pass
            def rows(room,nick):
                room.reads+=1
                old={"key":"old","question":"@豆灵 旧题"}
                if room.reads==1:return [old]
                return [old]+[{"key":str(i+1),"question":"@豆灵 "+q[1]}
                              for i,q in enumerate(questions[:visible["n"]])]
            def speaker(room,nick,anchor):
                identities.append(anchor)
                return {"speaker":questions[int(anchor)-1][0]}
            def send(room,answer,cancel,anchor):
                sent.append((answer,anchor))
                if expected_sends and len(sent)>=expected_sends:stop.set()
                return True
        def log(msg):
            logs.append(msg)
            if advance_on and advance_on in msg:visible["n"]=len(questions)
            if notify:notify(msg)
        key=Mock(return_value="sk-synthetic-fixture")
        backup=fb.DeepSeekFallback(enabled=True,consent=True,pair_scope=PAIR,credential_provider=key)
        expired=threading.Event()
        def timeout():
            expired.set()
            stop.set()
        timer=threading.Timer(3,timeout)
        timer.daemon=True
        timer.start()
        error=None
        try:
            with patch.object(plan,"credential",return_value="synthetic"), \
                 patch.object(plan,"request",side_effect=request_behavior) as primary, \
                 patch.object(fb,"_request",return_value="备用答") as secondary, \
                 patch.multiple(parallel_session,POLL_INTERVAL=.012,BURST_INTERVAL=.004,LOOP_WAIT=.004):
                try:
                    parallel_session.run(Room(),plan.Plan("fixture"),session.Options("豆灵"),stop,log,
                                         members=MembersFixture(),fallback=backup,min_send_gap=0)
                except Blocked as exc:
                    error=exc
            self.assertFalse(expired.is_set(),f"synthetic timeout: {logs[-15:]}")
        finally:
            timer.cancel()
            stop.set()
        return primary,secondary,key,sent,identities,logs,error

    def test_first_member_metadata_only_quota_waits_for_second_without_replaying_first(self):
        questions=[(A,"20+3 等于几？"),(B,"/核验"),(A,"30+4 等于几？")]
        primary,backup,key,sent,identities,logs,error=self.run_case(
            questions,[stream(lifecycle(),QUOTA)],initial_count=1,
            advance_on="备用服务暂未获本轮核验")
        self.assertIsNone(error)
        self.assertEqual(primary.call_count,1)
        backup.assert_called_once()
        self.assertEqual(backup.call_args.args[1],questions[2][1])
        self.assertEqual(sent,[("备用答","3")])
        self.assertEqual(identities,["1","2","3"])
        self.assertTrue(any("本机成员核验完成：2/2" in x for x in logs))

    def test_actual_partial_quota_skips_original_but_enables_later_authenticated_new_text(self):
        questions=[(A,"/核验"),(B,"/核验"),(A,"20+3 等于几？"),(A,"30+4 等于几？")]
        delta={"type":"response.output_text.delta","delta":"未完整合成内容"}
        primary,backup,key,sent,identities,logs,error=self.run_case(
            questions,[stream(lifecycle(),delta,QUOTA)])
        self.assertIsNone(error)
        self.assertEqual(primary.call_count,1)
        backup.assert_called_once()
        self.assertEqual(backup.call_args.args[1],questions[3][1])
        self.assertEqual(sent,[("备用答","4")])
        self.assertFalse(any(anchor=="3" for _,anchor in sent))
        self.assertTrue(any("已跳过" in x for x in logs))

    def test_preverification_queued_questions_never_become_fallback_after_later_verification(self):
        questions=[(A,"20+3 等于几？"),(A,"25+4 等于几？"),(B,"/核验"),
                   (A,"30+4 等于几？")]
        pair_ready=threading.Event()
        def request(*args,**kwargs):
            self.assertTrue(pair_ready.wait(1.5))
            return stream(lifecycle(),QUOTA)
        def notify(msg):
            if "本机成员核验完成：2/2" in msg:pair_ready.set()
        primary,backup,key,sent,identities,logs,error=self.run_case(
            questions,request,notify=notify)
        self.assertIsNone(error)
        self.assertEqual(primary.call_count,1)
        backup.assert_called_once()
        self.assertEqual(backup.call_args.args[1],questions[3][1])
        self.assertEqual(sent,[("备用答","4")])
        self.assertGreaterEqual(sum("接收时尚未完成" in x for x in logs),1)

    def test_valid_already_admitted_primary_answer_survives_other_partials_without_retry(self):
        a="20+3 等于几？"; b="40+5 等于几？"; later="30+4 等于几？"
        questions=[(A,"/核验"),(B,"/核验"),(A,a),(B,b),(A,later)]
        b_started=threading.Event()
        def request(*args,**kwargs):
            text=json.loads(kwargs["payload"]["input"][-1]["content"])["提问"]
            if text==a:
                self.assertTrue(b_started.wait(1.5))
                return stream(lifecycle(),{"type":"response.output_text.delta","delta":"fixture"},QUOTA)
            self.assertEqual(text,b)
            b_started.set()
            return stream({"type":"response.output_text.delta","delta":"正常主答"},
                          {"type":"response.completed"})
        primary,backup,key,sent,_,logs,error=self.run_case(questions,request,expected_sends=2)
        self.assertIsNone(error)
        self.assertEqual(primary.call_count,2)
        backup.assert_called_once()
        self.assertEqual(backup.call_args.args[1],later)
        self.assertEqual(sent,[("正常主答","4"),("备用答","5")])

    def test_conflicting_partial_error_never_latches_or_sends_that_question(self):
        questions=[(A,"/核验"),(B,"/核验"),(A,"20+3 等于几？"),(A,"30+4 等于几？")]
        delta={"type":"response.output_text.delta","delta":"fixture"}
        conflicting=failed(CONFIG,status="completed")
        good=stream({"type":"response.output_text.delta","delta":"正常主答"},
                    {"type":"response.completed"})
        primary,backup,key,sent,_,logs,error=self.run_case(
            questions,[stream(delta,conflicting),good],expected_sends=1)
        backup.assert_not_called()
        key.assert_not_called()
        self.assertFalse(any(anchor=="3" for _,anchor in sent))
        self.assertFalse(any("暂停新的 ChatGPT" in x for x in logs))
        if error is None:
            self.assertEqual(primary.call_count,2)
            self.assertEqual(sent,[("正常主答","4")])
        else:
            self.assertEqual(primary.call_count,1)
            self.assertEqual(sent,[])


if __name__=="__main__":
    unittest.main()

