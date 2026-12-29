"""Local named DeepSeek API choices for Group Relay.

Only the two documented official model IDs are accepted:
https://api-docs.deepseek.com/api/create-chat-completion/
https://api-docs.deepseek.com/quick_start/pricing/

Credentials are protected by the current Windows user. Registry status and
migration never decrypt them. All mutations are local and atomic. A legacy
v2 single-key configuration is presented unchanged until the first explicit
registry edit; its protected bytes are copied on that edit, not transferred
or re-encrypted. The original legacy file is retained for the old version.
"""
import base64
import hashlib
from dataclasses import dataclass
import json
import os
from pathlib import Path
import re
import tempfile
import threading
import uuid

from bridge import Blocked
from fallback_provider import (
    DeepSeekFallback, FallbackSettings, MODEL, MODELS, _dpapi, _valid_pair_scope,
    _valid_secret,
)

MAX_PROVIDERS = 24
MAX_BYTES = 512 * 1024
LEGACY_ID = "legacy-deepseek"
LEGACY_LABEL = "DeepSeek（原配置）"


@dataclass(frozen=True)
class ProviderEntry:
    id: str
    label: str
    model: str
    has_key: bool
    pair_scope: str | None
    selected: bool
    enabled: bool
    legacy: bool

    @property
    def consent(self):
        return self.pair_scope is not None

    @property
    def authorized(self):
        """A locally stored pair consent exists; compare it to the current verified pair."""
        return self.consent


@dataclass(frozen=True)
class RegistryStatus:
    entries: tuple[ProviderEntry, ...] = ()
    selected_id: str | None = None
    enabled: bool = False

    @property
    def selected(self):
        return next((entry for entry in self.entries if entry.id == self.selected_id), None)


def _valid_id(value):
    return isinstance(value, str) and (
        value == LEGACY_ID or re.fullmatch(r"[a-f0-9]{32}", value) is not None)


_CREDENTIAL_LIKE_LABEL = re.compile(
    r"(?<![A-Za-z0-9])sk-[A-Za-z0-9_-]*|"
    r"(?:api[ _-]*key|token|secret|bearer)[ :=_-]+[A-Za-z0-9_-]{8,}|"
    r"[A-Za-z0-9_-]{16,}", re.I)


def _valid_label(value):
    # The persisted display label must not contain a pasted key anywhere.
    # Short readable labels (including both official model IDs) remain valid.
    return (isinstance(value, str) and value == value.strip()
            and 1 <= len(value) <= 40 and not _CREDENTIAL_LIKE_LABEL.search(value)
            and re.search(r"[\x00-\x1f\x7f-\x9f\u202a-\u202e\u2066-\u2069]|https?://", value,
                          re.I) is None)


def _check_label_secret(label, secret):
    # Defense-in-depth for newly entered values, without decrypting old keys.
    if _valid_secret(secret) and secret.casefold() in label.casefold():
        raise Blocked("模型名称中不能含 API Key，请改用普通称呼。")


def _valid_model(value):
    return isinstance(value, str) and value in MODELS


def _valid_protected(value):
    try:
        return (isinstance(value, str) and 0 < len(value) <= 32768
                and bool(base64.b64decode(value, validate=True)))
    except (ValueError, TypeError):
        return False


def _invalid_registry():
    return Blocked("备用模型列表设置无效，未启用备用请求。")


def _check_record(record):
    if (not isinstance(record, dict) or set(record) != {
            "version", "revision", "selected_id", "enabled", "entries"
    } or not isinstance(record["revision"], str)
            or re.fullmatch(r"[a-f0-9]{32}", record["revision"]) is None
            or type(record["version"]) is not int or record["version"] != 1
            or type(record["enabled"]) is not bool or not isinstance(record["entries"], list)
            or len(record["entries"]) > MAX_PROVIDERS):
        raise _invalid_registry()
    ids, labels = set(), set()
    for entry in record["entries"]:
        if (not isinstance(entry, dict) or set(entry) != {
                "id", "label", "model", "encrypted_key", "pair_scope", "legacy"
        } or not _valid_id(entry["id"]) or not _valid_label(entry["label"])
                or not _valid_model(entry["model"]) or not _valid_protected(entry["encrypted_key"])
                or (entry["pair_scope"] is not None and not _valid_pair_scope(entry["pair_scope"]))
                or type(entry["legacy"]) is not bool or entry["legacy"] != (entry["id"] == LEGACY_ID)):
            raise _invalid_registry()
        label = entry["label"].casefold()
        if entry["id"] in ids or label in labels:
            raise _invalid_registry()
        ids.add(entry["id"])
        labels.add(label)
    selected_id = record["selected_id"]
    if selected_id is not None and (not _valid_id(selected_id) or selected_id not in ids):
        raise _invalid_registry()
    if record["enabled"]:
        selected = next((e for e in record["entries"] if e["id"] == selected_id), None)
        if selected is None or not _valid_pair_scope(selected["pair_scope"]):
            raise _invalid_registry()
    return record


