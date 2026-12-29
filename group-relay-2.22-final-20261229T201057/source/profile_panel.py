"""Local consent and independent profile editor; never reads chat or network."""
import tkinter as tk
from tkinter import ttk, messagebox

from bridge import Blocked
from members import LABELS
from profile_memory import (Candidate, categories, member_scope, group_scope,
                            MAX_ENTRIES, MAX_TEXT)

WHITE, INK, GRAY, TEAL, SOFT, LINE = "#ffffff", "#102e2f", "#506b6b", "#087e6c", "#e6f5ef", "#d2e2df"


def profile_targets(rows):
    """UI labels are not identifiers; scopes are built only from stored keys."""
    data = (list(rows) + [{}, {}])[:2]
    names = tuple((r.get("alias") or LABELS[i]) for i, r in enumerate(data))
    keys = [r.get("key") for r in data]
    pair = group_scope(keys)
    targets = []
    for i, key in enumerate(keys):
        scope = member_scope(key)
        if scope and not any(item[0] == scope for item in targets):
            label = LABELS[i] if names[i] == LABELS[i] else f"{LABELS[i]} · {names[i]}"
            targets.append((scope, label, (names[i],)))
    if pair:
        targets.append((pair, "群档案", names))
    return tuple(targets), pair, names


def is_enabled(profile, pair):
    return bool(pair and profile.enabled and profile.pair_scope == pair)


def queue_candidate(pending, candidate, rows, limit=10):
    """At most ten unpersisted, current candidates; no text is written to logs."""
    targets, pair, _ = profile_targets(rows)
    current = {scope for scope, _, _ in targets}
    pending[:] = [v for v in pending if isinstance(v, Candidate) and
                  v.scope in current and v.pair_scope == pair and pair]
    if (isinstance(candidate, Candidate) and pair and
            candidate.pair_scope == pair and candidate.scope in current and
            candidate not in pending and len(pending) < limit):
        pending.append(candidate)
        return True
    return False


def profile_summary(profiles, rows, pending):
    targets, pair, _ = profile_targets(rows)
    active = sum(is_enabled(profiles.snapshot(scope), pair) for scope, _, _ in targets)
    return f"{active}/3 个档案启用 · {len(pending)} 项待审"


