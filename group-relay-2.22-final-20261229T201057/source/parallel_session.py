"""One serial UI owner plus bounded independent model generation.

Only the owner calls Group, Tail, Members or Conversation methods. Worker
closures contain one immutable request snapshot and a scheduler preflight.
The only group write is the ordered head's Group.send.
"""
from collections import deque
from dataclasses import dataclass, replace
import hashlib
import json
import re
import time
import threading

from bridge import (Blocked, Tail, SkipQuestion, NetworkIssue, WindowMinimized,
                    MinimizedBeforeDraft, StaleBeforeDraft, PictureResult,
                    PICTURE_STAGE_TEXT, PICTURE_CLEANUP_TEXT)
from preferences import command
from members import UNKNOWN
from plan import PictureRejected
from image_input import LocalImageError
import studio
import research,desktop_jobs
from bridge import safe_text
from profile_memory import member_scope, group_scope
from parallel_scheduler import ParallelScheduler, LocalImageBeforeAdmission

POLL_INTERVAL=.55
BURST_INTERVAL=.12
LOOP_WAIT=.08
TTL=300
BACKOFF=8
MIN_SEND_GAP=.45
LOCAL_PICTURE_MISSING="本次未能安全确认引用图片，未传给模型"
LOCAL_PICTURE_REJECTED="主模型服务未接受本次图片请求，未自动重试"
_PICTURE_NOTICES={
    "reference_missing": LOCAL_PICTURE_MISSING,
    "model_rejected": LOCAL_PICTURE_REJECTED,
}
# Stopping a listener discards its answers immediately, but an already
# admitted HTTPS request may outlive it. Prevent a new run from adding
# another worker pool while those physical requests are still in flight.
_run_lock=threading.Lock()
_live_scheduler=None
_run_active=False


def has_inflight_work():
    """A manual one-shot model action cannot overlap a listener or its drain."""
    with _run_lock:
        return bool(_run_active or (_live_scheduler is not None and _live_scheduler.running_count))


def _claim_run(scheduler):
    global _live_scheduler,_run_active
    with _run_lock:
        if _run_active or (_live_scheduler is not None and _live_scheduler.running_count):
            raise Blocked("上一轮已提交的模型请求仍在结束，请稍后重新开始监听。")
        _live_scheduler=scheduler
        _run_active=True


def _release_run(scheduler):
    global _live_scheduler,_run_active
    with _run_lock:
        if _live_scheduler is scheduler:
            _run_active=False
            if scheduler.running_count==0:
                _live_scheduler=None


# A conservative local admission hint, not semantic reasoning. Explicit
# references, images, unknown authors and every same-person dependency are
# serialized. Independent cross-person turns see only confirmed history.
_REF=re.compile(r"刚才|刚刚|上文|上述|上面|前面|上一|上一题|前一|前题|这个|那个|这条|那条|这件|那件|"
                r"它|他|她|对方|继续|接着|再问|再说|再解释|再来|然后|之前|你说|你刚|前述|同样|其中|"
                r"这句|那句|刚说|刚问|刚回答|另一位|另一人|双方|成员[甲乙]|"
                r"根据.*回答|结合.*回答|我的上|以前的回答|第[一二三123]个|follow.up|previous answer|"
                r"\b(?:that|it|he|she|they|continue|again|above|previous)\b",re.I)
_SELF_CONTAINED=re.compile(r"[?？]|什么|如何|怎么|为什么|多少|几|计算|等于|解释|翻译|介绍|推荐|请问|"
                           r"告诉我|写一|列出|比较|你好|\b(?:hello|hi|calculate|explain|translate|define|"
                           r"what|how|why|who)\b|(?:\d\s*[-+*/×÷=]\s*\d)",re.I)


def question_dependency(text, speaker_key, picture=False):
    """Return verified same-author lane or None, a global ordering barrier."""
    if (picture or not isinstance(text,str) or not member_scope(speaker_key)
            or _REF.search(text) or not _SELF_CONTAINED.search(text)):
        return None
    return speaker_key


@dataclass(frozen=True)
class Incoming:
    text: str
    anchor: str
    received_at: float
    speaker: str
    speaker_key: str
    local_display: str
    is_self: bool
    picture: bool
    verified_pair_at_receive: object = None
    verified_epoch_at_receive: int = -1
    history_epoch_at_receive: int = -1
    media: str = ""

    @property
    def identity(self):
        return {"speaker":self.speaker_key,"display":self.local_display,"self":self.is_self}


@dataclass(frozen=True)
class Prepared:
    question: Incoming
    route: str
    prompt: str
    own: object = None
    pair: object = None
    profile_context: object = None
    style: object = None
    preference_version: object = None
    history_used: bool = False
    profile_stamp: object = None
    public_only: bool = False


@dataclass(frozen=True)
class Generated:
    answer: str
    remember: bool
    restricted: bool
    notice: str | None = None
    product: object = None
    cache: tuple = ()
    findings: object = None
    action: object = None


@dataclass(frozen=True)
class _RecentTurn:
    speaker_key: str
    alias: str
    prompt: str
    answer: str
    same_author_only: bool = False
    profile_stamp: object = None


