"""Local settings editor. Chat proposals only become settings on explicit save."""
import tkinter as tk
from tkinter import ttk, messagebox
from preferences import Style
from bridge import Blocked

TEAL, INK, SOFT, PALE, GRAY = "#087e6c", "#102e2f", "#e6f5ef", "#f1f6f5", "#486563"


def edit(panel):
    if panel.editor is not None:
        panel.editor.lift()
        return
    prefs=panel.preferences
    style,_=prefs.snapshot()
    w=panel.editor=tk.Toplevel(panel.root)
    w.title("记忆与规则  ·  Group Relay")
    w.configure(bg="white")
    w.transient(panel.root)
    w.resizable(False,False)
    p=panel.p
    width,height=p(650),p(586)
    x=max(0,min(panel.root.winfo_screenwidth()-width,panel.root.winfo_rootx()+p(100)))
    y=max(20,min(panel.root.winfo_screenheight()-height-70,panel.root.winfo_rooty()))
    w.geometry(f"{width}x{height}+{x}+{y}")
    w.grab_set()
    def label(text,x,y,size=13,bold=False,fg=INK):
        return panel.label(w,text,x,y,size,bold,fg)
    def btn(text,fn,x,y,width,primary=False):
        return panel.button(w,text,fn,x,y,width,34,TEAL if primary else SOFT,
                            "white" if primary else TEAL,False)
    def field(y,text):
        box=tk.Text(w,wrap="char",undo=True,font=panel.font(14),fg=INK,bg=PALE,
                    bd=0,highlightthickness=1,highlightbackground="#d2e2df",
                    highlightcolor=TEAL,padx=p(10),pady=p(7))
        box.place(x=p(24),y=p(y),width=p(600),height=p(84))
        scroll=ttk.Scrollbar(w,orient="vertical",command=box.yview)
        scroll.place(x=p(610),y=p(y+2),height=p(80),width=p(12))
        box.configure(yscrollcommand=scroll.set)
        box.insert("1.0",text)
        box.edit_reset()
        return box

    label("记忆与规则",24,16,21,True)
    label("只在「机器人示例群」群中使用。长期规则与备注会随提问发给模型，请勿写入隐私。",24,51,13,False,GRAY)
    period=tk.BooleanVar(w,value=style.no_stop)
    tk.Checkbutton(w,text="回复末尾不加句号（保留问号、感叹号和省略号）",
                   variable=period,fg=TEAL,bg="white",activebackground="white",
                   font=panel.font(14,True),cursor="hand2").place(x=p(20),y=p(77))
    label("长期规则",24,117,15,True)
    label("每行一条，例如「先说结论，尽量用两句话回答」",115,119,12,False,GRAY)
    rules=field(144,style.rules)
    label("长期备注",24,242,15,True)
    label("例如「每周六晚上八点是固定活动时间」",115,244,12,False,GRAY)
    notes=field(269,style.notes)
    label("本次对话",24,373,15,True)
    depth=ttk.Combobox(w,values=("关闭","最近 2 轮","最近 4 轮","最近 6 轮","最近 10 轮"),
                       state="readonly",font=panel.font(13))
    depths=(0,2,4,6,10)
    depth.current(depths.index(style.depth))
    depth.place(x=p(117),y=p(366),width=p(138),height=p(34))
    label("仅本次监听，结束自动清空",268,375,12,False,GRAY)
    def reset():
        prefs.clear_recent()
        clear.configure(text="已清空")
        panel.log("已清除本次上下文，下次提问重新开始。")
    clear=btn("清空上下文",reset,502,366,122)
    panel.line(w,24,415,600)
    proposal=label("",24,430,13,True)
    preview=label("",24,457,12,False,GRAY)
    accepted=[]
    def refresh():
        if panel.proposals:
            key,text=panel.proposals[0]
            kind="长期规则" if key=="rules" else "长期备注"
            proposal.configure(text=f"群内提议（{len(panel.proposals)}） · {kind}，尚未保存")
            preview.configure(text=text[:26]+("…" if len(text)>26 else ""))
            append.place(x=p(414),y=p(437),width=p(114),height=p(34))
            ignore.place(x=p(536),y=p(437),width=p(86),height=p(34))
        else:
            append.place_forget()
            ignore.place_forget()
            proposal.configure(text="监听时，也可以在群里提出新指令")
            preview.configure(text="例如「@豆灵 /规则 少用表情」或「@豆灵 /记住 周六聚会」。仅在这里保存后生效。")
        panel.sync_summary()
    def take(keep):
        if not panel.proposals:
            return
        key,text=panel.proposals.pop(0)
        if keep:
            box=rules if key=="rules" else notes
            old=box.get("1.0","end-1c").strip()
            if text not in old.splitlines():
                box.insert("end-1c",("\n" if old else "")+text)
                box.see("end")
            accepted.append((key,text))
        refresh()
    append=btn("加入编辑框",lambda:take(True),414,437,114)
    ignore=btn("忽略",lambda:take(False),536,437,86)
    refresh()
    panel.line(w,24,501,600)
    label("加密保存在本机，下一次提问生效",24,532,12,False,GRAY)
    def close(saved=False):
        if not saved:
            panel.proposals[:0]=accepted
        panel.editor=None
        panel.sync_summary()
        w.destroy()
    def commit():
        updated=Style(rules.get("1.0","end-1c").strip(),notes.get("1.0","end-1c").strip(),
                      period.get(),depths[depth.current()])
        try:
            prefs.save(updated)
        except (Blocked,OSError,ValueError):
            messagebox.showerror("保存失败","两栏各限 1200 字。请检查长度或本地存储权限。",parent=w)
            return
        panel.log("记忆与规则已保存，将从下一次提问开始使用。")
        close(True)
    btn("取消",close,397,523,84)
    btn("保存并应用",commit,490,523,134,True)
    w.protocol("WM_DELETE_WINDOW",close)
    w.bind("<Escape>",lambda _:close())
    w.bind("<Control-Return>",lambda _:commit())
    rules.focus_set()
