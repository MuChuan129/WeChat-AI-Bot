"""A single, user-selected local image. No group, history, file path logs, or fallback."""
import base64
import io
import threading
import tkinter as tk
from tkinter import filedialog, messagebox

from PIL import Image, ImageTk

from bridge import Blocked, NetworkIssue, SkipQuestion
from fallback_provider import ConfirmedQuotaExhausted
from image_input import load_local_image, LocalImageError
from plan import PictureRejected, PicturePolicyRejected, ConfirmedQuotaAfterOutput

BG = "#eff4f3"
INK = "#102e2f"
GRAY = "#506b6b"
ACCENT = "#087e6c"
WHITE = "#ffffff"

QUESTION_LIMIT = 500


def normalized_question(text):
    if not isinstance(text,str):
        return ""
    text=text.strip()
    if not text or len(text)>QUESTION_LIMIT or "\x00" in text:
        return ""
    return text


def decode_selection(path, cancel):
    """Return only normalized in-memory image bytes; never report the path."""
    if cancel.is_set():
        return None
    try:
        picture=load_local_image(path)
    except (LocalImageError, OSError, ValueError, TypeError):
        return ("error","无法安全读取这张图片，请选择有效的 JPG 或 PNG 后重试。")
    if cancel.is_set():
        return None
    return ("decoded",picture)


def identify_selection(provider, question, picture, cancel, confirmed):
    """Only a positive per-request confirmation can cross the model boundary."""
    query=normalized_question(question)
    if confirmed is not True or not query or not picture or cancel.is_set():
        return None

    def before():
        if cancel.is_set():
            raise SkipQuestion("本次选图识别已取消。")

    try:
        answer=provider.ask_local_image(query,cancel,before,lambda _line:None,picture=picture)
    except (ConfirmedQuotaExhausted, ConfirmedQuotaAfterOutput):
        return ("error","ChatGPT 套餐用量已受限，本次未自动调用备用。")
    except PicturePolicyRejected:
        return ("error","本次图片未通过内容检查，未自动重试，也未调用备用。")
    except PictureRejected:
        return ("error","所选 ChatGPT 主模型未接受图片，请核对模型或图片后重试。")
    except NetworkIssue:
        return ("error","网络或模型服务暂不可用。未自动重试、未切换备用。")
    except LocalImageError:
        return ("error","图片未通过安全校验，请重新选择。")
    except (Blocked,OSError,ValueError,TypeError):
        return ("error","ChatGPT 未完成本次识图，请检查登录、模型或用量。未启用备用。")
    if cancel.is_set():
        return None
    if not isinstance(answer,str) or not answer.strip():
        return ("error","未取得有效答复。未自动重试。")
    return ("answer",answer)


class LocalOperation:
    """Own exactly one physical worker. A cancelled worker retains the lock
    until it has actually returned, even if its window has already closed."""
    def __init__(self, action):
        self.cancel=threading.Event()
        self.done=threading.Event()
        self._lock=threading.Lock()
        self._result=None
        self._thread=threading.Thread(target=self._run,args=(action,),daemon=True)
        self._thread.start()

    def _run(self,action):
        try:
            value=action(self.cancel)
        except Exception:
            # Never retain exception text/traceback or route raw data to logs.
            value=("error","本地识图操作未完成。未自动重试。")
        with self._lock:
            if not self.cancel.is_set():
                self._result=value
        self.done.set()

    def discard(self):
        with self._lock:
            self.cancel.set()
            self._result=None

    def take(self):
        with self._lock:
            result=None if self.cancel.is_set() else self._result
            self._result=None
            return result


