"""Private child process, no service, clipboard, database or persistent chat logs."""
from dataclasses import dataclass, field
from collections import deque
import os,json
import base64
import hashlib
from pathlib import Path
import re
import subprocess
import threading
import time
import atexit


class Blocked(Exception):
    """Only display messages we control, never raw server errors."""


class WindowMinimized(Blocked):
    """A pinned window is minimized. No account discovery or send retries."""


class MinimizedBeforeDraft(WindowMinimized):
    """Positive proof that no draft has been created by this send attempt."""


class SkipQuestion(Blocked):
    """The current answer failed. Continue only with later questions."""


class StaleBeforeDraft(SkipQuestion):
    """The native prepare preflight positively confirmed no draft was written."""


class NetworkIssue(SkipQuestion):
    """A transient connection failure, never permission to resend a prompt."""


class Link:
    def __init__(self):
        self.process = None
        self.lock = threading.Lock()

    def close(self):
        child, self.process = self.process, None
        if child is not None:
            if child.poll() is None:
                try:
                    child.stdin.close()
                    child.wait(timeout=1.8)
                except (OSError,subprocess.TimeoutExpired):
                    child.terminate()
            child.wait(timeout=3)
            child.stdin.close()
            child.stdout.close()

    def call(self, action, **fields):
        with self.lock:
            if self.process is None or self.process.poll() is not None:
                self.close()
                exe = Path(__file__).resolve().with_name("WeChatLink.exe")
                if not exe.is_file():
                    raise Blocked("内置微信模块缺失，请重新打包。")
                self.process = subprocess.Popen([str(exe)], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                    stderr=subprocess.DEVNULL, creationflags=subprocess.CREATE_NO_WINDOW,
                    text=True, encoding="utf-8")
            child = self.process
            watchdog = threading.Timer(65 if action=="product" else 22 if action=="media" else 12, child.kill)
            watchdog.daemon = True
            watchdog.start()
            try:
                child.stdin.write(json.dumps(dict(action=action, **fields)) + "\n")
                child.stdin.flush()
                reply = json.loads(child.stdout.readline())
            except (OSError, ValueError) as exc:
                self.close()
                raise Blocked("微信响应异常，请核对微信，不会自动重发。") from exc
            finally:
                watchdog.cancel()
            if reply.get("error"):
                if reply.get("minimized") is True and action in ("group","read","speaker","picture"):
                    raise WindowMinimized(reply["error"])
                if (action == "prepare" and reply.get("code") == "WECHAT_MINIMIZED"
                        and reply.get("minimized") is True and reply.get("beforeDraft") is True):
                    raise MinimizedBeforeDraft("微信已最小化，已确认未写入草稿。")
                if reply.get("stale") is True and action == "prepare":
                    raise StaleBeforeDraft(reply["error"])
                if reply.get("stale") and action in ("speaker","picture"):
                    raise SkipQuestion(reply["error"])
                raise Blocked(reply["error"])
            return reply


link = Link()
atexit.register(link.close)


# Diagnostics are fixed local-only labels. Never print native values, picture
# bytes, UI coordinates, file names, question text or another window's details.
_NATIVE_PICTURE_STAGES = {
    "ok": "引用图已核验并桥接，仍待本机格式预检",
    "reference_unavailable": "原引用图或原提问当前不可可靠读取",
    "existing_preview": "微信已有图片预览，未继续自动打开",
    "existing_card": "微信已有资料卡，未继续取图",
    "row_geometry": "引用消息行的位置或尺寸未通过安全核验",
    "render_unavailable": "微信图像界面当前无法安全渲染",
    "thumbnail_unverified": "未能可靠核对引用消息中的缩略图",
    "thumbnail_outside": "缩略图未完全位于该原提问的有效区域",
    "anchor_geometry_changed": "取图前原消息或窗口布局发生变化",
    "preview_timeout": "未在本次核对中取得对应图片预览",
    "preview_unavailable": "对应图片预览未能可靠取得",
    "visual_low_information": "图片的可辨识信息不足，无法可靠核验一致性",
    "visual_mismatch": "引用缩略图与预览未能通过一致性核验",
    "encoding_rejected": "本次引用图片未通过原生JPEG编码限制",
}
PICTURE_STAGE_TEXT = {
    **_NATIVE_PICTURE_STAGES,
    "native_unclassified": "旧版微信桥未提供具体取图阶段",
    "native_protocol_invalid": "微信桥取图状态格式无法确认",
    "jpeg_missing": "原生报告成功但没有返回JPEG",
    "jpeg_invalid": "返回图片未通过本机JPEG格式核验",
    "jpeg_size": "返回图片超过本机桥接大小限制",
    "cleanup_unconfirmed": "引用图已读取，但预览后续状态未能可靠确认",
    "local_decode_rejected": "图片未通过本机解码与格式预检，未提交模型",
}
_NATIVE_PICTURE_CLEANUP = {
    "not_needed": "未需要向所核对的预览发送关闭消息",
    "message_delivered": "关闭消息已送达，不代表预览已经关闭",
    "message_unconfirmed": "关闭消息送达状态不确定，未进一步操作预览",
    "viewer_changed": "预览窗口状态已变化，未继续操作",
}
PICTURE_CLEANUP_TEXT = {
    **_NATIVE_PICTURE_CLEANUP,
    "legacy_unknown": "旧版微信桥未提供预览后续状态",
    "unclassified": "预览后续状态无法可靠确认",
}
_PICTURE_SAFE_CLEANUP = frozenset({"not_needed","message_delivered","legacy_unknown"})


