"""Synthetic desktop setting integration. No Tk root, live chat, provider or key reads."""
import base64
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

from profile_memory import Candidate, Profile, member_scope, group_scope
from profile_panel import profile_targets, queue_candidate, is_enabled, edit_profiles
from fallback_panel import fallback_runtime, fallback_status_text, edit_fallback, choose_backup


def fixture(i):
    return base64.b64encode(bytes([i])*32).decode("ascii")


def rows(a=1, b=2):
    return [{"key":fixture(a),"alias":"甲方","local":"禁止向界面代入的资料卡姓名一"},
            {"key":fixture(b),"alias":"乙方","local":"禁止向界面代入的资料卡姓名二"}]


class Widget:
    def __init__(self, *_a, **kw):
        self.kw=kw
        self.value=""
        self.index=-1
        self.children={}
        self.selected=()
        self.callbacks={}
    def configure(self, **kw): self.kw.update(kw)
    config=configure
    def __setitem__(self,k,v): self.kw[k]=v
    def cget(self,k): return self.kw.get(k,"normal")
    def place(self, **kw): self.kw.update(kw)
    def place_forget(self): pass
    def get(self): return self.value
    def set(self,v): self.value=v
    def delete(self,*args):
        if len(args)==1: self.children.pop(args[0],None)
        else: self.value=""
    def insert(self,*args,**kwargs):
        if "iid" in kwargs: self.children[kwargs["iid"]]=kwargs.get("values")
        else: self.value=str(args[1])
    def current(self,i=None):
        if i is not None:
            self.index=i
            self.value=self.kw["values"][i]
        return self.index
    def bind(self, event, callback): self.callbacks[event]=callback
    def trigger(self,event): self.callbacks[event](None)
    def heading(self,*args,**kwargs): pass
    def column(self,*args,**kwargs): pass
    def get_children(self): return tuple(self.children)
    def selection(self): return self.selected
    def selection_set(self,key): self.selected=(key,)
    def selection_remove(self,*keys): self.selected=tuple(k for k in self.selected if k not in keys)
    def see(self,*a): pass
    def focus_set(self): pass
    def yview(self,*a): pass


class Window:
    def __init__(self,*args): pass
    def winfo_screenwidth(self): return 1280
    def winfo_screenheight(self): return 800
    def winfo_rootx(self): return 100
    def winfo_rooty(self): return 100
    def title(self,*a): pass
    def configure(self,*a,**k): pass
    def transient(self,*a): pass
    def geometry(self,*a): pass
    def resizable(self,*a): pass
    def grab_set(self): pass
    def protocol(self,*a): pass
    def bind(self,*a): pass
    def destroy(self): pass


def fake_panel(member_rows):
    panel=Mock()
    panel.job=None
    panel.editor=None
    panel.root=Window()
    panel.p.side_effect=lambda n:n
    panel.font.side_effect=lambda *a:("Arial",12)
    panel.members.snapshot.return_value=member_rows
    panel.profile_proposals=[]
    panel.profiles.snapshot.return_value=Profile()
    panel.profiles.inactive_count.return_value=0
    buttons={}
    def button(parent,title,action,*a,**kw):
        buttons[title]=action
        return Widget()
    panel.button.side_effect=button
    panel.label.side_effect=lambda *a:Widget()
    return panel,buttons


def provider_entry(id="one",label="测试项",model="deepseek-flash",pair_scope=None,
                   selected=True,enabled=False,consent=False,legacy=False):
    return SimpleNamespace(id=id,label=label,model=model,pair_scope=pair_scope,
                           selected=selected,enabled=enabled,consent=consent,legacy=legacy,
                           has_key=True)


def registry_status(entries=(),selected_id=None,enabled=False):
    return SimpleNamespace(entries=tuple(entries),selected_id=selected_id,enabled=enabled)


