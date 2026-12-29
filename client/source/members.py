"""Only user-chosen aliases leave this PC. Keys are scoped to the bot."""
import base64
import hashlib
import json
import os
import re
import threading
import tkinter as tk
from tkinter import messagebox

import plan
from bridge import Blocked, safe_text


LABELS = ("成员甲", "成员乙")
UNKNOWN = "身份未知"


def fingerprint(text):
    return base64.b64encode(hashlib.sha256(text.encode()).digest()).decode("ascii")


def manual_key(bot, value):
    if not re.fullmatch(r"[a-zA-Z0-9_-]{5,64}",value):
        raise Blocked("请填写资料卡上的微信号，或留空等待自动识别。")
    member=fingerprint("GroupRelay/WeChat/v1\n"+value.lower())
    if member==bot:
        raise Blocked("请填写提问人的微信号，不能填机器人自己的微信号。")
    return fingerprint("GroupRelay/sender/v1\n"+bot+"\n"+member)


class Members:
    def __init__(self,path=None):
        self.path=path or plan.STORE.with_name("members.bin")
        self.lock=threading.RLock()
        self.rows=[{},{}]
        if self.path.exists():
            try:
                rows=json.loads(plan.protect(self.path.read_bytes(),True))
                if len(rows)!=2 or not all(isinstance(r,dict) for r in rows):
                    raise ValueError
                self.rows=rows
            except Exception as exc:
                raise Blocked("成员称呼文件无法读取，已保留原件。") from exc

    def snapshot(self):
        with self.lock:
            return [r.copy() for r in self.rows]

    def _save(self,rows):
        self.path.parent.mkdir(parents=True,exist_ok=True)
        tmp=self.path.with_suffix(".new")
        tmp.write_bytes(plan.protect(json.dumps(rows,ensure_ascii=False).encode()))
        os.replace(tmp,self.path)
        self.rows=rows

    def resolve(self,identity):
        key=identity.get("speaker")
        if not key or identity.get("self"):
            return UNKNOWN
        with self.lock:
            rows=self.snapshot()
            i=next((i for i,r in enumerate(rows) if r.get("key")==key),None)
            if i is None:
                i=next((i for i,r in enumerate(rows) if not r),None)
            if i is None:
                return UNKNOWN
            display=" ".join((identity.get("display") or "").split())[:32]
            rows[i]["key"]=key
            if display:
                rows[i]["local"]=display
            if rows!=self.rows:
                self._save(rows)
            return rows[i].get("alias") or LABELS[i]

    def apply(self,original,fields):
        with self.lock:
            if original!=self.rows:
                raise Blocked("刚识别到新成员，请重新打开成员称呼核对。")
            rows=self.snapshot()
            for i,(wxid,alias,clear) in enumerate(fields):
                if clear:
                    rows[i]={}
                    continue
                if wxid:
                    account=self.path.with_name("wechat-account.bin")
                    if not account.exists():
                        raise Blocked("请先绑定机器人微信号。")
                    bot=plan.protect(account.read_bytes(),True).decode("ascii")
                    key=manual_key(bot,wxid)
                    if rows[i].get("key")!=key:
                        rows[i]={"key":key}
                if alias:
                    if not rows[i]:
                        raise Blocked("尚未识别该成员。请先输入微信号，或等对方在群里 @ 豆灵提问后再设置。")
                    if (not safe_text(alias) or len(alias)>16 or alias in (*LABELS,UNKNOWN)
                            or re.search(r'[\x00-\x1f{}"\\]',alias) or (wxid and alias.lower()==wxid.lower())):
                        raise Blocked("请使用 1 至 16 字的日常称呼，避开账号、联系方式和系统占位名。")
                    rows[i]["alias"]=alias
                else:
                    rows[i].pop("alias",None)
            if rows[0] and rows[1]:
                if rows[0]["key"]==rows[1]["key"]:
                    raise Blocked("两个成员不能是同一个微信号。")
                if rows[0].get("alias") and rows[0]["alias"].casefold()==rows[1].get("alias","").casefold():
                    raise Blocked("请为两个人设置不同的称呼。")
            self._save(rows)


def edit_members(panel):
    if panel.editor is not None:
        panel.editor.lift()
        return
    original=panel.members.snapshot()
    p=panel.p
    w=panel.editor=tk.Toplevel(panel.root)
    w.title("成员称呼  ·  指定群聊")
    w.configure(bg="white")
    w.transient(panel.root)
    w.resizable(False,False)
    w.geometry(f"{p(620)}x{p(400)}+{panel.root.winfo_rootx()+p(115)}+{panel.root.winfo_rooty()+p(70)}")
    w.grab_set()
    def label(text,x,y,bold=False,color="#102e2f"):
        panel.label(w,text,x,y,13,bold,color)
    def entry(x,y,width,value="",mask=""):
        e=tk.Entry(w,font=panel.font(14),show=mask,bg="#eff4f3",relief="flat")
        e.place(x=p(x),y=p(y),width=p(width),height=p(33))
        e.insert(0,value)
        return e
    panel.label(w,"成员称呼",24,17,20,True)
    label("两人各 @ 豆灵提问一次即可自动识别，也可以提前填入各自的微信号。",24,58)
    label("微信号和资料卡昵称仅本机使用。模型看到自定义称呼，留空则用成员甲或成员乙。",24,82,False,"#506b6b")
    fields=[]
    for i,r in enumerate(original):
        y=119+i*100
        title=r.get("local") or ("已绑定，等待提问" if r else "等待首次提问")
        label(LABELS[i]+"   ·   "+title[:22],24,y,True,"#087e6c")
        label("清除绑定",518,y)
        clear=tk.BooleanVar(w,value=False)
        tk.Checkbutton(w,variable=clear,bg="white").place(x=p(486),y=p(y-3))
        label("称呼",24,y+38)
        name=entry(70,y+31,147,r.get("alias",""))
        label("微信号（留空不变）",245,y+38)
        number=entry(380,y+31,210,"","*")
        fields.append((number,name,clear))
    def close():
        panel.editor=None
        w.destroy()
    def save():
        try:
            panel.members.apply(original,[(n.get().strip(),a.get().strip(),c.get()) for n,a,c in fields])
        except (Blocked,OSError) as exc:
            messagebox.showerror("成员称呼",str(exc) if isinstance(exc,Blocked) else "保存失败，请检查本机存储。",parent=w)
            return
        import desktop_jobs
        from profile_memory import group_scope
        target=desktop_jobs.STATE/'desktop-members.bin'
        target.unlink(missing_ok=True)
        pair=group_scope([r.get('key') for r in panel.members.snapshot() if r.get('key')])
        if pair and messagebox.askyesno("本机电脑操作","是否允许当前两位成员执行限定电脑操作？请核对两人身份。选择否会关闭电脑操作。",default="no",parent=w):
            target.write_bytes(plan.protect(pair.encode()))
        panel.preferences.clear_recent()
        panel.log("成员称呼已保存，后续提问使用新称呼。")
        close()
    label("修改后清空本次问答上下文，长期规则保留。",24,344,False,"#506b6b")
    panel.button(w,"取消",close,360,334,94,40,lock=False)
    panel.button(w,"保存称呼",save,467,334,123,40,"#087e6c","white",False)
    w.protocol("WM_DELETE_WINDOW",close)
