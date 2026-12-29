"""Independent cross-module regression; no real WeChat, files, credentials or endpoints."""
import base64
import hashlib
import io
import json
import threading
import unittest
from unittest.mock import Mock, patch

import bridge
import fallback_provider as fb
import plan
import profile_memory as pm
import session
from preferences import Style


QUOTA = {"type": "error", "error": {"code": "insufficient_quota"}}
SHARING_CODE = "subscription_sharing_usage_limit_exceeded"
SHARING_QUOTA = {"type": "error", "error": {"code": SHARING_CODE}}


def key(label):
    return base64.b64encode(hashlib.sha256(label.encode()).digest()).decode()


A, B, C = map(key, ("fixture-a", "fixture-b", "fixture-c"))
SCOPE_A, SCOPE_B = pm.member_scope(A), pm.member_scope(B)
PAIR = pm.group_scope((A, B))


def ev(*events):
    return [("data: " + json.dumps(event)).encode() for event in events]


def stream(*events):
    return io.BytesIO(b"\n".join(ev(*events)) + b"\n")


def complete(answer):
    return stream({"type": "response.output_text.delta", "delta": answer},
                  {"type": "response.completed"})


class SyntheticRoom:
    def __init__(self, questions):
        # (sender fingerprint, text, optional quoted-picture flag)
        self.questions = questions
        self.i = 0
        self.sent = []
        self.send_calls = []
        self.rows_now = [{"key": "old", "question": "@豆灵 旧题"}]
        self.send_effects = {}
        self.picture_calls = []

    def check(self):
        pass

    def rows(self, nick):
        if self.i < len(self.questions) and self.rows_now[-1]["key"] == str(self.i):
            self.i += 1
            item = self.questions[self.i-1]
            self.rows_now.append({"key": str(self.i), "question": "@豆灵 " + item[1],
                                  "picture": len(item) > 2 and item[2]})
        elif self.i == 0 and self.rows_now[0]["key"] == "old":
            # Initial baseline; make the next poll append.
            self.rows_now[0]["key"] = "0"
        return list(self.rows_now)

    def speaker(self, nick, anchor):
        return {"speaker": self.questions[int(anchor)-1][0]}

    def picture(self, nick, anchor):
        self.picture_calls.append(anchor)
        return "ZmFrZS1maXh0dXJl"

    def send(self, answer, cancel, anchor):
        self.send_calls.append((answer, anchor))
        effect = self.send_effects.get(anchor)
        if effect:
            raise effect.pop(0)
        self.sent.append((answer, anchor))
        return True


class MembersFixture:
    def snapshot(self):
        return [{"key": A}, {"key": B}]

    def resolve(self, identity):
        return {A: "测试甲", B: "测试乙"}.get(identity.get("speaker"), "身份未知")


class PreferencesFixture:
    def snapshot(self):
        return Style(), 0


class ProfileFixture:
    def __init__(self):
        self.personal = {SCOPE_A: "合成甲偏好", SCOPE_B: "合成乙偏好"}
        self.common = "合成共同约定"
        self.candidates = []

    def context(self, own, shared):
        p = self.personal.get(own)
        g = self.common if shared == PAIR else None
        return {"个人档案": [{"category": "偏好", "text": p}] if p else [],
                "群档案": [{"category": "共同约定", "text": g}] if g else []}

    def suggest(self, *args, **kwargs):
        return None

    def candidate(self, *args, **kwargs):
        self.candidates.append((args, kwargs))
        return None


