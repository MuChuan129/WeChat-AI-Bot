"""Offline checks for backup authorization revocation and metadata-only gates."""
import json
from pathlib import Path
import tempfile
import threading
import unittest
from unittest.mock import Mock, patch

from bridge import Blocked
import fallback_provider as fb
from provider_registry import ProviderRegistry

KEY = "sk-synthetic-authorization-a"
PAIR = "g:" + "a" * 64 + ":" + "b" * 64
OTHER = "g:" + "a" * 64 + ":" + "c" * 64
QUOTA = fb.ConfirmedQuotaExhausted("synthetic quota")


class FallbackRevisionTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.path = Path(self.temp.name) / "registry.json"
        self.registry = ProviderRegistry(self.path)
        def crypt(raw, decrypt=False):
            if decrypt:
                if raw != b"synthetic-cipher": raise ValueError("wrong fixture")
                return KEY.encode()
            if raw != KEY.encode(): raise ValueError("wrong fixture")
            return b"synthetic-cipher"
        self.protect = patch("provider_registry._dpapi", side_effect=crypt)
        self.crypto = self.protect.start()
        self.addCleanup(self.protect.stop)
        self.id = self.registry.add("备选", fb.MODEL, KEY)
        self.registry.enable(self.id, pair_scope=PAIR, consent=True)
        self.runtime = self.registry.runtime(PAIR)
        self.crypto.reset_mock()
        self.cancel = threading.Event()
        self.before = Mock()
        self.log = Mock()
        self.transport = patch("fallback_provider._request", return_value="合成回答")
        self.request = self.transport.start()
        self.addCleanup(self.transport.stop)

    def ask(self):
        return self.runtime.answer_after_quota(QUOTA,"一加一等于几",self.cancel,
                                                self.before,self.log,pair_scope=PAIR)

    def test_current_metadata_does_not_decrypt_or_use_network(self):
        self.assertTrue(self.runtime.authorization_current(PAIR))
        self.assertFalse(self.runtime.authorization_current(OTHER))
        self.assertFalse(self.runtime.authorization_current(None))
        self.crypto.assert_not_called()
        self.request.assert_not_called()

    def test_disable_or_reselect_invalidates_previous_adapter(self):
        self.registry.disable(revoke=False)
        self.assertFalse(self.runtime.authorization_current(PAIR))
        self.registry.activate_saved(self.id,pair_scope=PAIR)
        self.assertFalse(self.runtime.authorization_current(PAIR))
        self.assertTrue(self.registry.runtime(PAIR).authorization_current(PAIR))
        self.crypto.assert_not_called()
        self.request.assert_not_called()
        with self.assertRaises(Blocked):
            self.ask()
        self.crypto.assert_not_called()
        self.request.assert_not_called()

    def test_external_metadata_edit_same_revision_fails_closed(self):
        raw = json.loads(self.path.read_text(encoding="utf-8"))
        raw["entries"][0]["label"] = "另一备选"
        self.path.write_text(json.dumps(raw),encoding="utf-8")
        self.assertFalse(self.runtime.authorization_current(PAIR))
        self.crypto.assert_not_called()
        self.request.assert_not_called()
        with self.assertRaises(Blocked):
            self.runtime.credential_provider()
        self.crypto.assert_not_called()

    def test_corrupt_registry_is_safe_error_without_credentials(self):
        self.path.write_bytes(b'{"sensitive-test-control-marker": ')
        with self.assertRaises(Blocked) as error:
            self.runtime.authorization_current(PAIR)
        self.assertNotIn("sensitive-test-control-marker", str(error.exception))
        self.crypto.assert_not_called()
        self.request.assert_not_called()

    def test_revoke_before_key_read(self):
        self.before.side_effect = lambda: self.registry.disable()
        with self.assertRaises(Blocked):
            self.ask()
        self.crypto.assert_not_called()
        self.request.assert_not_called()

    def test_revoke_after_key_read_before_request(self):
        self.before.side_effect = [None, None]
        def current():
            if self.before.call_count == 2:
                self.registry.disable()
        def before():
            current()
        self.before.side_effect = before
        with self.assertRaises(Blocked):
            self.ask()
        self.crypto.assert_called_once_with(b"synthetic-cipher",decrypt=True)
        self.request.assert_not_called()

    def test_revoke_on_log_before_transport_still_no_network(self):
        self.log.side_effect = lambda _: self.registry.disable()
        with self.assertRaises(Blocked):
            self.ask()
        self.request.assert_not_called()

    def test_revoke_during_synthetic_response_never_returns_old_answer(self):
        def result(*args, **kwargs):
            self.registry.disable()
            return "不应返回旧合成回答"
        self.request.side_effect = result
        with self.assertRaises(Blocked):
            self.ask()
        self.request.assert_called_once()
        self.assertFalse(self.runtime.authorization_current(PAIR))
        self.crypto.assert_called_once_with(b"synthetic-cipher",decrypt=True)
        self.assertNotIn(KEY, str(self.log.call_args_list))

    def test_revoke_on_final_owner_preflight_never_returns_answer(self):
        def before():
            if self.before.call_count == 3:
                self.registry.disable()
        self.before.side_effect = before
        with self.assertRaises(Blocked):
            self.ask()
        self.request.assert_called_once()
        self.assertFalse(self.runtime.authorization_current(PAIR))

    def test_unmodified_authorized_round_and_backward_constructor(self):
        self.assertEqual(self.ask(),"合成回答")
        self.crypto.assert_called_once_with(b"synthetic-cipher",decrypt=True)
        self.request.assert_called_once()
        self.assertTrue(self.runtime.authorization_current(PAIR))
        self.crypto.assert_called_once_with(b"synthetic-cipher",decrypt=True)
        old = fb.DeepSeekFallback(enabled=True,consent=True,pair_scope=PAIR,
                                  credential_provider=Mock(return_value=KEY))
        self.assertTrue(old.authorization_current(PAIR))
        self.assertFalse(old.authorization_current(OTHER))
        self.assertFalse(fb.DeepSeekFallback().authorization_current(PAIR))
        bad = fb.DeepSeekFallback(enabled=True,consent=True,pair_scope=PAIR,
                                  authorization_check=Mock(side_effect=OSError("private diagnostic")))
        with self.assertRaises(Blocked) as error:
            bad.authorization_current(PAIR)
        self.assertNotIn("private diagnostic", str(error.exception))
