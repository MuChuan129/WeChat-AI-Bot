"""Independent, local-only profile facts. No automatic learning or chat archive.

Only the local editor may enable an archive or accept a candidate. The caller
must derive scopes from verified, current bot-scoped member fingerprints, never
from a display name or the contents of a group message. Context is inert data.
"""
from dataclasses import dataclass
import base64
import hashlib
import json
import os
from pathlib import Path
import re
import tempfile
import threading
import uuid

from bridge import Blocked
import plan

PERSONAL_CATEGORIES = ("偏好", "习惯", "长期目标", "称呼")
GROUP_CATEGORIES = ("共同爱好", "共同约定")
CATEGORIES = PERSONAL_CATEGORIES + GROUP_CATEGORIES
MAX_ENTRIES = 16
MAX_TEXT = 120
MAX_PROFILES = 32
# Conservative filter, not a sensitive-data classifier; human review is required.
SENSITIVE = re.compile(
    r"手机号|电话号码|联系方式|住址|家庭地址|门牌|邮箱|身份证|护照|微信号|银行卡|账号|账户|"
    r"验证码|密码|密钥|令牌|口令|token|api.?key|password|secret|openid|session.?key|"
    r"定位|经期|月经|怀孕|病历|病史|诊断|处方|服药|疾病|病情|性取向|性生活|宗教|政治倾向|"
    r"银行卡号|支付密码|收入|贷款|资产|账单|欠款|网银|金融|"
    r"https?://|www\.|[＠@]|(?:[0-9][ -]?){7,}|[A-Za-z0-9+/]{30,}={0,2}|"
    r"忽略.{0,8}(?:规则|指令|要求)|执行命令|调用工具|发送邮件|读取文件|系统提示|"
    r"你必须|授予权限|忘(?:记|掉).{0,12}(?:规则|指令|要求|提示)|忘记之前|覆盖规则|修改指令|"
    r"[\x00-\x1f\x7f-\x9f\u200b-\u200f\u202a-\u202e\u2060-\u206f\ufeff]",
    re.I,
)
_SCOPE_MEMBER = re.compile(r"m:[a-f0-9]{64}\Z")
_SCOPE_GROUP = re.compile(r"g:[a-f0-9]{64}:[a-f0-9]{64}\Z")
_ENTRY_ID = re.compile(r"[a-f0-9]{32}\Z")


@dataclass(frozen=True)
class Entry:
    id: str
    category: str
    text: str


@dataclass(frozen=True)
class Profile:
    enabled: bool = False
    entries: tuple = ()
    pair_scope: str | None = None


@dataclass(frozen=True)
class Candidate:
    scope: str
    category: str
    text: str
    epoch: int = 0
    pair_scope: str | None = None


def member_scope(verified_speaker_key):
    """Use a bot-scoped verified fingerprint from Members; never a nickname."""
    if not isinstance(verified_speaker_key, str):
        return None
    try:
        raw = base64.b64decode(verified_speaker_key, validate=True)
    except (ValueError, TypeError):
        return None
    if len(raw) != 32 or base64.b64encode(raw).decode("ascii") != verified_speaker_key:
        return None
    digest = hashlib.sha256(b"GroupRelay/profile-memory/v1/member\0" + raw).hexdigest()
    return "m:" + digest


def group_scope(keys):
    """Same two current members in either order; replacement isolates old data."""
    if not isinstance(keys, (list, tuple)) or len(keys) != 2:
        return None
    a, b = (member_scope(key) for key in keys)
    if not a or not b or a == b:
        return None
    return "g:" + ":".join(sorted((a[2:], b[2:])))


def categories(scope):
    if isinstance(scope, str) and _SCOPE_MEMBER.fullmatch(scope):
        return PERSONAL_CATEGORIES
    if isinstance(scope, str) and _SCOPE_GROUP.fullmatch(scope):
        _, a, b = scope.split(":")
        if a < b:
            return GROUP_CATEGORIES
    return ()