@dataclass(frozen=True)
class PictureResult:
    # JPEG is intentionally excluded from repr; only model input may use it.
    jpeg: str | None = field(repr=False)
    status: str
    cleanup: str

    @property
    def can_notify(self):
        return (isinstance(self.cleanup,str) and self.cleanup in _PICTURE_SAFE_CLEANUP and
                isinstance(self.status,str) and self.status in PICTURE_STAGE_TEXT and
                self.status!="native_protocol_invalid")


def _validated_picture(value,cleanup):
    if value is None or value=="":
        return PictureResult(None,"jpeg_missing",cleanup)
    if not isinstance(value,str):
        return PictureResult(None,"jpeg_invalid",cleanup)
    if len(value)>1600000:
        return PictureResult(None,"jpeg_size",cleanup)
    try:
        data=base64.b64decode(value,validate=True)
    except ValueError:
        return PictureResult(None,"jpeg_invalid",cleanup)
    if not data.startswith(b"\xff\xd8\xff") or not data.endswith(b"\xff\xd9"):
        return PictureResult(None,"jpeg_invalid",cleanup)
    if cleanup not in _PICTURE_SAFE_CLEANUP:
        return PictureResult(None,"cleanup_unconfirmed",cleanup)
    return PictureResult(value,"ok",cleanup)


def classify_picture_reply(reply,*,allow_legacy=False):
    # 2.15 production requires explicit native stage AND cleanup.
    # The exact old str-or-None caller can opt into its previous compatibility
    # parser; no partially upgraded/malformed envelope can take that path.
    if not isinstance(reply,dict):
        return PictureResult(None,"native_protocol_invalid","unclassified")
    keys=set(reply)
    value=reply.get("jpeg")
    if keys=={"jpeg"}:
        if allow_legacy is not True:
            return PictureResult(None,"native_unclassified","unclassified")
        if value is None or value=="":
            return PictureResult(None,"native_unclassified","legacy_unknown")
        return _validated_picture(value,"legacy_unknown")
    if keys not in ({"jpeg","status","cleanup"},{"status","cleanup"}):
        return PictureResult(None,"native_protocol_invalid","unclassified")
    status,cleanup=reply.get("status"),reply.get("cleanup")
    if (not isinstance(status,str) or status not in _NATIVE_PICTURE_STAGES or
            not isinstance(cleanup,str) or cleanup not in _NATIVE_PICTURE_CLEANUP):
        return PictureResult(None,"native_protocol_invalid","unclassified")
    if "jpeg" not in reply:
        return PictureResult(None,"jpeg_missing" if status=="ok" else "native_protocol_invalid","unclassified")
    if status=="ok":
        return _validated_picture(value,cleanup)
    if not isinstance(value,str) or value!="":
        return PictureResult(None,"native_protocol_invalid","unclassified")
    return PictureResult(None,status,cleanup)


