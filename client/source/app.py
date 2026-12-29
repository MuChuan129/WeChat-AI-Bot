"""Local Windows control panel. Only one job and one process at a time."""
import ctypes as ct
import queue
import threading
import time
import sys
import webbrowser
from pathlib import Path
import tkinter as tk
from tkinter import ttk, messagebox, simpledialog

import os
if __name__=="__main__" and not any(a.startswith("--self-test") for a in sys.argv):
    import setup_public
    setup_public.configure("--configure" in sys.argv)
from bridge import Group, Blocked, NetworkIssue
from session import Options, user_error
from parallel_session import run as run_parallel, has_inflight_work
from local_image_panel import LocalImagePanel
from demo import demo
from preferences import Preferences
from memory_window import edit
from members import Members, edit_members
from profile_memory import ProfileMemory
from profile_panel import profile_targets, profile_summary, queue_candidate, edit_profiles
from fallback_provider import DeepSeekFallback
from provider_registry import ProviderRegistry
from fallback_panel import edit_fallback, fallback_status_text, fallback_runtime, entry_text, entry_state, choose_backup
import plan
import voice_local, desktop_jobs
from bridge import link
import os,subprocess

INK, DARK, ACCENT, SOFT = "#102e2f", "#103a39", "#087e6c", "#e6f5ef"
GRAY, BG, WHITE, LINE = "#506b6b", "#eff4f3", "#ffffff", "#d2e2df"


