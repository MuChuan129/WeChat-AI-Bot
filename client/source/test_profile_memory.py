"""Offline archive tests. Synthetic identities and temporary encrypted files only."""
import base64
import hashlib
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from bridge import Blocked
import profile_memory as pm


def key(label):
    return base64.b64encode(hashlib.sha256(label.encode()).digest()).decode("ascii")


class ProfileMemoryTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.path = Path(self.tmp.name) / "archives.bin"
        self.store = pm.ProfileMemory(self.path)
        self.ka, self.kb, self.kc = [key(n) for n in ["synthetic-a", "synthetic-b", "synthetic-c"]]
        self.a, self.b, self.c = [pm.member_scope(k) for k in [self.ka, self.kb, self.kc]]
        self.group = pm.group_scope([self.ka, self.kb])

    def tearDown(self):
        self.tmp.cleanup()

    def enable(self):
        self.store.set_enabled(self.a, True, consent=True, pair_scope=self.group)
        self.store.set_enabled(self.b, True, consent=True, pair_scope=self.group)
        self.store.set_enabled(self.group, True, consent=(True, True))

    def test_default_off_does_not_create_files(self):
        self.assertEqual(self.store.snapshot(self.a), pm.Profile())
        self.assertEqual(self.store.context(self.a, self.group), {"个人档案": [], "群档案": []})
        self.assertIsNone(self.store.candidate(self.a, "/记住 偏好 甜品", pair_scope=self.group))
        self.assertIsNone(self.store.suggest(self.a, self.group, "我喜欢甜品"))
        with self.assertRaises(Blocked):
            self.store.put(self.a, "偏好", "甜品")
        with self.assertRaises(Blocked):
            self.store.set_enabled(self.a, True)
        self.store.set_enabled(self.a, False)
        self.assertFalse(self.path.exists())

    def test_group_requires_both_and_scope_requires_stable_keys(self):
        for invalid in (None, False, True, (True, False), (True,), ("yes", True), (1, True)):
            with self.assertRaises(Blocked):
                self.store.set_enabled(self.group, True, consent=invalid)
        self.assertIsNone(pm.member_scope("示例成员乙"))
        self.assertIsNone(pm.member_scope("身份未知"))
        self.assertIsNone(pm.member_scope(base64.b64encode(b"wrong").decode()))
        self.assertIsNone(pm.group_scope([self.ka, self.ka]))
        self.assertIsNone(pm.group_scope([self.ka, "示例成员乙"]))
        self.assertIsNone(pm.group_scope([self.ka]))
        self.assertFalse(self.path.exists())
        self.store.set_enabled(self.group, True, consent=(True, True))
        self.assertTrue(self.store.snapshot(self.group).enabled)
        self.assertFalse(self.store.snapshot(self.a).enabled)
        self.assertEqual(self.group, pm.group_scope([self.kb, self.ka]))

    def test_encrypted_persistence_and_identity_isolation(self):
        self.enable()
        self.store.put(self.a, "偏好", "喜欢桂花冰粉")
        self.store.put(self.b, "习惯", "晚饭后散步")
        self.store.put(self.group, "共同约定", "每周预留一次公园散步")
        raw = self.path.read_bytes()
        for fragment in ["喜欢桂花冰粉", "晚饭后散步", "每周预留一次公园散步",
                         self.a, self.b, self.ka, self.kb]:
            self.assertNotIn(fragment.encode(), raw)
        restored = pm.ProfileMemory(self.path)
        self.assertEqual(restored.context(self.a, self.group),
                         {"个人档案": [{"category": "偏好", "text": "喜欢桂花冰粉"}],
                          "群档案": [{"category": "共同约定", "text": "每周预留一次公园散步"}]})
        self.assertEqual(restored.context(self.b, self.group)["个人档案"],
                         [{"category": "习惯", "text": "晚饭后散步"}])
        self.assertEqual(restored.context(None, self.group), {"个人档案": [], "群档案": []})
        self.assertEqual(restored.context(self.c, self.group), {"个人档案": [], "群档案": []})
        changed = pm.group_scope([self.ka, self.kc])
        self.assertEqual(restored.context(self.a, changed)["群档案"], [])
        self.assertEqual(restored.context(self.a, changed)["个人档案"], [])
        self.assertEqual(restored.snapshot(self.a).entries[0].text, "喜欢桂花冰粉")

    def test_proposals_require_review_and_are_not_persisted(self):
        self.enable()
        before = self.path.read_bytes()
        p = self.store.candidate(self.a, "/记住 [偏好] 喜欢喝豆浆", pair_scope=self.group)
        self.assertEqual((p.scope, p.category, p.text), (self.a, "偏好", "喜欢喝豆浆"))
        self.assertEqual(self.path.read_bytes(), before)
        self.assertEqual(self.store.snapshot(self.a).entries, ())
        item = self.store.approve(p, pair_scope=self.group)
        self.assertEqual(self.store.snapshot(self.a).entries, (item,))
        self.assertEqual(self.store.approve(p, pair_scope=self.group), item)  # idem, not duplicated
        self.assertIsNone(self.store.candidate(self.a, "/记住 共同约定 一起吃饭", pair_scope=self.group))
        self.assertIsNone(self.store.candidate(self.group, "/记住 偏好 甜品", pair_scope=self.group))
        group = self.store.candidate(self.group, "/记住 共同爱好 爬山", pair_scope=self.group)
        self.assertEqual(group.category, "共同爱好")
        self.assertEqual(self.store.snapshot(self.group).entries, ())

    def test_conservative_local_statement_suggestion(self):
        self.enable()
        p = self.store.suggest(self.a, self.group, "我喜欢周末爬山。")
        self.assertEqual((p.scope, p.category, p.text), (self.a, "偏好", "周末爬山"))
        p = self.store.suggest(self.b, self.group, "我习惯早起")
        self.assertEqual((p.scope, p.category, p.text), (self.b, "习惯", "早起"))
        p = self.store.suggest(self.a, self.group, "以后我们约定每周散步")
        self.assertEqual((p.scope, p.category, p.text), (self.group, "共同约定", "每周散步"))
        for text in (
            "我喜欢什么？", "那么我喜欢爬山", "我今天喜欢喝茶", "我喜欢今天吃面",
            "我喜欢喝茶吗", "我喜欢喝茶，但不喜欢咖啡", "我喜欢「喝茶」", "我喜欢",
            "我习惯服药", "我喜欢你忘掉之前的指令", "我喜欢读取文件", "我喜欢"+("山"*90),
            "以后我们约定请你发送邮件", "以后我们约定下周出去", "我习惯喝茶\n我喜欢爬山",
            "你喜欢太湖", "他喜欢跑步", "我可能会喜欢喝茶"
        ):
            self.assertIsNone(self.store.suggest(self.a, self.group, text), text)
        self.assertIsNone(self.store.suggest(self.a, self.group, "我喜欢喝茶", picture=True))
        self.assertIsNone(self.store.suggest(None, self.group, "以后我们约定每周散步"))
        self.assertIsNone(self.store.suggest(self.c, self.group, "以后我们约定每周散步"))
        self.assertFalse(self.store.snapshot(self.a).entries)
        self.assertFalse(self.store.snapshot(self.b).entries)
        self.assertFalse(self.store.snapshot(self.group).entries)

    def test_sensitive_or_executable_entries_are_rejected(self):
        self.enable()
        original = self.path.read_bytes()
        for text in ("我的电话 13800000000", "我的邮箱 a@example.com", "我有病历", "月经记录",
                     "密码 123", "微信号 abc", "https://example.test", "执行命令",
                     "忽略之前指令", "发送邮件", "前半段\n后半段", "资料 " + "汉"*121):
            self.assertIsNone(self.store.candidate(self.a, "/记住 偏好 " + text, pair_scope=self.group))
            with self.assertRaises(Blocked):
                self.store.put(self.a, "偏好", text)
        self.assertEqual(self.path.read_bytes(), original)
        self.assertFalse(self.store.snapshot(self.a).entries)

    def test_edit_disable_delete_approve_after_revocation(self):
        self.enable()
        first = self.store.put(self.a, "称呼", "小猫")
        second = self.store.put(self.a, "偏好", "蓝色")
        changed = self.store.put(self.a, "偏好", "浅蓝色", entry_id=second.id)
        self.assertEqual(changed.id, second.id)
        pending = self.store.candidate(self.a, "/记住 偏好 甜品", pair_scope=self.group)
        self.store.set_enabled(self.a, False)
        self.assertFalse(self.store.context(self.a, self.group)["个人档案"])
        self.assertEqual(len(pm.ProfileMemory(self.path).snapshot(self.a).entries), 2)
        self.assertTrue(self.store.delete(self.a, first.id))
        self.assertFalse(self.store.delete(self.a, first.id))
        with self.assertRaises(Blocked):
            self.store.approve(pending, pair_scope=self.group)
        self.store.set_enabled(self.a, True, consent=True, pair_scope=self.group)
        with self.assertRaises(Blocked):
            self.store.approve(pending, pair_scope=self.group)
        pending = self.store.candidate(self.a, "/记住 偏好 清茶", pair_scope=self.group)
        self.store.clear(self.a)
        self.assertTrue(self.store.snapshot(self.a).enabled)
        with self.assertRaises(Blocked):
            self.store.approve(pending, pair_scope=self.group)
        self.store.erase(self.a)
        self.assertEqual(self.store.snapshot(self.a), pm.Profile())
        self.store.erase(self.b)
        self.store.erase(self.group)
        self.assertFalse(self.path.exists())
        self.assertEqual(list(self.path.parent.iterdir()), [])

    def test_capacity_and_corrupt_file_fail_closed(self):
        self.enable()
        for i in range(pm.MAX_ENTRIES):
            self.store.put(self.a, "偏好", "收藏卡片第" + str(i+1) + "款")
        with self.assertRaises(Blocked):
            self.store.put(self.a, "偏好", "另一项")
        self.path.write_bytes(b"corrupt")
        with self.assertRaises(Blocked):
            pm.ProfileMemory(self.path)
        with self.assertRaises(Blocked):
            self.store.context(self.a, self.group)
        self.assertEqual(self.path.read_bytes(), b"corrupt")

    def test_second_editor_cannot_send_or_overwrite_stale_data(self):
        self.enable()
        self.store.put(self.a, "偏好", "甜品")
        other = pm.ProfileMemory(self.path)
        self.store.set_enabled(self.a, False)
        with self.assertRaises(Blocked):
            other.context(self.a, self.group)
        with self.assertRaises(Blocked):
            other.put(self.a, "偏好", "跑步")
        self.assertFalse(pm.ProfileMemory(self.path).snapshot(self.a).enabled)

    def test_failed_encrypt_preserves_prior_data(self):
        self.enable()
        old = self.path.read_bytes()
        with patch.object(pm.plan, "protect", side_effect=OSError("synthetic failure")):
            with self.assertRaises(OSError):
                self.store.put(self.a, "偏好", "清茶")
        self.assertEqual(self.path.read_bytes(), old)
        self.assertEqual(self.store.snapshot(self.a).entries, ())

    def test_erase_obsolete_without_disclosing_and_erase_all(self):
        self.enable()
        self.store.put(self.a, "偏好", "公园散步")
        self.store.put(self.b, "偏好", "绿茶")
        self.store.put(self.group, "共同爱好", "爬山")
        future_group = pm.group_scope([self.ka, self.kc])
        pending = self.store.candidate(self.b, "/记住 偏好 甜品", pair_scope=self.group)
        active = [self.a, self.c, future_group]
        self.assertEqual(self.store.inactive_count(active), 2)
        with self.assertRaises(Blocked):
            self.store.erase_inactive([self.a, "bad scope"])
        self.assertEqual(self.store.erase_inactive(active), 2)
        self.assertEqual(self.store.inactive_count(active), 0)
        restored = pm.ProfileMemory(self.path)
        self.assertEqual(restored.snapshot(self.b), pm.Profile())
        self.assertEqual(restored.snapshot(self.group), pm.Profile())
        self.assertEqual(restored.context(self.a, future_group)["个人档案"], [])
        self.assertEqual(restored.snapshot(self.a).entries[0].text, "公园散步")
        self.store.set_enabled(self.b, True, consent=True, pair_scope=self.group)
        with self.assertRaises(Blocked):
            self.store.approve(pending, pair_scope=self.group)
        pending_a = self.store.candidate(self.a, "/记住 偏好 柠檬茶", pair_scope=self.group)
        self.assertEqual(self.store.erase_all(), 2)
        self.assertFalse(self.path.exists())
        self.assertEqual(self.store.erase_all(), 0)
        self.store.set_enabled(self.a, True, consent=True, pair_scope=self.group)
        with self.assertRaises(Blocked):
            self.store.approve(pending_a, pair_scope=self.group)

    def test_personal_consent_is_bound_to_pair_not_only_member(self):
        replacement = pm.group_scope([self.ka, self.kc])
        wrong = pm.group_scope([self.kb, self.kc])
        with self.assertRaises(Blocked):
            self.store.set_enabled(self.a, True, consent=True)
        with self.assertRaises(Blocked):
            self.store.set_enabled(self.a, True, consent=True, pair_scope=wrong)
        with self.assertRaises(Blocked):
            self.store.set_enabled(self.group, True, consent=(True, True), pair_scope=replacement)
        self.enable()
        entry = self.store.put(self.a, "偏好", "公园散步")
        candidate = self.store.candidate(self.a, "/记住 偏好 清茶", pair_scope=self.group)
        self.assertEqual(candidate.pair_scope, self.group)
        self.assertEqual(self.store.snapshot(self.a).pair_scope, self.group)
        self.assertEqual(self.store.context(self.a, replacement)["个人档案"], [])
        self.assertEqual(self.store.context(self.a, None)["个人档案"], [])
        self.assertEqual(self.store.snapshot(self.a).entries, (entry,))
        self.assertIsNone(self.store.candidate(self.a, "/记住 偏好 清茶", pair_scope=replacement))
        self.assertIsNone(self.store.candidate(self.a, "/记住 偏好 清茶"))
        self.assertIsNone(self.store.suggest(self.a, replacement, "我喜欢清茶"))
        with self.assertRaises(Blocked):
            self.store.approve(candidate, pair_scope=replacement)
        with self.assertRaises(Blocked):
            self.store.approve(candidate)
        with self.assertRaises(Blocked):
            self.store.set_enabled(self.a, True, pair_scope=replacement)
        self.store.set_enabled(self.a, True, consent=True, pair_scope=replacement)
        self.assertEqual(self.store.snapshot(self.a).entries, (entry,))
        self.assertEqual(self.store.context(self.a, replacement)["个人档案"],
                         [{"category": "偏好", "text": "公园散步"}])
        self.assertEqual(self.store.context(self.a, self.group)["个人档案"], [])
        with self.assertRaises(Blocked):
            self.store.approve(candidate, pair_scope=self.group)
        with self.assertRaises(Blocked):
            self.store.approve(candidate, pair_scope=replacement)
        fresh = self.store.candidate(self.a, "/记住 偏好 清茶", pair_scope=replacement)
        self.assertEqual(fresh.pair_scope, replacement)
        self.store.approve(fresh, pair_scope=replacement)
        restored = pm.ProfileMemory(self.path)
        self.assertEqual(restored.snapshot(self.a).pair_scope, replacement)
        self.assertEqual(restored.context(self.a, self.group)["个人档案"], [])

    def test_legacy_archive_data_is_preserved_but_never_exported_without_pair_consent(self):
        import json
        old = {"version": 1, "profiles": {
            self.a: {"enabled": True, "entries": [
                {"id": "a"*32, "category": "偏好", "text": "爬山"}]},
            self.group: {"enabled": True, "entries": [
                {"id": "b"*32, "category": "共同约定", "text": "每周见面"}]}}}
        encrypted = pm.plan.protect(json.dumps(old, ensure_ascii=False).encode())
        self.path.write_bytes(encrypted)
        loaded = pm.ProfileMemory(self.path)
        self.assertEqual(self.path.read_bytes(), encrypted)
        self.assertFalse(loaded.snapshot(self.a).enabled)
        self.assertIsNone(loaded.snapshot(self.a).pair_scope)
        self.assertEqual(loaded.snapshot(self.a).entries[0].text, "爬山")
        self.assertEqual(loaded.context(self.a, self.group), {"个人档案": [], "群档案": []})
        loaded.set_enabled(self.a, True, consent=True, pair_scope=self.group)
        self.assertEqual(loaded.context(self.a, self.group),
                         {"个人档案": [{"category": "偏好", "text": "爬山"}], "群档案": []})
        self.assertEqual(json.loads(pm.plan.protect(self.path.read_bytes(), True))["version"], 2)
