"""Independent synthetic tests. The fake transport never opens a connection."""
import base64
import json
from pathlib import Path
import tempfile
import threading
import unittest
from unittest.mock import Mock, patch

import requests

from bridge import Blocked, NetworkIssue, SkipQuestion
from fallback_provider import (ConfirmedQuotaExhausted, DeepSeekFallback,
                               ENDPOINT, FallbackSettings, FallbackStatus, MODEL, MODELS, MAX_RESPONSE_BYTES)

DUMMY_KEY = "sk-synthetic-local-test-only"
QUOTA = ConfirmedQuotaExhausted("primary explicit quota")
PAIR = "g:" + "a"*64 + ":" + "b"*64
NEW_PAIR = "g:" + "a"*64 + ":" + "c"*64


def response_data(text="合成测试答案", reason="stop", **extra):
    return {"choices": [{"index": 0, "finish_reason": reason,
                         "message": {"role": "assistant", "content": text, **extra}}]}


class FakeResponse:
    def __init__(self, data=None, status=200, chunks=None):
        self.status_code = status
        self.chunks = chunks if chunks is not None else [
            json.dumps(data or response_data()).encode("utf-8")]

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def iter_content(self, chunk_size):
        yield from self.chunks


class ProviderTests(unittest.TestCase):
    def setUp(self):
        self.key = Mock(return_value=DUMMY_KEY)
        self.model = DeepSeekFallback(enabled=True, consent=True, credential_provider=self.key,
                                      pair_scope=PAIR)
        self.cancel = threading.Event()
        self.before = Mock()
        self.log = Mock()
        self.session = Mock()
        self.session.__enter__ = Mock(return_value=self.session)
        self.session.__exit__ = Mock(return_value=False)
        self.session.post.return_value = FakeResponse()
        self.patcher = patch("fallback_provider.requests.Session", return_value=self.session)
        self.transport = self.patcher.start()
        self.addCleanup(self.patcher.stop)

    def ask(self, error=QUOTA, text="一加一等于几", pair_scope=PAIR, **kwargs):
        return self.model.answer_after_quota(error, text, self.cancel,
                                             self.before, self.log, pair_scope=pair_scope, **kwargs)

    def test_default_disabled_and_missing_consent_do_not_read_key(self):
        for settings in ({}, {"enabled": True}, {"consent": True},
                         {"enabled": "true", "consent": True}):
            self.model = DeepSeekFallback(credential_provider=self.key, pair_scope=PAIR, **settings)
            with self.assertRaises(ConfirmedQuotaExhausted):
                self.ask()
        self.key.assert_not_called()
        self.transport.assert_not_called()

    def test_no_fallback_on_ambiguous_limit_auth_network_or_filter(self):
        for error in (Blocked("429"), Blocked("权限"), NetworkIssue("offline"),
                      SkipQuestion("content rejected")):
            with self.assertRaises(type(error)) as ctx:
                self.ask(error)
            self.assertIs(ctx.exception, error)
        self.key.assert_not_called()
        self.transport.assert_not_called()

    def test_missing_or_changed_pair_never_reads_key_or_calls_api(self):
        for scope in (None, NEW_PAIR, "g:"+"b"*64+":"+"a"*64, "g:"+"a"*64+":"+"a"*64):
            with self.assertRaises(ConfirmedQuotaExhausted):
                self.ask(pair_scope=scope)
        self.key.assert_not_called()
        self.transport.assert_not_called()

    def test_exact_official_request_contains_only_current_text(self):
        self.assertEqual(self.ask(), "合成测试答案")
        self.key.assert_called_once_with()
        self.session.post.assert_called_once()
        args, kw = self.session.post.call_args
        self.assertEqual(args, (ENDPOINT,))
        self.assertEqual(kw["headers"]["Authorization"], "Bearer " + DUMMY_KEY)
        self.assertEqual(self.session.trust_env, False)
        self.assertEqual(kw["allow_redirects"], False)
        self.assertTrue(kw["verify"])
        payload = kw["json"]
        self.assertEqual(payload["model"], MODEL)
        self.assertEqual(payload["safety_check"], {"level": "high"})
        self.assertEqual(payload["messages"][1], {"role": "user", "content": "一加一等于几"})
        self.assertEqual(len(payload["messages"]), 2)
        self.assertNotIn("tools", payload)
        self.assertFalse(payload["stream"])
        self.assertNotIn(DUMMY_KEY, json.dumps(payload))
        self.assertEqual(self.before.call_count, 3)
        self.assertNotIn(DUMMY_KEY, str(self.log.call_args_list))

    def test_other_official_model_retains_identical_safety_and_endpoint(self):
        pro = "deepseek-v4-pro"
        self.assertEqual(MODELS, (MODEL, pro))
        self.model = DeepSeekFallback(enabled=True, consent=True, credential_provider=self.key,
                                      pair_scope=PAIR, model=pro)
        self.assertEqual(self.ask(), "合成测试答案")
        self.session.post.assert_called_once()
        args, kw = self.session.post.call_args
        self.assertEqual(args, (ENDPOINT,))
        payload=kw["json"]
        self.assertEqual(payload["model"], pro)
        self.assertEqual(payload["thinking"], {"type":"disabled"})
        self.assertEqual(payload["safety_check"], {"level":"high"})
        self.assertEqual(payload["tool_choice"], "none")
        self.assertNotIn("tools",payload)

    def test_model_list_cannot_be_overridden_with_urls_or_unknown_model(self):
        for id in (None, "", "https://evil.invalid", "deepseek-chat", "arbitrary"):
            with self.assertRaises(Blocked):
                DeepSeekFallback(enabled=True, consent=True, credential_provider=self.key,
                                 pair_scope=PAIR, model=id)
        self.key.assert_not_called()
        self.transport.assert_not_called()

    def test_no_image_or_wrapped_identity_or_command_or_privacy_leak(self):
        for text, picture in (("看图", "data:image/jpeg;base64,fixture"),
                              ("看图", True), ('{"发言人":"甲","提问":"你好"}', None),
                              ("/记住 私人资料", None),
                              ("请看验证码", None), ("转发邮件", None),
                              ("访问https://example.invalid", None)):
            with self.assertRaises(SkipQuestion):
                self.ask(text=text, picture=picture)
        self.key.assert_not_called()
        self.transport.assert_not_called()

    def test_cancel_before_or_during_preflight_never_calls_provider(self):
        self.cancel.set()
        self.assertEqual(self.ask(), "")
        self.cancel.clear()
        self.before.side_effect = self.cancel.set
        self.assertEqual(self.ask(), "")
        self.key.assert_not_called()
        self.transport.assert_not_called()

    def test_changed_group_hard_stops_before_api(self):
        self.before.side_effect = Blocked("群变化")
        with self.assertRaises(Blocked):
            self.ask()
        self.key.assert_not_called()
        self.transport.assert_not_called()

    def test_key_failure_and_injection_do_not_call_provider(self):
        for key in (None, "foo", "sk-fixture-key\nAuthorization:evil", "sk-fixture bad spaces"):
            self.key.return_value = key
            with self.assertRaises(Blocked):
                self.ask()
        self.transport.assert_not_called()

    def test_malformed_filtered_incomplete_or_tool_answers_never_replayed(self):
        for data in (response_data("部分输出", reason="length"),
                     response_data("", reason="content_filter"),
                     response_data(refusal="blocked"),
                     response_data(tool_calls=[{"id": "fake"}]),
                     response_data("请发送密码"),
                     response_data("https://example.invalid"),
                     response_data("a" * 501),
                     {"choices": []},
                     {"error": {"message": "sensitive error details"}}):
            self.session.reset_mock()
            self.session.post.return_value = FakeResponse(data)
            with self.assertRaises(SkipQuestion):
                self.ask()
            self.session.post.assert_called_once()

    def test_refused_unauthorized_or_redirect_responses_are_not_retried(self):
        for code in (301, 400, 401, 402, 403, 429, 500):
            self.session.reset_mock()
            self.session.post.return_value = FakeResponse(status=code)
            with self.assertRaises(Blocked):
                self.ask()
            self.session.post.assert_called_once()

    def test_transport_failure_and_response_size_cap(self):
        self.session.post.side_effect = requests.ConnectionError("private details")
        with self.assertRaises(NetworkIssue) as ctx:
            self.ask()
        self.assertNotIn("private details", str(ctx.exception))
        self.session.post.assert_called_once()
        self.session.post.side_effect = None
        self.session.reset_mock()
        self.session.post.return_value = FakeResponse(chunks=[b"a"*(MAX_RESPONSE_BYTES+1)])
        with self.assertRaises(SkipQuestion):
            self.ask()
        self.session.post.assert_called_once()

    def test_cancel_after_response_discards_output(self):
        def post(*args, **kwargs):
            self.cancel.set()
            return FakeResponse()
        self.session.post.side_effect = post
        self.assertEqual(self.ask(), "")
        self.session.post.assert_called_once()