class Panel:
    def __init__(self, root):
        self.root = root
        self.job = None
        self.auto="--auto" in sys.argv and "--manual" not in sys.argv
        self.parked=False
        self.group = None
        self.catalog = []
        self.account_ready = False
        self.local_image = None
        self.cancel = threading.Event()
        self.queue = queue.Queue()
        self.controls = []
        self.editor = None
        self.proposals = []
        self.profile_proposals = []
        self.profile_lock = threading.RLock()
        self._had_editor = False
        self._member_edit_before = None
        self.preferences = Preferences()
        self.members = Members()
        self.profiles = ProfileMemory()
        self.provider_registry = ProviderRegistry()
        self.fallback_choices = ()
        root.title(TITLE)
        root.iconbitmap(str(Path(__file__).with_name("GroupRelay.ico")))
        root.configure(bg=BG)
        self.s = max(0.55, min(root.winfo_fpixels("1i") / 96, (root.winfo_screenheight()-115) / 748,
                              (root.winfo_screenwidth()-55) / 866))
        self.p = lambda x: round(x*self.s)
        root.tk.call("tk", "scaling", self.s * 96 / 72)
        self.font = lambda size, bold=False: ("Microsoft YaHei UI", -self.p(size), "bold" if bold else "normal")
        root.option_add("*Font", self.font(14))
        root.option_add("*TCombobox*Listbox.font", self.font(14))
        p = self.p
        width, height = p(866), p(748)
        root.geometry(f"{width}x{height}+{(root.winfo_screenwidth()-width)//2}+{max(10,(root.winfo_screenheight()-height)//2-26)}")
        root.resizable(False, False)
        root.protocol("WM_DELETE_WINDOW", self.close)
        self.draw_header()
        left = self.box(root, 22, 98, 392, 552)
        right = self.box(root, 430, 98, 414, 552)
        self.label(left, "01    连接 ChatGPT", 20, 16, 17, True)
        self.account = self.label(left, "尚未登录", 20, 50, 13, False, GRAY, 345)
        self.sign = self.button(left, "Continue with ChatGPT", self.login, 20, 82, 250, 40, "#15191b", WHITE)
        self.button(left, "退出登录", self.logout, 279, 82, 91, 40)
        self.label(left, "ChatGPT 套餐主模型", 20, 143, 14, True)
        self.button(left, "刷新列表", self.refresh_models, 276, 137, 94, 29, WHITE, ACCENT)
        self.model = ttk.Combobox(left, state="readonly", font=self.font(14))
        self.model.place(x=p(20), y=p(174), width=p(350), height=p(38))
        self.model.set("登录后选择可用模型")
        self.model.bind("<<ComboboxSelected>>",lambda _:self.update_start_state())
        self.label(left, "使用 ChatGPT 套餐额度", 20, 222, 13, False, GRAY)
        self.usage_button = self.button(left, "管理用量 ↗", lambda: webbrowser.open(plan.USAGE), 261, 216, 110, 32, WHITE, ACCENT, False)
        self.button(left, "测试模型", self.probe, 20, 263, 109, 40)
        self.button(left, "离线演示", self.offline, 140, 263, 109, 40)
        self.image_button = self.button(left, "选图识别", self.open_local_image, 260, 263, 110, 40)
        self.image_button.configure(state="disabled")
        self.line(left, 20, 324, 350)
        self.label(left, "记忆与规则", 20, 341, 15, True)
        self.edit_button = self.button(left, "编辑规则", lambda:edit(self), 246, 335, 124, 34, SOFT, ACCENT, False)
        self.summary=self.label(left,"",20,374,13,False,GRAY,354)
        self.sync_summary()
        self.line(left, 20, 408, 350)
        self.profile_button = self.button(left, "个人/群档案", lambda:edit_profiles(self), 20, 418, 155, 32, SOFT, ACCENT)
        self.profile_label = self.label(left, "", 187, 427, 12, False, GRAY, 183)
        self.label(left, "API 备用模型 · 独立计费", 20, 466, 13, True)
        self.fallback_button = self.button(left, "管理 API", lambda:edit_fallback(self), 258, 456, 112, 30, SOFT, ACCENT)
        self.fallback_model = ttk.Combobox(left,state="disabled",font=self.font(12))
        self.fallback_model.place(x=p(20),y=p(491),width=p(350),height=p(31))
        self.fallback_model.bind("<<ComboboxSelected>>",lambda _:self.select_fallback())
        self.fallback_label = self.label(left, "", 20, 529, 12, False, GRAY, 350)
        self.sync_settings_summary()
        self.label(right, "02    "+os.getenv("GR_GROUP","指定群")[:10], 20, 16, 17, True)
        self.button(right, "重新检测", self.detect, 288, 12, 106, 33)
        self.room = self.label(right, "正在核对指定群…", 20, 55, 14, True, ACCENT, 370)
        self.button(right,"更换群聊",self.reconfigure,20,71,100,30,WHITE,ACCENT)
        self.button(right,"绑定微信号",self.bind_account,288,71,106,30,WHITE,ACCENT)
        self.label(right, "机器人在群里的昵称", 20, 111, 13, True)
        self.label(right, "监听模式", 266, 111, 13, True)
        self.nick = tk.Entry(right, font=self.font(15), bg=BG, fg=INK, relief="flat",
                             highlightthickness=1, highlightbackground=LINE, highlightcolor=ACCENT)
        self.nick.insert(0,"豆灵")
        self.nick.place(x=p(20), y=p(140), width=p(228), height=p(37))
        self.label(right, "并行生成最多2", 266, 149, 14, True, ACCENT)
        self.label(right, "自动回复", 20, 193, 14, True, ACCENT)
        self.label(right, "按接收顺序回群", 95, 195, 12, False, GRAY)
        self.button(right,"成员称呼",self.open_members,288,184,106,32,SOFT,ACCENT)
        self.label(right, "联网查询 · 语音播报 · 识图与文件 · 电脑任务", 20, 220, 12, False, GRAY, 377)
        self.label(right, "试试「用语音总结昨天的 AI 新闻」「查看来源」", 20, 241, 12, False, GRAY, 377)
        self.line(right, 20, 262, 374)
        self.label(right, "运行记录 · 模型返回≠已确认回群", 20, 275, 14, True)
        self.logbox = tk.Text(right, font=self.font(12), bg="#f5f9f8", fg=INK, state="disabled",
                              relief="flat", padx=p(9), pady=p(5), wrap="char", spacing3=p(2))
        self.logbox.place(x=p(20), y=p(305), width=p(374), height=p(232))
        self.status = self.label(root, "就绪", 25, 665, 13, True, INK, 372)
        self.label(root, "运行时自动收起微信 · 停止后恢复 · 关闭即退出", 25, 698, 13, False, GRAY, 480)
        self.toggle=self.button(root,"显示微信",self.toggle_window,411,676,100,46,WHITE,INK,False)
        self.stop = self.button(root, "停止", self.pause, 522, 676, 102, 46, WHITE, INK, False)
        self.start = self.button(root, "开始监听并自动回复", self.listen, 635, 676, 209, 46, ACCENT, WHITE)
        self.stop.configure(state="disabled")
        self.start.configure(state="disabled")
        root.after(100, self.pump)
        root.after(180, self.detect)
        if "--check-startup" not in sys.argv:root.after(1200,self.poll_alerts)

    def box(self, parent, x, y, w, h, bg=WHITE):
        f=tk.Frame(parent,bg=bg)
        f.place(x=self.p(x), y=self.p(y), width=self.p(w), height=self.p(h))
        return f

    def line(self, parent, x, y, w):
        self.box(parent,x,y,w,1,LINE)

    def label(self, parent, text, x, y, size=14, bold=False, color=INK, wrap=0):
        widget=tk.Label(parent,text=text,font=self.font(size,bold),bg=parent["bg"],fg=color,
                        anchor="w",justify="left",wraplength=self.p(wrap),bd=0,padx=0,pady=0)
        widget.place(x=self.p(x),y=self.p(y))
        return widget

    def button(self,parent,text,fn,x,y,w,h,bg=SOFT,fg=ACCENT,lock=True):
        b=tk.Button(parent,text=text,font=self.font(13 if h<45 else 15,True),
                    bg=bg,fg=fg,activebackground="#c8eee2",activeforeground=INK,
                    disabledforeground="#91aaa5",cursor="hand2",relief="flat",bd=0,command=fn)
        b.place(x=self.p(x),y=self.p(y),width=self.p(w),height=self.p(h))
        if lock:
            self.controls.append(b)
        return b

    def draw_header(self):
        bar=self.box(self.root,0,0,866,79,DARK)
        p=self.p
        icon=tk.Canvas(bar,bg=DARK,bd=0,highlightthickness=0)
        icon.place(x=p(22),y=p(15),width=p(51),height=p(51))
        icon.create_oval(p(2),p(2),p(45),p(43),fill="#83e6c9",outline="")
        icon.create_polygon(p(8),p(31),p(6),p(47),p(23),p(39),fill="#83e6c9")
        for x in [12,21,30]:
            icon.create_oval(p(x),p(20),p(x+5),p(25),fill=DARK,outline="")
        self.label(bar,"Group Relay",84,12,23,True,WHITE)
        self.label(bar,"微信群问答   /   直连版 2.30",85,45,12,False,"#bfdfda")
        self.label(bar,"语音",300,29,13,True,WHITE)
        self.timbre=ttk.Combobox(bar,state="readonly",font=self.font(13),values=voice_local.NAMES)
        self.timbre.set(voice_local.current())
        self.timbre.place(x=p(345),y=p(22),width=p(135),height=p(35))
        self.timbre.bind("<<ComboboxSelected>>",lambda e:voice_local.select(self.timbre.get()))
        self.button(bar,"工作台",lambda:os.startfile(str(desktop_jobs._dir())),497,22,83,35,SOFT,ACCENT,False)
        self.button(bar,"用法",self.quick_help,590,22,74,35,SOFT,ACCENT,False)
        self.badge=self.label(bar,"●  未监听",710,28,14,True,"#a9f3db")

    def quick_help(self):
        messagebox.showinfo("豆灵 · 发新消息时请先 @豆灵",
            "联网查一下昨天的 AI 新闻\n用语音总结昨天的 AI 热点新闻\n查看来源\n联网搜一下最新的科技新闻，整理成 Word 并打开查看\n\n已绑定的两人可直接说\n打开计算器 / 打开工作台 / 浏览器搜索 Python 教程\n记笔记 明天带雨伞 / 整理工作台\n10分钟后提醒我喝水 / 明天上午9点提醒我开会\n\n选择 Serena 后，开始监听时自动预热。停止监听或切换音色可释放显存。\n提醒仅在电脑弹窗。联网只搜索当前提问关键词。",parent=self.root)

    def poll_alerts(self):
        try:
            notices=desktop_jobs.due()
            if notices:
                top=tk.Toplevel(self.root)
                top.title("豆灵提醒")
                top.attributes("-topmost",True)
                top.configure(bg=WHITE)
                tk.Label(top,text="到时间啦",bg=WHITE,fg=ACCENT,font=self.font(20,True)).pack(padx=24,pady=16)
                tk.Label(top,text="\n".join(notices),bg=WHITE,fg=INK,font=self.font(16),wraplength=self.p(425)).pack(padx=24,pady=6)
                tk.Button(top,text="知道了",command=top.destroy,font=self.font(14),bg=SOFT,fg=ACCENT).pack(pady=15)
        except Exception:pass
        self.root.after(1500,self.poll_alerts)

    def sync_summary(self):
        style,_ = self.preferences.snapshot()
        recent=f"最近 {style.depth} 轮" if style.depth else "单轮问答"
        count=len([x for x in style.rules.splitlines() if x.strip()])
        punctuation="末尾不加句号" if style.no_stop else "自然标点"
        self.summary.configure(text=f"{punctuation}  ·  {recent}  ·  {count} 条自定义规则")
        self.edit_button.configure(text=f"待确认 {len(self.proposals)} 条" if self.proposals else "编辑规则")

    def sync_settings_summary(self):
        rows = self.members.snapshot()
        _, pair, _ = profile_targets(rows)
        with self.profile_lock:
            queue_candidate(self.profile_proposals,None,rows)
            self.profile_label.configure(text=profile_summary(self.profiles,rows,self.profile_proposals))
        try:
            status=self.provider_registry.status()
            self.fallback_choices=tuple(status.entries)
            self.fallback_model["values"]=[entry_text(v)+" · "+entry_state(v,pair) for v in self.fallback_choices]
            selected=next((i for i,v in enumerate(self.fallback_choices) if v.id==status.selected_id),None)
            if selected is not None:
                self.fallback_model.current(selected)
            else:
                self.fallback_model.set("请选择保存的 API 选项" if self.fallback_choices else "点击「管理 API」添加 Key")
            caption=fallback_status_text(status,pair)
        except (Blocked,OSError):
            self.fallback_choices=()
            self.fallback_model["values"]=[]
            self.fallback_model.set("备用设置待核对")
            caption="设置待核对 · 未启用"
        self.fallback_model.configure(state="readonly" if self.fallback_choices and not self.job else "disabled")
        self.fallback_label.configure(text=caption)

    def select_fallback(self):
        # Direct selection is deliberate, not a model request. Previously
        # authorized unchanged entries can be selected without re-entering a Key.
        if self.job or self.editor is not None:
            return
        i=self.fallback_model.current()
        if not 0<=i<len(self.fallback_choices):
            return
        chosen_id=self.fallback_choices[i].id
        try:
            status=self.provider_registry.status()
            entry=next((v for v in status.entries if v.id==chosen_id),None)
            if entry is None:
                raise Blocked("选项已变化，请重新选择。")
            _,pair,_=profile_targets(self.members.snapshot())
            if not entry.selected or not entry.enabled:
                active=choose_backup(self.provider_registry,entry,pair)
                self.log("已选择此前获授权的备用模型。" if active else
                         "备用已选；尚未获当前双方授权，请在「管理 API」确认。")
        except (Blocked,OSError):
            self.log("无法选择备用模型，请在「管理 API」核对设置。")
        self.sync_settings_summary()

    def post_profile_proposal(self, item):
        # Keep candidate content bounded at the producer, even if a legacy
        # rules editor is open and UI events have temporarily paused.
        with self.profile_lock:
            if queue_candidate(self.profile_proposals,item,self.members.snapshot()):
                self.queue.put(("profile_proposal",None))

    def current_fallback(self):
        try:
            return fallback_runtime(self.provider_registry,self.members.snapshot())
        except (Blocked,OSError):
            self.log("备用模型设置待核对，本轮不会调用备用服务。")
            return DeepSeekFallback()

    def log(self, text):
        self.queue.put(("log",text))

    def launch(self, name, worker):
        if self.job:
            return
        self.cancel=threading.Event()
        self.job=name
        self.busy(True)
        self.status.configure(text=name + "…")
        self.badge.configure(text="●  "+name)
        def task():
            try:
                worker()
            except Exception as exc:
                self.log(user_error(exc))
            finally:
                self.queue.put(("end",None))
        threading.Thread(target=task,daemon=True).start()

    def busy(self, on):
        for b in self.controls+[self.nick]:
            b.configure(state="disabled" if on else "normal")
        self.model.configure(state="disabled" if on else "readonly")
        self.fallback_model.configure(state="disabled" if on or not self.fallback_choices else "readonly")
        self.update_start_state(force_disabled=on)
        self.stop.configure(state="normal" if on else "disabled")

    def update_start_state(self, force_disabled=False):
        chosen=self.model.current()
        ready=bool(self.group and 0<=chosen<len(self.catalog))
        self.start.configure(state="normal" if ready and not self.job and not force_disabled else "disabled")
        image_button=getattr(self,"image_button",None)
        if image_button is not None:
            selected=0<=chosen<len(self.catalog)
            # An earlier, cancelled listener can still own an admitted HTTPS
            # operation. Do not permit this independent workflow to overlap it.
            allowed=(selected and bool(getattr(self,"account_ready",False)) and
                     not self.job and not force_disabled and self.editor is None and
                     not has_inflight_work())
            image_button.configure(state="normal" if allowed else "disabled")

    def pump(self):
        if self._member_edit_before is not None and self.editor is None:
            if self.members.snapshot() != self._member_edit_before:
                with self.profile_lock:
                    self.profile_proposals.clear()
                self.preferences.clear_recent()
                self.sync_settings_summary()
            self._member_edit_before = None
        if self._had_editor and self.editor is None:
            self.sync_settings_summary()
        self._had_editor = self.editor is not None
        while self.editor is None and not self.queue.empty():
            kind,data=self.queue.get()
            if kind=="log":
                self.status.configure(text=data)
                self.logbox.configure(state="normal")
                self.logbox.insert("end",time.strftime("%H:%M:%S")+"   "+data+"\n")
                if int(self.logbox.index("end-1c").split(".")[0])>80:
                    self.logbox.delete("1.0","2.0")
                self.logbox.see("end")
                self.logbox.configure(state="disabled")
            elif kind=="group":
                self.group=data
                caption=(f"微信号已核对   ·   {data.name[:22]}   ·   {data.count} 人" if data else "尚未连接，请在微信主窗口打开「指定群聊」。")
                self.room.configure(text=caption,fg=ACCENT if data else GRAY)
                self.update_start_state()
            elif kind=="account":
                self.account_ready=bool(data)
                label=data.split("@")[0][:2]+"***" if data and "@" in data else data
                self.account.configure(text="已授权  ·  "+label[:39] if data else "尚未登录")
                self.update_start_state()
            elif kind=="catalog":
                self.catalog=data
                self.model["values"]=[a for a,b in data]
                if data:
                    self.model.current(0)
                else:
                    self.model.set("登录后选择可用模型")
                self.update_start_state()
            elif kind=="welcome":
                self.log("已登录，将使用 ChatGPT 套餐。")
            elif kind=="proposal":
                if data not in self.proposals and len(self.proposals)<5:
                    self.proposals.append(data)
                    self.sync_summary()
                    self.log("群内有新提议，请打开「记忆与规则」确认。")
                else:
                    self.log("提议重复或已满 5 条，已跳过。")
            elif kind=="profile_proposal":
                self.sync_settings_summary()
                self.log("有新的档案候选，停止监听后可在「个人/群档案」中审核。")
            elif kind=="parked":
                self.parked=data
                self.toggle.configure(text="显示微信" if data else "收起微信")
            elif kind=="end":
                self.sync_settings_summary()
                if self.cancel.is_set():
                    self.status.configure(text="已停止，不会自动重试。")
                self.badge.configure(text="●  未监听")
                self.job=None
                self.busy(False)
                if self.auto and self.group and self.catalog and not self.cancel.is_set():
                    self.auto=False
                    self.listen()
        # A physically draining request may end after the listener has
        # already reported its stop. Refresh just this admission control.
        if not self.job and self.editor is None and self.account_ready:
            self.update_start_state()
        self.root.after(90,self.pump)

    def open_local_image(self):
        if self.job or self.editor is not None or self.local_image is not None or has_inflight_work():
            messagebox.showinfo("选图识别","请先结束当前任务，等待已提交的模型请求结束，再打开选图识别。",parent=self.root)
            return
        index=self.model.current()
        if not self.account_ready or not 0<=index<len(self.catalog):
            messagebox.showinfo("选图识别","请先登录 ChatGPT 并选择一个套餐主模型。",parent=self.root)
            return
        name,slug=self.catalog[index]
        self.job="本地选图识别"
        self.busy(True)
        self.stop.configure(state="disabled")
        self.usage_button.configure(state="disabled")
        self.edit_button.configure(state="disabled")
        self.badge.configure(text="●  本地识图")
        self.status.configure(text="本地选图识别 · 不自动回群")
        try:
            view=LocalImagePanel(self.root,self.p,self.font,plan.Plan(slug),name,self.finish_local_image,
                draining=lambda:self.status.configure(text="正在结束本地识图请求，结束前不能开始监听。"))
            self.local_image=view
            self.editor=view.window
        except Exception:
            self.finish_local_image()
            messagebox.showerror("选图识别","本地识图窗口无法打开，请稍后再试。",parent=self.root)

    def finish_local_image(self):
        self.local_image=None
        self.editor=None
        self.job=None
        self.usage_button.configure(state="normal")
        self.edit_button.configure(state="normal")
        self.status.configure(text="本地识图已关闭 · 未自动回群")
        self.badge.configure(text="●  未监听")
        self.busy(False)

    def open_members(self):
        if self.job:
            self.log("请先停止监听并等待任务结束，再修改成员称呼。")
            return
        self._member_edit_before = self.members.snapshot()
        edit_members(self)

    def reconfigure(self):
        if self.job or self.editor:
            self.log("请先停止监听并关闭编辑窗口。")
            return
        if messagebox.askokcancel("更换群聊","将关闭程序。下次启动时重新选择群聊。每个群独立保存账号与授权。",parent=self.root):
            (Path(os.environ["LOCALAPPDATA"])/"WeChatAIBot"/"target.json").unlink(missing_ok=True)
            self.close()

    def bind_account(self):
        wxid=simpledialog.askstring("绑定机器人微信号",
            "在机器人微信打开「指定群聊」，关闭资料卡。\n输入机器人自己的微信号（非昵称），匹配成功后将替换本机绑定。\n仅本机核对，不会发给模型。",
            parent=self.root,show="*")
        if wxid:
            self.detect(bind_id=wxid)

    def detect(self,bind_id=None):
        def task():
            self.queue.put(("group",None))
            record=plan.load()
            if record.get("access"):
                self.queue.put(("account",record.get("email","ChatGPT")))
            if self.auto and not bind_id:
                # Launch the locally installed desktop client only if no client exists.
                path=Path(os.environ.get("ProgramFiles","C:/Program Files"))/"Tencent/Weixin/Weixin.exe"
                running=subprocess.run(["tasklist","/FI","IMAGENAME eq Weixin.exe","/NH"],capture_output=True,
                                       creationflags=subprocess.CREATE_NO_WINDOW,timeout=5)
                if path.is_file() and b"weixin.exe" not in running.stdout.lower():
                    subprocess.Popen([str(path)],cwd=path.parent,creationflags=subprocess.CREATE_NO_WINDOW)
                    self.log("已启动微信。如需扫码，请完成微信登录，程序会自动连接。")
                for i in range(40):
                    if self.cancel.is_set():return
                    try:
                        link.call("focus")
                        group=Group.connected()
                        break
                    except Blocked as exc:
                        if i==39 or "绑定缺失" in str(exc):raise
                        if not i%8:self.log("正在等待机器人微信登录并定位指定群聊…")
                        if self.cancel.wait(2):return
            else:
                group=Group.connected(bind_id=bind_id)
            self.queue.put(("group",group))
            self.log(("已绑定机器人微信号。" if bind_id else "微信号和目标群已核对。") + ("请登录 ChatGPT。" if not record.get("access") else ""))
            if record.get("access") and not self.catalog and not self.cancel.is_set():
                self.fetch()
        self.launch("检测微信",task)

    def fetch(self):
        self.log("正在获取账号可用的模型列表…")
        try:
            models=plan.models()
        except NetworkIssue:
            self.log("模型列表暂时无法加载，3 秒后自动重试一次。")
            if self.cancel.wait(3):
                return
            models=plan.models()
        self.queue.put(("catalog",models))
        self.log(f"已获取 {len(models)} 个可用模型，请选择。")

    def login(self):
        def task():
            self.log("请在浏览器中登录并确认套餐权限。")
            record=plan.login(self.cancel)
            self.queue.put(("account",record["email"]))
            if not record.get("welcomed"):
                record["welcomed"]=True
                plan.save(record)
                self.queue.put(("welcome",None))
            self.fetch()
        self.launch("等待登录",task)

    def logout(self):
        def task():
            ok=plan.logout()
            self.queue.put(("account",None))
            self.queue.put(("catalog",[]))
            self.log("已退出登录。" if ok else "本地已退出，远端撤销未确认，请检查 ChatGPT 设置。")
        if messagebox.askyesno("退出登录","退出本软件的 ChatGPT 登录并撤销此会话吗？",default="no"):
            self.launch("退出登录",task)

    def refresh_models(self):
        self.launch("刷新模型",self.fetch)

    def chosen(self):
        i=self.model.current()
        if i<0 or i>=len(self.catalog):
            self.log("请先登录并刷新可用模型。")
            return None
        return plan.Plan(self.catalog[i][1])

    def probe(self):
        provider=self.chosen()
        if not provider:
            return
        def task():
            ans=provider.ask("37+58 等于几？只回答数字。",self.cancel,lambda:None,self.log)
            self.log("测试通过，模型答复 95。未发送微信。" if ans=="95" else "回答未通过固定题校验。未发送微信。")
        self.launch("测试模型",task)

    def offline(self):
        self.launch("离线演示",lambda:demo(self.cancel,self.log))

    def listen(self):
        if not self.group:
            self.log("请先点击右上角「重新检测」，等微信群显示绿色已连接后再开始监听。")
            return
        provider=self.chosen()
        if not provider:
            return
        opts=Options(self.nick.get().strip())
        group=self.group
        fallback=self.current_fallback()
        def listen_until_stopped():
            # Keep Windows awake only during this worker's lifetime, without
            # requiring the display to stay on or changing the power plan.
            power=ct.windll.kernel32.SetThreadExecutionState
            active=power(0x80000001)  # ES_CONTINUOUS | ES_SYSTEM_REQUIRED
            try:
                if not active:
                    self.log("无法阻止自动睡眠，请保持电脑唤醒。")
                link.call("park",channel=group.gid)
                self.queue.put(("parked",True))
                self.log("已收起机器人微信，可最小化本程序。")
                voice_local.listening(self.log)
                run_parallel(group,provider,opts,self.cancel,self.log,preferences=self.preferences,members=self.members,
                    propose=lambda k,v:self.queue.put(("proposal",(k,v))),
                    profiles=self.profiles,profile_propose=self.post_profile_proposal,
                    fallback=fallback)
            finally:
                voice_local.stop()
                try:link.call("restore")
                except Blocked:pass
                self.queue.put(("parked",False))
                if active:
                    power(0x80000000)
        self.launch("群聊监听",listen_until_stopped)

    def toggle_window(self):
        if self.job!="群聊监听" or not self.group:
            self.log("监听时可以在这里显示或收起微信。")
            return
        def switch():
            try:
                link.call("restore" if self.parked else "park",channel=self.group.gid)
                self.queue.put(("parked",not self.parked))
            except Blocked as exc:self.log(str(exc))
        threading.Thread(target=switch,daemon=True).start()

    def pause(self):
        self.auto=False
        self.cancel.set()
        self.status.configure(text="正在停止。已经发出的请求无法撤回。")

    def close(self):
        self.cancel.set()
        voice_local.stop()
        if self.local_image is not None:
            self.local_image.abort_app_close()
        if link.process is not None:
            try:link.call("restore")
            except Blocked:pass
        self.root.destroy()


