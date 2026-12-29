"""Independent provider registry review; synthetic credentials and local temporary files only."""
import base64
import contextlib
import json
from pathlib import Path
import tempfile
import threading
import unittest
from unittest.mock import Mock, patch

import fallback_provider as fb
import provider_registry as pr
from bridge import Blocked

PAIR = "g:" + "1"*64 + ":" + "2"*64
OTHER_PAIR = "g:" + "1"*64 + ":" + "3"*64
KEY_LEGACY = "sk-fixture-legacy-not-real"
KEY_NEW = "sk-fixture-added-not-real"
KEY_REPLACE = "sk-fixture-rotate-not-real"
LEGACY_BLOB = b"\x00\xff\x81legacy-opaque-fixture"
NEW_BLOB = b"\x00\xff\x82new-opaque-fixture"
REPLACE_BLOB = b"\x00\xff\x83replace-opaque-fixture"


class RegistryReview(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.legacy = self.root/"fallback-settings.json"
        self.path = self.root/"registry.json"
        self.legacy.write_text(json.dumps({
            "version":2,"provider":"deepseek","enabled":True,"consent":True,
            "encrypted_key":base64.b64encode(LEGACY_BLOB).decode(),
            "pair_scope":PAIR,
        }), encoding="utf8")
        self.old_bytes=self.legacy.read_bytes()
        self.r=pr.ProviderRegistry(self.path,fb.FallbackSettings(self.legacy))
        pairs={KEY_LEGACY.encode():LEGACY_BLOB,KEY_NEW.encode():NEW_BLOB,KEY_REPLACE.encode():REPLACE_BLOB}
        inverse={v:k for k,v in pairs.items()}
        self.crypt=Mock(side_effect=lambda raw,decrypt=False:(inverse if decrypt else pairs)[raw])
        self.stack=contextlib.ExitStack()
        self.addCleanup(self.stack.close)
        self.stack.enter_context(patch.object(fb,"_dpapi",self.crypt))
        # Accommodate an explicit imported function alias, if the registry owns one.
        if hasattr(pr,"_dpapi"):
            self.stack.enter_context(patch.object(pr,"_dpapi",self.crypt))
        self.network=self.stack.enter_context(patch.object(fb.requests,"Session",
                    side_effect=AssertionError("external network must never be used in this fixture")))

    def entry(self,id):
        return next(x for x in self.r.status().entries if x.id==id)

    def add(self):
        return self.r.add("合成第二模型",pr.MODELS[-1],KEY_NEW)

    def assert_legacy_unchanged(self):
        self.assertEqual(self.legacy.read_bytes(),self.old_bytes)

    def test_legacy_is_lazy_and_explicit_add_preserves_active_and_ciphertext(self):
        initial=self.r.status()
        self.assertFalse(self.path.exists())
        self.assertEqual(initial.selected_id,pr.LEGACY_ID)
        self.assertTrue(initial.enabled)
        self.assertEqual(len(initial.entries),1)
        self.assertTrue(initial.selected.has_key)
        self.crypt.assert_not_called()
        self.network.assert_not_called()
        new=self.add()
        status=self.r.status()
        self.assertEqual(status.selected_id,pr.LEGACY_ID)
        self.assertTrue(status.enabled)
        self.assertEqual({x.id for x in status.entries},{pr.LEGACY_ID,new})
        self.assertFalse(self.entry(new).authorized)
        self.assertTrue(self.path.exists())
        raw=self.path.read_bytes()
        self.assertIn(base64.b64encode(LEGACY_BLOB),raw)
        for key in (KEY_LEGACY,KEY_NEW):
            self.assertNotIn(key.encode(),raw)
        self.crypt.assert_called_once_with(KEY_NEW.encode())
        self.assert_legacy_unchanged()
        self.r=pr.ProviderRegistry(self.path,fb.FallbackSettings(self.legacy))
        self.assertEqual(self.r.status().selected_id,pr.LEGACY_ID)
        self.assertEqual(len(self.r.status().entries),2)
        self.assert_legacy_unchanged()
        self.network.assert_not_called()

    def test_switch_preserves_prior_consent_but_new_model_needs_explicit_consent(self):
        new=self.add()
        self.r.select(new)
        self.assertEqual(self.r.status().selected_id,new)
        self.assertFalse(self.r.status().enabled)
        with self.assertRaises(Blocked):
            self.r.activate_saved(new,pair_scope=PAIR)
        with self.assertRaises(Blocked):
            self.r.enable(new,pair_scope=PAIR,consent=False)
        self.r.enable(new,pair_scope=PAIR,consent=True)
        self.assertTrue(self.r.status().enabled)
        self.assertEqual(self.r.status().selected_id,new)
        self.r.select(pr.LEGACY_ID)
        self.assertFalse(self.r.status().enabled)
        self.r.activate_saved(pr.LEGACY_ID,pair_scope=PAIR)
        self.assertTrue(self.r.status().enabled)
        self.r.disable(revoke=False)
        self.assertFalse(self.r.status().enabled)
        self.r.activate_saved(pr.LEGACY_ID,pair_scope=PAIR)
        self.assertTrue(self.r.status().enabled)
        self.r.disable(revoke=True)
        self.assertFalse(self.r.status().enabled)
        with self.assertRaises(Blocked):
            self.r.activate_saved(pr.LEGACY_ID,pair_scope=PAIR)
        self.assertEqual(self.crypt.call_count,1) # one new key encryption, no decryption
        self.network.assert_not_called()
        self.assert_legacy_unchanged()

    def test_changed_pair_key_and_model_do_not_inherit_authorization(self):
        with self.assertRaises(Blocked):
            self.r.activate_saved(pr.LEGACY_ID,pair_scope=OTHER_PAIR)
        with self.assertRaises(Blocked):
            self.r.enable(pr.LEGACY_ID,pair_scope=OTHER_PAIR,consent=True,renew_consent=False)
        self.r.enable(pr.LEGACY_ID,pair_scope=OTHER_PAIR,consent=True,renew_consent=True)
        self.assertTrue(self.r.status().enabled)
        self.r.replace_key(pr.LEGACY_ID,KEY_REPLACE)
        self.assertFalse(self.r.status().enabled)
        with self.assertRaises(Blocked):
            self.r.activate_saved(pr.LEGACY_ID,pair_scope=OTHER_PAIR)
        self.r.enable(pr.LEGACY_ID,pair_scope=OTHER_PAIR,consent=True)
        different=next(model for model in pr.MODELS if model!=self.entry(pr.LEGACY_ID).model)
        self.r.change_model(pr.LEGACY_ID,different)
        self.assertFalse(self.r.status().enabled)
        with self.assertRaises(Blocked):
            self.r.activate_saved(pr.LEGACY_ID,pair_scope=OTHER_PAIR)
        self.network.assert_not_called()
        self.assert_legacy_unchanged()

    def test_duplicate_model_never_decrypts_or_inherits_consent(self):
        different=next(model for model in pr.MODELS if model!=self.entry(pr.LEGACY_ID).model)
        new=self.r.duplicate_model(pr.LEGACY_ID,"合成另一型号",different)
        self.assertEqual(self.r.status().selected_id,pr.LEGACY_ID)
        self.assertTrue(self.r.status().enabled)
        self.assertEqual(self.entry(new).model,different)
        self.assertTrue(self.entry(new).has_key)
        self.assertFalse(self.entry(new).authorized)
        with self.assertRaises(Blocked):
            self.r.activate_saved(new,pair_scope=PAIR)
        self.crypt.assert_not_called()
        self.network.assert_not_called()
        self.assert_legacy_unchanged()

    def test_invalid_model_never_writes_encrypts_or_calls_network(self):
        with self.assertRaises(Blocked):
            self.r.add("合成未知模型","https://example.invalid/untrusted",KEY_NEW)
        self.assertFalse(self.path.exists())
        self.crypt.assert_not_called()
        self.network.assert_not_called()
        self.assert_legacy_unchanged()

    def test_key_cannot_accidentally_be_saved_as_plaintext_label(self):
        for label in (KEY_NEW, "合成名 " + KEY_NEW):
            with self.subTest(label=label):
                with self.assertRaises(Blocked):
                    self.r.add(label, pr.MODELS[-1], KEY_NEW)
        with self.assertRaises(Blocked):
            self.r.rename(pr.LEGACY_ID, "合成名 " + KEY_LEGACY)
        self.assertFalse(self.path.exists())
        self.crypt.assert_not_called()
        self.network.assert_not_called()
        self.assert_legacy_unchanged()

    def test_main_dropdown_uses_saved_authorization_without_disturbing_primary(self):
        import app
        new=self.add()
        self.r.disable(revoke=False)
        p=Mock(job=None,editor=None)
        p.provider_registry=self.r
        p.fallback_choices=self.r.status().entries
        p.catalog=[("ChatGPT synthetic","fixture-chatgpt-slug")]
        p.model.current.return_value=0
        with patch.object(app,"profile_targets",return_value=((),PAIR,())):
            p.fallback_model.current.return_value=0
            app.Panel.select_fallback(p)
            self.assertTrue(self.r.status().enabled)
            self.assertEqual(self.r.status().selected_id,pr.LEGACY_ID)
            self.assertEqual(app.Panel.chosen(p).model,"fixture-chatgpt-slug")
            p.fallback_model.current.return_value=1
            app.Panel.select_fallback(p)
            self.assertFalse(self.r.status().enabled)
            self.assertEqual(self.r.status().selected_id,new)
            self.assertEqual(app.Panel.chosen(p).model,"fixture-chatgpt-slug")
        self.assertEqual(self.crypt.call_count,1)
        self.network.assert_not_called()
        self.assert_legacy_unchanged()

    def test_start_rechecks_group_primary_model_and_busy_state(self):
        import app
        p=Mock(job=None,group=None)
        p.controls=[p.start]
        p.fallback_choices=[]
        p.catalog=[("ChatGPT synthetic","fixture-chatgpt-slug")]
        p.model.current.return_value=0
        p.update_start_state.side_effect=lambda **k:app.Panel.update_start_state(p,**k)
        app.Panel.busy(p,False)
        self.assertEqual(p.start.configure.call_args.kwargs["state"],"disabled")
        app.Panel.listen(p)
        p.chosen.assert_not_called()
        p.group=Mock()
        p.catalog=[]
        app.Panel.update_start_state(p)
        self.assertEqual(p.start.configure.call_args.kwargs["state"],"disabled")
        p.catalog=[("ChatGPT synthetic","fixture-chatgpt-slug")]
        p.model.current.return_value=-1
        app.Panel.update_start_state(p)
        self.assertEqual(p.start.configure.call_args.kwargs["state"],"disabled")
        p.model.current.return_value=0
        app.Panel.update_start_state(p)
        self.assertEqual(p.start.configure.call_args.kwargs["state"],"normal")
        p.job="合成检测"
        app.Panel.busy(p,True)
        self.assertEqual(p.start.configure.call_args.kwargs["state"],"disabled")
        self.network.assert_not_called()

    def test_stale_runtime_refuses_credential_after_registry_mutation(self):
        runtime=self.r.runtime(PAIR)
        self.assertTrue(runtime.enabled)
        self.crypt.assert_not_called()
        self.add()
        self.crypt.reset_mock()
        with patch.object(fb,"_request",return_value="合成回答") as call:
            with self.assertRaises(Blocked):
                runtime.answer_after_quota(fb.ConfirmedQuotaExhausted("fixture"),"合成提问",
                    threading.Event(),lambda:None,lambda _:None,pair_scope=PAIR)
            self.crypt.assert_not_called()
            call.assert_not_called()
            fresh=self.r.runtime(PAIR)
            self.assertTrue(fresh.enabled)
            self.assertEqual(fresh.answer_after_quota(fb.ConfirmedQuotaExhausted("fixture"),
                "合成提问",threading.Event(),lambda:None,lambda _:None,pair_scope=PAIR),"合成回答")
            call.assert_called_once()
            args,kwargs=call.call_args
            self.assertEqual(args[0],KEY_LEGACY)
            self.assertEqual(args[1],"合成提问")
            self.assertEqual(kwargs.get("model",args[3] if len(args)>3 else fb.MODEL),self.entry(pr.LEGACY_ID).model)
        self.network.assert_not_called()
        self.assert_legacy_unchanged()

    def test_selected_pro_entry_reaches_only_the_actual_quota_fallback_in_session(self):
        import plan
        import session
        from test_feature_integration_review import (A, B, PAIR as SESSION_PAIR, SyntheticRoom,
            MembersFixture, PreferencesFixture, complete, stream, QUOTA)
        new=self.add()
        self.r.select(new)
        self.r.enable(new,pair_scope=SESSION_PAIR,consent=True)
        runtime=self.r.runtime(SESSION_PAIR)
        self.crypt.reset_mock()
        room=SyntheticRoom([(A,"甲先核验"),(B,"乙先核验"),(A,"第三条合成文字"),
                            (B,"第四条合成文字")])
        stop=threading.Event()
        with patch.object(plan,"credential",return_value="synthetic"), \
             patch.object(plan,"request",side_effect=[complete("甲答"),complete("乙答"),stream(QUOTA)]) as primary, \
             patch.object(fb,"_request",return_value="备用答") as request, \
             patch.object(stop,"wait",side_effect=lambda _:stop.set() if room.i==4 else None):
            session.run(room,plan.Plan("fixture-primary"),session.Options("豆灵"),stop,lambda _:None,
                        members=MembersFixture(),preferences=PreferencesFixture(),fallback=runtime)
        self.assertEqual(room.sent,[("甲答","1"),("乙答","2"),("备用答","3"),("备用答","4")])
        self.assertEqual(primary.call_count,3)
        self.assertEqual(request.call_count,2)
        self.assertEqual([v.args[1] for v in request.call_args_list],["第三条合成文字","第四条合成文字"])
        for args,kwargs in (v for v in request.call_args_list):
            self.assertEqual(args[0],KEY_NEW)
            self.assertEqual(kwargs.get("model",args[3] if len(args)>3 else fb.MODEL),pr.MODELS[-1])
        self.assertEqual(self.crypt.call_count,2)
        self.assertTrue(all(v.args==(NEW_BLOB,) and v.kwargs=={"decrypt":True} for v in self.crypt.call_args_list))
        self.network.assert_not_called()
        self.assert_legacy_unchanged()

    def test_deleting_last_entry_does_not_revive_legacy_on_restart(self):
        new=self.add()
        self.r.delete(pr.LEGACY_ID)
        self.assertFalse(self.r.status().enabled)
        self.r.delete(new)
        self.assertTrue(self.path.exists())
        self.r=pr.ProviderRegistry(self.path,fb.FallbackSettings(self.legacy))
        self.assertEqual(self.r.status().entries,())
        self.assertIsNone(self.r.status().selected_id)
        self.assertFalse(self.r.status().enabled)
        self.assert_legacy_unchanged()
        self.network.assert_not_called()

    def test_corrupt_v3_never_falls_back_to_authorized_legacy(self):
        self.path.write_bytes(b"fixture-corrupt")
        with self.assertRaises(Blocked):
            pr.ProviderRegistry(self.path,fb.FallbackSettings(self.legacy)).status()
        self.assertEqual(self.path.read_bytes(),b"fixture-corrupt")
        self.assert_legacy_unchanged()
        self.crypt.assert_not_called()
        self.network.assert_not_called()


if __name__=="__main__":
    unittest.main()

