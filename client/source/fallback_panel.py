"""Local list of named DeepSeek API backups. Never reads or displays a saved Key."""
import tkinter as tk
from tkinter import ttk, messagebox

from bridge import Blocked
from provider_registry import MODELS
from profile_panel import profile_targets

WHITE, INK, GRAY, TEAL, SOFT = "#ffffff", "#102e2f", "#506b6b", "#087e6c", "#e6f5ef"



def selected_entry(status):
    return next((entry for entry in status.entries if entry.id == status.selected_id), None)


def entry_text(entry):
    return f"{entry.label} · {entry.model}"


def entry_state(entry, pair):
    if not entry.has_key:
        return "缺少密钥"
    if entry.consent and entry.pair_scope != pair:
        return "成员变化 · 需重新同意"
    if entry.enabled and entry.pair_scope == pair and pair:
        return "已启用 · 已授权"
    if entry.consent and pair and entry.pair_scope == pair:
        return "已授权 · 可直接选用"
    if entry.selected:
        return "已选 · 未启用"
    return "已保存 · 未验证"


def fallback_status_text(status, pair):
    current = selected_entry(status)
    if current is None:
        return "未选备用 · 默认关闭" if status.entries else "未配置 · 添加 API Key"
    if status.enabled and current.enabled and current.has_key and pair and current.pair_scope == pair:
        return "已启用 · 仅明确额度耗尽"
    if current.pair_scope and current.pair_scope != pair:
        return "成员变化 · 需重新同意"
    return "已选 · 未启用"


def choose_backup(registry, entry, pair):
    """A deliberate selection may activate an already authorized, unchanged option."""
    if entry.consent and entry.has_key and pair and entry.pair_scope == pair:
        registry.activate_saved(entry.id,pair_scope=pair)
        return True
    registry.select(entry.id)
    return False


def fallback_runtime(registry, rows):
    """Delegate exact selected ID, model, pair and revision binding to the registry."""
    _, pair, _ = profile_targets(rows)
    return registry.runtime(pair)


