"""Independent quote-stage acceptance. Synthetic images, bridge and providers only."""
import base64
import io
import threading
import unittest
from unittest.mock import patch

from PIL import Image
import bridge
import plan
from fallback_provider import ConfirmedQuotaExhausted
import parallel_session
import test_parallel_review as fixtures
from test_feature_integration_review import A, B, PAIR, complete

FAILURES = ("reference_unavailable","existing_preview","existing_card",
            "row_geometry","render_unavailable","thumbnail_unverified",
            "thumbnail_outside","anchor_geometry_changed","preview_timeout",
            "preview_unavailable","visual_low_information","visual_mismatch",
            "encoding_rejected")
Q = "合成引用图测试"
NEXT = "关不了"
CANARY = "FIXTURE_PRIVATE_NATIVE_DETAIL_DO_NOT_LOG"

def jpeg():
    with Image.new("RGB",(144,144),"white") as im:
        for y in range(144):
            for x in range(144):
                if (x//24+y//24)%2:
                    im.putpixel((x,y),(38,94,151))
        f=io.BytesIO()
        im.save(f,"JPEG")
        return base64.b64encode(f.getvalue()).decode("ascii")

JPEG=jpeg()
FAKE_JPEG=base64.b64encode(b"\xff\xd8\xffsynthetic malformed fixture\xff\xd9").decode("ascii")

def envelope(status="ok",cleanup="message_delivered",image=JPEG):
    return {"status":status,"cleanup":cleanup,"jpeg":image}

class NativeBoundaryReview(unittest.TestCase):
    def take(self,reply,legacy=False):
        group=bridge.Group("synthetic_channel","synthetic_room",3)
        with patch.object(bridge.link,"call",return_value=reply) as call:
            result=group.picture("fixturebot","anchor_123") if legacy else group.picture_result("fixturebot","anchor_123")
        call.assert_called_once_with("picture",channel="synthetic_channel",nick="fixturebot",anchor="anchor_123")
        return result

    def assert_result(self,r,status,cleanup,can_notify=False,image=None):
        self.assertIsInstance(r,bridge.PictureResult)
        self.assertEqual((r.status,r.cleanup,r.can_notify,r.jpeg),(status,cleanup,can_notify,image))
        if image:
            self.assertNotIn(image,repr(r),"picture bytes must not be included in repr")

    def test_new_strict_native_success_exact_jpeg_safe_cleanup(self):
        for cleanup in ("message_delivered","not_needed"):
            with self.subTest(cleanup=cleanup):
                self.assert_result(self.take(envelope(cleanup=cleanup)),"ok",cleanup,True,JPEG)
        self.assertEqual(self.take(envelope(),legacy=True),JPEG)

    def test_every_native_failure_code_is_allowlisted_and_never_has_image(self):
        for status in FAILURES:
            for cleanup in ("not_needed","message_delivered"):
                with self.subTest(status=status,cleanup=cleanup):
                    self.assert_result(self.take(envelope(status,cleanup,"")),status,cleanup,True)
        self.assertEqual(set(FAILURES)|{"ok"},
                         set(bridge._NATIVE_PICTURE_STAGES))

    def test_unknown_partial_or_extra_native_payload_fail_closed(self):
        replies=[None,[],{},{"status":"ok","jpeg":JPEG}, {"cleanup":"not_needed","jpeg":JPEG},
                 envelope(CANARY,"not_needed",""),envelope("ok",CANARY,JPEG),
                 {"status":"ok","cleanup":"not_needed","jpeg":JPEG,"path":CANARY},
                 {"jpeg":JPEG,"path":CANARY},envelope("visual_mismatch","not_needed",JPEG)]
        for reply in replies:
            with self.subTest(sample=type(reply).__name__):
                r=self.take(reply)
                self.assert_result(r,"native_protocol_invalid","unclassified")
                self.assertNotIn(CANARY,repr(r))

    def test_explicit_empty_corrupt_too_large_and_missing_jpeg_fail_before_model(self):
        for value,expected in ((None,"jpeg_missing"),("","jpeg_missing"),
                               (42,"jpeg_invalid"),("not base64!","jpeg_invalid"),
                               (base64.b64encode(b"PNG fake").decode(),"jpeg_invalid"),
                               ("A"*1600001,"jpeg_size")):
            with self.subTest(expected=expected,value_type=type(value).__name__):
                self.assert_result(self.take(envelope("ok","not_needed",value)),expected,"not_needed",True)
        self.assert_result(self.take({"status":"ok","cleanup":"not_needed"}),
                           "jpeg_missing","unclassified")

    def test_legacy_adapter_only_explicit_not_production(self):
        old={"jpeg":JPEG}
        result=self.take(old)
        self.assert_result(result,"native_unclassified","unclassified")
        self.assertIsNone(self.take(old,legacy=True))
        self.assertIsNone(self.take({"jpeg":""},legacy=True))
        self.assertIsNone(self.take({"jpeg":JPEG,"extra":CANARY},legacy=True))
        self.assert_result(bridge.classify_picture_reply(old,allow_legacy=True),
                           "ok","legacy_unknown",True,JPEG)
        self.assert_result(bridge.classify_picture_reply({"jpeg":JPEG,"extra":CANARY},
                                                          allow_legacy=True),
                           "native_protocol_invalid","unclassified")

    def test_unsafe_cleanup_never_releases_image_or_allows_notification(self):
        for cleanup in ("message_unconfirmed","viewer_changed"):
            with self.subTest(cleanup=cleanup):
                self.assert_result(self.take(envelope("ok",cleanup,JPEG)),"cleanup_unconfirmed",cleanup)
                self.assert_result(self.take(envelope("visual_mismatch",cleanup,"")),"visual_mismatch",cleanup)

    def test_native_group_failure_not_masked_as_picture_notice(self):
        group=bridge.Group("fixture_channel","fixture_room",3)
        with patch.object(bridge.link,"call",side_effect=bridge.Blocked("synthetic wrong group")):
            with self.assertRaisesRegex(bridge.Blocked,"wrong group"):
                group.picture_result("fixture","anchor")

class ParallelQuoteStageReview(unittest.TestCase):
    def setup_case(self,questions,expected_sends,reply_by_anchor=None):
        self.f=fixtures.ParallelSessionReview()
        self.room=self.f.fixture(questions,expected_sends)
        self.calls=[]
        self.responses=reply_by_anchor if reply_by_anchor is not None else {}
        real=bridge.Group("synthetic_channel","synthetic_room",3)
        def picture_result(nick,anchor):
            self.room.touch()
            self.calls.append(anchor)
            response=self.responses[anchor]
            if isinstance(response,Exception):
                raise response
            with patch.object(bridge.link,"call",return_value=response) as mocked:
                result=real.picture_result(nick,anchor)
                mocked.assert_called_once_with("picture",channel="synthetic_channel",nick=nick,anchor=anchor)
                return result
        self.room.picture_result=picture_result
        return self.room

    def model(self,behavior=None,before_behavior=None):
        return self.f.provider(behavior or (lambda q,p:"合成新答"),before_behavior)

    def assert_never_logged(self):
        logs="\n".join(self.f.logs)
        self.assertNotIn(CANARY,logs)
        self.assertNotIn(JPEG,logs)
        self.assertNotIn(FAKE_JPEG,logs)
        return logs

    def test_normal_quote_stages_log_only_fixed_diagnostics_then_same_author_notice(self):
        for status in FAILURES:
            with self.subTest(status=status):
                self.setup_case([(A,Q,True),(A,NEXT)],2,
                                {"1":envelope(status,"not_needed","")})
                model=self.model()
                self.f.run_listener(model)
                self.assertEqual(self.calls,["1"])
                self.assertEqual(model.started,[NEXT])
                self.assertEqual([anchor for _,anchor in self.room.sent],["1","2"])
                notice=self.room.sent[0][0]
                self.assertIn("未传给模型",notice)
                self.assertNotRegex(notice,r"手动|选图|另行上传")
                self.assertIn(notice,str(model.contexts[NEXT][1]))
                self.assertNotIn(Q,str(model.contexts[NEXT][1]))
                logs=self.assert_never_logged()
                self.assertIn("("+status+")",logs.replace("（","(").replace("）",")"))
                self.assertIn(bridge.PICTURE_STAGE_TEXT[status],logs)

    def test_strict_legacy_protocol_unknown_extra_and_cleanup_skip_no_reply(self):
        for response in ({"jpeg":JPEG},
                         {"status":"ok","cleanup":"not_needed","jpeg":JPEG,"path":CANARY},
                         envelope(CANARY,"not_needed",""),envelope("ok",CANARY,JPEG),
                         envelope("ok","message_unconfirmed",JPEG),
                         envelope("visual_mismatch","viewer_changed","")):
            with self.subTest(status=response.get("status","legacy"),cleanup=response.get("cleanup","legacy")):
                self.setup_case([(A,Q,True),(A,NEXT)],1,{"1":response})
                model=self.model()
                self.f.run_listener(model)
                self.assertEqual(self.calls,["1"])
                self.assertEqual(model.started,[NEXT])
                self.assertEqual([anchor for _,anchor in self.room.sent],["2"])
                self.assertEqual(model.contexts[NEXT][1],())
                logs=self.assert_never_logged()
                self.assertIn("未提交模型" if response.get("cleanup") not in ("message_unconfirmed","viewer_changed")
                              else "未上传模型",logs)

    def test_only_quoted_anchor_can_release_valid_native_image_to_primary(self):
        self.setup_case([(A,"合成纯文字题"),(A,Q,True),(A,NEXT)],3,
                        {"2":envelope()})
        model=self.model()
        self.f.run_listener(model)
        self.assertEqual(self.calls,["2"])
        self.assertIsNone(model.pictures["合成纯文字题"])
        self.assertEqual(model.pictures[Q],JPEG)
        self.assertIsNone(model.pictures[NEXT])
        self.assertEqual([anchor for _,anchor in self.room.sent],["1","2","3"])
        self.assert_never_logged()

    def test_real_plan_strict_decode_before_request_gate_only_next_text_reaches_mock_api(self):
        self.setup_case([(A,Q,True),(A,NEXT)],2,{"1":envelope(image=FAKE_JPEG)})
        requests=[]
        def fake_request(endpoint,**kw):
            requests.append((endpoint,kw.get("payload")))
            return complete("合成纯文字答")
        # These two functions are all real-model boundaries used by Plan.
        with patch.object(plan,"credential",return_value="fixture-access"),\
             patch.object(plan,"request",side_effect=fake_request):
            self.f.run_listener(plan.Plan("synthetic-model"))
        self.assertEqual(self.calls,["1"])
        self.assertEqual(len(requests),1)
        self.assertNotIn("input_image",str(requests[0][1]))
        self.assertNotIn(FAKE_JPEG,str(requests[0][1]))
        self.assertIn(NEXT,str(requests[0][1]))
        self.assertEqual([anchor for _,anchor in self.room.sent],["1","2"])
        self.assertIn("未传给模型",self.room.sent[0][0])
        logs=self.assert_never_logged()
        self.assertIn("local_decode_rejected",logs)

    def test_real_plan_valid_synthetic_quote_only_one_verified_image_mock_api(self):
        self.setup_case([(A,Q,True)],1,{"1":envelope()})
        requests=[]
        def fake_request(endpoint,**kw):
            requests.append(kw.get("payload"))
            return complete("合成图片答")
        with patch.object(plan,"credential",return_value="fixture-access"),\
             patch.object(plan,"request",side_effect=fake_request):
            self.f.run_listener(plan.Plan("synthetic-model"))
        self.assertEqual(self.calls,["1"])
        self.assertEqual(len(requests),1)
        parts=[p for message in requests[0]["input"] if isinstance(message.get("content"),list)
               for p in message["content"] if isinstance(p,dict) and p.get("type")=="input_image"]
        self.assertEqual(len(parts),1)
        encoded=parts[0]["image_url"]
        self.assertTrue(encoded.startswith("data:image/jpeg;base64,"))
        self.assertTrue(base64.b64decode(encoded.split(",",1)[1]).startswith(b"\xff\xd8\xff"))
        self.assert_never_logged()

    def test_after_admission_local_image_error_does_not_claim_unsubmitted_or_notify(self):
        self.setup_case([(A,Q,True),(A,NEXT)],1,{"1":envelope()})
        def behave(q,p):
            if q==Q:raise __import__("image_input").LocalImageError(CANARY)
            return "合成新答"
        model=self.model(behave)
        self.f.run_listener(model)
        self.assertEqual(model.started,[Q,NEXT])
        self.assertEqual([anchor for _,anchor in self.room.sent],["2"])
        self.assertEqual(model.contexts[NEXT][1],())
        self.assertNotIn("local_decode_rejected",self.assert_never_logged())

    def test_provider_explicit_rejection_only_fixed_notice_and_no_retry(self):
        self.setup_case([(A,Q,True),(A,NEXT)],2,{"1":envelope()})
        def behave(q,p):
            if q==Q:raise plan.PictureRejected(CANARY)
            return "合成新答"
        model=self.model(behave)
        self.f.run_listener(model)
        notice=self.room.sent[0][0]
        self.assertIn("主模型服务未接受本次图片请求",notice)
        self.assertIn("未自动重试",notice)
        self.assertNotIn("未传给模型",notice)
        self.assertEqual(model.started,[Q,NEXT])
        self.assertIn(notice,str(model.contexts[NEXT][1]))
        self.assert_never_logged()

    def test_fallback_cannot_read_quoted_picture_or_receive_it(self):
        first="计算10+3等于几？"; after="计算6+7等于几？"
        self.setup_case([(A,"/核验"),(B,"/核验"),(A,first),(A,Q,True),(A,after)],2,{})
        def behavior(q,p):raise ConfirmedQuotaExhausted("synthetic exact quota")
        class Backup:
            enabled=True
            consent=True
            pair_scope=PAIR
            def __init__(self):self.calls=[]
            def answer_after_quota(self,error,text,cancel,before,log,*,picture=None,pair_scope=None):
                before()
                self.calls.append((text,picture,pair_scope))
                return "合成备用答"
        backup=Backup()
        model=self.model(behavior)
        self.f.run_listener(model,fallback=backup)
        self.assertEqual(self.calls,[])
        self.assertEqual(model.started,[first])
        self.assertEqual(backup.calls,[(first,None,PAIR),(after,None,PAIR)])
        self.assertEqual([anchor for _,anchor in self.room.sent],["3","5"])

    def test_old_synthetic_group_without_status_api_still_compatible(self):
        f=fixtures.ParallelSessionReview()
        room=f.fixture([(A,Q,True),(A,NEXT)],2)
        room.picture=lambda nick,anchor:None
        model=f.provider()
        f.run_listener(model)
        self.assertEqual(model.started,[NEXT])
        self.assertEqual([anchor for _,anchor in room.sent],["1","2"])
        self.assertIn(room.sent[0][0],str(model.contexts[NEXT][1]))

if __name__=="__main__":
    unittest.main()