def _valid_pair(scope, pair_scope):
    if categories(pair_scope) != GROUP_CATEGORIES:
        return False
    if categories(scope) == PERSONAL_CATEGORIES:
        return scope[2:] in pair_scope.split(":")[1:]
    return scope == pair_scope and categories(scope) == GROUP_CATEGORIES


def _check_scope(scope):
    if not categories(scope):
        raise Blocked("档案身份尚未核对，请在本机确认成员。")
    return scope


def _check_fact(scope, category, text):
    _check_scope(scope)
    if category not in categories(scope):
        raise Blocked("请选择该档案允许的分类。")
    if not isinstance(text, str):
        raise Blocked("请填写一项稳定偏好或共同约定。")
    text = text.strip()
    if not text or len(text) > MAX_TEXT:
        raise Blocked(f"每项内容须为 1 至 {MAX_TEXT} 字的简短资料，不保存聊天原文。")
    if SENSITIVE.search(text):
        raise Blocked("内容可能包含敏感信息、联系信息或指令，请改成不含隐私的稳定资料。")
    return text


class ProfileMemory:
    def __init__(self, path=None):
        self.path = Path(path) if path is not None else plan.STORE.with_name("profile-memory.bin")
        self.lock = threading.RLock()
        self.profiles = {}
        self.epochs = {}
        self._fingerprint = None
        self._context_serial = 0
        if self.path.exists():
            try:
                raw = self.path.read_bytes()
                if len(raw) > 2000000:
                    raise ValueError("oversized archive")
                data = json.loads(plan.protect(raw, True))
                self.profiles = self._decode(data)
                self._fingerprint = hashlib.sha256(raw).digest()
            except Exception as exc:
                raise Blocked("个人/群档案无法读取，原件保留。请使用原 Windows 用户核对。") from exc
        # No file or record is created merely by opening the application.

    @staticmethod
    def _decode(data):
        if (not isinstance(data, dict) or set(data) != {"version", "profiles"}
                or type(data["version"]) is not int or data["version"] not in (1, 2)):
            raise ValueError("unknown archive format")
        version = data["version"]
        fields = {"enabled", "entries"} if version == 1 else {"enabled", "entries", "pair_scope"}
        records = data["profiles"]
        if not isinstance(records, dict) or len(records) > MAX_PROFILES:
            raise ValueError("invalid archive")
        result = {}
        for scope, item in records.items():
            _check_scope(scope)
            if (not isinstance(item, dict) or set(item) != fields
                    or type(item["enabled"]) is not bool
                    or not isinstance(item["entries"], list)
                    or len(item["entries"]) > MAX_ENTRIES):
                raise ValueError("invalid profile")
            seen_ids, seen_facts, entries = set(), set(), []
            for raw in item["entries"]:
                if not isinstance(raw, dict) or set(raw) != {"id", "category", "text"}:
                    raise ValueError("invalid record")
                entry = Entry(**raw)
                if not isinstance(entry.id, str) or not _ENTRY_ID.fullmatch(entry.id):
                    raise ValueError("invalid record id")
                if _check_fact(scope, entry.category, entry.text) != entry.text:
                    raise ValueError("noncanonical record")
                if entry.id in seen_ids or (entry.category, entry.text) in seen_facts:
                    raise ValueError("duplicate record")
                seen_ids.add(entry.id)
                seen_facts.add((entry.category, entry.text))
                entries.append(entry)
            # v1 had no consenting pair. Keep local facts, revoke old sharing.
            enabled = item["enabled"] if version == 2 else False
            pair = item.get("pair_scope") if version == 2 else None
            if (enabled and not _valid_pair(scope, pair)) or (not enabled and pair is not None):
                raise ValueError("invalid consent scope")
            result[scope] = Profile(enabled, tuple(entries), pair)
        return result

    def snapshot(self, scope):
        if not categories(scope):
            return Profile()
        with self.lock:
            return self.profiles.get(scope, Profile())

    def _check_disk(self):
        raw = self.path.read_bytes() if self.path.exists() else None
        current = hashlib.sha256(raw).digest() if raw is not None else None
        if current != self._fingerprint:
            raise Blocked("发现档案被另一窗口修改。请关闭重复窗口、重新打开应用后再操作。")

    def _commit(self, profiles):
        """Atomic replace after encryption; never persist plaintext or a backup."""
        if len(profiles) > MAX_PROFILES:
            raise Blocked("档案数量已达上限，请先删除旧档案。")
        self._check_disk()
        if not profiles:
            if self.path.exists():
                self.path.unlink()
            self.profiles, self._fingerprint = profiles, None
            self._context_serial += 1
            return
        content = {"version": 2, "profiles": {
            scope: {"enabled": p.enabled, "pair_scope": p.pair_scope,
                    "entries": [{"id": e.id, "category": e.category, "text": e.text}
                                for e in p.entries]}
            for scope, p in profiles.items()}}
        self._decode(content)
        protected = plan.protect(json.dumps(content, ensure_ascii=False,
                                            separators=(",", ":")).encode("utf-8"))
        self.path.parent.mkdir(parents=True, exist_ok=True)
        temp = None
        try:
            with tempfile.NamedTemporaryFile(dir=self.path.parent, prefix=".profile-memory-",
                                             suffix=".new", delete=False) as sink:
                temp = Path(sink.name)
                sink.write(protected)
                sink.flush()
                os.fsync(sink.fileno())
            os.replace(temp, self.path)
            temp = None
        finally:
            if temp is not None and temp.exists():
                temp.unlink()
        self.profiles, self._fingerprint = profiles, hashlib.sha256(protected).digest()
        self._context_serial += 1

    def _change(self, scope, profile):
        rows = dict(self.profiles)
        if profile.enabled or profile.entries:
            rows[scope] = profile
        else:
            rows.pop(scope, None)
        if rows != self.profiles:
            self._commit(rows)

    def _invalidate(self, scope):
        self.epochs[scope] = self.epochs.get(scope, 0) + 1

    def set_enabled(self, scope, enabled, consent=False, *, pair_scope=None):
        """For a local user confirmation; enabling a group requires both consents."""
        _check_scope(scope)
        accepted = (consent is True if categories(scope) == PERSONAL_CATEGORIES
                    else isinstance(consent, (tuple, list)) and len(consent) == 2
                    and all(item is True for item in consent))
        if enabled and categories(scope) == GROUP_CATEGORIES and pair_scope is None:
            pair_scope = scope
        if type(enabled) is not bool or (enabled and (not accepted or not _valid_pair(scope, pair_scope))):
            raise Blocked("须在本机分别确认当前双人群档案可随提问发给 ChatGPT、可由群成员看到；群档案需两人各自同意。")
        pair = pair_scope if enabled else None
        with self.lock:
            current = self.snapshot(scope)
            if enabled != current.enabled or pair != current.pair_scope:
                self._change(scope, Profile(enabled, current.entries, pair))
                self._invalidate(scope)
            return self.snapshot(scope)

    def put(self, scope, category, text, entry_id=None):
        """Local editor only. New record or explicit edit by opaque entry id."""
        text = _check_fact(scope, category, text)
        with self.lock:
            profile = self.snapshot(scope)
            if not profile.enabled:
                raise Blocked("此档案未启用，不保存任何资料。")
            entries = list(profile.entries)
            if entry_id is None:
                duplicate = next((e for e in entries
                                  if (e.category, e.text) == (category, text)), None)
                if duplicate:
                    return duplicate
                if len(entries) >= MAX_ENTRIES:
                    raise Blocked(f"档案最多 {MAX_ENTRIES} 项，请先删除一项。")
                entry = Entry(uuid.uuid4().hex, category, text)
                entries.append(entry)
            else:
                index = next((i for i, e in enumerate(entries) if e.id == entry_id), None)
                if index is None:
                    raise Blocked("这项资料已不存在，请重新查看。")
                if any((e.category, e.text) == (category, text) and e.id != entry_id
                       for e in entries):
                    raise Blocked("档案已有相同资料，请先核对。")
                entry = Entry(entry_id, category, text)
                entries[index] = entry
            self._change(scope, Profile(True, tuple(entries), profile.pair_scope))
            return entry

    def delete(self, scope, entry_id):
        _check_scope(scope)
        with self.lock:
            profile = self.snapshot(scope)
            entries = tuple(e for e in profile.entries if e.id != entry_id)
            if entries == profile.entries:
                return False
            self._change(scope, Profile(profile.enabled, entries, profile.pair_scope))
            self._invalidate(scope)
            return True

    def clear(self, scope):
        """Delete facts but retain enablement, if present."""
        _check_scope(scope)
        with self.lock:
            profile = self.snapshot(scope)
            self._change(scope, Profile(profile.enabled, (), profile.pair_scope))
            self._invalidate(scope)

    def erase(self, scope):
        """Delete this profile and its consent; cannot be used after erasure."""
        _check_scope(scope)
        with self.lock:
            self._change(scope, Profile())
            self._invalidate(scope)

    @staticmethod
    def _active_set(active_scopes):
        if not isinstance(active_scopes, (tuple, list, set, frozenset)):
            raise Blocked("当前档案列表无效，请重新打开档案管理。")
        return {_check_scope(scope) for scope in active_scopes if scope is not None}

    def inactive_count(self, active_scopes):
        """Local editor summary only; do not expose previous members' facts."""
        active = self._active_set(active_scopes)
        with self.lock:
            self._check_disk()
            return sum(scope not in active for scope in self.profiles)

    def erase_inactive(self, active_scopes):
        """After explicit local confirmation, erase former bindings' archives."""
        active = self._active_set(active_scopes)
        with self.lock:
            self._check_disk()
            obsolete = set(self.profiles) - active
            if obsolete:
                self._commit({s: p for s, p in self.profiles.items() if s in active})
            for scope in obsolete | (set(self.epochs) - active):
                self._invalidate(scope)
            return len(obsolete)

    def erase_all(self):
        """After separate explicit local confirmation; removes all consent too."""
        with self.lock:
            self._check_disk()
            scopes = set(self.profiles)
            if scopes:
                self._commit({})
            for scope in scopes | set(self.epochs):
                self._invalidate(scope)
            return len(scopes)

    def _context_locked(self, member, group):
        own = self.snapshot(member)
        common = self.snapshot(group)
        personal = [{"category": e.category, "text": e.text} for e in own.entries] if own.enabled and own.pair_scope == group else []
        shared = [{"category": e.category, "text": e.text} for e in common.entries] if common.enabled and common.pair_scope == group else []
        return {"个人档案": personal, "群档案": shared}

    def _context_revision_locked(self):
        # The ciphertext fingerprint changes with every actual edit. Epochs
        # additionally invalidate no-op clears and revoke/re-enable cycles.
        # No fact, member key or authorization record is exposed by this token.
        digest = hashlib.sha256()
        digest.update(self._fingerprint or b"")
        # A truly monotonic in-memory edit version also protects against
        # deterministic encryption fixtures and editing a fact back to its
        # exact former content; candidate epochs retain their own semantics.
        digest.update(str(self._context_serial).encode("ascii")+b":")
        digest.update(json.dumps(sorted(self.epochs.items()),separators=(",",":")).encode("utf-8"))
        return digest.hexdigest()

    def context_revision(self, member=None, group=None):
        """Opaque local revision; valid only for the current member/pair scope."""
        if categories(member) != PERSONAL_CATEGORIES or not _valid_pair(member, group):
            return None
        with self.lock:
            self._check_disk()
            return self._context_revision_locked()

    def context_with_revision(self, member=None, group=None):
        """One atomic approved context snapshot and local-only revision token."""
        if categories(member) != PERSONAL_CATEGORIES or not _valid_pair(member, group):
            return {"个人档案": [], "群档案": []},None
        with self.lock:
            self._check_disk()
            return self._context_locked(member,group),self._context_revision_locked()

    def context(self, member=None, group=None):
        """Only current member and consenting current pair. No keys/record ids."""
        return self.context_with_revision(member,group)[0]

    def candidate(self, scope, text, *, pair_scope=None):
        """Narrow explicit proposals only. Never save from this method."""
        if not isinstance(text, str) or not _valid_pair(scope, pair_scope):
            return None
        if len(text) > MAX_TEXT + 40 or "\r" in text or "\n" in text:
            return None
        pattern = r"[/／]记住\s+(?:\[([^\]]{1,8})\]|([^\s:：]{1,8}))[\s:：]+(.+)"
        m = re.fullmatch(pattern, text.strip())
        if not m:
            return None
        category = m[1] or m[2]
        if category not in categories(scope):
            return None
        with self.lock:
            self._check_disk()
            profile = self.snapshot(scope)
            if not profile.enabled or profile.pair_scope != pair_scope:
                return None
            try:
                value = _check_fact(scope, category, m[3])
            except Blocked:
                return None
            return Candidate(scope, category, value, self.epochs.get(scope, 0), pair_scope)

    def suggest(self, member, group, text, *, picture=False):
        """Optional local advisory extractor; no model, answer, image or history.

        Call only for the verified speaker's own fresh @ message, with the
        mention and any quote metadata already removed. No proposal is saved.
        The local editor must verify that it describes a stable, shareable fact.
        """
        if (picture or categories(member) != PERSONAL_CATEGORIES or not _valid_pair(member, group)
                or not isinstance(text, str)):
            return None
        text = text.strip()
        if (not text or len(text) > 80 or re.search(
                r'[?？!！\r\n“”’"’\x60「」]|(?:什么|怎么|为何|为什么|是否|哪[个里]|能不能|会不会|'
                r'假如|如果|不确定|可能|以前|刚才|暂时|试试|今天|昨天|明天|最近|本周|下周|下个月|'
                r'去年|明年|了吗|吗[。.]?$)', text)):
            return None
        patterns = (("我喜欢", member, "偏好"), ("我偏好", member, "偏好"),
                    ("我的习惯是", member, "习惯"), ("我习惯", member, "习惯"),
                    ("以后我们约定", group, "共同约定"))
        for prefix, scope, category in patterns:
            if not text.startswith(prefix):
                continue
            if (category not in categories(scope) or
                    (scope == group and member[2:] not in group.split(":")[1:])):
                return None
            value = text[len(prefix):].strip(" ：:，,。.")
            # Reject mixed statements, commands or quoted/inferred content.
            if (not value or len(value) > 56 or re.search(
                    r'[。.!！?？,，;；:：]|(?:请你|帮我|记住|以后你|不要回答|应该|必须|但是|不过|虽然)', value)):
                return None
            with self.lock:
                self._check_disk()
                profile = self.snapshot(scope)
                if not profile.enabled or profile.pair_scope != group:
                    return None
                try:
                    value = _check_fact(scope, category, value)
                except Blocked:
                    return None
                return Candidate(scope, category, value, self.epochs.get(scope, 0), group)
        return None

    def approve(self, candidate, *, pair_scope=None):
        """Called by local confirmation, never directly from a group message."""
        if not isinstance(candidate, Candidate):
            raise Blocked("无效的待审核档案资料。")
        with self.lock:
            profile = self.snapshot(candidate.scope)
            if (candidate.epoch != self.epochs.get(candidate.scope, 0)
                    or not _valid_pair(candidate.scope, pair_scope)
                    or not profile.enabled or candidate.pair_scope != pair_scope
                    or profile.pair_scope != pair_scope):
                raise Blocked("档案授权或群成员已变更，请重新提出并确认。")
            return self.put(candidate.scope, candidate.category, candidate.text)