def edit_fallback(panel):
    if panel.job:
        panel.log("请先停止监听并等待任务结束，再管理 API 备用模型。")
        return
    if panel.editor is not None:
        panel.editor.lift()
        return
    rows = panel.members.snapshot()
    _, pair, names = profile_targets(rows)
    registry = panel.provider_registry
    try:
        before = registry.status()
    except (Blocked,OSError) as exc:
        messagebox.showerror("备用模型",str(exc) if isinstance(exc,Blocked) else "无法读取备用模型设置。",parent=panel.root)
        return

    p = panel.p
    w = panel.editor = tk.Toplevel(panel.root)
    w.title("管理 API 备用模型 · DeepSeek 官方")
    w.configure(bg=WHITE)
    w.transient(panel.root)
    width,height=p(768),p(620)
    x=max(0,min(w.winfo_screenwidth()-width,panel.root.winfo_rootx()+p(49)))
    y=max(8,min(w.winfo_screenheight()-height-p(50),panel.root.winfo_rooty()))
    w.geometry(f"{width}x{height}+{x}+{y}")
    w.resizable(False,False)
    w.grab_set()

    def label(text,x,y,size=13,bold=False,color=INK,wrap=0):
        return panel.label(w,text,x,y,size,bold,color,wrap)
    def button(text,action,x,y,width,main=False):
        return panel.button(w,text,action,x,y,width,32,TEAL if main else SOFT,
                            WHITE if main else TEAL,False)

    label("API 备用模型",24,12,21,True)
    label("保存一个 Key 即新增一项；以后可直接选用。名称和模型可见，Key 本机加密、不回显。",24,42,13,False,GRAY,715)
    label("仅在 ChatGPT 明确额度耗尽且无输出时备用；DeepSeek 独立计费，只发送当次匿名文字，不发送历史、档案、图片。",24,66,12,False,GRAY,715)
    state = label("",24,103,15,True,TEAL,714)
    listing=ttk.Treeview(w,columns=("name","model","saved","state"),show="headings",selectmode="browse")
    listing.heading("name",text="选项名称")
    listing.heading("model",text="官方模型")
    listing.heading("saved",text="密钥状态")
    listing.heading("state",text="备用授权")
    listing.column("name",width=p(180),stretch=True)
    listing.column("model",width=p(155),stretch=False)
    listing.column("saved",width=p(146),stretch=False)
    listing.column("state",width=p(210),stretch=True)
    listing.place(x=p(24),y=p(136),width=p(703),height=p(121))
    scroll=ttk.Scrollbar(w,orient="vertical",command=listing.yview)
    scroll.place(x=p(728),y=p(136),width=p(14),height=p(121))
    listing.configure(yscrollcommand=scroll.set)
    refs={}
    # A form can either add a separate item, or edit the currently highlighted one.
    # Never fill the Key from storage, never combine an unapproved Key replacement with enable.
    label("新增 / 修改选项",24,271,14,True)
    label("名称",24,302,12,False,GRAY)
    name=tk.Entry(w,font=panel.font(13),bg="#eff4f3",fg=INK)
    name.place(x=p(76),y=p(294),width=p(260),height=p(32))
    label("模型",351,302,12,False,GRAY)
    model=ttk.Combobox(w,state="readonly",values=MODELS,font=panel.font(13))
    model.place(x=p(405),y=p(294),width=p(335),height=p(32))
    label("新 Key",24,342,12,False,GRAY)
    secret=tk.Entry(w,show="*",font=panel.font(13),bg="#eff4f3",fg=INK)
    secret.place(x=p(76),y=p(334),width=p(410),height=p(32))
    label("仅本机输入；不回显旧值",500,342,12,False,GRAY)
    confirms=[tk.BooleanVar(w,value=False),tk.BooleanVar(w,value=False)]
    checkboxes=[]
    for i, person in enumerate(names):
        chk=tk.Checkbutton(w,variable=confirms[i],bg=WHITE,fg=INK,activebackground=WHITE,
                           font=panel.font(12),anchor="w",justify="left",wraplength=p(705),
                           text=f"{person} 本人同意：仅明确额度耗尽时，允许所选 DeepSeek 模型接收当次匿名文字，并独立计费。")
        chk.place(x=p(24),y=p(466+i*30),width=p(713),height=p(30))
        checkboxes.append(chk)
    label("每轮监听仍须两位成员分别发新的有效 @豆灵 完成本轮核对。",24,530,12,False,GRAY,710)

    def clear_checks():
        for var in confirms:
            var.set(False)

    def guard():
        if panel.job or panel.members.snapshot()!=rows:
            raise Blocked("成员或运行状态已改变，请关闭窗口并重新打开核对。")

    def error(exc):
        messagebox.showerror("API 备用模型",
            str(exc) if isinstance(exc,Blocked) else "本机设置操作失败，请检查本机存储权限。",parent=w)

    def highlighted():
        selection=listing.selection()
        return refs.get(selection[0]) if selection else None

    def set_field(entry):
        name.delete(0,"end")
        secret.delete(0,"end")
        model.set(entry.model if entry else MODELS[0])
        if entry:
            name.insert(0,entry.label)
        clear_checks()

    def on_select(_=None):
        set_field(highlighted())
        update_controls()

    def update_controls():
        entry=highlighted()
        for b in (rename,change,key_update,pick,remove,duplicate):
            b.configure(state="normal" if entry else "disabled")
        # Authorization can only be granted for the actual active selection.
        enable.configure(state="normal" if entry and entry.selected and entry.has_key and pair else "disabled")
        for box in checkboxes:
            box.configure(state="normal" if entry and entry.selected and pair else "disabled")

    def refresh(choose=None):
        status=registry.status()
        current=selected_entry(status)
        caption=entry_text(current)+" · "+fallback_status_text(status,pair) if current else fallback_status_text(status,pair)
        state.configure(text=caption)
        for item in listing.get_children():
            listing.delete(item)
        refs.clear()
        for item in status.entries:
            refs[item.id]=item
            listing.insert("","end",iid=item.id,values=(item.label,item.model,
                "已保存 / 未验证" if item.has_key else "未设置",
                ("★ " if item.selected else "")+entry_state(item,pair)))
        key=choose if choose in refs else status.selected_id
        if key in refs:
            listing.selection_set(key)
            listing.see(key)
            set_field(refs[key])
        else:
            set_field(None)
        update_controls()
        panel.sync_settings_summary()
        return status

    def new_form():
        selection=listing.selection()
        if selection:
            listing.selection_remove(*selection)
        set_field(None)
        name.focus_set()
        update_controls()

    def close():
        secret.delete(0,"end")
        panel.editor=None
        panel.sync_settings_summary()
        w.destroy()

    def action(kind):
        entry=highlighted()
        try:
            guard()
            if kind=="add":
                value=secret.get().strip()
                if not value or not name.get().strip() or model.get() not in MODELS:
                    raise Blocked("新增必须填写独立名称、选择官方模型，并输入新 API Key。")
                added=registry.add(name.get().strip(),model.get(),value)
                panel.log("已新增本机 API 选项；未调用模型、未自动启用。")
                refresh(added)
                return
            if kind in ("disable","revoke"):
                registry.disable(revoke=kind=="revoke")
                panel.log("备用已停用并撤回同意，密钥选项保留。" if kind=="revoke" else
                          "备用已暂时停用，已有同意和密钥保留。")
                refresh(entry.id if entry else None)
                return
            if not entry:
                raise Blocked("请先选中一个已保存的 API 选项。")
            if kind=="duplicate":
                if secret.get().strip() or not entry.has_key or not name.get().strip() or model.get() not in MODELS:
                    raise Blocked("请填写新名称并选择模型；沿用已保存 Key 时不要填写新 Key。")
                added=registry.duplicate_model(entry.id,name.get().strip(),model.get())
                panel.log("已沿用加密 Key 新增另一个 API 选项，未授权、未自动启用。")
                refresh(added)
                return
            if kind=="rename":
                registry.rename(entry.id,name.get().strip())
                panel.log("已更新备用模型选项名称。")
            elif kind=="model":
                if model.get() not in MODELS:
                    raise Blocked("请选择官方模型。")
                registry.change_model(entry.id,model.get())
                panel.log("模型已修改；须重新确认同意才能启用。")
            elif kind=="key":
                value=secret.get().strip()
                if not value:
                    raise Blocked("更换 Key 时请在遮蔽输入框输入新 Key。")
                registry.replace_key(entry.id,value)
                panel.log("Key 已加密更换；须重新确认同意才能启用。")
            elif kind=="select":
                if secret.get().strip() or model.get()!=entry.model or name.get().strip()!=entry.label:
                    clear_checks()
                    messagebox.showerror("API 备用模型","表单含未保存的修改，请先保存或清空，再选择已保存的备用项。",parent=w)
                    return
                if not entry.selected or not entry.enabled:
                    active=choose_backup(registry,entry,pair)
                    panel.log("已选择此前授权的备用并启用。" if active else
                              "已选择备用项；未授权或成员变化，需双方同意后启用。")
            elif kind=="delete":
                warning="删除此新版本机 API 选项、对应密钥记录及授权？此操作不可撤回。"
                if entry.legacy:
                    warning+="\n旧版本专用回退配置仍保留，不会在这里删除。"
                if not messagebox.askyesno("删除选项",warning,parent=w,default="no"):
                    return
                registry.delete(entry.id)
                panel.log("已移除此新版备用选项。")
                refresh()
                return
            elif kind=="enable":
                # No implicit selection, and never reuse checkbox approval after a change.
                if not entry.selected or not pair or not all(v.get() for v in confirms):
                    raise Blocked("请先选为当前备用，并由两位已绑定成员分别确认同意。")
                if secret.get().strip() or model.get()!=entry.model or name.get().strip()!=entry.label:
                    raise Blocked("表单含未保存的修改，请先保存，再确认所选的模型与授权。")
                registry.enable(entry.id,pair_scope=pair,consent=True,renew_consent=True)
                panel.log("当前备用已针对本成员组合启用，仅明确额度耗尽时调用。")
            refresh(entry.id)
        except (Blocked,OSError) as exc:
            secret.delete(0,"end")
            clear_checks()
            error(exc)

    duplicate=button("沿用选中 Key 新增",lambda:action("duplicate"),540,263,200)
    button("清空表单",new_form,24,380,105)
    button("保存新增",lambda:action("add"),138,380,113,True)
    rename=button("修改名称",lambda:action("rename"),260,380,106)
    change=button("更换模型",lambda:action("model"),375,380,106)
    key_update=button("更新 Key",lambda:action("key"),490,380,106)
    remove=button("删除选项",lambda:action("delete"),606,380,117)

    pick=button("选为备用（已有授权可直接用）",lambda:action("select"),24,424,250)
    button("暂时停用（保留同意）",lambda:action("disable"),285,424,222)
    button("停用并撤回同意",lambda:action("revoke"),518,424,205)
    enable=button("双方同意并启用",lambda:action("enable"),24,566,176,True)
    button("关闭",close,643,566,97)
    label("新增、换 Key 或换模型须重新确认同意；已有有效授权无需再填 Key。",216,570,12,False,GRAY,410)
    listing.bind("<<TreeviewSelect>>",on_select)
    w.protocol("WM_DELETE_WINDOW",close)
    w.bind("<Escape>",lambda _:close())
    try:
        refresh(before.selected_id)
    except (Blocked,OSError) as exc:
        error(exc)
        close()