def edit_profiles(panel):
    if panel.job:
        panel.log("请先停止监听并等待任务结束，再管理档案。")
        return
    if panel.editor is not None:
        panel.editor.lift()
        return

    original = panel.members.snapshot()
    targets, pair, _ = profile_targets(original)
    scopes = [item[0] for item in targets]
    profiles = panel.profiles
    p = panel.p
    w = panel.editor = tk.Toplevel(panel.root)
    w.title("个人/群档案 · 机器人示例群")
    w.configure(bg=WHITE)
    w.transient(panel.root)
    width, height = p(770), p(620)
    x = max(0, min(w.winfo_screenwidth()-width, panel.root.winfo_rootx()+p(48)))
    y = max(8, min(w.winfo_screenheight()-height-p(55), panel.root.winfo_rooty()))
    w.geometry(f"{width}x{height}+{x}+{y}")
    w.resizable(False, False)
    w.grab_set()

    def label(text, x, y, size=13, bold=False, color=INK, wrap=0):
        return panel.label(w, text, x, y, size, bold, color, wrap)

    def button(text, action, x, y, width, *, primary=False):
        return panel.button(w, text, action, x, y, width, 32,
                            TEAL if primary else SOFT, WHITE if primary else TEAL, False)

    def error(exc):
        msg = str(exc) if isinstance(exc, Blocked) else "本机档案操作失败，原资料未授权或请重新打开核对。"
        messagebox.showerror("个人/群档案", msg, parent=w)

    def guard():
        if panel.job or panel.members.snapshot() != original:
            raise Blocked("成员或运行状态已改变，请关闭此窗口并重新核对后操作。")

    def close():
        panel.editor = None
        panel.sync_settings_summary()
        w.destroy()

    label("独立档案",24,12,21,True)
    label("保存于本机并加密。个人与群档案分开、默认关闭；只保存可公开的简短稳定资料，绝不保存整段聊天。",24,42,13,False,GRAY,715)
    label("启用后，当次发言人的个人档案与已同意的群档案才可能随本群提问发给 ChatGPT。",24,66,13,False,GRAY,715)
    label("每次开始监听，两位已绑定成员须各自发一条新的有效 @豆灵，完成本轮核对后才可使用。",24,88,12,False,GRAY,715)

    selector = ttk.Combobox(w, state="readonly", values=[v[1] for v in targets], font=panel.font(14))
    selector.place(x=p(24), y=p(115), width=p(240), height=p(30))
    status = label("", 280, 119, 13, True, TEAL, 460)
    consent_vars = [tk.BooleanVar(w, value=False), tk.BooleanVar(w, value=False)]
    boxes = []
    for i, var in enumerate(consent_vars):
        c = tk.Checkbutton(w, variable=var, bg=WHITE, fg=INK,
                           activebackground=WHITE, anchor="w", justify="left",
                           font=panel.font(12), wraplength=p(670), padx=0, pady=0)
        boxes.append(c)

    def selected():
        i = selector.current()
        return targets[i] if 0 <= i < len(targets) else (None, "", ())

    def refresh_summary():
        panel.sync_settings_summary()

    def update_list():
        scope, _, _ = selected()
        for item in tree.get_children():
            tree.delete(item)
        for item in candidates.get_children():
            candidates.delete(item)
        item_refs.clear()
        pending_refs.clear()
        if scope:
            snapshot = profiles.snapshot(scope)
            for entry in snapshot.entries:
                tree.insert("", "end", iid=entry.id, values=(entry.category, entry.text))
                item_refs[entry.id] = entry
            for i, item in enumerate(panel.profile_proposals):
                if (isinstance(item, Candidate) and item.scope == scope and
                        pair and item.pair_scope == pair):
                    key = f"pending{i}"
                    candidates.insert("", "end", iid=key, values=(item.category, item.text))
                    pending_refs[key] = item
            count.configure(text=f"{len(snapshot.entries)} / {MAX_ENTRIES} 项，待审 {len(pending_refs)} 项")
        else:
            count.configure(text="尚未核对成员")
        sync_old()
        refresh_summary()

    def refresh(reset_form=True):
        scope, _, users = selected()
        for var in consent_vars:
            var.set(False)
        for box in boxes:
            box.place_forget()
        cat.configure(state="readonly")
        content.configure(state="normal")
        cat["values"] = categories(scope)
        if reset_form:
            cat.set("")
            content.delete(0, "end")
        active = False
        if scope:
            current = profiles.snapshot(scope)
            active = is_enabled(current, pair)
            text = ("已启用 · 仅当前成员组合" if active else
                    "需重新授权 · 成员组合已变" if current.enabled else
                    "未启用 · 不发送资料")
            if not pair:
                text = "等待双方绑定 · 只可管理本机旧资料"
            status.configure(text=text)
            for i, name in enumerate(users):
                boxes[i].configure(text=f"{name} 本人确认：允许此档案资料随当前群提问发给 ChatGPT，并可由另一位群员知晓。")
                boxes[i].place(x=p(24), y=p(151+i*27), width=p(700), height=p(26))
        else:
            status.configure(text="请先设置成员称呼或等待成员识别")
        enabled = bool(scope and pair)
        for widget in (cat, content, add, modify, approve):
            widget.configure(state=("readonly" if widget is cat else "normal") if active else "disabled")
        for widget in (disable, delete, clear, erase):
            widget.configure(state="normal" if scope else "disabled")
        enable.configure(state="normal" if enabled else "disabled")
        reject.configure(state="normal" if scope else "disabled")
        update_list()

    def drop_pending(scope):
        panel.profile_proposals[:] = [item for item in panel.profile_proposals if item.scope != scope]

    def changed(scope, msg, drop=False):
        if drop:
            drop_pending(scope)
        panel.preferences.clear_recent()
        panel.log(msg)
        refresh()

    def authorize():
        scope, _, users = selected()
        try:
            guard()
            if not scope or not pair or not users or not all(consent_vars[i].get() for i in range(len(users))):
                raise Blocked("启用前须由该档案本人确认；群档案必须两位成员分别确认。")
            consent = True if len(users)==1 else (True, True)
            profiles.set_enabled(scope, True, consent=consent, pair_scope=pair)
            changed(scope, "档案已对当前成员组合启用。", drop=True)
        except (Blocked, OSError) as exc:
            error(exc)

    def disable_profile():
        scope, _, _ = selected()
        try:
            guard()
            if not scope:
                return
            profiles.set_enabled(scope, False)
            changed(scope, "档案已停用，保留本机资料，不再随提问发送。", drop=True)
        except (Blocked, OSError) as exc:
            error(exc)

    def sync_old():
        try:
            num = profiles.inactive_count(scopes)
            old_count.configure(text=f"换绑旧档案：{num} 个")
            old_delete.configure(state="normal" if num else "disabled")
        except (Blocked, OSError):
            old_count.configure(text="旧档案状态待核对")
            old_delete.configure(state="disabled")

    def remove_old():
        try:
            guard()
            num = profiles.inactive_count(scopes)
            if num and messagebox.askyesno("清理旧档案",
                    f"永久删除 {num} 个不属于当前绑定的档案及其同意记录？此操作不可撤回。",
                    parent=w, default="no"):
                profiles.erase_inactive(scopes)
                panel.profile_proposals[:] = [v for v in panel.profile_proposals if v.scope in scopes]
                panel.preferences.clear_recent()
                panel.log("已清理换绑旧档案。")
                refresh()
        except (Blocked, OSError) as exc:
            error(exc)

    def selected_entry():
        vals = tree.selection()
        return item_refs.get(vals[0]) if vals else None

    def select_fact(_=None):
        e = selected_entry()
        if e and content.cget("state") != "disabled":
            cat.set(e.category)
            content.delete(0, "end")
            content.insert(0, e.text)

    def put(editing=False):
        scope, _, _ = selected()
        e = selected_entry()
        try:
            guard()
            if not scope or not is_enabled(profiles.snapshot(scope), pair):
                raise Blocked("请先启用该档案并确认当前成员组合。")
            if editing and not e:
                raise Blocked("请先选择要修改的资料。")
            profiles.put(scope, cat.get(), content.get().strip(), entry_id=e.id if editing else None)
            changed(scope, "档案资料已在本机保存。", drop=editing)
        except (Blocked, OSError) as exc:
            error(exc)

    def remove():
        scope, _, _ = selected()
        e = selected_entry()
        try:
            guard()
            if e and messagebox.askyesno("删除资料","确定删除当前选中的资料？",parent=w,default="no"):
                profiles.delete(scope, e.id)
                changed(scope, "已删除选中档案资料。", drop=True)
        except (Blocked, OSError) as exc:
            error(exc)

    def wipe(erase_it):
        scope, _, _ = selected()
        try:
            guard()
            if not scope:
                return
            msg = ("永久清除所选档案及其启用授权？" if erase_it else
                   "清空所选档案的全部资料（保留启用授权）？")
            if messagebox.askyesno("清理档案",msg+" 此操作不可撤回。",parent=w,default="no"):
                (profiles.erase if erase_it else profiles.clear)(scope)
                changed(scope,"已清除档案及授权。" if erase_it else "已清空档案资料。",drop=True)
        except (Blocked, OSError) as exc:
            error(exc)

    def review(accept):
        selection = candidates.selection()
        item = pending_refs.get(selection[0]) if selection else None
        if not item:
            return
        scope, _, _ = selected()
        try:
            guard()
            if item.scope != scope or item.pair_scope != pair:
                raise Blocked("候选的成员组合已改变，只能拒绝。")
            if accept:
                if not is_enabled(profiles.snapshot(scope), pair):
                    raise Blocked("请先确认该档案本轮启用授权。")
                if not messagebox.askyesno("审核档案候选",
                        "确认这是本人认可、可公开的稳定资料，允许保存并随当前群提问发给 ChatGPT？",
                        parent=w, default="no"):
                    return
                profiles.approve(item, pair_scope=pair)
                panel.preferences.clear_recent()
            if item in panel.profile_proposals:
                panel.profile_proposals.remove(item)
            panel.log("已通过档案候选审核。" if accept else "已拒绝档案候选，未保存。")
            update_list()
        except (Blocked, OSError) as exc:
            error(exc)

    enable = button("启用（须同意）",authorize,24,210,160,primary=True)
    disable = button("停用",disable_profile,195,210,92)
    clear = button("清空资料",lambda:wipe(False),298,210,105)
    erase = button("清除档案和授权",lambda:wipe(True),414,210,160)
    count = label("",588,218,12,False,GRAY)
    panel.line(w,24,250,720)

    def table(y, height, title):
        label(title,24,y,14,True)
        actual = ttk.Treeview(w, columns=("cat","text"), show="headings",
                              selectmode="browse", height=3)
        actual.heading("cat",text="分类")
        actual.heading("text",text="资料")
        actual.column("cat",width=p(92),stretch=False)
        actual.column("text",width=p(588),stretch=True)
        actual.place(x=p(24),y=p(y+22),width=p(704),height=p(height))
        bar = ttk.Scrollbar(w,orient="vertical",command=actual.yview)
        bar.place(x=p(728),y=p(y+22),width=p(13),height=p(height))
        actual.configure(yscrollcommand=bar.set)
        return actual

    tree = table(263,94,"本机档案资料")
    item_refs = {}
    cat = ttk.Combobox(w,state="readonly",font=panel.font(12))
    cat.place(x=p(24),y=p(388),width=p(112),height=p(31))
    content = tk.Entry(w,font=panel.font(13),bg="#eff4f3",fg=INK)
    content.place(x=p(145),y=p(388),width=p(324),height=p(31))
    add = button("新增",lambda:put(False),478,388,80)
    modify = button("保存修改",lambda:put(True),566,388,93)
    delete = button("删除",remove,667,388,76)
    tree.bind("<<TreeviewSelect>>",select_fact)

    candidates = table(433,69,"待审资料建议 · 未批准不会保存")
    pending_refs = {}
    approve = button("审核并保存",lambda:review(True),24,534,116,primary=True)
    reject = button("拒绝选中",lambda:review(False),151,534,104)
    old_count = label("",269,541,12,False,GRAY)
    old_delete = button("清除换绑旧档案",remove_old,420,534,160)
    button("关闭",close,657,578,85)
    label(f"每项不超过 {MAX_TEXT} 字；关闭窗口后才能重新开始监听。",24,585,12,False,GRAY)
    if targets:
        selector.current(0)
    selector.bind("<<ComboboxSelected>>",lambda _:refresh())
    w.protocol("WM_DELETE_WINDOW",close)
    w.bind("<Escape>",lambda _:close())
    refresh()