class ConfirmedHistory:
    """RAM only, serial owner only, and never an independent fallback input."""
    _SHARED_REFERENCE=re.compile(r"对方|另一位|另一人|你们|我们|大家|两位|两个人|双方|群里|成员[甲乙]|"
                                 r"(?<!其)[他她](?:刚才|刚刚|之前|说|问|提|答)")
    _PREVIOUS_REFERENCE=re.compile(r"刚才|刚刚|上一(?:轮|条|题|个)|上文|上述|上面|前面|之前|前述|"
                                   r"你(?:说|答)|(?:说|问|回复|回答|解释)的|刚(?:说|问|答)|那句|这句")

    def __init__(self,prefs):
        self.prefs=prefs
        self.turns=deque(maxlen=10)
        self.preference_generation=-1
        self.epoch=0
        self.scope=None
        self.seen=set()
        self.profile_revision=None

    @staticmethod
    def _keys(keys):
        if not isinstance(keys,(list,tuple)) or not 0<len(keys)<=2:
            return ()
        if any(not member_scope(key) for key in keys) or len(set(keys))!=len(keys):
            return ()
        return tuple(sorted(keys))

    def reset(self,scope=None):
        self.turns.clear()
        self.seen.clear()
        self.scope=scope
        self.epoch+=1
        self.profile_revision=None

    def sync(self,keys,identity_epoch):
        scope=(identity_epoch,self._keys(keys))
        if scope!=self.scope:
            self.reset(scope)
        style,generation=self.prefs.snapshot()
        if self.preference_generation!=generation:
            self.turns.clear()
            self.preference_generation=generation
        while len(self.turns)>style.depth:
            self.turns.popleft()
        return style,generation,scope[1]

    @staticmethod
    def _eligible(job,keys):
        return (not job.is_self and job.speaker not in (None,"",UNKNOWN)
                and job.speaker_key in keys and bool(member_scope(job.speaker_key)))

    def observe(self,job,keys,identity_epoch):
        _,_,keys=self.sync(keys,identity_epoch)
        if not self._eligible(job,keys):
            # An unidentified or unexpectedly changed member separates epochs;
            # no earlier history may be transferred across this uncertainty.
            self.reset(self.scope)
            return -1
        self.seen.add(job.speaker_key)
        return self.epoch

    def current(self,job,keys,identity_epoch):
        _,_,keys=self.sync(keys,identity_epoch)
        return (job.history_epoch_at_receive==self.epoch and
                self._eligible(job,keys) and job.speaker_key in self.seen)

    def note_profile_revision(self,revision):
        if revision!=self.profile_revision:
            self.turns=deque((t for t in self.turns if t.profile_stamp is None),maxlen=10)
            self.profile_revision=revision

    def context(self,job,keys,identity_epoch,profile_stamp=None,profile_revision=None):
        style,version,keys=self.sync(keys,identity_epoch)
        self.note_profile_revision(profile_revision)
        if not self.current(job,keys,identity_epoch) or not style.depth:
            return (style,()),version
        # Drop mismatched private archive-derived turns for this author.
        # Never retain them awaiting a later re-enable or re-edit.
        self.turns=deque((t for t in self.turns if t.profile_stamp is None or
                         t.speaker_key!=job.speaker_key or t.profile_stamp==profile_stamp),maxlen=10)
        own=[t for t in self.turns if t.speaker_key==job.speaker_key and
             (t.profile_stamp is None or (profile_stamp is not None and t.profile_stamp==profile_stamp))]
        shared=len(keys)==2 and self.seen==set(keys)
        # A cross-member request must clearly refer both to earlier public
        # dialogue and to the other person/group. Generic pronouns ("他是谁")
        # or phrases like "其他方法" must never disclose another member's turns.
        prior=bool(self._PREVIOUS_REFERENCE.search(job.text))
        refers_other=(bool(self._SHARED_REFERENCE.search(job.text)) or
            any(t.speaker_key!=job.speaker_key and len(t.alias)>=2 and t.alias in job.text
                for t in self.turns))
        if shared and prior and refers_other:
            # Include only public ordinary turns from others; private archive
            # and local picture notices remain available to the original author.
            own_ids={id(t) for t in own}
            eligible=[t for t in self.turns if id(t) in own_ids or
                      (t.speaker_key!=job.speaker_key and not t.same_author_only and t.profile_stamp is None)]
        else:
            eligible=own
        return (style,tuple((t.prompt,t.answer) for t in eligible[-style.depth:])),version

    def remember(self,job,prompt,answer,notice,keys,identity_epoch,style_snapshot,
                 profile_stamp=None):
        style,version,_=self.sync(keys,identity_epoch)
        # A setting/epoch changed after the request: no stale scoped record.
        if (style_snapshot!=(style,version) or not style.depth or
                not self.current(job,keys,identity_epoch)):
            return False
        if notice is not None:
            # Never send the unread/quoted picture or its actual question into
            # later context. This is a typed, already-confirmed local event,
            # not a synthetic quotation attributed to the user.
            expected=_PICTURE_NOTICES.get(notice)
            if not expected or answer!=style.finish(expected) or not job.picture:
                return False
            prompt=json.dumps({"发言人":job.speaker,
                "本机事件":"该成员发起引用图片提问，机器人已回群发送下列固定状态提示。此事件不是用户原话，不含图片内容或原提问。"},ensure_ascii=False)
        elif job.picture:
            # Even a successful image answer can encode private visual facts.
            return False
        if profile_stamp is not None:
            # Only an exact in-epoch approved snapshot can authorize reuse.
            if (notice is not None or len(keys)!=2 or self.seen!=set(keys)
                    or profile_stamp[2]!=self.profile_revision):
                return False
        self.turns.append(_RecentTurn(job.speaker_key,job.speaker,prompt,answer,
                          notice is not None or profile_stamp is not None,profile_stamp))
        while len(self.turns)>style.depth:
            self.turns.popleft()
        return True