LEGACY_TITLE="Group Relay  ·  微信直连版"
PREVIOUS_TITLE=LEGACY_TITLE+" 2.21"
TITLE=LEGACY_TITLE+" 2.30"


def main():
    if "--self-test-serena" in sys.argv:
        # Exercise the real 24 kHz product route without touching WeChat.
        import studio,io,wave
        from unittest.mock import patch
        from threading import Event
        preparing=Event()
        with patch.object(voice_local,"current",return_value="Serena"):
            try:
                voice_local.listening(lambda _:preparing.set())
                assert preparing.wait(6)
                for message in ("嗨，今天过得怎么样呀？","晚安，明天见。"):
                    data=studio.make("wav",message).data
                    with wave.open(io.BytesIO(data),"rb") as w:
                        assert w.getframerate()==24000 and w.getnframes()>9000
            finally:voice_local.stop()
        return
    if "--self-test" in sys.argv:
        import studio
        assert voice_local.wav("自动测试",voice_local.NAMES[0])[:4]==b"RIFF"
        for kind in "docx xlsx pptx pdf png csv txt md wav".split():
            product=studio.make(kind,"内容,结果\n测试文本,12")
            if kind=="wav":
                assert product.data[:4]==b"RIFF"
            else:
                body,pictures=studio.read_file(product.filename,product.data)
                assert "测试文本" in body or pictures,kind
        return
    if hasattr(ct,"windll"):
        ct.windll.user32.SetProcessDPIAware()
        ct.windll.shell32.SetCurrentProcessExplicitAppUserModelID("GroupRelay.Desktop.Local")
        create=ct.windll.kernel32.CreateMutexW
        create.restype=ct.c_void_p
        mutex=create(None,False,ct.c_wchar_p("Local\\GroupRelayDesktopOne"))
        if not mutex or ct.windll.kernel32.GetLastError()==183:
            find=ct.windll.user32.FindWindowW
            find.restype=ct.c_void_p
            handle=find(None,ct.c_wchar_p(TITLE)) or find(None,ct.c_wchar_p(PREVIOUS_TITLE)) or find(None,ct.c_wchar_p(LEGACY_TITLE))
            if handle:
                ct.windll.user32.ShowWindow(ct.c_void_p(handle),9)
                ct.windll.user32.SetForegroundWindow(ct.c_void_p(handle))
            return
    root=tk.Tk()
    try:
        panel=Panel(root)
    except (Blocked,OSError) as exc:
        messagebox.showerror("Group Relay",user_error(exc),parent=root)
        root.destroy()
        return
    if "--check-startup" in sys.argv:
        def check():
            if panel.job:
                root.after(200,check)
                return
            if not panel.group or not panel.catalog or panel.model.current()<0:
                root.destroy()
                sys.exit(2)
            root.destroy()
        root.after(750,check)
    root.mainloop()


if __name__=="__main__":
    main()