class LocalImagePanel:
    """One modal view; input, preview, and results stay in memory only."""
    def __init__(self, root, p, font, provider, model_name, released, draining=None):
        self.root=root
        self.p=p
        self.font=font
        self.provider=provider
        self.model_name=model_name
        self._release_callback=released
        self._draining_callback=draining
        self._released=False
        self._closing=False
        self._timer=None
        self.operation=None
        self.picture=None
        self.photo=None
        w=self.window=tk.Toplevel(root)
        try:
            w.title("选图识别 · 仅本地结果")
            w.configure(bg=BG)
            w.transient(root)
            w.resizable(False,False)
            width,height=p(706),p(640)
            x=max(0,(root.winfo_screenwidth()-width)//2)
            y=max(0,(root.winfo_screenheight()-height)//2)
            w.geometry(f"{width}x{height}+{x}+{y}")
            w.protocol("WM_DELETE_WINDOW",self.close)
            self.label(w,"本地图片识别",24,18,20,True)
            self.label(w,"选图并填写问题，点击识别后发送给模型。结果不自动回微信群。",24,52,13,color=GRAY)
            self.model_caption=self.label(w,"ChatGPT 主模型："+str(model_name),24,79,13,True,ACCENT,654)
            self.choose_button=self.button(w,"选择 JPG / PNG",self.choose,24,111,157,35)
            self.clear_button=self.button(w,"清除图片",self.clear,189,111,103,35)
            self.picture_label=self.label(w,"未选择图片",308,119,13,color=GRAY)
            preview_frame=tk.Frame(w,bg=WHITE,highlightbackground="#d2e2df",highlightthickness=1)
            preview_frame.place(x=p(24),y=p(157),width=p(312),height=p(243))
            self.preview=tk.Label(preview_frame,text="图片预览",bg=WHITE,fg=GRAY,font=font(15))
            self.preview.pack(fill="both",expand=True,padx=p(6),pady=p(6))
            self.label(w,"你想了解图片的什么？",354,158,14,True)
            self.question=tk.Text(w,wrap="word",font=font(14),bg=WHITE,fg=INK,relief="flat",padx=p(9),pady=p(8))
            self.question.place(x=p(354),y=p(188),width=p(328),height=p(153))
            self.label(w,"限 500 字。请确认有权处理所选图片。",354,349,12,color=GRAY,wrap=326)
            self.label(w,"不带群聊、档案、历史；不调用备用模型。",354,373,12,color=GRAY,wrap=326)
            self.label(w,"识别结果 · 仅在本窗口显示",24,414,14,True)
            self.answer=tk.Text(w,wrap="word",font=font(14),bg=WHITE,fg=INK,relief="flat",
                                padx=p(9),pady=p(8),state="disabled")
            self.answer.place(x=p(24),y=p(442),width=p(658),height=p(131))
            self.status=self.label(w,"未发送任何图片。",24,587,13,color=GRAY,wrap=380)
            self.close_button=self.button(w,"关闭",self.close,448,588,94,37,WHITE,INK)
            self.submit_button=self.button(w,"开始识别",self.submit,550,588,132,37,ACCENT,WHITE)
            self._refresh_controls()
            w.grab_set()
        except Exception:
            w.destroy()
            raise

    def label(self,parent,text,x,y,size,bold=False,color=INK,wrap=0):
        label=tk.Label(parent,text=text,font=self.font(size,bold),bg=BG,fg=color,anchor="w",
                       justify="left",wraplength=self.p(wrap),padx=0,pady=0)
        label.place(x=self.p(x),y=self.p(y))
        return label

    def button(self,parent,text,command,x,y,width,height,bg=WHITE,fg=ACCENT):
        button=tk.Button(parent,text=text,font=self.font(13,True),bg=bg,fg=fg,
                         relief="flat",bd=0,cursor="hand2",command=command,
                         disabledforeground="#91aaa5")
        button.place(x=self.p(x),y=self.p(y),width=self.p(width),height=self.p(height))
        return button

    def _set_answer(self,text):
        self.answer.configure(state="normal")
        self.answer.delete("1.0","end")
        if text:
            self.answer.insert("1.0",text)
        self.answer.configure(state="disabled")

    def _refresh_controls(self):
        busy=self.operation is not None
        self.choose_button.configure(state="disabled" if busy else "normal")
        self.clear_button.configure(state="normal" if self.picture and not busy else "disabled")
        self.submit_button.configure(state="normal" if self.picture and not busy else "disabled")
        self.question.configure(state="disabled" if busy else "normal")
        self.close_button.configure(text="取消并关闭" if busy else "关闭")

    def _clear_sensitive(self):
        self.picture=None
        self.preview.configure(image="",text="图片预览")
        self.photo=None
        self.picture_label.configure(text="未选择图片")
        self.question.configure(state="normal")
        self.question.delete("1.0","end")
        self._set_answer("")

    def clear(self):
        if self.operation is not None or self._closing:
            return
        self._clear_sensitive()
        self.status.configure(text="已清除。未发送任何新图片。")
        self._refresh_controls()

    def choose(self):
        if self.operation is not None or self._closing:
            return
        selected=filedialog.askopenfilename(parent=self.window,title="选取你要识别的一张图片",
                    filetypes=[("JPEG/PNG","*.jpg *.jpeg *.png"),("JPEG","*.jpg *.jpeg"),("PNG","*.png")])
        if not selected:
            return
        self._clear_sensitive()
        # The source path is confined to this decoding operation. No app
        # history, logs, widgets, model payloads, or returned values contain it.
        self._start(lambda cancel:decode_selection(selected,cancel),"正在本机校验图片…")

    def _show_preview(self,picture):
        # Preview this same validated image; final model submission applies
        # the normal strict JPEG validation/encoding boundary once more.
        data=base64.b64decode(picture,validate=True)
        with Image.open(io.BytesIO(data)) as original:
            original.load()
            width,height=original.size
            preview=original.copy()
        try:
            preview.thumbnail((self.p(290),self.p(227)),Image.Resampling.LANCZOS)
            photo=ImageTk.PhotoImage(preview,master=self.window)
        finally:
            preview.close()
        self.picture=picture
        self.photo=photo
        self.preview.configure(image=photo,text="")
        self.picture_label.configure(text=f"{width} × {height} · 就绪")
        self.status.configure(text="图片已在本机校验，尚未发送。")

    def submit(self):
        if self.operation is not None or self._closing or not self.picture:
            return
        question=normalized_question(self.question.get("1.0","end-1c"))
        if not question:
            self.status.configure(text="请填写 1 至 500 字的识图问题。")
            return
        approved=True  # The explicit submit button covers this single selected picture.
        picture=self.picture
        provider=self.provider
        self._set_answer("")
        self._start(lambda cancel:identify_selection(provider,question,picture,cancel,approved),
                    "正在向所选 ChatGPT 主模型提交…")

    def _start(self,action,status):
        if self.operation is not None or self._closing:
            return
        self.status.configure(text=status)
        self.operation=LocalOperation(action)
        self._refresh_controls()
        self._schedule_poll()

    def _schedule_poll(self):
        if self._timer is None and not self._released:
            self._timer=self.root.after(100,self._poll)

    def _poll(self):
        self._timer=None
        operation=self.operation
        if operation is not None and not operation.done.is_set():
            self._schedule_poll()
            return
        self.operation=None
        value=operation.take() if operation is not None else None
        if self._closing:
            self._finish()
            return
        if value is not None:
            kind,content=value
            if kind=="decoded":
                try:
                    self._show_preview(content)
                except Exception:
                    self._clear_sensitive()
                    self.status.configure(text="无法显示安全预览，未发送。")
            elif kind=="answer":
                self._set_answer(content)
                self.status.configure(text="识别完成。结果仅在本窗口显示。")
            else:
                self.status.configure(text=content)
        self._refresh_controls()

    def close(self):
        if self._closing:
            return
        self._closing=True
        if self.operation is not None:
            self.operation.discard()
        self._clear_sensitive()
        self.window.grab_release()
        self.window.destroy()
        if self.operation is not None and not self.operation.done.is_set():
            # Keep the outer app locked until the physical worker returns.
            callback=getattr(self,"_draining_callback",None)
            if callback is not None:
                callback()
            self._schedule_poll()
        else:
            self.operation=None
            self._finish()

    def _finish(self):
        if self._released:
            return
        self._released=True
        if self._timer is not None:
            try:
                self.root.after_cancel(self._timer)
            except tk.TclError:
                pass
            self._timer=None
        self.provider=None
        callback=self._release_callback
        self._release_callback=None
        self._draining_callback=None
        if callback is not None:
            callback()

    def abort_app_close(self):
        # The root itself is exiting; no callback may enable another job.
        self._release_callback=None
        self._draining_callback=None
        if not self._closing:
            self.close()
        if self.operation is not None:
            self.operation.discard()
        self._finish()