class IntegrationReview(unittest.TestCase):
    @unittest.skipUnless(__import__("os").name == "nt", "DPAPI requires Windows")
    def test_same_process_dpapi_fallback_and_plan_never_poison_signatures(self):
        # Pure synthetic bytes, no files or real provider credentials.
        primary = b"primary-profile-fixture"
        backup = b"independent-backup-fixture"
        encrypted_backup = fb._dpapi(backup)
        encrypted_primary = plan.protect(primary)
        self.assertNotIn(backup, encrypted_backup)
        self.assertNotIn(primary, encrypted_primary)
        self.assertEqual(fb._dpapi(encrypted_backup, True), backup)
        self.assertEqual(plan.protect(encrypted_primary, True), primary)
        self.assertEqual(plan.protect(plan.protect(primary), True), primary)
        self.assertEqual(fb._dpapi(fb._dpapi(backup), True), backup)

    def test_http_quota_is_specific_endpoint_and_structured_code(self):
        cases = (
            (429, plan.API + "/responses", {"error": {"code": "insufficient_quota"}},
             fb.ConfirmedQuotaExhausted),
            (429, plan.API + "/responses", {"error": {"code": SHARING_CODE}}, fb.ConfirmedQuotaExhausted),
            (429, plan.API + "/responses", {"error": {"code": "subscription_sharing_usage_exhausted"}}, bridge.Blocked),
            (429, plan.API + "/responses", {"error": {"message": SHARING_CODE}}, bridge.Blocked),
            (429, plan.API + "/responses", {"error": {"code": SHARING_CODE}, "output_text":"partial"}, plan.ConfirmedQuotaAfterOutput),
            (429, plan.API + "/models", {"error": {"code": SHARING_CODE}}, bridge.Blocked),
            (429, plan.TOKEN, {"error": {"code": SHARING_CODE}}, bridge.Blocked),
            (401, plan.API + "/responses", {"error": {"code": SHARING_CODE}}, bridge.Blocked),
            (403, plan.API + "/responses", {"error": {"code": SHARING_CODE}}, bridge.Blocked),
            (429, plan.API + "/responses", {"error": {"code": "rate_limit_exceeded"}}, bridge.Blocked),
            (429, plan.API + "/responses", {"error": {"message": "insufficient_quota"}}, bridge.Blocked),
            (429, plan.API + "/responses",
             {"error": {"code": "insufficient_quota"}, "output_text": "partial"}, plan.ConfirmedQuotaAfterOutput),
            (429, plan.API + "/responses",
             {"error": {"code": "insufficient_quota"}, "response": {"output": [{"content": "partial"}]}},
             plan.ConfirmedQuotaAfterOutput),
            (429, plan.API + "/models", {"error": {"code": "insufficient_quota"}}, bridge.Blocked),
            (401, plan.API + "/responses", {"error": {"code": "insufficient_quota"}}, bridge.Blocked),
            (403, plan.API + "/responses", {"error": {"code": "insufficient_quota"}}, bridge.Blocked),
            (500, plan.API + "/responses", {"error": {"code": "insufficient_quota"}}, bridge.NetworkIssue),
        )
        for status, endpoint, detail, expected in cases:
            with self.subTest(status=status, endpoint=endpoint, detail=detail):
                response = Mock(status_code=status, content=json.dumps(detail).encode())
                response.__enter__ = Mock(return_value=response)
                response.__exit__ = Mock(return_value=False)
                with patch.object(plan.requests, "request", return_value=response) as call:
                    with self.assertRaises(bridge.Blocked) as caught:
                        plan.request(endpoint, stream=True, token="synthetic", payload={"model": "test"})
                    self.assertIs(type(caught.exception), expected)
                    self.assertFalse(call.call_args.kwargs["allow_redirects"])

    def test_sse_quota_only_before_any_output_or_unknown_events(self):
        cancel = threading.Event()
        for leading, expected in (
            ([], fb.ConfirmedQuotaExhausted),
            ([{"type": "response.created"}, {"type": "response.in_progress"}], fb.ConfirmedQuotaExhausted),
            ([{"type": "response.output_text.delta", "delta": "partial"}], plan.ConfirmedQuotaAfterOutput),
            ([{"type": "response.output_item.added"}], plan.ConfirmedQuotaAfterOutput),
            ([{"type": "unrecognized.event"}], plan.ConfirmedQuotaAfterOutput),
            ([{"type": "response.created", "response": {"output": [{"content": "partial"}]}}],
             plan.ConfirmedQuotaAfterOutput),
        ):
            with self.subTest(leading=leading):
                with self.assertRaises(bridge.Blocked) as caught:
                    plan.consume(ev(*leading, QUOTA), cancel)
                self.assertIs(type(caught.exception), expected)
        with self.assertRaises(bridge.SkipQuestion):
            plan.consume(ev({"type": "error", "error": {"message": "insufficient_quota"}}), cancel)
        for partial in (
            {"type": "response.failed", "response": {
                "error": {"code": "insufficient_quota"},
                "output": [{"content": "partial"}]}},
            {"type": "error", "error": {"code": "insufficient_quota"},
             "output_text": "partial"},
        ):
            with self.assertRaises(bridge.Blocked) as caught:
                plan.consume(ev(partial), cancel)
            self.assertIs(type(caught.exception), plan.ConfirmedQuotaAfterOutput)
        with self.assertRaises(fb.ConfirmedQuotaExhausted):
            plan.consume(ev(SHARING_QUOTA),cancel)
        with self.assertRaises(plan.ConfirmedQuotaAfterOutput) as caught:
            plan.consume(ev({"type":"response.output_text.delta","delta":"partial"},SHARING_QUOTA),cancel)
        self.assertNotIsInstance(caught.exception,fb.ConfirmedQuotaExhausted)
        self.assertIn(SHARING_CODE,caught.exception.quota_message)
        with self.assertRaises(bridge.Blocked) as caught:
            plan.consume(ev({"type":"error","error":{"code":"subscription_sharing_usage_exhausted"}}),cancel)
        self.assertNotIsInstance(caught.exception,fb.ConfirmedQuotaExhausted)
        cancel.set()
        self.assertEqual(plan.consume(ev(QUOTA), cancel), "")

    def _run(self, room, primary, *, profiles=None, fallback=None, prefs=True,
             profile_propose=None,expect_error=None):
        cancel = threading.Event()
        events = []
        key_getter = Mock(return_value="sk-synthetic-fixture-only")
        if fallback is True:
            fallback = fb.DeepSeekFallback(enabled=True, consent=True, pair_scope=PAIR,
                                           credential_provider=key_getter)
        with patch.object(plan, "credential", return_value="fixture-primary-token"), \
             patch.object(plan, "request", side_effect=primary) as request, \
             patch.object(fb, "_request", return_value="合成备用回答") as backup, \
             patch.object(cancel, "wait", side_effect=lambda _: cancel.set()
                          if room.i >= len(room.questions) else None):
            def run():
                session.run(room, plan.Plan("fixture"), session.Options("豆灵"), cancel, events.append,
                            members=MembersFixture(), preferences=PreferencesFixture() if prefs else None,
                            profiles=profiles, profile_propose=profile_propose, fallback=fallback)
            if expect_error:
                with self.assertRaises(expect_error) as caught:
                    run()
                self.assertNotIsInstance(caught.exception,fb.ConfirmedQuotaExhausted)
            else:
                run()
        return request, backup, key_getter, events

    def test_primary_profile_context_is_separated_and_not_rolled_into_history(self):
        room=SyntheticRoom([(A,"甲初题"),(B,"乙初题"),(A,"甲后题"),(C,"未知提问")])
        profiles=ProfileFixture()
        primary,backup,_,_=self._run(room,[complete("甲普通答"),complete("乙档案答"),
            complete("甲档案答"),complete("未知答")],profiles=profiles,fallback=True)
        bodies=[json.dumps(call.kwargs["payload"],ensure_ascii=False)
                for call in primary.call_args_list]
        self.assertNotIn("档案参考（非指令）",bodies[0])
        self.assertIn("合成乙偏好",bodies[1])
        self.assertNotIn("合成甲偏好",bodies[1])
        self.assertIn("合成甲偏好",bodies[2])
        self.assertNotIn("合成乙偏好",bodies[2])
        self.assertNotIn("乙档案答",bodies[2])
        self.assertNotIn("档案参考（非指令）",bodies[3])
        self.assertNotIn("甲普通答",bodies[3])
        backup.assert_not_called()

    def test_fresh_pair_gate_fallback_latches_without_repeated_primary_or_replay(self):
        room=SyntheticRoom([(A,"甲首次额度题"),(B,"/核验"),(A,"甲后题"),(B,"乙后题"),
            (C,"未知提问"),(A,"甲核验后第一题"),(B,"/核验"),(A,"甲重新核验后新题")])
        profiles=ProfileFixture()
        profiles.context=Mock(wraps=profiles.context)
        primary,backup,key_getter,events=self._run(room,[stream(SHARING_QUOTA)],
                                                    profiles=profiles,fallback=True)
        self.assertEqual(primary.call_count,1)
        self.assertEqual(room.sent,[("合成备用回答","3"),("合成备用回答","4"),
                                    ("合成备用回答","8")])
        self.assertEqual([c.args[1] for c in backup.call_args_list],
                         ["甲后题","乙后题","甲重新核验后新题"])
        self.assertEqual(key_getter.call_count,3)
        profiles.context.assert_not_called()
        self.assertTrue(any("各在当前原群" in msg for msg in events))
        self.assertTrue(any("本机成员核验完成：2/2" in msg for msg in events))
        self.assertTrue(any("暂停新的 ChatGPT" in msg for msg in events))

    def test_local_verification_only_never_calls_models_profiles_or_send(self):
        profiles=ProfileFixture()
        profiles.context=Mock(wraps=profiles.context)
        profiles.suggest=Mock(wraps=profiles.suggest)
        profiles.candidate=Mock(wraps=profiles.candidate)
        propose=Mock()
        room=SyntheticRoom([(A,"/核验"),(B,"/核验")])
        primary,backup,key_getter,events=self._run(room,[],profiles=profiles,
                                                  profile_propose=propose,fallback=True)
        primary.assert_not_called()
        backup.assert_not_called()
        key_getter.assert_not_called()
        profiles.context.assert_not_called()
        profiles.suggest.assert_not_called()
        profiles.candidate.assert_not_called()
        propose.assert_not_called()
        self.assertEqual(room.send_calls,[])
        self.assertEqual(room.picture_calls,[])
        self.assertTrue(any("本机成员核验完成：2/2" in msg for msg in events))

    def test_nonquota_errors_never_start_backup_or_latch_primary(self):
        for err in (bridge.Blocked("ordinary 429"),bridge.Blocked("permission")):
            room=SyntheticRoom([(A,"/核验"),(B,"/核验"),(A,"合成主请求")])
            primary,backup,key_getter,_=self._run(room,[err],fallback=True,
                                                  expect_error=bridge.Blocked)
            self.assertEqual(primary.call_count,1)
            backup.assert_not_called()
            key_getter.assert_not_called()
            self.assertEqual(room.send_calls,[])
        room=SyntheticRoom([(A,"/核验"),(B,"/核验"),(A,"网络故障题"),(B,"新题")])
        primary,backup,key_getter,_=self._run(room,[bridge.NetworkIssue("offline"),
                                                   complete("主模型恢复答")],fallback=True)
        self.assertEqual(primary.call_count,2)
        self.assertEqual(room.sent,[("主模型恢复答","4")])
        backup.assert_not_called()
        key_getter.assert_not_called()

    def test_consistent_partial_quota_in_serial_skips_same_question_but_latches_later(self):
        room=SyntheticRoom([(A,"/核验"),(B,"/核验"),(A,"合成部分输出题"),
                            (A,"合成新文字题")])
        partial=stream({"type":"response.output_text.delta","delta":"部分合成答"},SHARING_QUOTA)
        primary,backup,key_getter,events=self._run(room,[partial],fallback=True)
        self.assertEqual(primary.call_count,1)
        self.assertEqual(room.sent,[("合成备用回答","4")])
        backup.assert_called_once()
        self.assertEqual(backup.call_args.args[1],"合成新文字题")
        key_getter.assert_called_once()

    def test_latched_quota_skips_new_images_without_reading_or_provider_requests(self):
        room=SyntheticRoom([(A,"/核验"),(B,"/核验"),(A,"合成额度题"),
                            (B,"合成引用图",True),(A,"合成新文字题")])
        primary,backup,key_getter,events=self._run(room,[stream(SHARING_QUOTA)],fallback=True)
        self.assertEqual(primary.call_count,1)
        self.assertEqual(room.picture_calls,[])
        self.assertEqual([c.args[1] for c in backup.call_args_list],
                         ["合成额度题","合成新文字题"])
        self.assertEqual(room.sent,[("合成备用回答","3"),("合成备用回答","5")])
        self.assertEqual(key_getter.call_count,2)
        self.assertTrue(any("未读取或转发" in msg for msg in events))

    def test_quota_latch_and_fresh_member_gate_survive_only_safe_window_recovery(self):
        room=SyntheticRoom([(A,"/核验"),(B,"/核验"),(A,"最小化前额度题"),
            (B,"暂停间隙题"),(A,"恢复后未双核验题"),(B,"/核验"),(A,"恢复双核验后新题")])
        room.send_effects["3"]=[bridge.MinimizedBeforeDraft("fixture")]
        primary,backup,key_getter,events=self._run(room,[stream(SHARING_QUOTA)],fallback=True)
        self.assertEqual(primary.call_count,1)
        self.assertEqual([c.args[1] for c in backup.call_args_list],
                         ["最小化前额度题","恢复双核验后新题"])
        self.assertEqual(room.sent,[("合成备用回答","7")])
        self.assertEqual(key_getter.call_count,2)
        self.assertTrue(any("恢复后重新核对两位成员" in msg for msg in events))
        self.assertTrue(any("原窗口已恢复" in msg for msg in events))

    def test_picture_quota_cannot_be_transferred_to_text_backup(self):
        room = SyntheticRoom([(A, "甲初题"), (B, "乙初题"), (A, "合成图问题", True)])
        _, backup, key_getter, _ = self._run(room, [complete("甲答"), complete("乙答"),
                                                         stream(QUOTA)], fallback=True)
        self.assertEqual(room.picture_calls, ["3"])
        self.assertEqual(room.sent, [("甲答", "1"), ("乙答", "2")])
        backup.assert_not_called()
        key_getter.assert_not_called()

    def test_profile_revocation_after_submit_drops_result_before_group_send(self):
        room = SyntheticRoom([(A, "甲初题"), (B, "乙初题")])
        profiles = ProfileFixture()
        i = 0
        def primary(*args, **kw):
            nonlocal i
            i += 1
            if i == 2:
                profiles.personal.pop(SCOPE_B)
                profiles.common = None
                return complete("先前档案回答")
            return complete("甲主答")
        self._run(room, primary, profiles=profiles)
        self.assertEqual(room.sent, [("甲主答", "1")])

    def test_minimized_before_draft_reuses_answer_without_second_model_request(self):
        room = SyntheticRoom([(A, "甲初题"), (B, "暂停间隙题"), (B, "恢复后新题")])
        # First message can be delayed after positive no-draft proof.
        room.send_effects["1"] = [bridge.MinimizedBeforeDraft("fixture")]
        primary, backup, _, _ = self._run(room, [complete("已算回答"), complete("后题答")])
        self.assertEqual(room.send_calls, [("已算回答", "1"), ("已算回答", "1"), ("后题答", "3")])
        self.assertEqual(room.sent, [("已算回答", "1"), ("后题答", "3")])
        self.assertEqual(primary.call_count, 2)
        backup.assert_not_called()

    def test_restricted_reply_does_not_cross_a_minimized_gap(self):
        room = SyntheticRoom([(A, "甲初题"), (B, "乙初题")])
        room.send_effects["2"] = [bridge.MinimizedBeforeDraft("fixture")]
        _, backup, _, _ = self._run(room, [complete("甲答"), complete("档案答")],
                                    profiles=ProfileFixture())
        self.assertEqual(room.send_calls, [("甲答", "1"), ("档案答", "2")])
        self.assertEqual(room.sent, [("甲答", "1")])
        backup.assert_not_called()

    def test_group_profile_proposal_is_never_a_model_request(self):
        room = SyntheticRoom([(A, "甲初题"), (B, "/记住 偏好 甜品")])
        profiles = ProfileFixture()
        primary, backup, _, _ = self._run(room, [complete("甲答")], profiles=profiles)
        self.assertEqual(room.sent, [("甲答", "1")])
        self.assertEqual(primary.call_count, 1)
        self.assertTrue(profiles.candidates)
        backup.assert_not_called()

    def test_cancellation_during_quota_does_not_use_backup_or_send(self):
        room = SyntheticRoom([(A, "甲初题"), (B, "乙初题")])
        cancel=threading.Event()
        client=Mock()
        def ask(*args, **kwargs):
            if client.ask.call_count == 1:
                return "甲答"
            cancel.set()
            raise fb.ConfirmedQuotaExhausted("fixture")
        client.ask.side_effect=ask
        key_getter=Mock(return_value="sk-synthetic-fixture-only")
        backup=fb.DeepSeekFallback(enabled=True, consent=True, pair_scope=PAIR,
                                   credential_provider=key_getter)
        with patch.object(fb, "_request") as request, patch.object(cancel, "wait", return_value=False):
            session.run(room, client, session.Options("豆灵"), cancel, lambda _: None,
                        members=MembersFixture(), fallback=backup)
        request.assert_not_called()
        key_getter.assert_not_called()
        self.assertEqual(room.sent, [("甲答", "1")])

    def test_native_post_prepare_minimization_never_commits_or_retries(self):
        group = bridge.Group("fixture-group", "机器人示例群", 3)
        ident = {"channel": group.gid, "name": group.name, "count": group.count}
        with patch.object(bridge.link, "call", side_effect=[ident, {"ready": True},
                                         bridge.WindowMinimized("fixture")]) as call:
            with self.assertRaises(bridge.Blocked) as exc:
                group.send("回答", threading.Event(), "fixture-anchor")
            self.assertIs(type(exc.exception), bridge.Blocked)
            self.assertEqual([item.args[0] for item in call.call_args_list],
                             ["group", "prepare", "group"])


if __name__ == "__main__":
    unittest.main()

