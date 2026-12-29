"""First-run setup for the public Windows build."""
import os,json,hashlib,subprocess
from pathlib import Path
import tkinter as tk
from tkinter import ttk,messagebox
def gpu():
    try:
        r=subprocess.run(['nvidia-smi','--query-gpu=name,memory.total','--format=csv,noheader'],capture_output=True,timeout=4,creationflags=subprocess.CREATE_NO_WINDOW)
        return r.stdout.decode(errors='replace').strip().splitlines()[0]
    except Exception:return '未检测到 NVIDIA 显卡，可用内置语音'
def valid(group,count):
    return isinstance(group,str) and group.isprintable() and 1<=len(group.strip())<=60 and type(count)==int and 3<=count<=500
def configure(change=False):
    base=Path(os.environ['LOCALAPPDATA'])/'WeChatAIBot'
    path=base/'target.json'
    group,count='',3
    try:
        cfg=json.loads(path.read_text('utf8'))
        if valid(cfg['group'],cfg['count']):group,count=cfg['group'],cfg['count']
    except (OSError,ValueError,KeyError,TypeError):pass
    if not group or change:
        root=tk.Tk()
        root.title('豆灵 2.30  ·  首次配置')
        root.configure(bg='#f2f7f6',padx=28,pady=22)
        root.option_add('*Font','{Microsoft YaHei UI} 11')
        def label(s,b=False):
            tk.Label(root,text=s,bg='#f2f7f6',fg='#135951' if b else '#243b43',justify='left',wraplength=485,font=('Microsoft YaHei UI',16 if b else 10,'bold' if b else 'normal')).pack(anchor='w',pady=5)
        label('选择机器人服务的微信群',True)
        label('仅监听一个群。请使用唯一群名，人数包括机器人自己。')
        label('微信群完整名称')
        name=ttk.Entry(root,width=42)
        name.insert(0,group)
        name.pack(fill='x')
        label('群内人数（3 到 500）')
        size=ttk.Entry(root)
        size.insert(0,str(count))
        size.pack(fill='x')
        label('语音环境',True)
        label(gpu())
        lab=Path(os.environ['LOCALAPPDATA'])/'Programs'/'Qwen3-TTS-Local'
        label('内置中文语音可用  ·  '+('已找到 Serena 组件' if (lab/'relay_serena.py').exists() else 'Serena 可选安装'))
        label('下一步请绑定机器人微信号，登录自己的模型账号，核对群名后手动开始监听。问题和附件可能发送给所选模型服务。')
        ok=[]
        def save():
            g=name.get().strip()
            try:n=int(size.get())
            except ValueError:n=0
            if not valid(g,n):return messagebox.showerror('检查配置','请填写完整群名和 3 到 500 的整数人数。')
            base.mkdir(parents=True,exist_ok=True)
            path.write_text(json.dumps(dict(group=g,count=n),ensure_ascii=False),'utf8')
            ok.append((g,n))
            root.destroy()
        tk.Button(root,text='保存并打开控制台',bg='#126e61',fg='white',relief='flat',command=save,pady=8).pack(fill='x',pady=10)
        root.mainloop()
        if not ok:raise SystemExit
        group,count=ok[0]
    scope=hashlib.sha256(f'{count}:{group}'.encode()).hexdigest()[:20]
    os.environ.update(GR_GROUP=group,GR_SIZE=str(count),GR_PROFILE='WeChatAIBot-'+scope)

