"""Independent 2.14 continuity acceptance. Only synthetic rooms and model calls."""
import json
import threading
import time
import unittest

import bridge
from fallback_provider import ConfirmedQuotaExhausted
from plan import PictureRejected
from image_input import LocalImageError
from preferences import Style
import test_parallel_review as fixtures
from test_feature_integration_review import A, B, C, PAIR, ProfileFixture, SCOPE_A

PIC_TEXT = "合成原图题 TEST_IMAGE_QUESTION_CANARY"
AFTER = "关不了"

class RevisionProfileFixture(ProfileFixture):
    """Test authorization/content version independently from returned facts."""
    def __init__(self):
        super().__init__()
        self.revision=0
    def context_revision(self, member, group):
        return (self.revision,self.revision)

class DialogueContinuityReview(unittest.TestCase):
    def make(self, questions, sends):
        self.f = fixtures.ParallelSessionReview()
        self.room = self.f.fixture(questions, sends)
        self.questions = questions
        return self.room

    def missing(self):
        def picture(nick, anchor):
            self.room.touch()
            self.room.picture_calls.append(anchor)
            return None
        self.room.picture = picture

    def add_sequential_rows(self, prefix_count=0):
        """Expose next synthetic mention after the preceding send is confirmed."""
        room = self.room
        questions = self.questions
        def rows(nick):
            room.touch()
            room.reads += 1
            old = {"key": "old", "question": "@豆灵 合成旧题"}
            if room.reads == 1:
                return [old]
            limit = min(len(questions), prefix_count + len(room.sent) + 1)
            return [old] + [
                {"key": str(i+1), "question": "@豆灵 " + q[1],
                 "picture": (len(q) > 2 and q[2])}
                for i, q in enumerate(questions[:limit])
            ]
        room.rows = rows

    def listen(self, behavior=None, **kwargs):
        model = self.f.provider(behavior or (lambda q, p: "合成答 " + q))
        self.f.run_listener(model, **kwargs)
        return model

    def history(self, model, question):
        raw = model.contexts[question][1]
        self.assertIsInstance(raw, tuple)
        for entry in raw:
            self.assertEqual(len(entry), 2)
            self.assertTrue(all(isinstance(v, str) for v in entry))
        return raw

    def confirm_notice(self, model, next_question, idx=0):
        notice = self.room.sent[idx][0]
        history = self.history(model, next_question)
        answers = [answer for _, answer in history]
        self.assertIn(notice, answers, "confirmed local notice was omitted from same-member follow-up")
        self.assertNotIn("TEST_IMAGE_QUESTION_CANARY", str(history))
        self.assertNotIn("fixture-image-", str(history))
        return notice

    def test_missing_image_confirmation_is_remembered_for_same_member_even_first_1_of_2(self):
        for verified in (False, True):
            with self.subTest(two_verified=verified):
                prefix = [(A, "/核验"), (B, "/核验")] if verified else []
                self.make(prefix + [(A, PIC_TEXT, True), (A, AFTER)], 2)
                self.missing()
                model = self.listen()
                self.assertEqual(model.started, [AFTER])
                notice = self.confirm_notice(model, AFTER)
                self.assertIn("模型", notice)
                self.assertRegex(notice, r"未|没")
                self.assertRegex(notice, r"图|图片")
                self.assertNotRegex(notice, r"手动|选图|另行上传")
                self.assertNotIn("关闭微信大图预览", notice)
                self.assertEqual(len(self.room.picture_calls), 1)

    def test_provider_picture_rejection_confirmed_safe_notice_excludes_original_image_question(self):
        self.make([(A, PIC_TEXT, True), (A, AFTER)], 2)
        def answer(q, p):
            if q == PIC_TEXT:
                self.assertEqual(p.pictures[q], "fixture-image-1")
                raise PictureRejected("synthetic definite picture refusal")
            return "后续解释"
        model = self.listen(answer)
        self.assertEqual(model.started, [PIC_TEXT, AFTER])
        self.assertIsNone(model.pictures[AFTER])
        self.confirm_notice(model, AFTER)

    def test_exact_local_image_error_before_transport_gate_can_send_and_remember_safe_notice(self):
        self.make([(A,PIC_TEXT,True),(A,AFTER)],2)
        def before_behavior(q,p):
            if q==PIC_TEXT:
                raise LocalImageError("synthetic strict validation, no transport")
        model=self.f.provider(lambda q,p:"合成后续",before_behavior)
        self.f.run_listener(model)
        self.assertEqual(model.started,[AFTER])
        notice=self.confirm_notice(model,AFTER)
        self.assertRegex(notice,r"未|没")
        self.assertIn("模型",notice)

    def test_image_error_after_transport_gate_or_on_non_image_never_sends_false_notice(self):
        for case in ("quoted_after_gate","plain_before_gate","plain_after_gate"):
            with self.subTest(case=case):
                picture=case=="quoted_after_gate"
                first=PIC_TEXT if picture else "合成纯文字疑问"
                self.make([(A,first,picture),(A,AFTER)],1)
                def before_behavior(q,p):
                    if q==first and case=="plain_before_gate":
                        raise LocalImageError("synthetic local error without a picture")
                def behavior(q,p):
                    if q==first:
                        raise LocalImageError("synthetic erroneous post-admission classification")
                    return "合成后续"
                model=self.f.provider(behavior,before_behavior)
                self.f.run_listener(model)
                if case=="plain_before_gate":
                    self.assertNotIn(first,model.started)
                else:
                    self.assertIn(first,model.started)
                self.assertEqual([anchor for _,anchor in self.room.sent],["2"])
                self.assertEqual(self.history(model,AFTER),())

    def test_successful_picture_answer_never_enters_future_text_history(self):
        self.make([(A,PIC_TEXT,True),(A,AFTER)],2)
        answer="合成图片事实测试_CANARY"
        model=self.listen(lambda q,p:answer if q==PIC_TEXT else "合成后续")
        self.assertEqual(self.room.sent[0][0],answer)
        h=str(self.history(model,AFTER))
        self.assertNotIn(answer,h)
        self.assertNotIn("TEST_IMAGE_QUESTION_CANARY",h)

    def test_local_notice_does_not_enter_other_members_prompt_even_explicit_reference(self):
        independent = "计算 37+58 等于几？"
        explicit = "能继续解释刚才的情况吗"
        self.make([(A, PIC_TEXT, True), (B, independent), (B, explicit), (A, AFTER)], 4)
        self.missing()
        model = self.listen()
        notice = self.room.sent[0][0]
        for query in (independent, explicit):
            self.assertNotIn(notice, str(self.history(model, query)))
            self.assertNotIn("TEST_IMAGE_QUESTION_CANARY", str(self.history(model, query)))
        self.confirm_notice(model, AFTER)
        self.assertEqual([anchor for _,anchor in self.room.sent],["1","2","3","4"])

    def test_unknown_sender_never_imports_or_contributes_local_notice(self):
        self.make([(C, PIC_TEXT, True), (C, "未知人短追问"), (A, AFTER)], 3)
        self.missing()
        model = self.listen()
        notice = self.room.sent[0][0]
        for query in ("未知人短追问", AFTER):
            self.assertNotIn(notice, str(self.history(model,query)))
        self.assertEqual(self.history(model, "未知人短追问"), ())
        self.assertEqual(self.history(model, AFTER), ())
        # A previously bound sender's local hint must not be available to C.
        self.make([(A, PIC_TEXT, True), (C, "看不懂")], 2)
        self.missing()
        model = self.listen()
        self.assertEqual(self.history(model,"看不懂"), ())

    def test_ordinary_same_member_short_followup_uses_confirmed_answer(self):
        first = "如何关闭合成预览？"
        self.make([(A,first),(A,AFTER)],2)
        def behavior(q,p):
            if q==first:
                return "点击合成预览里的返回按钮"
            self.assertEqual(self.room.sent,[("点击合成预览里的返回按钮","1")])
            return "后续"
        model=self.listen(behavior)
        history=self.history(model,AFTER)
        self.assertTrue(any(first in text and answer=="点击合成预览里的返回按钮"
                            for text,answer in history))
        self.assertEqual(model.peak,1)

    def test_independent_cross_member_only_own_history_but_explicit_cross_reference_public(self):
        a1="解释苹果是什么？"; b1="计算5+7等于几？"
        
        b2="计算3+6等于几？"; b3="继续解释测试甲刚才的苹果"
        other_word="如何理解其他数学方法？"; ambiguous="他是谁？"
        self.make([(A,"/核验"),(B,"/核验"),(A,a1),(B,b1),(B,b2),(B,other_word),
                   (B,ambiguous),(B,b3)],6)
        self.add_sequential_rows(prefix_count=2)
        answers={a1:"合成甲公共答",b1:"合成乙旧答",b2:"合成乙新答",
                 other_word:"合成乙其他",ambiguous:"合成乙独立人问",b3:"合成跨成员追问答"}
        model=self.listen(lambda q,p:answers[q])
        for q in (b1,b2,other_word,ambiguous):
            self.assertNotIn(answers[a1],str(self.history(model,q)),q)
        self.assertIn(answers[b1],str(self.history(model,b2)))
        self.assertIn(answers[a1],str(self.history(model,b3)))
        self.assertIn(answers[b2],str(self.history(model,b3)))

    def test_unconfirmed_parallel_generation_cannot_appear_in_another_prompt(self):
        a="40+3 等于几？"; b="68+2 等于几？"; a2="关不了"
        self.make([(A,a),(B,b),(A,a2)],3)
        b_started=threading.Event()
        def behavior(q,p):
            if q==a:
                self.assertTrue(b_started.wait(1))
                end=time.perf_counter()+1
                while b not in p.completed and time.perf_counter()<end:
                    time.sleep(.002)
                self.assertIn(b,p.completed)
                self.assertEqual(self.room.sent,[])
                return "合成甲43"
            if q==b:
                b_started.set()
                return "合成乙70"
            self.assertEqual([anchor for _,anchor in self.room.sent],["1","2"])
            return "合成甲后续"
        model=self.listen(behavior)
        self.assertEqual(model.peak,2)
        self.assertEqual(model.completed[:2],[b,a])
        self.assertEqual(self.history(model,a),())
        self.assertEqual(self.history(model,b),())
        self.assertIn("合成甲43",str(self.history(model,a2)))
        self.assertEqual([anchor for _,anchor in self.room.sent],["1","2","3"])

    def test_stale_before_draft_discards_local_notice(self):
        self.make([(A,PIC_TEXT,True),(A,AFTER)],1)
        self.missing()
        self.room.effects["1"]=bridge.StaleBeforeDraft("synthetic vanished before draft")
        model=self.listen()
        self.assertEqual([anchor for _,anchor in self.room.attempts],["1","2"])
        self.assertEqual([anchor for _,anchor in self.room.sent],["2"])
        self.assertEqual(self.history(model,AFTER),())

    def test_ambiguous_local_send_or_wrong_group_never_injects_history_or_sends_later(self):
        for effect in ("ambiguous","wrong_group"):
            with self.subTest(effect=effect):
                self.make([(A,PIC_TEXT,True),(A,AFTER)],0)
                self.missing()
                if effect=="ambiguous":
                    self.room.effects["1"]=bridge.Blocked("synthetic ambiguous acknowledgement")
                else:
                    original=self.room.picture
                    def replaced(nick,anchor):
                        value=original(nick,anchor)
                        self.room.valid=False
                        return value
                    self.room.picture=replaced
                model=self.f.provider()
                with self.assertRaises(bridge.Blocked):
                    self.f.run_listener(model)
                self.assertEqual(self.room.sent,[])
                self.assertNotIn(AFTER,model.started)
                self.assertFalse(self.f.timed_out)

    def test_member_replacement_clears_earlier_group_epoch_notices_and_ordinary_history(self):
        ordinary="如何设置合成窗口？"
        self.make([(A,ordinary),(A,PIC_TEXT,True),(A,AFTER)],3)
        self.missing()
        keys=[A,B]
        self.f.people.snapshot=lambda:[{"key":key} for key in keys]
        room=self.room
        original=room.send
        def changed(answer,cancel,anchor):
            sent=original(answer,cancel,anchor)
            if anchor=="2":
                keys[:]=[A,C]
            return sent
        room.send=changed
        # Only expose the follow-up after the group membership actually changes.
        self.add_sequential_rows()
        model=self.listen(lambda q,p:"合成甲历史" if q==ordinary else "甲新的追问回答")
        history=str(self.history(model,AFTER))
        self.assertNotIn(self.room.sent[1][0],history)
        self.assertNotIn("合成甲历史",history)

    def test_depth_zero_and_explicit_clear_remove_same_member_notice(self):
        for change in ("zero","clear"):
            with self.subTest(change=change):
                self.make([(A,PIC_TEXT,True),(A,AFTER)],2)
                self.missing()
                style=Style(depth=0 if change=="zero" else 6)
                epoch=[0]
                self.f.preferences.snapshot=lambda:(style,epoch[0])
                if change=="clear":
                    original=self.room.send
                    def clear_at_confirmation(answer,cancel,anchor):
                        sent=original(answer,cancel,anchor)
                        if anchor=="1":epoch[0]+=1
                        return sent
                    self.room.send=clear_at_confirmation
                model=self.listen()
                self.assertEqual(self.history(model,AFTER),())

    def test_depth_limit_applies_to_combined_local_and_ordinary_turns(self):
        q2="如何恢复窗口？"; q3="还有其他方法吗"; q4="继续告诉我"
        self.make([(A,PIC_TEXT,True),(A,q2),(A,q3),(A,q4)],4)
        self.missing()
        self.f.preferences.snapshot=lambda:(Style(depth=2),0)
        model=self.listen()
        self.confirm_notice(model,q2)
        self.assertLessEqual(len(self.history(model,q3)),2)
        h=self.history(model,q4)
        self.assertLessEqual(len(h),2)
        self.assertNotIn(self.room.sent[0][0],str(h))
        self.assertIn("合成答 "+q3,str(h))

    def test_new_listener_does_not_reuse_previous_local_notice(self):
        self.make([(A,PIC_TEXT,True)],1)
        self.missing()
        model=self.listen()
        notice=self.room.sent[0][0]
        self.assertEqual(model.started,[])
        self.make([(A,AFTER)],1)
        model=self.listen()
        self.assertEqual(self.history(model,AFTER),())
        self.assertNotIn(notice,str(self.history(model,AFTER)))

    def test_pause_recovery_removes_old_notice_and_skips_pause_gap(self):
        second="另一条合成图片题"; gap="暂停间隙合成题"
        self.make([(A,PIC_TEXT,True),(A,second,True),(B,gap),(A,AFTER)],2)
        self.missing()
        room=self.room
        room.effects["2"]=[bridge.MinimizedBeforeDraft("synthetic not yet drafted")]
        room.recovered=False
        room.recovery_reads=0
        def rows(nick):
            room.touch()
            room.reads+=1
            old={"key":"old","question":"@豆灵 合成旧题"}
            if room.reads==1:return [old]
            limit=2
            if room.recovered:
                room.recovery_reads+=1
                limit=3 if room.recovery_reads==1 else 4
            return [old]+[{"key":str(i+1),"question":"@豆灵 "+q[1],
                           "picture":len(q)>2 and q[2]} for i,q in enumerate(self.questions[:limit])]
        room.rows=rows
        def logger(msg):
            if "暂停接收" in msg:room.recovered=True
        model=self.listen(logger=logger)
        self.assertEqual([anchor for _,anchor in room.sent],["1","4"])
        self.assertEqual(model.started,[AFTER])
        self.assertEqual(self.history(model,AFTER),())

    def test_same_author_profile_related_confirmed_public_answer_only_same_revision(self):
        first="如何理解合成档案？"; cross="继续解释测试甲刚才的答复"
        self.make([(A,"/核验"),(B,"/核验"),(A,first),(A,AFTER),(B,cross)],3)
        profiles=RevisionProfileFixture()
        answer="合成档案相关公开答"
        model=self.listen(lambda q,p:answer if q==first else "合成后续",
                          profiles=profiles)
        own=str(self.history(model,AFTER))
        other=str(self.history(model,cross))
        self.assertIn(answer,own)
        self.assertNotIn(answer,other)
        for raw in ("合成甲偏好","合成共同约定","合成乙偏好"):
            self.assertNotIn(raw,own)
            self.assertNotIn(raw,other)

    def test_profile_related_history_disappears_on_content_or_revision_or_consent_change(self):
        first="如何理解合成档案？"
        for mutation in ("content","revision_only","revoked","legacy_without_revision"):
            with self.subTest(mutation=mutation):
                self.make([(A,"/核验"),(B,"/核验"),(A,first),(A,AFTER)],2)
                profiles=ProfileFixture() if mutation=="legacy_without_revision" else RevisionProfileFixture()
                original=self.room.send
                def change(answer,cancel,anchor):
                    sent=original(answer,cancel,anchor)
                    if anchor=="3" and mutation!="legacy_without_revision":
                        profiles.revision+=1
                        if mutation=="content":profiles.personal[SCOPE_A]="合成变化事实"
                        if mutation=="revoked":
                            profiles.personal.clear()
                            profiles.common=None
                    return sent
                self.room.send=change
                model=self.listen(lambda q,p:"合成旧档案相关公开答" if q==first else "合成后续",
                                  profiles=profiles)
                self.assertNotIn("合成旧档案相关公开答",str(self.history(model,AFTER)))
                self.assertNotIn("合成甲偏好",str(self.history(model,AFTER)))

    def test_profile_change_before_send_and_stale_draft_never_record(self):
        first="如何理解合成档案？"
        for mutation in ("during_model","stale_before_draft"):
            with self.subTest(mutation=mutation):
                self.make([(A,"/核验"),(B,"/核验"),(A,first),(A,AFTER)],1)
                profiles=RevisionProfileFixture()
                if mutation=="stale_before_draft":
                    self.room.effects["3"]=bridge.StaleBeforeDraft("synthetic anchor vanished")
                def behavior(q,p):
                    if q==first:
                        if mutation=="during_model":profiles.revision+=1
                        return "合成须丢弃档案相关公开答"
                    return "合成后续"
                model=self.listen(behavior,profiles=profiles)
                self.assertEqual([anchor for _,anchor in self.room.sent],["4"])
                self.assertNotIn("合成须丢弃档案相关公开答",str(self.history(model,AFTER)))

    @unittest.skipUnless(__import__("os").name=="nt","synthetic DPAPI requires Windows")
    def test_real_profile_revision_changes_even_when_content_and_consent_return_to_same_values(self):
        from pathlib import Path
        from tempfile import TemporaryDirectory
        from profile_memory import ProfileMemory
        # Only a new synthetic temporary file. Never query the live config path.
        with TemporaryDirectory() as directory:
            profiles=ProfileMemory(Path(directory)/"synthetic-profile.bin")
            profiles.set_enabled(SCOPE_A,True,True,pair_scope=PAIR)
            row=profiles.put(SCOPE_A,"偏好","合成偏好甲")
            orig,rev0=profiles.context_with_revision(SCOPE_A,PAIR)
            profiles.put(SCOPE_A,"偏好","合成偏好乙",row.id)
            profiles.put(SCOPE_A,"偏好","合成偏好甲",row.id)
            reverted,rev1=profiles.context_with_revision(SCOPE_A,PAIR)
            self.assertEqual(orig,reverted)
            self.assertNotEqual(rev0,rev1)
            profiles.set_enabled(SCOPE_A,False)
            profiles.set_enabled(SCOPE_A,True,True,pair_scope=PAIR)
            reopened,rev2=profiles.context_with_revision(SCOPE_A,PAIR)
            self.assertEqual(orig,reopened)
            self.assertNotEqual(rev1,rev2)
            self.assertEqual(profiles.context_revision(SCOPE_A,PAIR),rev2)

    def test_confirmed_send_logged_before_revision_error_no_replay_or_stale_record(self):
        first="如何理解合成档案？"
        self.make([(A,"/核验"),(B,"/核验"),(A,first),(A,AFTER)],2)
        profiles=RevisionProfileFixture()
        sent_then_error=[False]
        revision=profiles.context_revision
        def possibly_unavailable(member,pair):
            if sent_then_error[0]:
                sent_then_error[0]=False
                raise bridge.Blocked("synthetic revision read failure after acknowledgement")
            return revision(member,pair)
        profiles.context_revision=possibly_unavailable
        original=self.room.send
        def induce_error(answer,cancel,anchor):
            result=original(answer,cancel,anchor)
            if anchor=="3":sent_then_error[0]=True
            return result
        self.room.send=induce_error
        first_answer="合成已发送但不得写历史的档案答"
        model=self.f.provider(lambda q,p:first_answer if q==first else "合成后续")
        try:
            self.f.run_listener(model,profiles=profiles)
        except bridge.Blocked:
            pass
        self.assertEqual(self.room.sent[0],(first_answer,"3"))
        self.assertEqual([anchor for _,anchor in self.room.attempts].count("3"),1)
        self.assertTrue(any("已确认回群" in msg for msg in self.f.logs),self.f.logs)
        if AFTER in model.contexts:
            self.assertNotIn(first_answer,str(self.history(model,AFTER)))
        self.assertFalse(self.f.timed_out)

    def test_profile_history_not_restored_by_same_authorization_after_new_listener(self):
        first="如何理解合成档案？"
        profiles=RevisionProfileFixture()
        self.make([(A,"/核验"),(B,"/核验"),(A,first)],1)
        self.listen(lambda q,p:"合成上一监听的档案相关公开答",profiles=profiles)
        self.make([(A,"/核验"),(B,"/核验"),(A,AFTER)],1)
        model=self.listen(profiles=profiles)
        self.assertEqual(self.history(model,AFTER),())

    def test_authorized_backup_only_uses_current_pure_text_no_history_or_picture(self):
        quota="计算31+9等于几？"
        self.make([(A,"/核验"),(B,"/核验"),(A,PIC_TEXT,True),(A,quota),(A,AFTER)],3)
        self.missing()
        def behavior(q,p):
            self.assertEqual(q,quota)
            raise ConfirmedQuotaExhausted("synthetic exact quota")
        class Backup:
            enabled=True
            consent=True
            pair_scope=PAIR
            def __init__(self):self.calls=[]
            def answer_after_quota(self,error,text,cancel,before,log,*,picture=None,pair_scope=None):
                before()
                self.calls.append((text,picture,pair_scope))
                return "合成独立备用答"
        backup=Backup()
        model=self.listen(behavior,fallback=backup)
        self.assertEqual(model.started,[quota])
        self.assertEqual(backup.calls,[(quota,None,PAIR),(AFTER,None,PAIR)])
        self.assertEqual([anchor for _,anchor in self.room.sent],["3","4","5"])

if __name__ == "__main__":
    unittest.main()
