"""No real config, API or group access. Every path and credential is synthetic."""
import base64
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch, Mock

from bridge import Blocked
from fallback_provider import FallbackSettings, MODEL, MODELS
from provider_registry import ProviderRegistry, RegistryStatus, LEGACY_ID

KEY_A = "sk-synthetic-fixture-a1"
KEY_B = "sk-synthetic-fixture-b2"
PAIR = "g:" + "a"*64 + ":" + "b"*64
NEW_PAIR = "g:" + "a"*64 + ":" + "c"*64
PRO = "deepseek-v4-pro"


class RegistryTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.directory = Path(self.temp.name)
        self.path = self.directory / "providers.json"
        self.legacy = FallbackSettings(self.directory / "fallback-settings.json")
        self.registry = ProviderRegistry(self.path, self.legacy)
        # Produce identifiable but fake protected material; no decrypt except
        # explicit get_secret calls in this fixture. Never save a plaintext key.
        self.cipher = {b"cipher-A": KEY_A.encode(), b"cipher-B": KEY_B.encode()}
        def protect(data, decrypt=False):
            if decrypt:
                return self.cipher[data]
            return next(k for k, v in self.cipher.items() if v == data)
        self.patches = [patch("provider_registry._dpapi", side_effect=protect),
                        patch("fallback_provider._dpapi", side_effect=protect)]
        self.protect, self.old_protect = (p.start() for p in self.patches)
        for p in self.patches:
            self.addCleanup(p.stop)

    def test_status_defaults_and_does_not_create_files_or_decrypt(self):
        self.assertEqual(self.registry.status(), RegistryStatus())
        self.assertFalse(self.path.exists())
        self.assertFalse(self.legacy.path.exists())
        self.protect.assert_not_called()
        self.old_protect.assert_not_called()

    def test_add_preserves_existing_choice_without_auto_activation_and_allows_same_model(self):
        a = self.registry.add("甲", MODEL, KEY_A)
        before = self.registry.status()
        self.assertEqual(before.selected_id, a)
        self.assertFalse(before.enabled)
        self.assertFalse(before.selected.consent)
        self.registry.enable(a, pair_scope=PAIR, consent=True)
        b = self.registry.add("乙", MODEL, KEY_B)
        state = self.registry.status()
        self.assertEqual(state.selected_id, a)
        self.assertTrue(state.enabled)
        self.assertEqual([e.id for e in state.entries], [a, b])
        self.assertEqual([e.enabled for e in state.entries], [True, False])
        self.assertEqual([e.authorized for e in state.entries], [True, False])
        self.assertNotIn(KEY_A, self.path.read_text("utf-8"))
        self.assertNotIn(KEY_B, self.path.read_text("utf-8"))
        self.assertEqual(ProviderRegistry(self.path, self.legacy).status(), state)
        self.protect.assert_called()

    def test_duplicate_model_reuses_protected_bytes_without_reentering_key(self):
        a = self.registry.add("甲", MODEL, KEY_A)
        self.registry.enable(a, pair_scope=PAIR, consent=True)
        self.protect.reset_mock()
        b = self.registry.duplicate_model(a, "甲 Pro", PRO)
        result = self.registry.status()
        self.assertEqual(result.selected.id, a)
        self.assertTrue(result.enabled)
        self.assertEqual(result.entries[1].id, b)
        self.assertFalse(result.entries[1].authorized)
        raw = json.loads(self.path.read_text("utf-8"))
        self.assertEqual(raw["entries"][0]["encrypted_key"], raw["entries"][1]["encrypted_key"])
        self.protect.assert_not_called()
        with self.assertRaises(Blocked):
            self.registry.activate_saved(b, pair_scope=PAIR)
        self.registry.select(b)
        self.registry.enable(b, pair_scope=PAIR, consent=True)
        self.assertEqual(self.registry.get_secret(b, pair_scope=PAIR), KEY_A)
        self.assertEqual(self.registry.runtime(PAIR).model, PRO)

    def test_select_disable_and_direct_use_saved_authorization_without_reconfiguring(self):
        a = self.registry.add("一", MODEL, KEY_A)
        b = self.registry.add("二", PRO, KEY_B)
        self.registry.enable(a, pair_scope=PAIR, consent=True)
        self.registry.select(b)
        state = self.registry.status()
        self.assertEqual(state.selected_id, b)
        self.assertFalse(state.enabled)
        self.assertTrue(state.entries[0].authorized)
        with self.assertRaises(Blocked):
            self.registry.activate_saved(b, pair_scope=PAIR)
        self.registry.enable(b, pair_scope=PAIR, consent=True)
        self.registry.activate_saved(a, pair_scope=PAIR)
        self.assertEqual(self.registry.status().selected_id, a)
        self.assertEqual([e.enabled for e in self.registry.status().entries], [True, False])
        self.protect.reset_mock()
        self.assertEqual(self.registry.get_secret(a, pair_scope=PAIR), KEY_A)
        with self.assertRaises(Blocked):
            self.registry.get_secret(b, pair_scope=PAIR)
        self.protect.assert_called_once_with(b"cipher-A", decrypt=True)
        self.registry.activate_saved(b, pair_scope=PAIR)
        self.assertEqual(self.registry.status().selected_id, b)
        self.assertEqual(self.registry.runtime(PAIR).model, PRO)

    def test_explicit_consent_and_current_pair_required_before_key_read(self):
        a = self.registry.add("模型甲", MODEL, KEY_A)
        self.protect.reset_mock()
        for scope in (None, "g:bad", PAIR):
            with self.assertRaises(Blocked):
                self.registry.enable(a, pair_scope=scope)
        with self.assertRaises(Blocked):
            self.registry.get_secret(a, pair_scope=PAIR)
        self.registry.enable(a, pair_scope=PAIR, consent=True)
        for scope in (None, NEW_PAIR, "g:"+"b"*64+":"+"a"*64):
            self.assertFalse(self.registry.runtime(scope).enabled)
            with self.assertRaises(Blocked):
                self.registry.get_secret(a, pair_scope=scope)
            with self.assertRaises(Blocked):
                self.registry.activate_saved(a, pair_scope=scope)
        with self.assertRaises(Blocked):
            self.registry.enable(a, pair_scope=NEW_PAIR, consent=True)
        self.protect.assert_not_called()
        self.registry.enable(a, pair_scope=NEW_PAIR, consent=True, renew_consent=True)
        self.assertTrue(self.registry.runtime(NEW_PAIR).enabled)
        self.assertFalse(self.registry.runtime(PAIR).enabled)
        self.assertEqual(self.registry.get_secret(a, pair_scope=NEW_PAIR), KEY_A)

    def test_rename_preserves_authorized_key_and_model_replace_revokes(self):
        a = self.registry.add("甲", MODEL, KEY_A)
        b = self.registry.add("乙", PRO, KEY_B)
        self.registry.enable(a, pair_scope=PAIR, consent=True)
        self.registry.rename(a, "我的备用")
        self.assertEqual(self.registry.status().selected.label, "我的备用")
        self.assertTrue(self.registry.status().enabled)
        self.registry.change_model(a, MODEL)  # no change, retains approval
        self.assertTrue(self.registry.status().enabled)
        self.registry.change_model(a, PRO)
        self.assertFalse(self.registry.status().enabled)
        self.assertIsNone(self.registry.status().selected.pair_scope)
        self.registry.enable(a, pair_scope=PAIR, consent=True)
        self.registry.replace_key(a, KEY_B)
        self.assertFalse(self.registry.status().enabled)
        self.assertIsNone(self.registry.status().selected.pair_scope)
        self.registry.enable(a, pair_scope=PAIR, consent=True)
        self.assertEqual(self.registry.get_secret(a, pair_scope=PAIR), KEY_B)
        self.assertEqual(self.registry.status().entries[1].id, b)

    def test_disable_revoke_and_delete_only_effect_selected_option(self):
        a = self.registry.add("甲", MODEL, KEY_A)
        b = self.registry.add("乙", PRO, KEY_B)
        self.registry.enable(a, pair_scope=PAIR, consent=True)
        self.registry.select(b)
        self.registry.enable(b, pair_scope=PAIR, consent=True)
        self.registry.disable(revoke=True)
        self.assertIsNone(self.registry.status().selected.pair_scope)
        self.registry.activate_saved(a, pair_scope=PAIR)
        self.registry.disable(revoke=False)
        self.assertEqual(self.registry.status().selected.pair_scope, PAIR)
        self.registry.activate_saved(a, pair_scope=PAIR)
        self.registry.delete(a)
        self.assertEqual(self.registry.status().selected_id, None)
        self.assertFalse(self.registry.status().enabled)
        self.assertEqual([e.id for e in self.registry.list_entries()], [b])

    def test_stale_runtime_cannot_follow_a_different_selected_or_changed_model(self):
        a = self.registry.add("甲", MODEL, KEY_A)
        b = self.registry.add("乙", PRO, KEY_B)
        self.registry.enable(a, pair_scope=PAIR, consent=True)
        old = self.registry.runtime(PAIR)
        self.protect.reset_mock()
        self.registry.select(b)
        self.registry.enable(b, pair_scope=PAIR, consent=True)
        with self.assertRaises(Blocked):
            old.credential_provider()
        self.registry.activate_saved(a, pair_scope=PAIR)
        with self.assertRaises(Blocked):
            old.credential_provider()  # switching back is still a new listener
        same_entry = self.registry.runtime(PAIR)
        self.registry.replace_key(a, KEY_B)
        self.registry.enable(a, pair_scope=PAIR, consent=True)
        with self.assertRaises(Blocked):
            same_entry.credential_provider()  # same ID/model but different key
        new = self.registry.runtime(PAIR)
        self.registry.change_model(a, PRO)
        self.registry.enable(a, pair_scope=PAIR, consent=True)
        with self.assertRaises(Blocked):
            new.credential_provider()
        self.registry.disable()
        self.assertEqual([c.kwargs.get("decrypt",False) for c in self.protect.call_args_list], [False])

    def test_invalid_name_model_and_duplicate_name_never_encrypt(self):
        a = self.registry.add("Alpha", MODEL, KEY_A)
        self.protect.reset_mock()
        for label, model, key in (("alpha", PRO, KEY_B), ("sk-fixture-leak", MODEL, KEY_A),
                                  ("名字", "https://evil.invalid", KEY_B),
                                  ("名字", MODEL, "short")):
            with self.assertRaises(Blocked):
                self.registry.add(label, model, key)
        with self.assertRaises(Blocked):
            self.registry.change_model(a, "unknown-model")
        self.protect.assert_not_called()

    def test_display_names_cannot_store_credential_like_strings(self):
        a = self.registry.add("正常选项", MODEL, KEY_A)
        self.protect.reset_mock()
        original = self.path.read_bytes()
        for label in ("名称 "+KEY_B, "sk-短测试", "备份 sk-fixture",
                      "abcdefghijklmnop", "备注 ABCD1234efgh5678",
                      "token: pretend1234", "名称 "+KEY_A):
            with self.assertRaises(Blocked):
                self.registry.add(label, MODEL, KEY_B)
            with self.assertRaises(Blocked):
                self.registry.rename(a, label)
            with self.assertRaises(Blocked):
                self.registry.duplicate_model(a, label, PRO)
        self.assertEqual(self.path.read_bytes(), original)
        self.protect.assert_not_called()
        self.registry.rename(a, PRO)  # official readable model ID remains valid
        self.assertEqual(self.registry.status().selected.label, PRO)

    def test_exact_new_key_in_label_is_rejected_even_if_shape_filter_missed_it(self):
        # Simulate a hypothetical future looser label filter; exact new secret
        # comparison still prevents writing it or authorizing a replacement.
        with patch("provider_registry._valid_label", return_value=True):
            with self.assertRaises(Blocked):
                self.registry.add("备注 "+KEY_A.upper(), MODEL, KEY_A)
            self.protect.assert_not_called()
            entry = self.registry.add("乙", MODEL, KEY_A)
            self.registry.rename(entry,"备注 "+KEY_B)
            self.protect.reset_mock()
            before=self.path.read_bytes()
            with self.assertRaises(Blocked):
                self.registry.replace_key(entry, KEY_B)
            self.assertEqual(self.path.read_bytes(),before)
            self.protect.assert_not_called()

    def test_legacy_readonly_view_then_migrate_without_decryption_or_state_change(self):
        self.legacy.save(enabled=True, consent=True, secret=KEY_A, pair_scope=PAIR)
        original = self.legacy.path.read_bytes()
        self.protect.reset_mock()
        self.old_protect.reset_mock()
        virtual = self.registry.status()
        self.assertEqual(virtual.selected_id, LEGACY_ID)
        self.assertTrue(virtual.selected.enabled)
        self.assertTrue(virtual.selected.legacy)
        self.assertEqual(virtual.selected.pair_scope, PAIR)
        self.assertFalse(self.path.exists())
        self.protect.assert_not_called()
        self.old_protect.assert_not_called()
        b = self.registry.add("我的新模型", PRO, KEY_B)
        result = self.registry.status()
        self.assertEqual(result.selected_id, LEGACY_ID)
        self.assertTrue(result.enabled)
        self.assertFalse(result.entries[1].enabled)
        payload = json.loads(self.path.read_text("utf-8"))
        self.assertEqual(payload["entries"][0]["encrypted_key"],
                         json.loads(original)["encrypted_key"])
        self.assertEqual(self.legacy.path.read_bytes(), original)
        self.old_protect.assert_not_called()
        self.protect.assert_called_once_with(KEY_B.encode("ascii"))
        self.registry.delete(LEGACY_ID)
        self.registry.delete(b)
        self.assertEqual(self.registry.list_entries(), ())
        self.assertEqual(self.legacy.path.read_bytes(), original)
        self.assertEqual(ProviderRegistry(self.path,self.legacy).status(), RegistryStatus())

    def test_legacy_disabled_remains_disabled_without_registry_write(self):
        self.legacy.save(enabled=False, consent=False, secret=KEY_A)
        self.protect.reset_mock()
        self.old_protect.reset_mock()
        state = self.registry.status()
        self.assertEqual(state.selected_id, LEGACY_ID)
        self.assertFalse(state.enabled)
        self.assertFalse(state.selected.authorized)
        with self.assertRaises(Blocked):
            self.registry.activate_saved(LEGACY_ID, pair_scope=PAIR)
        self.assertFalse(self.path.exists())
        self.protect.assert_not_called()
        self.old_protect.assert_not_called()

    def test_tampered_disallowed_model_or_authorization_fails_closed(self):
        a = self.registry.add("甲", MODEL, KEY_A)
        raw = self.path.read_bytes()
        for field, value in (("model", "other-provider"), ("pair_scope", "g:untrusted"),
                             ("encrypted_key", "bogus")):
            data = json.loads(raw)
            data["entries"][0][field] = value
            self.path.write_text(json.dumps(data), "utf-8")
            self.protect.reset_mock()
            with self.assertRaises(Blocked):
                self.registry.status()
            with self.assertRaises(Blocked):
                self.registry.get_secret(a,pair_scope=PAIR)
            self.protect.assert_not_called()
