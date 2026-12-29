"""One serial worker. UI actions and background network work use separate threads."""
from dataclasses import dataclass
import json
import ssl
import time

from bridge import (Blocked, Tail, NetworkIssue, SkipQuestion, StaleBeforeDraft,
                    WindowMinimized, MinimizedBeforeDraft)
from preferences import Conversation, command
from members import UNKNOWN
from plan import PictureRejected, ConfirmedQuotaAfterOutput
from fallback_provider import ConfirmedQuotaExhausted
from profile_memory import member_scope, group_scope


@dataclass(frozen=True)
class Options:
    nickname: str


def run(group, provider, options, cancel, log, *,
        tail_factory=Tail, preferences=None, propose=None, members=None,
        profiles=None, profile_propose=None, fallback=None):
    if not options.nickname or len(options.nickname) > 40 or "@" in options.nickname:
        raise Blocked("请填写不带 @ 的机器人群昵称。")
    tail = None
    memory = Conversation(preferences) if preferences is not None else None
    count = 0
    next_check = 0
    paused = False
    checked = False
    seen_members=set()
    observed_pair=None
    # A confirmed ChatGPT quota condition is latched for this listening run.
    # The primary service must not be repeatedly queried while exhausted.
    quota_error=None

    def confirm_group():
        if cancel.is_set():
            raise Blocked("监听已结束。")
        group.check()

    def scopes(identity, note=False):
        nonlocal observed_pair
        if members is None or not isinstance(identity,dict) or identity.get("self"):
            return None,None
        key=identity.get("speaker")
        keys=[r.get("key") for r in members.snapshot() if r.get("key")]
        pair=group_scope(keys)
        if observed_pair!=pair and note:
            seen_members.clear()
            observed_pair=pair
        if not pair or not key or key not in keys or not member_scope(key):
            if note:
                if seen_members:
                    log("本轮成员核验重置：当前身份或成员组合待核对。")
                seen_members.clear()
            return None,None
        if note and key not in seen_members:
            seen_members.add(key)
            log(f"本轮成员核验：{len(seen_members)}/2；两位成员可各发一次 @{options.nickname} /核验（只在本机确认身份，不调用模型）。")
        # Do not rely solely on previously known aliases in a same-named group.
        # Both verified people must have freshly spoken in this pinned session.
        if observed_pair!=pair or seen_members!=set(keys):
            return None,None
        return member_scope(key),pair

    def pause_for_send(answer, anchor, *, restricted=False):
        # Repeat only with positive proof that no draft could have been created.
        # Keep the computed text in RAM briefly; never repeat the model request.
        waiting=False
        deadline=time.monotonic()+300
        while not cancel.is_set():
            if waiting and time.monotonic()>=deadline:
                log("已计算的回答等待超过五分钟，已丢弃；恢复后不补发。")
                return False,True,False
            try:
                try:
                    confirm_group()
                except WindowMinimized as exc:
                    raise MinimizedBeforeDraft("写入前微信已最小化。") from exc
                return group.send(answer,cancel,anchor),waiting,False
            except MinimizedBeforeDraft:
                if restricted:
                    log("微信已最小化，含档案或备用服务的回答不跨暂停发送；请恢复后重新核对两位成员。")
                    return False,True,False
                if not waiting:
                    log("微信最小化：已计算的回答仅在本机短暂等待；恢复原窗口且原提问可核对时才发送。")
                    waiting=True
                cancel.wait(3)
            except StaleBeforeDraft:
                log("原提问已离开可见列表，未写入草稿；已跳过，继续处理新提问。")
                return False,waiting,True
        return False,waiting,False

    while not cancel.is_set():
        try:
            if tail is None:
                confirm_group()
                if not checked:
                    log("正在核对模型连接…")
                    provider.check()
                    checked = True
                    confirm_group()
                # Take a fresh baseline after a pause. Never replay the gap.
                seen_members.clear()
                observed_pair=None
                tail = tail_factory(group, options.nickname)
                if members is not None:
                    tail.identify = True
                next_check = time.monotonic() + 5
                log("原窗口已恢复，继续监听新提问。" if paused else "自动回复已开启，等待新的 @ 提问。")
                paused = False
            if time.monotonic() >= next_check:
                confirm_group()
                next_check = time.monotonic() + 5
            text = tail.next()
            if not text:
                cancel.wait(1.5)
                continue
            speaker = members.resolve(tail.identity) if members is not None else None
            own, shared = scopes(getattr(tail,"identity",None),note=True) if members is not None else (None,None)
            plain_text=text
            has_picture=getattr(tail,"picture",False) is True
            # A local-only identity check helps establish the pair without a
            # paid model request, without answering in the group or saving facts.
            if plain_text in ("/核验","／核验"):
                log("本机成员核验完成：2/2。" if own and shared else
                    f"本机成员核验：{len(seen_members)}/2，等待当前原群另一位已绑定成员。")
                continue
            proposal = command(text)
            if proposal:
                if profiles is not None and proposal[0]=="notes":
                    candidate=None
                    if own and not has_picture:
                        candidate=profiles.candidate(own,text,pair_scope=shared)
                        if candidate is None and shared:
                            candidate=profiles.candidate(shared,text,pair_scope=shared)
                    if candidate is not None and profile_propose:
                        profile_propose(candidate)
                        log("档案提议待本机审核，尚未保存。")
                    else:
                        log("档案提议未保存：请核对身份、启用对应档案并填写有效分类。")
                elif propose and proposal[1]:
                    propose(*proposal)
                else:
                    log("指令缺少内容，请使用 /规则 或 /记住 加文字。")
                continue
            confirm_group()
            if profiles is not None and profile_propose and own:
                candidate=profiles.suggest(own,shared,text,picture=has_picture)
                if candidate is not None:
                    profile_propose(candidate)
            count += 1
            if speaker:
                text=json.dumps({"发言人":speaker,"提问":text},ensure_ascii=False)
                log(f"第 {count} 条提问  ·  {speaker}")
            else:
                log(f"正在回答第 {count} 条提问。")
            model_args={}
            remember=True
            if memory:
                context = memory.context()
                if speaker == UNKNOWN:
                    context = (context[0],())
                model_args["context"]=context
            restricted_reply=False
            profile_context=None
            if quota_error is None and profiles is not None and own:
                profile_context=profiles.context(own,shared)
                if any(profile_context.values()):
                    model_args["profile_context"]=profile_context
                    restricted_reply=True
            def before_primary():
                confirm_group()
                # Consent and identity must remain unchanged up until submission.
                if profile_context and (scopes(getattr(tail,"identity",None)) != (own,shared)
                        or profiles.context(own,shared)!=profile_context):
                    raise SkipQuestion("档案同意或成员已变化，本题取消发送。")
            if has_picture and quota_error is not None:
                raise SkipQuestion("ChatGPT 本轮用量已暂停，备用只接受文字；本次引用图未读取或转发。")
            if has_picture:
                log("正在核对这条提问引用的图片…")
                model_args["picture"]=group.picture(options.nickname,tail.anchor)
                confirm_group()
                if not model_args["picture"]:
                    log("未取得匹配的引用图，不发送图片或提问给模型。")
                    answer="这次没能读到引用的图片，请关闭微信大图预览，再引用原图问一次"
                    remember=False
            used_fallback=False
            if remember:
                try:
                    if quota_error is None:
                        try:
                            answer = provider.ask(text, cancel, before_primary, log, **model_args)
                        except ConfirmedQuotaExhausted as exc:
                            # Keep only the controlled diagnostic, not the
                            # traceback or request data from the failed primary.
                            quota_error=ConfirmedQuotaExhausted(str(exc))
                            log(str(quota_error))
                            log("本轮已暂停新的 ChatGPT 套餐请求；检查用量后重新开始监听才会重试主服务。")
                        except ConfirmedQuotaAfterOutput as exc:
                            # Exact quota information can pause future primary
                            # requests, but this generated/incomplete turn is
                            # never retried with the backup or sent to WeChat.
                            quota_error=ConfirmedQuotaExhausted(exc.quota_message)
                            log(str(exc))
                            log(str(quota_error))
                            log("本轮已暂停新的 ChatGPT 套餐请求。本题未回群，也不会重试。")
                            if fallback is None or not fallback.enabled or not fallback.consent:
                                raise Blocked("当前备用未启用或授权不匹配，监听已停止。")
                            raise SkipQuestion("请完成双方本机核验后发送新的纯文字提问。")
                    if quota_error is not None:
                        # Independent provider only gets the current newly seen
                        # text, never stored turns, identity tags, images or profiles.
                        if fallback is None or not fallback.enabled or not fallback.consent:
                            raise Blocked("ChatGPT 已确认用量限制；当前备用未启用或授权不匹配，监听已停止。")
                        if not own or not shared:
                            raise SkipQuestion("备用服务暂未启用本轮：请两位已绑定成员各在当前原群发一次新 @（可发 /核验），以核验当前成员。")
                        if has_picture:
                            raise SkipQuestion("本题引用图片，备用只获准处理文字，图片未转交备用服务。")
                        def before_fallback():
                            confirm_group()
                            if scopes(getattr(tail,"identity",None))!=(own,shared):
                                raise Blocked("备用服务已暂停：成员身份发生变化。")
                        answer=fallback.answer_after_quota(quota_error,plain_text,cancel,before_fallback,log,
                                                           picture=None,pair_scope=shared)
                        remember=False
                        used_fallback=True
                        restricted_reply=True
                except PictureRejected as exc:
                    log(str(exc))
                    answer="这次图片请求没成功，可以换个支持看图的模型再试"
                    remember=False
                finally:
                    model_args.pop("picture",None)
            if not used_fallback and profile_context and any(profile_context.values()):
                # Avoid indirect cross-person profile leakage through the public
                # rolling context. Recheck revocation again before returning an answer.
                remember=False
                before_primary()
            if memory and answer:
                answer = context[0].finish(answer)
            if cancel.is_set():
                return
            if not answer:
                raise SkipQuestion("未获得有效回答。")
        except WindowMinimized:
            if not paused:
                log("微信已最小化，界面无法可靠读取，暂停接收。恢复原窗口后继续新提问。")
            paused = True
            tail = None
            cancel.wait(3)
            continue
        except SkipQuestion as exc:
            if not checked and isinstance(exc, NetworkIssue):
                log("模型连接暂不可用，稍后自动重新检查。")
                cancel.wait(15)
            else:
                log(str(exc) + " 已跳过本题，继续监听新提问。")
                cancel.wait(8)
            continue

        # Once a draft may exist, fail closed even on a temporary UI failure.
        sent,waited,stale = pause_for_send(answer,tail.anchor,restricted=restricted_reply)
        if sent:
            if memory and remember and speaker != UNKNOWN:
                memory.remember(text,answer)
            log("已确认回群，继续监听新提问。")
        if waited:
            # Never replay unseen messages while the UI was inaccessible.
            tail=None
            paused=True
        if stale and not waited:
            continue
        cancel.wait(1.5)


def user_error(exc):
    if isinstance(exc, Blocked):
        return str(exc)
    if isinstance(exc, ssl.SSLError):
        return "安全连接失败，请检查网络和系统时间。"
    if isinstance(exc, FileNotFoundError):
        return "本机文件缺失，请核对程序目录。"
    if isinstance(exc, OSError):
        return "连接中断，请检查网络连接。未确认的发送不会重试。"
    return "操作失败，已停止。请核对微信版本、目标群和模型设置。"