class SettingsTests(unittest.TestCase):
    def test_scopes_do_not_use_profile_card_or_alias_and_follow_pair(self):
        tgt,pair,names=profile_targets(rows())
        self.assertEqual(pair,group_scope([fixture(1),fixture(2)]))
        self.assertEqual([r[0] for r in tgt],[member_scope(fixture(1)),member_scope(fixture(2)),pair])
        self.assertEqual(names,("甲方","乙方"))
        self.assertFalse(any("资料卡" in r[1] for r in tgt))
        switched,p2,_=profile_targets(rows(1,3))
        self.assertEqual(tgt[0][0],switched[0][0])
        self.assertNotEqual(pair,p2)
        self.assertFalse(is_enabled(Profile(True,(),pair),p2))
        self.assertTrue(is_enabled(Profile(True,(),pair),pair))
        self.assertIsNone(profile_targets([{"key":fixture(1)},{}])[1])

    def test_pending_candidates_bound_and_invalidated_on_rebinding(self):
        _,pair,_=profile_targets(rows())
        own=member_scope(fixture(1))
        pending=[]
        for n in range(15):
            queue_candidate(pending,Candidate(own,"偏好",str(n),pair_scope=pair),rows())
        self.assertEqual(len(pending),10)
        self.assertFalse(queue_candidate(pending,pending[0],rows()))
        queue_candidate(pending,None,rows(1,3))
        self.assertFalse(pending)
        self.assertFalse(queue_candidate(pending,Candidate(own,"偏好","stable",pair_scope=pair),rows(1,3)))

    def test_runtime_checks_pair_and_never_decrypts_for_display(self):
        api=Mock()
        _,pair,_=profile_targets(rows())
        entry=provider_entry(pair_scope=pair,enabled=True,consent=True)
        api.status.return_value=registry_status((entry,),entry.id,True)
        api.runtime.side_effect=lambda scope:SimpleNamespace(enabled=scope==pair,consent=scope==pair,
                                                              model="deepseek-flash",pair_scope=scope)
        active=fallback_runtime(api,rows())
        api.runtime.assert_called_once_with(pair)
        self.assertTrue(active.enabled and active.consent)
        self.assertEqual(active.pair_scope,pair)
        self.assertEqual(active.model,"deepseek-flash")
        api.get_secret.assert_not_called()
        self.assertIn("已启用",fallback_status_text(api.status.return_value,pair))
        old=fallback_runtime(api,rows(1,3))
        self.assertFalse(old.enabled or old.consent)
        self.assertIn("重新同意",fallback_status_text(api.status.return_value,profile_targets(rows(1,3))[1]))
        api.get_secret.assert_not_called()

    def test_busy_guards_prevent_settings_windows(self):
        panel=Mock(job="群聊监听",editor=None)
        with patch("profile_panel.tk.Toplevel",side_effect=AssertionError),patch("fallback_panel.tk.Toplevel",side_effect=AssertionError):
            edit_profiles(panel)
            edit_fallback(panel)
        self.assertEqual(panel.log.call_count,2)

    def test_saved_authorized_entry_can_activate_without_key_or_new_consent(self):
        api=Mock()
        _,pair,_=profile_targets(rows())
        entry=provider_entry(pair_scope=pair,selected=False,consent=True)
        self.assertTrue(choose_backup(api,entry,pair))
        api.activate_saved.assert_called_once_with(entry.id,pair_scope=pair)
        api.select.assert_not_called()
        api.get_secret.assert_not_called()
        other=profile_targets(rows(1,3))[1]
        self.assertFalse(choose_backup(api,entry,other))
        api.select.assert_called_once_with(entry.id)
        api.enable.assert_not_called()

    def fake_fallback(self, entries):
        from contextlib import ExitStack
        panel,buttons=fake_panel(rows())
        panel.provider_registry.status.return_value=registry_status(entries,entries[0].id if entries else None,
                                                                    bool(entries and entries[0].enabled))
        vars=[]
        fields=[]
        combo=[]
        tree=[]
        def variable(*_a,**kw):
            v=Widget()
            v.set(kw.get("value"))
            vars.append(v)
            return v
        def field(*_a,**kw):
            v=Widget(**kw)
            fields.append(v)
            return v
        def combobox(*_a,**kw):
            v=Widget(**kw)
            combo.append(v)
            return v
        def listing(*_a,**kw):
            v=Widget(**kw)
            tree.append(v)
            return v
        ctx=ExitStack()
        self.addCleanup(ctx.close)
        for name,value in (("tk.Toplevel",Window),("tk.Checkbutton",Widget),("ttk.Scrollbar",Widget)):
            ctx.enter_context(patch("fallback_panel."+name,value))
        for name,fn in (("tk.Entry",field),("tk.BooleanVar",variable),("ttk.Combobox",combobox),("ttk.Treeview",listing)):
            ctx.enter_context(patch("fallback_panel."+name,side_effect=fn))
        error=ctx.enter_context(patch("fallback_panel.messagebox.showerror"))
        ctx.enter_context(patch("fallback_panel.messagebox.askyesno",return_value=True))
        edit_fallback(panel)
        return panel,buttons,vars,fields,combo,tree,error

    def test_fallback_window_requires_two_independent_consents_and_masks_key(self):
        entry=provider_entry()
        panel,buttons,vars,fields,combo,tree,error=self.fake_fallback((entry,))
        _,pair,_=profile_targets(rows())
        self.assertFalse(any(v.get() for v in vars))
        self.assertEqual(fields[1].cget("show"),"*")
        self.assertEqual(fields[1].get(),"")
        vars[0].set(True)
        buttons["双方同意并启用"]()
        panel.provider_registry.enable.assert_not_called()
        error.assert_called_once()
        vars[0].set(True)
        vars[1].set(True)
        buttons["双方同意并启用"]()
        panel.provider_registry.enable.assert_called_once_with(entry.id,pair_scope=pair,
                                                               consent=True,renew_consent=True)
        panel.provider_registry.get_secret.assert_not_called()

    def test_new_key_creates_independent_visible_entry_without_activation(self):
        _,pair,_=profile_targets(rows())
        existing=provider_entry(pair_scope=pair,enabled=True,consent=True)
        panel,buttons,vars,fields,combo,tree,error=self.fake_fallback((existing,))
        one=provider_entry(id="two",label="第二个选项",model="deepseek-v4-pro",selected=False)
        panel.provider_registry.add.return_value=one.id
        panel.provider_registry.status.return_value=registry_status((existing,one),existing.id,True)
        buttons["清空表单"]()
        fields[0].set(one.label)
        combo[0].set(one.model)
        fields[1].set("sk-test-fixture-only")
        buttons["保存新增"]()
        panel.provider_registry.add.assert_called_once_with(one.label,one.model,"sk-test-fixture-only")
        panel.provider_registry.enable.assert_not_called()
        panel.provider_registry.select.assert_not_called()
        panel.provider_registry.replace_key.assert_not_called()
        panel.provider_registry.get_secret.assert_not_called()
        self.assertEqual(set(tree[0].get_children()),{existing.id,one.id})
        self.assertEqual(fields[1].get(),"")
        error.assert_not_called()

    def test_reuse_key_adds_another_model_without_decrypt_or_activation(self):
        existing=provider_entry()
        panel,buttons,vars,fields,combo,tree,error=self.fake_fallback((existing,))
        one=provider_entry(id="two",label="Pro备用",model="deepseek-v4-pro",selected=False)
        panel.provider_registry.duplicate_model.return_value=one.id
        panel.provider_registry.status.return_value=registry_status((existing,one),existing.id,False)
        fields[0].set(one.label)
        combo[0].set(one.model)
        buttons["沿用选中 Key 新增"]()
        panel.provider_registry.duplicate_model.assert_called_once_with(existing.id,one.label,one.model)
        panel.provider_registry.enable.assert_not_called()
        panel.provider_registry.get_secret.assert_not_called()
        error.assert_not_called()

    def test_unsaved_form_cannot_activate_previous_key(self):
        _,pair,_=profile_targets(rows())
        entry=provider_entry(pair_scope=pair,consent=True,enabled=False)
        panel,buttons,vars,fields,combo,tree,error=self.fake_fallback((entry,))
        fields[1].set("sk-synthetic-unsaved")
        buttons["选为备用（已有授权可直接用）"]()
        error.assert_called_once()
        panel.provider_registry.activate_saved.assert_not_called()
        panel.provider_registry.select.assert_not_called()
        panel.provider_registry.get_secret.assert_not_called()
        self.assertEqual(fields[1].get(),"sk-synthetic-unsaved")

    def test_temporary_disable_differs_from_revocation(self):
        existing=provider_entry()
        panel,buttons,vars,fields,combo,tree,error=self.fake_fallback((existing,))
        buttons["暂时停用（保留同意）"]()
        buttons["停用并撤回同意"]()
        self.assertEqual([x.kwargs["revoke"] for x in panel.provider_registry.disable.call_args_list],[False,True])
        panel.provider_registry.get_secret.assert_not_called()
        error.assert_not_called()

    def test_start_requires_connected_group_and_valid_primary_model(self):
        from app import Panel
        panel=Mock(group=None,catalog=[("GPT","fixture")],job=None)
        panel.model.current.return_value=0
        Panel.update_start_state(panel)
        panel.start.configure.assert_called_with(state="disabled")
        panel.group=object()
        panel.model.current.return_value=-1
        Panel.update_start_state(panel)
        panel.start.configure.assert_called_with(state="disabled")
        panel.model.current.return_value=0
        Panel.update_start_state(panel)
        panel.start.configure.assert_called_with(state="normal")
        Panel.update_start_state(panel,force_disabled=True)
        panel.start.configure.assert_called_with(state="disabled")

    def test_group_scope_window_requires_both_checkboxes(self):
        panel,buttons=fake_panel(rows())
        _,pair,_=profile_targets(rows())
        vars=[]
        combo=[]
        def variable(*_a,**kw):
            v=Widget()
            v.set(kw.get("value"))
            vars.append(v)
            return v
        def combobox(*_a,**kw):
            v=Widget(**kw)
            combo.append(v)
            return v
        with patch("profile_panel.tk.Toplevel",Window),patch("profile_panel.tk.Entry",Widget),\
             patch("profile_panel.tk.BooleanVar",side_effect=variable),patch("profile_panel.tk.Checkbutton",Widget),\
             patch("profile_panel.ttk.Combobox",side_effect=combobox),patch("profile_panel.ttk.Treeview",Widget),\
             patch("profile_panel.ttk.Scrollbar",Widget),patch("profile_panel.messagebox.showerror") as error:
            edit_profiles(panel)
            # Trigger the selector callback by rebooting the fake combobox
            # value and opening group consent from the same captured scope.
            combo[0].current(2)
            combo[0].trigger("<<ComboboxSelected>>")
            vars[0].set(True)
            buttons["启用（须同意）"]()
            panel.profiles.set_enabled.assert_not_called()
            error.assert_called_once()
            vars[1].set(True)
            buttons["启用（须同意）"]()
            panel.profiles.set_enabled.assert_called_once_with(pair,True,consent=(True,True),pair_scope=pair)


if __name__=="__main__":
    unittest.main()