class ProviderRegistry:
    """One registry, one selected option and at most one enabled backup.

    Entry selection is separate from consent and never activates a different
    entry automatically. Key/model replacement revokes the changed entry's
    prior consent. New member combinations need renewed, explicit approval.
    No key, label, model-selection metadata or member fingerprint is included
    in the chat message sent to the official service.
    """
    def __init__(self, path=None, legacy=None):
        self.path = Path(path) if path is not None else (
            Path(os.getenv("LOCALAPPDATA", ".")) / os.getenv("GR_PROFILE","WeChatAIBot") / "providers.json")
        # A custom path also gets an isolated legacy sibling, not the real
        # settings directory; synthetic tests never consult real credentials.
        self.legacy = legacy if legacy is not None else FallbackSettings(
            self.path.with_name("fallback-settings.json"))
        if self.path == self.legacy.path:
            raise Blocked("备用模型列表路径不能覆盖原配置。")
        self._lock = threading.RLock()

    def _record(self):
        try:
            with self.path.open("rb") as f:
                raw = f.read(MAX_BYTES + 1)
        except FileNotFoundError:
            # Virtual, read-only migration. The file is only written when the
            # user explicitly adds/edits a choice, never just on UI inspection.
            old = self.legacy._record()
            record = {"version": 1, "selected_id": None, "enabled": False, "entries": []}
            if old["encrypted_key"] is not None:
                record["entries"].append({
                    "id": LEGACY_ID, "label": LEGACY_LABEL, "model": MODEL,
                    "encrypted_key": old["encrypted_key"], "pair_scope": old["pair_scope"],
                    "legacy": True,
                })
                record["selected_id"] = LEGACY_ID
                record["enabled"] = old["enabled"]
            # Deterministic virtual revision: no mutation/decryption is necessary
            # until the first explicit edit. Any legacy change invalidates it.
            record["revision"] = hashlib.sha256(json.dumps(
                record, sort_keys=True, separators=(",", ":")).encode("utf-8")).hexdigest()[:32]
            return _check_record(record)
        except OSError:
            raise Blocked("无法读取备用模型列表。") from None
        try:
            if len(raw) > MAX_BYTES:
                raise ValueError()
            return _check_record(json.loads(raw.decode("utf-8")))
        except (ValueError, TypeError, RecursionError):
            raise _invalid_registry() from None

    @staticmethod
    def _entry(record, entry_id):
        candidate = next((e for e in record["entries"] if e["id"] == entry_id), None)
        if candidate is None:
            raise Blocked("备用模型选项不存在，请重新选择。")
        return candidate

    @staticmethod
    def _status(record):
        selected = record["selected_id"]
        enabled = record["enabled"]
        entries = tuple(ProviderEntry(
            id=e["id"], label=e["label"], model=e["model"], has_key=True,
            pair_scope=e["pair_scope"], selected=selected == e["id"],
            enabled=enabled and selected == e["id"], legacy=e["legacy"],
        ) for e in record["entries"])
        return RegistryStatus(entries, selected, enabled)

    def status(self):
        with self._lock:
            return self._status(self._record())

    def list_entries(self):
        return self.status().entries

    def _write(self, record):
        # Old listener closures fail closed after any explicit settings edit.
        # This remains true after switching back or replacing and re-enabling.
        record["revision"] = uuid.uuid4().hex
        _check_record(record)
        payload = json.dumps(record, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        if len(payload) > MAX_BYTES:
            raise Blocked("备用模型列表过大。")
        temp = None
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            with tempfile.NamedTemporaryFile(mode="wb", dir=self.path.parent,
                                             prefix=".providers-", suffix=".new",
                                             delete=False) as f:
                temp = Path(f.name)
                f.write(payload)
                f.flush()
                os.fsync(f.fileno())
            os.replace(temp, self.path)
        except OSError:
            raise Blocked("无法保存备用模型列表。") from None
        finally:
            if temp is not None:
                try:
                    temp.unlink(missing_ok=True)
                except OSError:
                    pass
        return self._status(record)

    @staticmethod
    def _label(record, label, except_id=None):
        if isinstance(label, str):
            label = label.strip()
        if not _valid_label(label):
            raise Blocked("请填写 1–40 字的模型名称，不要填写密钥或链接。")
        if any(e["label"].casefold() == label.casefold() and e["id"] != except_id
               for e in record["entries"]):
            raise Blocked("备用模型名称已存在，请使用不同名称。")
        return label

    @staticmethod
    def _protected(secret):
        if not _valid_secret(secret):
            raise Blocked("备用模型 API Key 格式无效。")
        return base64.b64encode(_dpapi(secret.encode("ascii"))).decode("ascii")

    def add(self, label, model, secret):
        with self._lock:
            record = self._record()
            if len(record["entries"]) >= MAX_PROVIDERS:
                raise Blocked("已达到备用模型选项上限。")
            label = self._label(record, label)
            _check_label_secret(label, secret)
            if not _valid_model(model):
                raise Blocked("请选择受支持的 DeepSeek 官方模型。")
            entry_id = uuid.uuid4().hex
            record["entries"].append({
                "id": entry_id, "label": label, "model": model,
                "encrypted_key": self._protected(secret), "pair_scope": None, "legacy": False,
            })
            # Adding another key must not change the already-selected and
            # authorized backup. First choice is only selected, not enabled.
            if record["selected_id"] is None:
                record["selected_id"] = entry_id
                record["enabled"] = False
            self._write(record)
            return entry_id

    def duplicate_model(self, entry_id, label, model):
        """Explicitly add a new option using the same protected API key bytes."""
        with self._lock:
            record = self._record()
            source = self._entry(record, entry_id)
            if len(record["entries"]) >= MAX_PROVIDERS:
                raise Blocked("已达到备用模型选项上限。")
            label = self._label(record, label)
            if not _valid_model(model):
                raise Blocked("请选择受支持的 DeepSeek 官方模型。")
            new_id = uuid.uuid4().hex
            record["entries"].append({
                "id": new_id, "label": label, "model": model,
                "encrypted_key": source["encrypted_key"], "pair_scope": None, "legacy": False,
            })
            if record["selected_id"] is None:
                record["selected_id"] = new_id
                record["enabled"] = False
            self._write(record)
            return new_id

    def select(self, entry_id):
        with self._lock:
            record = self._record()
            if entry_id is not None:
                self._entry(record, entry_id)
            if record["selected_id"] != entry_id:
                record["selected_id"] = entry_id
                record["enabled"] = False
            return self._write(record)

    def rename(self, entry_id, label):
        with self._lock:
            record = self._record()
            entry = self._entry(record, entry_id)
            entry["label"] = self._label(record, label, except_id=entry_id)
            return self._write(record)

    @staticmethod
    def _revoke_entry(record, entry):
        entry["pair_scope"] = None
        if record["selected_id"] == entry["id"]:
            record["enabled"] = False

    def replace_key(self, entry_id, secret):
        with self._lock:
            record = self._record()
            entry = self._entry(record, entry_id)
            _check_label_secret(entry["label"], secret)
            entry["encrypted_key"] = self._protected(secret)
            self._revoke_entry(record, entry)
            return self._write(record)

    def change_model(self, entry_id, model):
        with self._lock:
            record = self._record()
            entry = self._entry(record, entry_id)
            if not _valid_model(model):
                raise Blocked("请选择受支持的 DeepSeek 官方模型。")
            if entry["model"] != model:
                entry["model"] = model
                self._revoke_entry(record, entry)
            return self._write(record)

    def delete(self, entry_id):
        """Delete this registry option; the untouched old-version file is not modified."""
        with self._lock:
            record = self._record()
            entry = self._entry(record, entry_id)
            record["entries"].remove(entry)
            if record["selected_id"] == entry_id:
                record["selected_id"] = None
                record["enabled"] = False
            # Persist even an empty list so an explicitly removed legacy
            # choice never reappears from the old-version file next startup.
            return self._write(record)

    def enable(self, entry_id, *, pair_scope, consent=False, renew_consent=False):
        with self._lock:
            record = self._record()
            entry = self._entry(record, entry_id)
            if record["selected_id"] != entry_id:
                raise Blocked("请先选择要启用的备用模型。")
            if consent is not True or not _valid_pair_scope(pair_scope):
                raise Blocked("请核对当前两名成员并分别确认同意备用服务和当次文字传输。")
            if type(renew_consent) is not bool:
                raise Blocked("备用模型授权状态无效。")
            if (entry["pair_scope"] is not None and entry["pair_scope"] != pair_scope
                    and not renew_consent):
                raise Blocked("成员组合已变化，必须取得当前两名成员重新同意。")
            entry["pair_scope"] = pair_scope
            record["enabled"] = True
            return self._write(record)

    def activate_saved(self, entry_id, *, pair_scope):
        """Explicitly choose and enable an already-authorized same-pair option."""
        with self._lock:
            record = self._record()
            entry = self._entry(record, entry_id)
            if not _valid_pair_scope(pair_scope) or entry["pair_scope"] != pair_scope:
                raise Blocked("当前两名成员尚未同意此选项，请重新确认。")
            record["selected_id"] = entry_id
            record["enabled"] = True
            return self._write(record)

    def disable(self, revoke=True):
        with self._lock:
            if type(revoke) is not bool:
                raise Blocked("备用模型授权状态无效。")
            record = self._record()
            record["enabled"] = False
            if revoke and record["selected_id"] is not None:
                self._entry(record, record["selected_id"])["pair_scope"] = None
            return self._write(record)

    @staticmethod
    def _record_fingerprint(record):
        # The record has only protected credential bytes. This in-memory
        # check also catches external edits that fail to advance the revision.
        return hashlib.sha256(json.dumps(record, sort_keys=True,
                                         separators=(",", ":")).encode("utf-8")).digest()

    @classmethod
    def _has_current_authorization(cls, record, entry, *, entry_id,
                                   pair_scope, model, revision, record_fingerprint):
        return (
            record["enabled"] is True and record["selected_id"] == entry_id
            and _valid_pair_scope(pair_scope) and entry["pair_scope"] == pair_scope
            and (model is None or entry["model"] == model)
            and (revision is None or record["revision"] == revision)
            and (record_fingerprint is None or
                 cls._record_fingerprint(record) == record_fingerprint)
        )

    def authorization_current(self, entry_id, *, pair_scope, model,
                              revision, record_fingerprint=None):
        """Validate selected consent metadata only. Does not call _dpapi."""
        if (not _valid_id(entry_id) or not _valid_model(model)
                or not isinstance(revision, str)
                or re.fullmatch(r"[a-f0-9]{32}", revision) is None):
            return False
        with self._lock:
            record = self._record()
            entry = next((item for item in record["entries"] if item["id"] == entry_id), None)
            return (
                entry is not None and self._has_current_authorization(
                    record, entry, entry_id=entry_id, pair_scope=pair_scope, model=model,
                    revision=revision, record_fingerprint=record_fingerprint)
            )

    def get_secret(self, entry_id, *, pair_scope, model=None, revision=None,
                   record_fingerprint=None):
        """Only the exact selected, enabled option may decrypt during a real request."""
        with self._lock:
            record = self._record()
            entry = self._entry(record, entry_id)
            if not self._has_current_authorization(
                    record, entry, entry_id=entry_id, pair_scope=pair_scope, model=model,
                    revision=revision, record_fingerprint=record_fingerprint):
                raise Blocked("备用模型未启用、成员已变化或授权已撤回。")
            try:
                secret = _dpapi(base64.b64decode(entry["encrypted_key"], validate=True),
                                decrypt=True).decode("ascii")
            except (ValueError, UnicodeError):
                raise Blocked("备用模型密钥无效，请重新配置。") from None
            if not _valid_secret(secret):
                raise Blocked("备用模型密钥无效，请重新配置。")
            return secret

    def runtime(self, pair_scope):
        """Construct an adapter for one approved current pair, without decrypting a key."""
        with self._lock:
            record = self._record()
            status = self._status(record)
            entry = status.selected
            if (entry is None or not entry.enabled or not entry.consent
                    or not _valid_pair_scope(pair_scope) or entry.pair_scope != pair_scope):
                return DeepSeekFallback()
            revision = record["revision"]
            record_fingerprint = self._record_fingerprint(record)
        # A stale listener cannot silently pick a different account/model or
        # bypass a subsequent disable/revocation in the local registry. The
        # revision also rejects an old closure if that entry is re-selected.
        return DeepSeekFallback(enabled=True, consent=True, pair_scope=pair_scope,
                                model=entry.model, credential_provider=lambda:
                                self.get_secret(entry.id, pair_scope=pair_scope,
                                                model=entry.model, revision=revision,
                                                record_fingerprint=record_fingerprint),
                                authorization_check=lambda:
                                self.authorization_current(entry.id, pair_scope=pair_scope,
                                                           model=entry.model, revision=revision,
                                                           record_fingerprint=record_fingerprint))