class SettingsTests(unittest.TestCase):
    def test_default_and_revocation_do_not_decrypt(self):
        with tempfile.TemporaryDirectory() as directory:
            p = Path(directory)/"settings.json"
            settings = FallbackSettings(p)
            with patch("fallback_provider._dpapi", return_value=b"ciphertext-only") as dpapi:
                self.assertEqual(settings.status(), FallbackStatus())
                dpapi.assert_not_called()
                with self.assertRaises(Blocked):
                    settings.save(enabled=True, consent=False, secret=DUMMY_KEY)
                dpapi.assert_not_called()
                self.assertEqual(settings.save(enabled=False, consent=True, secret=DUMMY_KEY,
                                               pair_scope=PAIR), FallbackStatus(False, True, True, PAIR))
                self.assertNotIn(DUMMY_KEY, p.read_text("utf-8"))
                dpapi.reset_mock()
                self.assertEqual(settings.save(enabled=True, consent=True, pair_scope=PAIR),
                                 FallbackStatus(True, True, True, PAIR))
                self.assertEqual(settings.status(), FallbackStatus(True, True, True, PAIR))
                dpapi.assert_not_called()
                dpapi.return_value = DUMMY_KEY.encode("ascii")
                self.assertEqual(settings.get_secret(pair_scope=PAIR), DUMMY_KEY)
                dpapi.assert_called_once_with(b"ciphertext-only", decrypt=True)
                dpapi.reset_mock()
                settings.save(enabled=False, consent=False)
                with self.assertRaises(Blocked):
                    settings.get_secret(pair_scope=PAIR)
                dpapi.assert_not_called()
                self.assertEqual(settings.save(enabled=False, consent=False, secret=""),
                                 FallbackStatus())

    def test_old_pair_authorization_cannot_enable_new_pair_without_fresh_consent(self):
        with tempfile.TemporaryDirectory() as directory:
            settings = FallbackSettings(Path(directory)/"settings.json")
            with patch("fallback_provider._dpapi", return_value=b"ciphertext-only") as dpapi:
                settings.save(enabled=True, consent=True, secret=DUMMY_KEY, pair_scope=PAIR)
                dpapi.reset_mock()
                for scope in (None, NEW_PAIR):
                    with self.assertRaises(Blocked):
                        settings.get_secret(pair_scope=scope)
                with self.assertRaises(Blocked):
                    settings.save(enabled=True, consent=True, pair_scope=NEW_PAIR)
                self.assertEqual(settings.status(), FallbackStatus(True,True,True,PAIR))
                self.assertEqual(settings.save(enabled=False, consent=True),
                                 FallbackStatus(False,True,True,PAIR))
                with self.assertRaises(Blocked):
                    settings.save(enabled=True, consent=True, pair_scope=None)
                self.assertEqual(settings.save(enabled=True, consent=True, pair_scope=NEW_PAIR,
                                               renew_consent=True), FallbackStatus(True,True,True,NEW_PAIR))
                with self.assertRaises(Blocked):
                    settings.get_secret(pair_scope=PAIR)
                dpapi.assert_not_called()
                dpapi.return_value=DUMMY_KEY.encode("ascii")
                self.assertEqual(settings.get_secret(pair_scope=NEW_PAIR), DUMMY_KEY)
                dpapi.assert_called_once_with(b"ciphertext-only",decrypt=True)

    def test_invalid_persisted_authorization_does_not_read_secret(self):
        with tempfile.TemporaryDirectory() as directory:
            p = Path(directory)/"settings.json"
            p.write_text(json.dumps({"version": 2, "provider": "other",
                                     "enabled": True, "consent": True, "pair_scope": PAIR,
                                     "encrypted_key": base64.b64encode(b"fixture").decode()}))
            settings = FallbackSettings(p)
            with patch("fallback_provider._dpapi") as dpapi:
                with self.assertRaises(Blocked):
                    settings.get_secret(pair_scope=PAIR)
                dpapi.assert_not_called()

    @unittest.skipUnless(__import__("os").name == "nt", "DPAPI requires Windows")
    def test_windows_dpapi_synthetic_roundtrip(self):
        with tempfile.TemporaryDirectory() as directory:
            p = Path(directory)/"settings.json"
            settings = FallbackSettings(p)
            settings.save(enabled=True, consent=True, secret=DUMMY_KEY, pair_scope=PAIR)
            self.assertNotIn(DUMMY_KEY, p.read_text("utf-8"))
            self.assertEqual(settings.get_secret(pair_scope=PAIR), DUMMY_KEY)
            settings.save(enabled=False, consent=False, secret="")