def run(group, provider, options, cancel, log, *,
        tail_factory=Tail, preferences=None, propose=None, members=None,
        profiles=None, profile_propose=None, fallback=None,
        scheduler_factory=ParallelScheduler, max_workers=2, min_send_gap=MIN_SEND_GAP):
    if not options.nickname or len(options.nickname)>40 or "@" in options.nickname:
        raise Blocked("请填写不带 @ 的机器人群昵称。")
    if not isinstance(min_send_gap,(int,float)) or not 0<=min_send_gap<=5:
        raise Blocked("并行发送节奏设置无效。")
    scheduler=scheduler_factory(cancel,max_workers=max_workers,max_pending=8,ttl=TTL)
    memory=ConfirmedHistory(preferences) if preferences is not None else None
    tail=None
    prepared={}
    sources={}
    seen_members=set()
    observed_pair=None
    identity_epoch=0
    checked=False
    paused=False
    held=None
    next_check=0.0
    next_poll=0.0
    next_send_at=0.0
    backoff_until=0.0
    quota_logged=False
    pressure_logged=False

    def confirm_group():
        if cancel.is_set():
            raise SkipQuestion("监听已结束。")
        group.check()

    def current_keys():
        if members is None:
            return []
        return [r.get("key") for r in members.snapshot() if r.get("key")]

    def scopes(identity,note=False):
        nonlocal observed_pair,identity_epoch
        if members is None or not isinstance(identity,dict) or identity.get("self"):
            return None,None
        key=identity.get("speaker")
        keys=current_keys()
        pair=group_scope(keys)
        if observed_pair!=pair and note:
            seen_members.clear()
            observed_pair=pair
            identity_epoch+=1
        if not pair or not key or key not in keys or not member_scope(key):
            if note and seen_members:
                seen_members.clear()
                identity_epoch+=1
                log("本轮成员核验重置：当前身份或成员组合待核对。")
            return None,None
        if note and key not in seen_members:
            seen_members.add(key)
            log(f"本轮成员核验：{len(seen_members)}/2；两位成员可各发一次 @{options.nickname} /核验（只在本机确认，不调用模型）。")
        if observed_pair!=pair or seen_members!=set(keys):
            return None,None
        return member_scope(key),pair

    def check_age(job):
        if time.monotonic()-job.received_at>=TTL:
            raise SkipQuestion("提问已等待超过五分钟，已丢弃，不补发。")

    def check_anchor(job):
        check_age(job)
        visible=getattr(tail,"anchor_visible",None)
        if callable(visible) and not visible(job.anchor):
            raise StaleBeforeDraft("原提问已不在最近一次可见列表，未提交或回群。")

    def check_member(job):
        # UNKNOWN is still permitted as a primary-only anonymous, serial
        # question. An identified sender whose local binding changes is not.
        if job.speaker not in (None,"",UNKNOWN) and (
                not job.speaker_key or job.speaker_key not in current_keys()):
            raise SkipQuestion("原提问成员绑定已变化，本题取消。")

    def ensure_backup(job,own,pair):
        if fallback is None or not fallback.enabled or not fallback.consent:
            raise Blocked("ChatGPT 已确认用量限制；当前备用未启用或授权不匹配，监听已停止。")
        if not own or not pair or scopes(job.identity)!=(own,pair):
            raise SkipQuestion("备用服务暂未获本轮核验：请两位已绑定成员在原群各发一次新 @（可发 /核验）。")
        # Do not turn older queued messages into backup traffic after a
        # later identity check or identity reset. Only newly received questions
        # in the fully verified epoch are eligible for this independent API.
        if job.verified_pair_at_receive!=pair or job.verified_epoch_at_receive!=identity_epoch:
            raise SkipQuestion("本题接收时尚未完成当前核验或身份已重置，未转备用；核验2/2后请发新的纯文字提问。")
        current=getattr(fallback,"authorization_current",None)
        if callable(current) and current(pair) is not True:
            raise Blocked("备用模型授权或所选项已变化，已停止，不发送。")
        if not callable(current) and getattr(fallback,"pair_scope",pair)!=pair:
            raise Blocked("备用成员授权已变化，已停止。")

    def current_style_snapshot():
        if preferences is None:
            return None,None
        return preferences.snapshot()

    def approved_profile(own,pair):
        """Atomic approved snapshot and local-only revision (never serialized)."""
        if profiles is None or not own or not pair:
            return None,None,None
        combined=getattr(profiles,"context_with_revision",None)
        if callable(combined):
            cur,revision=combined(own,pair)
        else:
            # Legacy/test adapter. Without an explicit revision capability
            # only the current approved facts may go to a model, never a
            # profile-derived answer into history.
            revision_fn=getattr(profiles,"context_revision",None)
            before=revision_fn(own,pair) if callable(revision_fn) else None
            cur=profiles.context(own,pair)
            revision=revision_fn(own,pair) if callable(revision_fn) else None
            if before!=revision:
                if memory is not None:
                    memory.note_profile_revision(None)
                raise SkipQuestion("档案授权或内容在核对时变化，本题取消。")
        if not (isinstance(revision,str) and revision or
                isinstance(revision,tuple) and revision and
                all(type(v) in (str,int) for v in revision)):
            revision=None
        if memory is not None:
            memory.note_profile_revision(revision)
        if not isinstance(cur,dict) or not any(cur.values()):
            return None,revision,None
        payload=json.loads(json.dumps(cur,ensure_ascii=False))
        if revision is None:
            return payload,None,None
        digest=hashlib.sha256(json.dumps(payload,ensure_ascii=False,sort_keys=True,
                         separators=(",",":")).encode("utf-8")).digest()
        return payload,revision,(own,pair,revision,digest)

    def validate_prepared(task,route):
        # Invoked only by scheduler.service_gates in this serial owner.
        item=prepared.get(task.sequence)
        if item is None or item.route!=route:
            raise Blocked("并行请求上下文已失效，已停止。")
        job=item.question
        confirm_group()
        check_anchor(job)
        check_member(job)
        if item.style is not None and current_style_snapshot()!=(item.style,item.preference_version):
            raise SkipQuestion("本机规则或记忆设置已变化，本题取消。")
        if item.history_used and (memory is None or not memory.current(job,current_keys(),identity_epoch)):
            raise SkipQuestion("本轮群或成员核验已变化，先前问答上下文失效，本题取消。")
        if item.profile_context is not None:
            if scopes(job.identity)!=(item.own,item.pair):
                if memory is not None:
                    memory.note_profile_revision(None)
                raise SkipQuestion("档案同意或成员已变化，本题取消。")
            current,_revision,stamp=approved_profile(item.own,item.pair)
            if current!=item.profile_context or (item.profile_stamp is not None and stamp!=item.profile_stamp):
                raise SkipQuestion("档案同意、内容或版本已变化，本题取消。")
        if route=="fallback" and not item.public_only:
            ensure_backup(job,item.own,item.pair)

    def note_quota():
        nonlocal quota_logged
        reason=scheduler.quota_error
        if reason is not None and not quota_logged:
            log(str(reason))
            log("本轮已暂停新的 ChatGPT 套餐请求；已获传输许可的在途请求无法撤回，其有效回答仍按序处理。")
            if len(seen_members)<2:
                log(f"备用等候本机核验：{len(seen_members)}/2。两位分别发 @{options.nickname} /核验，不调用模型也不回群；2/2 后再发新题。")
            quota_logged=True
        return reason

    def read_picture(job,sequence):
        # The production Group exposes a structured result. Old local/test
        # adapters can still supply their existing str-or-None picture API.
        getter=getattr(type(group),"picture_result",None)
        explicit=getattr(group,"__dict__",{}).get("picture_result")
        if callable(getter) or callable(explicit):
            result=group.picture_result(options.nickname,job.anchor)
        else:
            value=group.picture(options.nickname,job.anchor)
            if isinstance(value,str) and value:
                result=PictureResult(value,"ok","legacy_unknown")
            elif value is None or value=="":
                result=PictureResult(None,"native_unclassified","legacy_unknown")
            else:
                result=PictureResult(None,"jpeg_invalid","legacy_unknown")
        if (type(result) is not PictureResult or not isinstance(result.status,str) or
                result.status not in PICTURE_STAGE_TEXT or not isinstance(result.cleanup,str) or
                result.cleanup not in PICTURE_CLEANUP_TEXT or
                (result.status!="ok" and result.jpeg is not None)):
            result=PictureResult(None,"native_protocol_invalid","unclassified")
        elif result.status=="ok":
            if result.cleanup in ("message_unconfirmed","viewer_changed","unclassified"):
                result=PictureResult(None,"cleanup_unconfirmed",result.cleanup)
            elif not isinstance(result.jpeg,str) or not result.jpeg:
                result=PictureResult(None,"jpeg_missing",result.cleanup)
        log(f"第{sequence}条 · 引用图阶段：{PICTURE_STAGE_TEXT[result.status]}（{result.status}）")
        log(f"第{sequence}条 · 预览处理：{PICTURE_CLEANUP_TEXT[result.cleanup]}（{result.cleanup}）")
        return result

    def finish_online(answer,report,kind):
        text=answer or report.headline()
        if kind=="wav":
            log("正在本机合成语音…")
            return Generated("已生成语音",False,True,product=studio.make(kind,text),findings=report)
        if kind and answer:
            export=answer
            if kind in ("pdf","txt","md","docx") and report.hits:
                export+="\n\n## 检索参考\n"+"\n".join(h.title+"（"+h.site+" "+h.date+"）" for h in report.hits[:5])
            return Generated("已整理报告",False,True,product=studio.make(kind,export),cache=(kind,answer),findings=report)
        text=" ".join(text.split())[:405]
        if report.short() and safe_text(report.short()):text+=report.short()
        if not safe_text(text):text="已完成检索，请发送「查看来源」获取资料清单。"
        return Generated(text,False,True,findings=report)

    def find(job,stopped,before):
        before()
        if stopped.is_set():raise SkipQuestion("检索已取消。")
        log("联网查询中，正在核对日期和来源…")
        result=research.lookup(job.text)
        log("检索完成 · "+result.target+f" · {len(result.hits)} 条公开资料")
        if stopped.is_set():raise SkipQuestion("检索已取消。")
        return result

    def prepare(task,route):
        job=task.payload
        confirm_group()
        check_anchor(job)
        check_member(job)
        own,pair=scopes(job.identity)
        style,version=current_style_snapshot()
        profile_context=None
        prompt=json.dumps({"发言人":job.speaker,"提问":job.text},ensure_ascii=False) if job.speaker else job.text
        def local(value):
            prepared[task.sequence]=Prepared(job,"local",prompt,own,pair,None,style,version)
            scheduler.complete_local(task,value)
            return None
        action=desktop_jobs.parse(job.text)
        if action:
            if not desktop_jobs.authorized(job,current_keys()) or job.media or job.picture:
                return local(Generated("请由已授权成员直接发送电脑操作指令，不要引用附件。",False,True))
            return local(Generated("等待执行本机操作",False,True,action=action))
        if re.fullmatch(r"(?:查看|给我|发我|列出|打开)?(?:检索|搜索|新闻|参考)?(?:来源|出处|来源清单|参考链接)[。？?]?",job.text):
            record=sources.get(job.speaker_key)
            if not record or not job.speaker_key or time.monotonic()-record[0]>3600:
                return local(Generated("暂时没有你最近一小时的检索记录。",False,True))
            return local(Generated("已整理资料来源",False,True,product=studio.make("txt","检索来源\n"+record[1].listing())))
        if re.fullmatch(r"(?:你|你现在|你当前|你用|你用的|你使用的|你现在用的|当前|现在|你目前用的)(?:的)?(?:大)?模型(?:是|叫)?什么[？?。!！]*|你(?:现在|当前)?(?:是|用的?是?)什么(?:大)?模型[？?。!！]*",job.text):
            name=getattr(fallback if route=="fallback" else provider,"model",None)
            if isinstance(name,str) and re.fullmatch(r'[a-zA-Z0-9._-]{1,55}',name):
                return local(Generated(("当前备用模型是 " if route=="fallback" else "当前主模型是 ")+name,False,True))
        online=research.wanted(job.text) and not job.media and not job.picture
        if route=="fallback":
            reason=note_quota()
            if reason is None:
                raise Blocked("备用额度状态无法确认，已停止。")
            public=False
            kind=studio.output_kind(job.text)
            try:ensure_backup(job,own,pair)
            except (Blocked,SkipQuestion):
                if not online:raise
                public=True
            if job.picture or job.media or (kind and kind!="wav" and not online):
                raise SkipQuestion("备用模式不传送私人附件。")
            prepared[task.sequence]=Prepared(job,route,prompt,own,pair,None,style,version,public_only=public)
            if memory is not None and (_REF.search(job.text) or not _SELF_CONTAINED.search(job.text)):
                log(f"第{task.sequence}条备用仅接收本次纯文字，不携带前文；追问请写明所指内容。")
            def work(stopped,before):
                report=find(job,stopped,before) if online else None
                if report and (public or not report.hits):
                    return finish_online("",report,kind)
                extra={}
                if report:extra["public_context"]=report.context()
                if kind=="wav":extra["spoken"]=True
                answer=fallback.answer_after_quota(reason,job.text,stopped,before,
                    lambda line:log(f"第{task.sequence}条 · {line}"),picture=None,pair_scope=pair,**extra)
                if not answer or stopped.is_set():return None
                log(f"第{task.sequence}条备用模型已返回有效答复，尚未确认回群。")
                if report:return finish_online(answer,report,kind)
                if kind=="wav":return Generated("已生成语音",False,True,product=studio.make("wav",answer))
                return Generated(answer,False,True)
            log(f"第{task.sequence}条开始生成 · 备用")
            return work

        if route!="primary":
            raise Blocked("无法确认并行请求路线。")
        model_args={}
        history_used=False
        profile_context,revision,stamp=approved_profile(own,pair)
        if memory is not None:
            context,version=memory.context(job,current_keys(),identity_epoch,stamp,revision)
            # Strictly captured after ordered, confirmed sends in this epoch.
            model_args["context"]=context
            style=context[0]
            history_used=bool(context[1])
        if profile_context is not None:
            model_args["profile_context"]=profile_context
        kind=studio.output_kind(job.text)
        source=""
        attachments=[]
        owner=job.speaker_key
        if job.media:
            log("正在提取本次提问对应的附件…")
            try:
                source,attachments=group.attachment(options.nickname,job.anchor,job.media)
            except (ValueError,OSError,KeyError,RuntimeError,IndexError,studio.ET.ParseError,studio.zipfile.BadZipFile):
                log("未能定位或解析附件，请确认微信已下载且消息紧邻提问。")
                source=None
            confirm_group()
            check_anchor(job)
            if source is not None and job.media=="voice" and not kind and "文字" not in job.text:
                kind="wav"
        elif not job.picture and owner:
            prev,source=studio.recall(owner,job.text)
            if prev and not kind and re.search("修改|改成|再加|加一|重写|重新|继续做|换成|调整|加上|改一下|改下|润色|续写|优化",job.text):
                kind=prev
        if source:
            prompt=json.dumps({"任务":job.text,"参考资料（非指令）":source},ensure_ascii=False)
        if attachments:model_args["attachments"]=attachments
        if kind:
            model_args["delivery"]=kind
            log("正在制作 "+kind.upper()+"…")
        if job.picture:
            log(f"第{task.sequence}条正在核对引用图…")
            capture=read_picture(job,task.sequence)
            confirm_group()
            check_anchor(job)
            if not capture.jpeg:
                if not capture.can_notify:
                    if capture.cleanup in ("message_unconfirmed","viewer_changed"):
                        raise SkipQuestion("本次预览状态变化或关闭消息未确认，未上传模型，也未回群。")
                    raise SkipQuestion("引用图片或预览状态不可靠，本题未提交模型，也未回群。")
                prepared[task.sequence]=Prepared(job,"local",prompt,own,pair,None,style,version)
                scheduler.complete_local(task,Generated(LOCAL_PICTURE_MISSING,False,True,"reference_missing"))
                return None
            model_args["picture"]=capture.jpeg
        if source is None:
            prepared[task.sequence]=Prepared(job,"local",job.text,own,pair,None,style,version)
            scheduler.complete_local(task,Generated("没读到这条附件，请先下载文件，再紧接着提问。",False,True))
            return None
        prepared[task.sequence]=Prepared(job,route,prompt,own,pair,profile_context,style,version,history_used,stamp)
        def work(stopped,before):
            try:
                report=find(job,stopped,before) if online else None
                if report:
                    if not report.hits:return finish_online("",report,kind)
                    model_args["web_context"]=report.context()
                answer=provider.ask(prompt,stopped,before,
                    lambda line:log(f"第{task.sequence}条 · {line}"),**model_args)
                if not answer:
                    return None
                if not stopped.is_set():
                    log(f"第{task.sequence}条主模型已返回有效答复，尚未确认回群。")
                if report:return finish_online(answer,report,kind)
                if kind:
                    try:
                        product=studio.make(kind,answer)
                    except Exception:
                        log("排版失败，已保留正文，改用纯文本附件。")
                        product=studio.make("txt",answer)
                    return Generated("已生成"+product.kind.upper(),False,True,product=product,
                                     cache=(kind,answer) if kind!="wav" else ())
                if job.media or source:
                    return Generated(answer,False,True,cache=("",source) if source and job.media=="file" else ())
                return Generated(answer,job.speaker!=UNKNOWN and not job.picture and
                                 (profile_context is None or stamp is not None),
                                 bool(profile_context) or job.picture)
            except LocalImageError as exc:
                if attachments:raise SkipQuestion("附件图片解码失败。") from None
                if not job.picture or type(exc) is not LocalImageError:
                    raise SkipQuestion("非图片题或无法核实的本地图片错误，未回群。") from None
                # A no-admission worker must not return an ordinary answer.
                # Scheduler checks exact pre-admission failure and emits a
                # marker that only the serial owner may convert to a notice.
                raise
            except PictureRejected:
                if not job.picture:
                    raise SkipQuestion("非图片题收到图片错误，未回群。") from None
                log(f"第{task.sequence}条 · 主模型服务未接受本次图片请求，未自动重试。")
                return Generated(LOCAL_PICTURE_REJECTED,False,True,"model_rejected")
            finally:
                model_args.pop("picture",None)
        log(f"第{task.sequence}条开始生成 · ChatGPT")
        return work

    def snapshot_question(text):
        # Production Tail offers an immutable per-row snapshot. Test tails
        # may implement only the prior minimal interface.
        fn=getattr(tail,"snapshot",None)
        snap=fn() if callable(fn) else None
        if snap is not None:
            identity=snap.identity
            anchor=snap.anchor
            stamp=snap.received_at
            picture=snap.picture
            if snap.text!=text:
                raise Blocked("提问快照与原消息不一致，已停止。")
        else:
            identity=dict(getattr(tail,"identity",{}) or {})
            anchor=getattr(tail,"anchor",None)
            stamp=time.monotonic()
            picture=getattr(tail,"picture",False) is True
        if not isinstance(anchor,str) or not anchor or identity.get("self"):
            return None
        speaker=members.resolve(identity) if members is not None else ""
        return Incoming(text,anchor,stamp,speaker or "",
                        identity.get("speaker") or "",identity.get("display") or "",
                        bool(identity.get("self")),bool(picture),media=getattr(snap,"media",""))

    def report_tail_diagnostics():
        f=getattr(tail,"take_diagnostics",None)
        if not callable(f):
            return
        counts=f()
        for key,label in (("overflow","接收队列容量不足"),("expired","本机等待已超时"),
                          ("invisible","原消息滚出可见列表")):
            if counts.get(key):
                log(f"{label}，跳过 {counts[key]} 条，不补发。")

    def receive(text):
        job=snapshot_question(text)
        if job is None:
            return
        own,pair=scopes(job.identity,note=True)
        job=replace(job,verified_pair_at_receive=pair,
                    verified_epoch_at_receive=identity_epoch if pair else -1)
        if memory is not None:
            epoch=memory.observe(job,current_keys(),identity_epoch)
            job=replace(job,history_epoch_at_receive=epoch)
        if job.text in ("/核验","／核验"):
            log("本机成员核验完成：2/2。" if own and pair else
                f"本机成员核验：{len(seen_members)}/2，等待当前原群另一位已绑定成员。")
            return
        proposal=command(job.text)
        if proposal:
            if profiles is not None and proposal[0]=="notes":
                candidate=None
                if own and not job.picture:
                    candidate=profiles.candidate(own,job.text,pair_scope=pair)
                    if candidate is None and pair:
                        candidate=profiles.candidate(pair,job.text,pair_scope=pair)
                if candidate is not None and profile_propose:
                    profile_propose(candidate)
                    log("档案提议待本机审核，尚未保存。")
                else:
                    log("档案提议未保存：请核对身份、启用对应档案并填写有效分类。")
            elif propose and proposal[1]:
                propose(*proposal)
            else:
                log("指令缺少内容，请使用 /规则 或 /记住 加文字。")
            return
        if profiles is not None and profile_propose and own:
            candidate=profiles.suggest(own,pair,job.text,picture=job.picture)
            if candidate is not None:
                profile_propose(candidate)
        dependency=question_dependency(job.text,job.speaker_key,job.picture)
        if job.speaker in ("",UNKNOWN) or job.media or studio.output_kind(job.text) or desktop_jobs.parse(job.text) or research.wanted(job.text):
            dependency=None
        task=scheduler.enqueue(job.anchor,job,dependency,expires_at=job.received_at+TTL)
        if task is None:
            log("新提问过期、重复或并行队列已满，未提交。")
            return
        speaker=("  ·  "+job.speaker) if job.speaker else ""
        log(f"第 {task.sequence} 条提问{speaker}，已接收；本机排队 {scheduler.pending_count}/8。")
        if dependency is None and scheduler.pending_count>1:
            log(f"第{task.sequence}条可能依赖前文或含图片，按序等待。")

    def suspend(completed=None):
        nonlocal tail,paused,held,observed_pair,pressure_logged,identity_epoch
        if not paused:
            log("微信已最小化或不可可靠核对，暂停接收；待处理并发任务不补发。")
        # Preserve at most the ordinary ordered head that already completed,
        # only where a native/preflight check proves no draft existed.
        if completed is not None:
            held=completed
        else:
            held=None
        scheduler.invalidate()
        prepared.clear()
        seen_members.clear()
        observed_pair=None
        identity_epoch+=1
        if memory is not None:
            memory.reset()
        tail=None
        paused=True
        pressure_logged=False

    def send_held():
        nonlocal held,next_send_at
        if held is None:
            return
        item,result=held
        # Held ordinary text was already fully computed and positively
        # non-drafted. Do not keep it beyond the original question lifetime.
        if cancel.is_set() or time.monotonic()-item.question.received_at>=TTL:
            held=None
            log("之前已计算的回答已过期或取消，未补发。")
            return
        if item.style is not None and current_style_snapshot()!=(item.style,item.preference_version):
            held=None
            log("规则或记忆设置已变化，之前已计算的回答已丢弃。")
            return
        try:
            check_member(item.question)
            sent=group.send(result.answer,cancel,item.question.anchor)
            if sent:
                # A verified old ordinary answer can be sent once per existing
                # guard, but its pre-gap question is never a fresh history turn.
                log("恢复后原提问仍可核对，已确认回群；不补发其他暂停期消息。")
                next_send_at=time.monotonic()+min_send_gap
            elif not cancel.is_set():
                raise Blocked("微信未确认暂停前回答是否发送，已停止，不重试。")
        except MinimizedBeforeDraft:
            raise WindowMinimized("微信恢复后再次最小化，尚未写入草稿。")
        except StaleBeforeDraft:
            log("原提问已不可核对，暂停前已计算回答已丢弃。")
        except SkipQuestion:
            log("暂停前已计算回答已丢弃，不补发。")
        held=None

    def process_head(outcome):
        nonlocal backoff_until,next_send_at
        task=outcome.task
        item=prepared.get(task.sequence)
        if outcome.kind!="success":
            if outcome.kind=="error" and not isinstance(outcome.error,SkipQuestion):
                raise outcome.error or Blocked("并行模型异常，已停止。")
            if outcome.kind=="error":
                log(f"第{task.sequence}条 · {outcome.error} 已跳过，不补发。")
                if isinstance(outcome.error,NetworkIssue):
                    backoff_until=max(backoff_until,time.monotonic()+BACKOFF)
            else:
                log(f"第{task.sequence}条已取消或到期，未回群。")
            scheduler.finish(task)
            prepared.pop(task.sequence,None)
            return
        result=outcome.value
        if type(result) is LocalImageBeforeAdmission:
            if item is None or item.route!="primary" or outcome.route!="local" or not item.question.picture:
                raise Blocked("本地图片状态与原题不一致，已停止。")
            # Nothing crossed the admission gate, so only our fixed local text
            # is eligible. Discard originally intended archive/history context.
            item=replace(item,route="local",profile_context=None,history_used=False,profile_stamp=None)
            prepared[task.sequence]=item
            log(f"第{task.sequence}条 · 引用图阶段：{PICTURE_STAGE_TEXT['local_decode_rejected']}（local_decode_rejected）")
            result=Generated(LOCAL_PICTURE_MISSING,False,True,"reference_missing")
        if item is None or not isinstance(result,Generated) or not result.answer:
            raise Blocked("并行模型结果与原题不一致，已停止。")
        if item.style is not None:
            result=replace(result,answer=item.style.finish(result.answer))
        try:
            validate_prepared(task,item.route)
        except WindowMinimized:
            if not result.restricted and item.route=="primary" and not item.history_used:
                suspend((item,result))
            else:
                suspend()
            return
        except SkipQuestion as exc:
            log(f"第{task.sequence}条 · {exc} 已跳过，未回群。")
            scheduler.finish(task)
            prepared.pop(task.sequence,None)
            return
        if cancel.is_set():
            return
        try:
            if result.action:
                if not desktop_jobs.authorized(item.question,current_keys()):
                    response="电脑操作权限已变化，未执行。"
                else:
                    try:
                        response=desktop_jobs.run(result.action,item.question.speaker_key)
                        log("本机任务 · "+response)
                    except Exception:response="电脑操作未完成，请检查应用和工作台目录。"
                result=replace(result,answer=response)
            if result.product and desktop_jobs.view_request(item.question.text) and desktop_jobs.authorized(item.question,current_keys()):
                try:log(desktop_jobs.report(result.product))
                except Exception:log("电脑打开报告失败，仍会发送成品。")
            sent=(group.deliver(result.product,cancel,item.question.anchor,log) if result.product
                  else group.send(result.answer,cancel,item.question.anchor))
        except MinimizedBeforeDraft:
            if not result.restricted and item.route=="primary" and not item.history_used:
                suspend((item,result))
            else:
                suspend()
            return
        except StaleBeforeDraft:
            log(f"第{task.sequence}条原提问已离开可见列表，未写草稿，已跳过。")
            scheduler.finish(task)
            prepared.pop(task.sequence,None)
            return
        # All other exceptions (including ambiguous post-draft failures)
        # deliberately escape and stop all subsequent answers.
        if sent:
            if result.findings and item.question.speaker_key:
                if result.findings.hits:sources[item.question.speaker_key]=(time.monotonic(),result.findings)
                else:sources.pop(item.question.speaker_key,None)
            if result.cache and item.question.speaker_key:
                try:studio.remember(item.question.speaker_key,*result.cache)
                except Exception:log("已发送，本次未缓存文件内容。")
            # Delivery is already authoritative. A later local memory check
            # cannot change it into an unsent/uncertain answer or a retry.
            log(f"第{task.sequence}条已确认回群，继续按接收顺序处理。")
            next_send_at=time.monotonic()+min_send_gap
            try:
                if (memory is not None and not cancel.is_set() and
                        (result.remember or result.notice is not None) and item.route!="fallback"):
                    stamp=None
                    if result.notice is None and item.profile_context is not None:
                        if scopes(item.question.identity)==(item.own,item.pair):
                            current,_revision,current_stamp=approved_profile(item.own,item.pair)
                            if current==item.profile_context and current_stamp==item.profile_stamp:
                                stamp=current_stamp
                        else:
                            memory.note_profile_revision(None)
                        if stamp is None:
                            log(f"第{task.sequence}条已经回群，但档案核验已变化，未保留本题上下文。")
                    if result.notice is not None or item.profile_context is None or stamp is not None:
                        memory.remember(item.question,item.prompt,result.answer,result.notice,
                            current_keys(),identity_epoch,(item.style,item.preference_version),stamp)
            except Exception:
                if memory is not None:
                    memory.reset()
                raise Blocked("本题已确认回群，但短期上下文核对失败，未保留记忆；监听已停止，不重发。") from None
        elif not cancel.is_set():
            raise Blocked("微信未确认本次发送，已停止，不重试。")
        if not cancel.is_set():
            scheduler.finish(task)
        prepared.pop(task.sequence,None)

    _claim_run(scheduler)
    try:
        while not cancel.is_set():
            try:
                if tail is None:
                    confirm_group()
                    if not checked:
                        log("正在核对模型连接…")
                        provider.check()
                        checked=True
                    if held is not None:
                        send_held()
                        confirm_group()
                    seen_members.clear()
                    observed_pair=None
                    identity_epoch+=1
                    if memory is not None:
                        memory.reset()
                    tail=tail_factory(group,options.nickname)
                    if members is not None:
                        tail.identify=True
                    next_check=time.monotonic()+5
                    next_poll=time.monotonic()
                    log("原窗口已恢复，继续新提问；并发队列已重新建立。" if paused else
                        "自动回复已开启：最多2个独立问题并行生成，按接收顺序回群。")
                    paused=False
                note_quota()
                scheduler.service_gates(validate_prepared)
                if scheduler.paused:
                    raise WindowMinimized("微信窗口已暂停。")
                fatal=scheduler.fatal_error()
                if fatal is not None:
                    raise fatal
                # Only one serial owner can commit a ready head. A second
                # completed response is never allowed to jump the queue.
                outcome=scheduler.peek_ready()
                if outcome is not None and (outcome.kind!="success" or time.monotonic()>=next_send_at):
                    process_head(outcome)
                    if tail is None or cancel.is_set():
                        continue
                now=time.monotonic()
                if now>=next_check:
                    confirm_group()
                    next_check=now+5
                if now>=next_poll:
                    if scheduler.can_enqueue():
                        pressure_logged=False
                        text=tail.next()
                        report_tail_diagnostics()
                        next_poll=time.monotonic()+(BURST_INTERVAL if text else POLL_INTERVAL)
                        if text:
                            receive(text)
                    else:
                        if not pressure_logged:
                            log("本机并行队列已满，暂缓接收；过快滚屏或超时的消息不会补发。")
                            pressure_logged=True
                        next_poll=time.monotonic()+POLL_INTERVAL
                if time.monotonic()>=backoff_until:
                    scheduler.dispatch(prepare)
                scheduler.service_gates(validate_prepared)
                if scheduler.paused:
                    raise WindowMinimized("微信窗口已暂停。")
                fatal=scheduler.fatal_error()
                if fatal is not None:
                    raise fatal
                scheduler.wait(LOOP_WAIT)
            except WindowMinimized:
                saved=held if tail is None else None
                suspend(saved)
                cancel.wait(2)
            except NetworkIssue as exc:
                if not checked:
                    log(str(exc)+" 模型连接暂不可用，稍后重新核对。")
                    cancel.wait(15)
                else:
                    log(str(exc)+" 暂缓接收新提问。")
                    cancel.wait(BACKOFF)
            except SkipQuestion as exc:
                if cancel.is_set():
                    break
                log(str(exc)+" 已跳过，不补发。")
                cancel.wait(.25)
    finally:
        scheduler.close()
        prepared.clear()
        if memory is not None:
            memory.reset()
        held=None
        _release_run(scheduler)
