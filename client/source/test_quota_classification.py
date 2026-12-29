"""Offline admission/quota classification fixtures. No actual credentials or API."""
import io
import json
import threading
import unittest
from unittest.mock import Mock, patch

import plan
from bridge import Blocked, NetworkIssue, SkipQuestion
from fallback_provider import ConfirmedQuotaExhausted
from plan import ConfirmedQuotaAfterOutput

QUOTA = "subscription_sharing_usage_limit_exceeded"
GENERIC_QUOTA = "insufficient_quota"
UNAVAILABLE = "subscription_sharing_usage_unavailable"
OTHER = "subscription_sharing_usage_exhausted"  # intentionally undocumented
RESPONSES = plan.API + "/responses"


def fault(code, **props):
    return {"error": {"code": code, **props}}


def ev(*rows):
    return io.BytesIO(b"".join(b"data: " + json.dumps(row).encode() + b"\n" for row in rows))


def terminal(code):
    return {"type": "response.failed", "response": {"error": {"code": code}, "output": []}}


class QuotaClassification(unittest.TestCase):
    def http_error(self, status, payload, expected, message=None,
                   *, endpoint=RESPONSES, inference=True, form=None):
        raw = payload if isinstance(payload,bytes) else json.dumps(payload).encode()
        response = Mock(status_code=status, content=raw)
        response.__enter__ = Mock(return_value=response)
        response.__exit__ = Mock(return_value=False)
        with patch.object(plan.requests,"request",return_value=response) as request:
            with self.assertRaises(Blocked) as caught:
                plan.request(endpoint, token="SYNTHETIC-TEST-TOKEN", stream=True,
                             payload={"model":"fixture"} if inference else None, form=form)
            self.assertIs(type(caught.exception),expected)
            request.assert_called_once()
            self.assertFalse(request.call_args.kwargs["allow_redirects"])
        if message:
            self.assertEqual(str(caught.exception),message)
        self.assertNotIn("PRIVATE-FIXTURE",str(caught.exception))
        if expected is ConfirmedQuotaAfterOutput:
            self.assertIn(caught.exception.quota_message,[
                plan.LIMIT+f"（错误码：{c}）" for c in (QUOTA,GENERIC_QUOTA)])
            self.assertEqual(caught.exception.visible,str(caught.exception)==plan.VISIBLE_PARTIAL_LIMIT)
        return str(caught.exception)

    def stream_error(self, rows, expected, message=None, *, has_picture=False):
        with self.assertRaises(Blocked) as caught:
            plan.consume(ev(*rows),threading.Event(),has_picture=has_picture)
        self.assertIs(type(caught.exception),expected)
        if message:
            self.assertEqual(str(caught.exception),message)
        self.assertNotIn("PRIVATE-FIXTURE",str(caught.exception))
        if expected is ConfirmedQuotaAfterOutput:
            self.assertIn(caught.exception.quota_message,[
                plan.LIMIT+f"（错误码：{c}）" for c in (QUOTA,GENERIC_QUOTA)])
            self.assertEqual(caught.exception.visible,str(caught.exception)==plan.VISIBLE_PARTIAL_LIMIT)
        return str(caught.exception)

    def test_exact_official_429_or_generic_quota_only_on_responses_post(self):
        for code in (QUOTA,GENERIC_QUOTA):
            with self.subTest(code=code):
                self.http_error(429,fault(code,message="PRIVATE-FIXTURE"),
                                ConfirmedQuotaExhausted,
                                plan.LIMIT + f"（错误码：{code}）")
                self.http_error(429,fault(code),Blocked,plan.RATE_LIMIT,
                                endpoint=plan.API+"/models")
                self.http_error(429,fault(code),Blocked,plan.RATE_LIMIT,inference=False)
                self.http_error(429,fault(code),Blocked,plan.RATE_LIMIT,
                                endpoint=plan.TOKEN,inference=False,form={"grant_type":"fixture"})

    def test_admission_detail_message_and_unknown_or_rate_codes_not_quota(self):
        for data in (fault(OTHER),fault("rate_limit_exceeded"),fault("slow_down"),
                     fault(QUOTA+"x"),fault(QUOTA.upper()),fault([QUOTA]),
                     {"detail":QUOTA+" PRIVATE-FIXTURE"}, {"error":{"message":QUOTA}},
                     {"error":QUOTA}, {"code":QUOTA}, b"PRIVATE-FIXTURE "+QUOTA.encode()):
            with self.subTest(data=data):
                self.http_error(429,data,Blocked,plan.RATE_LIMIT)
        self.http_error(401,{"detail":QUOTA},Blocked,plan.AUTH_REQUIRED)
        self.http_error(403,{"detail":QUOTA},Blocked,plan.PERMISSION_DENIED)
        self.http_error(503,{"detail":QUOTA},NetworkIssue)

    def test_known_nonquota_status_and_fixed_diagnostic(self):
        for status,code,expected,message in (
            (503,UNAVAILABLE,NetworkIssue,plan.USAGE_UNAVAILABLE),
            (503,"subscription_sharing_user_unavailable",NetworkIssue,plan.USER_UNAVAILABLE),
            (403,"subscription_sharing_user_not_eligible",Blocked,plan.SUBSCRIPTION_INELIGIBLE),
            (403,"subscription_sharing_route_not_supported",Blocked,plan.ROUTE_DENIED),
            (403,"chatpass_v2_scope_not_authorized",Blocked,plan.ROUTE_DENIED),
            (403,"chatpass_v2_invalid_authorization_context",Blocked,plan.ROUTE_DENIED),
            (401,"subscription_sharing_invalid_user",Blocked,plan.AUTH_REQUIRED),
            (400,"subscription_sharing_unsupported_capability",Blocked,plan.CAPABILITY_UNSUPPORTED),
            (400,OTHER,Blocked,plan.UNKNOWN_PLAN_ERROR),
            (429,UNAVAILABLE,Blocked,plan.RATE_LIMIT),
            (401,QUOTA,Blocked,plan.AUTH_REQUIRED), (403,QUOTA,Blocked,plan.PERMISSION_DENIED),
            (503,QUOTA,NetworkIssue,None), (500,GENERIC_QUOTA,NetworkIssue,None),
        ):
            with self.subTest(status=status,code=code):
                self.http_error(status,fault(code,message="PRIVATE-FIXTURE",param="PRIVATE-FIXTURE"),
                                expected,message)
        self.http_error(400,{"error":"invalid_grant","error_description":"PRIVATE-FIXTURE"},
                        Blocked,plan.AUTH_REQUIRED,endpoint=plan.TOKEN,inference=False,
                        form={"grant_type":"fixture"})

    def test_http_output_evidence_or_conflicting_envelope_prevents_switch(self):
        for body,message in (
            ({"error":{"code":QUOTA},"output_text":"partial"},plan.VISIBLE_PARTIAL_LIMIT),
            ({"error":{"code":QUOTA},"response":{"output":[{"content":"partial"}]}},plan.PARTIAL_LIMIT),
            ({"error":{"code":QUOTA,"reasoning_content":"partial"}},plan.PARTIAL_LIMIT),
            ({"error":{"code":QUOTA},"refusal":"PRIVATE-FIXTURE"},plan.PARTIAL_LIMIT),
            ({"error":{"code":QUOTA},"tool_calls":[{"id":"fixture"}]},plan.PARTIAL_LIMIT),
        ):
            self.http_error(429,body,ConfirmedQuotaAfterOutput,message)
        self.http_error(429,{"error":{"code":QUOTA},"code":"rate_limit_exceeded"},Blocked,plan.RATE_LIMIT)

    def test_sse_exact_quota_only_before_any_generation(self):
        for code in (QUOTA,GENERIC_QUOTA):
            for error in (terminal(code),{"type":"error","code":code},
                          {"type":"error","error":{"code":code}}):
                msg=plan.LIMIT + f"（错误码：{code}）"
                self.stream_error([error],ConfirmedQuotaExhausted,msg)
                self.stream_error([{"type":"response.created"},
                                   {"type":"response.queued"},
                                   {"type":"response.in_progress","response":{"output":[]}},
                                   error],ConfirmedQuotaExhausted,msg)
                for lead,message in (
                    ({"type":"response.output_text.delta","delta":"partial"},plan.VISIBLE_PARTIAL_LIMIT),
                    ({"type":"response.reasoning_summary_text.delta","delta":""},plan.PARTIAL_LIMIT),
                    ({"type":"response.refusal.delta","delta":"refused"},plan.PARTIAL_LIMIT),
                    ({"type":"response.output_item.added","item":{}},plan.PARTIAL_LIMIT),
                    ({"type":"unrecognized.event"},plan.PARTIAL_LIMIT),
                    ({"type":"response.created","response":{"output":[{}]}},plan.PARTIAL_LIMIT),
                    ({"type":"response.in_progress","response":{"reasoning_content":"partial"}},plan.PARTIAL_LIMIT),
                ):
                    self.stream_error([lead,error],ConfirmedQuotaAfterOutput,message)
        self.stream_error([{"type":"error","error":{"code":QUOTA,"content":"partial"}}],
                          ConfirmedQuotaAfterOutput,plan.PARTIAL_LIMIT)
        self.stream_error([{"type":"response.failed","response":{"error":{"code":QUOTA},
                                                               "refusal":"PRIVATE-FIXTURE"}}],
                          ConfirmedQuotaAfterOutput,plan.PARTIAL_LIMIT)

    def test_sse_lookalike_and_nonquota_codes_never_confirm(self):
        for rows,expected,message in (
            ([{"type":"error","message":QUOTA}],SkipQuestion,None),
            ([{"type":"error","error":{"message":QUOTA}}],SkipQuestion,None),
            ([{"type":"error","code":"rate_limit_exceeded"}],Blocked,plan.RATE_LIMIT),
            ([terminal(OTHER)],Blocked,plan.UNKNOWN_PLAN_ERROR),
            ([terminal(UNAVAILABLE)],NetworkIssue,plan.USAGE_UNAVAILABLE),
            ([terminal("subscription_sharing_user_unavailable")],NetworkIssue,plan.USER_UNAVAILABLE),
            ([terminal("subscription_sharing_user_not_eligible")],Blocked,plan.SUBSCRIPTION_INELIGIBLE),
            ([terminal("subscription_sharing_invalid_user")],Blocked,plan.AUTH_REQUIRED),
            ([terminal("chatpass_v2_scope_not_authorized")],Blocked,plan.ROUTE_DENIED),
            ([terminal("chatpass_v2_invalid_authorization_context")],Blocked,plan.ROUTE_DENIED),
            ([terminal("subscription_sharing_unsupported_capability")],Blocked,plan.CAPABILITY_UNSUPPORTED),
            ([{"type":"response.incomplete","response":{"error":{"code":QUOTA}}}],SkipQuestion,None),
            ([{"type":"error","code":"rate_limit_exceeded","error":{"code":QUOTA}}],SkipQuestion,None),
            ([{"type":"error","error":{"code":[QUOTA]}}],SkipQuestion,None),
        ):
            with self.subTest(rows=rows):
                self.stream_error(rows,expected,message,has_picture=True)
        self.stream_error([terminal("invalid_image")],plan.PictureRejected,None,has_picture=True)

    def test_conflicting_nested_code_or_nonfailed_status_cannot_confirm_quota(self):
        for data in ({"error":{"code":QUOTA},"response":{"error":{"code":"rate_limit_exceeded"}}},
                     {"error":{"code":QUOTA},"response":{"status":"completed"}},
                     {"error":{"code":QUOTA},"status":"incomplete"},
                     {"error":{"code":QUOTA},"response":{"status":"in_progress"}}):
            self.http_error(429,data,Blocked,plan.RATE_LIMIT)
        for event in ({"type":"error","error":{"code":QUOTA},
                       "response":{"error":{"code":"permission_denied"}}},
                      {"type":"response.failed","error":{"code":"rate_limit_exceeded"},
                       "response":{"error":{"code":QUOTA}}},
                      {"type":"response.failed","response":{"error":{"code":QUOTA},"status":"completed"}},
                      {"type":"error","code":QUOTA,"status":"in_progress"}):
            self.stream_error([event],Blocked,plan.UNKNOWN_PLAN_ERROR)
        self.stream_error([{"type":"response.failed","response":{"error":{"code":QUOTA},"status":"failed"}}],
                          ConfirmedQuotaExhausted,plan.LIMIT + f"（错误码：{QUOTA}）")
        self.assertNotIn("PRIVATE-FIXTURE",plan._confirmed_quota_message("PRIVATE-FIXTURE"))

    def test_realistic_response_lifecycle_config_does_not_mean_generated_output(self):
        # Documented Response metadata copied structurally, with synthetic ids.
        def response(status, config, **extra):
            return {"object":"response","id":"resp_fixture","status":status,
                    "output":[],"error":None,"usage":None,
                    "reasoning":config,**extra}
        for config in ({"effort":None,"summary":None},
                       {"effort":"medium","summary":"auto"},
                       {"effort":"high","summary":"detailed","context":"auto","mode":"standard"},
                       {"effort":"none","generate_summary":None}):
            for code in (QUOTA,GENERIC_QUOTA):
                created = response("in_progress",config)
                active = response("in_progress",config)
                failed = response("failed",config)
                failed["error"] = {"code":code}
                with self.subTest(config=config,code=code):
                    self.stream_error([{"type":"response.created","response":created},
                                       {"type":"response.in_progress","response":active},
                                       {"type":"response.failed","response":failed}],
                                      ConfirmedQuotaExhausted,plan.LIMIT+f"（错误码：{code}）")
                    self.http_error(429,failed,ConfirmedQuotaExhausted,
                                    plan.LIMIT+f"（错误码：{code}）")
        self.stream_error([{"type":"response.created","response":{"output":[],"usage":None,
                                  "reasoning":{"effort":"medium","summary":None}}},terminal(QUOTA)],
                          ConfirmedQuotaExhausted)
        # Explicit zero final usage is still no generation.
        zero={"output_tokens":0,"output_tokens_details":{"reasoning_tokens":0}}
        self.stream_error([{"type":"response.in_progress","response":{"output":[],"usage":zero,
                              "reasoning":{"effort":"low","summary":None}}},terminal(QUOTA)],
                          ConfirmedQuotaExhausted)

    def test_unknown_config_real_internal_progress_usage_and_empty_generation_skip_only_current(self):
        for response in (
            {"reasoning":{"effort":"imaginary","summary":None}},
            {"reasoning":{"effort":"low","summary":"generated summary"}},
            {"reasoning":{"effort":"low","text":"PRIVATE-FIXTURE"}},
            {"reasoning":[{"type":"reasoning","summary":[]}]},
            {"reasoning":"PRIVATE-FIXTURE"},
            {"output":[{"type":"reasoning","summary":[{"type":"summary_text","text":"PRIVATE-FIXTURE"}]}]},
            {"usage":{"output_tokens":1,"output_tokens_details":{"reasoning_tokens":1}}},
            {"usage":{"output_tokens":0,"output_tokens_details":{"reasoning_tokens":1}}},
            {"usage":{"output_tokens":True}},
            {"usage":{}},
        ):
            with self.subTest(response=response):
                self.stream_error([{"type":"response.created","response":response},terminal(QUOTA)],
                                  ConfirmedQuotaAfterOutput,plan.PARTIAL_LIMIT)
        for lead in ({"type":"response.created","reasoning":{"effort":"low","summary":None}},
                     {"type":"response.output_text.delta","delta":""},
                     {"type":"response.output_text.delta","delta":"  "},
                     {"type":"response.content_part.added","part":{"type":"output_text","text":""}},
                     {"type":"response.function_call_arguments.delta","delta":""},
                     {"type":"response.reasoning_text.delta","delta":"PRIVATE-FIXTURE"},
                     {"type":"future.event"}):
            self.stream_error([lead,terminal(QUOTA)],ConfirmedQuotaAfterOutput,plan.PARTIAL_LIMIT)
        for usage in ({"output_tokens":7},{"output_tokens":0,"output_tokens_details":{"reasoning_tokens":2}},
                      {"output_tokens":"0"}):
            self.http_error(429,{"object":"response","error":{"code":QUOTA},"status":"failed",
                                  "output":[],"reasoning":{"effort":"high","summary":None},"usage":usage},
                            ConfirmedQuotaAfterOutput,plan.PARTIAL_LIMIT)

    def test_visible_text_classification_only_when_nonempty_actual_answer(self):
        for lead in ({"type":"response.output_text.done","text":"PRIVATE-FIXTURE"},
                     {"type":"response.content_part.added","part":{"type":"output_text","text":"PRIVATE-FIXTURE"}},
                     {"type":"response.output_item.done","item":{"type":"message","role":"assistant",
                                    "content":[{"type":"output_text","text":"PRIVATE-FIXTURE"}]}},
                     {"type":"response.in_progress","response":{"output":[{"type":"message",
                       "role":"assistant","content":[{"type":"output_text","text":"PRIVATE-FIXTURE"}]}]}}):
            self.stream_error([lead,terminal(QUOTA)],ConfirmedQuotaAfterOutput,plan.VISIBLE_PARTIAL_LIMIT)
        self.stream_error([{"type":"response.output_item.done","item":{"type":"message","role":"assistant",
                             "content":[{"type":"refusal","refusal":"PRIVATE-FIXTURE"}]}},terminal(QUOTA)],
                          ConfirmedQuotaAfterOutput,plan.PARTIAL_LIMIT)

    def test_contradictions_after_progress_never_latch(self):
        progress={"type":"response.output_text.delta","delta":"PRIVATE-FIXTURE"}
        for data in (
            {"error":{"code":QUOTA},"output_text":"PRIVATE-FIXTURE","response":{"status":"completed"}},
            {"error":{"code":QUOTA},"output_text":"PRIVATE-FIXTURE","response":{"error":{"code":"rate_limit_exceeded"}}},
            {"error":{"code":QUOTA},"output_text":"PRIVATE-FIXTURE","type":"response.completed"},
        ):
            self.http_error(429,data,Blocked,plan.RATE_LIMIT)
        for end in (
            {"type":"response.failed","response":{"error":{"code":QUOTA},"status":"completed"}},
            {"type":"response.failed","error":{"code":"rate_limit_exceeded"},
             "response":{"error":{"code":QUOTA}}},
        ):
            self.stream_error([progress,end],Blocked,plan.UNKNOWN_PLAN_ERROR)
        self.stream_error([{"type":"response.created","response":{"object":"wrong","output":[]}},terminal(QUOTA)],
                          Blocked,plan.UNKNOWN_PLAN_ERROR)
        self.stream_error([{"type":"response.created","response":{"id":"resp_one","status":"in_progress"}},
                           {"type":"response.failed","response":{"id":"resp_two","error":{"code":QUOTA}}}],
                          Blocked,plan.UNKNOWN_PLAN_ERROR)
        self.stream_error([progress,terminal(OTHER)],Blocked,plan.UNKNOWN_PLAN_ERROR)

    def test_cancelled_request_stream_cannot_trigger_fallback(self):
        cancel=threading.Event()
        cancel.set()
        self.assertEqual(plan.consume(ev(terminal(QUOTA)),cancel),"")