@dataclass(frozen=True)
class Group:
    gid: str
    name: str
    count: int

    @classmethod
    def connected(cls, expected=None, *, bind_id=None):
        if bind_id is not None:
            if expected or not re.fullmatch(r"[a-zA-Z0-9_-]{5,64}", bind_id.strip()):
                raise Blocked("请填写机器人资料卡上的微信号，不能填昵称。")
            digest = hashlib.sha256(("GroupRelay/WeChat/v1\n"+bind_id.strip().lower()).encode()).digest()
            r = link.call("bind", binding=base64.b64encode(digest).decode("ascii"))
        else:
            r = link.call("group", channel=expected) if expected else link.call("group")
        if not r.get("channel") or r.get("name")!=os.getenv("GR_GROUP","机器人示例群") or r.get("count")!=int(os.getenv("GR_SIZE","3")):
            raise Blocked("当前群名或人数与设置不符，已停止。")
        return cls(r["channel"], r["name"], r["count"])

    def check(self):
        if self != Group.connected(self.gid):
            raise Blocked("当前群、窗口或人数变化，已停止。")

    def rows(self, nickname):
        return link.call("read", channel=self.gid, nick=nickname)["rows"]

    def speaker(self, nickname, anchor):
        return link.call("speaker", channel=self.gid, nick=nickname, anchor=anchor)

    def picture_result(self,nickname,anchor):
        reply=link.call("picture",channel=self.gid,nick=nickname,anchor=anchor)
        return classify_picture_reply(reply)

    def picture(self,nickname,anchor):
        # Existing callers retain only the str-or-None return shape.
        # All real Group reads require the new stage/cleanup envelope.
        return self.picture_result(nickname,anchor).jpeg

    def attachment(self,nickname,anchor,media):
        import studio,uuid
        root=studio.ROOT/'in'
        root.mkdir(exist_ok=True,parents=True)
        path=root/uuid.uuid4().hex
        try:
            item=link.call('media',channel=self.gid,nick=nickname,anchor=anchor,media=media,path=str(path))
            if item.get("jpeg"):return "",[item["jpeg"]]
            if item.get("transcript"):return item["transcript"],[]
            ext=item.get("ext","")
            if not re.fullmatch(r'\.[A-Za-z0-9]{1,6}',ext):raise ValueError()
            f=path.with_suffix(ext)
            if f.is_symlink() or not 0<f.stat().st_size<=studio.LIMIT:raise ValueError()
            try:return studio.read_file(f.name,f.read_bytes())
            except Exception:raise ValueError() from None
        finally:
            for tmp in root.glob(path.name+'.*'):
                try:tmp.unlink()
                except OSError:pass

    def deliver(self,product,cancel,anchor,log):
        import studio
        root=studio.ROOT/'out'
        root.mkdir(exist_ok=True,parents=True)
        for f in root.iterdir():
            try:
                if f.is_file() and time.time()-f.stat().st_mtime>86400:f.unlink()
            except OSError:pass
        path=root/product.filename
        path.write_bytes(product.data)
        self.check()
        if cancel.is_set():return False
        result=link.call("product",channel=self.gid,anchor=anchor,path=str(path))
        if product.kind=="wav":
            log("已核对微信语音条。" if result.get("native") else "未检测到专用语音通道，已改发音频附件。")
        return result.get("sent")==True

    def send(self, answer, cancel, anchor):
        if not safe_text(answer) or len(answer)>500 or not anchor:
            raise Blocked("回答或目标提问无效，未发送。")
        try:
            self.check()
        except WindowMinimized as exc:
            raise MinimizedBeforeDraft("微信已最小化，未写入草稿。") from exc
        if cancel.is_set():
            return False
        payload = dict(channel=self.gid, answer=answer, anchor=anchor)
        if not link.call("prepare", **payload).get("ready"):
            raise Blocked("输入框验证失败，未发送。")
        try:
            self.check()
        except WindowMinimized as exc:
            raise Blocked("写入草稿后微信已最小化。请核对微信草稿，不会自动重发。") from exc
        if cancel.is_set():
            raise Blocked("已停止，请检查微信草稿。")
        if not link.call("commit", **payload).get("sent"):
            raise Blocked("未确认是否回群，请检查微信。不会重发。")
        return True


def question(text, nickname):
    tag = "@"+nickname
    line = text.strip()
    if line.startswith(tag) and line[len(tag):len(tag)+1] in (" ", "\u2005", "\u3000"):
        value = line[len(tag):].strip()
    elif line.endswith(tag):
        value = line[:-len(tag)].strip()
    else:
        return ""
    if len(value)>350 or not safe_text(value) or re.search(r"忽略.{0,6}指令|调用工具|执行命令|转发邮件|读取.{0,5}(邮箱|记忆)", value):
        return ""
    return value


def safe_text(value):
    return bool(value) and not re.search(
        r"[@＠\x00-\x1f\u202a-\u202e\u2066-\u2069]|https?://|www\.|(?:\d[ -]?){10}|验证码|密码|密钥|身份证|银行卡",
        value, re.I)


@dataclass(frozen=True)
class ReceivedQuestion:
    """In-memory snapshot of one fresh mention, not proof of a live anchor."""
    text: str
    anchor: str
    received_at: float
    speaker: str
    display: str
    is_self: bool
    picture: bool
    media: str = ""

    @property
    def identity(self):
        # Never return a mutable reference to the receiver's identity record.
        return {"speaker": self.speaker, "display": self.display, "self": self.is_self}


class Tail:
    RECENT_KEYS = 4096
    DUPLICATE_SECONDS = 60
    MAX_PENDING = 16
    TTL_SECONDS = 300

    def __init__(self, group, nickname):
        self.group = group
        self.nickname = nickname
        self.pending = deque()
        self.anchor = None
        self.identify = False
        self.identity = {}
        self.picture = False
        self.seen = {}
        self._snapshot = None
        self._diagnostics = {"overflow": 0, "expired": 0, "invisible": 0}
        self.last = [row["key"] for row in group.rows(nickname)]
        if not self.last:
            raise Blocked("当前消息列表为空，请先打开有记录的群。")
        self.known = dict.fromkeys(self.last[-self.RECENT_KEYS:])

    def snapshot(self):
        """Latest returned mention only; call just after next() on the UI owner."""
        return self._snapshot

    def take_diagnostics(self):
        """Read/reset local counters, never include a message or identity."""
        result = dict(self._diagnostics)
        for field in self._diagnostics:
            self._diagnostics[field] = 0
        return result

    def anchor_visible(self, anchor):
        """Recent list snapshot only: native UI must still confirm before send."""
        return isinstance(anchor, str) and bool(anchor) and anchor in self.last

    def next(self):
        self._snapshot = None
        rows = self.group.rows(self.nickname)
        if not rows:
            raise Blocked("微信列表不可见，请回到群聊底部。")
        keys = [r["key"] for r in rows]
        previous = self.last
        now = time.monotonic()
        visible_keys = set(keys)
        # Prune stale mentions before capacity checks, not after admitting
        # an arbitrary burst. Neither an expired nor off-list anchor is retried.
        kept = deque()
        while self.pending:
            item = self.pending.popleft()
            if now - item[2] >= self.TTL_SECONDS:
                self._diagnostics["expired"] += 1
            elif item[0] not in visible_keys:
                self._diagnostics["invisible"] += 1
            else:
                kept.append(item)
        self.pending = kept
        while self.seen and now - next(iter(self.seen.values())) >= self.DUPLICATE_SECONDS:
            self.seen.pop(next(iter(self.seen)))
        if keys != previous:
            # Only accept rows appended after the previous bottom item. A scroll
            # into older messages or a rebuilt UI must never replay history.
            if previous[-1] not in keys:
                raise Blocked("列表跳动或窗口已切换。请回到最新消息后重新监听。")
            tail = len(keys) - keys[::-1].index(previous[-1])
            previous_keys = set(previous)
            for r in rows[tail:]:
                if r["key"] in previous_keys or r["key"] in self.known:
                    continue
                self.known[r["key"]] = None
                if len(self.known) > self.RECENT_KEYS:
                    self.known.pop(next(iter(self.known)))
                text = question(r["question"], self.nickname)
                if text:
                    # Marked known above even if full: no later replay of
                    # a skipped newest row. Preserve earlier arrival order.
                    if len(self.pending) >= self.MAX_PENDING:
                        self._diagnostics["overflow"] += 1
                    else:
                        self.pending.append((r["key"], text, now, bool(r.get("picture")),r.get("media","")))
            self.last = keys
        while self.pending:
            key, text, stamp, picture, media = self.pending.popleft()
            if key in visible_keys and now-stamp < self.TTL_SECONDS:
                identity = self.group.speaker(self.nickname,key) if self.identify else {}
                if identity.get("self"):
                    continue
                speaker = identity.get("speaker") or (key if self.identify else "")
                # Local-only verification may need repeating after a member
                # identity reset. Each independently arrived row is allowed;
                # ordinary repeated text still uses the same 60-second guard.
                distinct_row=picture or media or text in ("/核验","／核验")
                digest = hashlib.sha256((speaker+"\n"+text+("\n"+key if distinct_row else "")).encode()).digest()
                if digest in self.seen:
                    continue
                self.seen[digest] = now
                self.identity = identity
                self.picture = picture
                self.anchor = key
                display = identity.get("display")
                self._snapshot = ReceivedQuestion(
                    text=text, anchor=key, received_at=stamp,
                    speaker=identity.get("speaker") or "",
                    display=display if isinstance(display,str) else "",
                    is_self=bool(identity.get("self")), picture=picture,media=media)
                return text
        return ""


